"""Member (distributed) loads, checked against beam formulas, equilibrium and the
internal-force sign conventions."""

import math

import numpy as np
import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import FrameParameters, Model, build_frame
from opensees_gui.core.member_loads import (diagram_along, local_axes, member_load_global,
                                            member_load_local)
from opensees_gui.core.results import COMPONENTS, diagram_ends
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")

E, G, I, A = 2.0e8, 7.7e7, 2.0e-4, 0.01


def run(m, tmp_path, name="model.py"):
    script = tmp_path / name
    script.write_text(generate_script(m), encoding="utf-8")
    result = run_script(script)
    assert result.ok, result.stdout + result.stderr
    return result.results


def beam(L, supports, n_elements=1):
    """Horizontal beam along X, strong axis Iz in vertical bending."""
    m = Model()
    xs = np.linspace(0, L, n_elements + 1)
    nodes = [m.add_node(x, 0, 0) for x in xs]
    s = m.add_section(E=E, G=G, A=A, Iy=I / 10, Iz=I, J=1e-5)
    elems = [m.add_element(a.tag, b.tag, s.tag) for a, b in zip(nodes, nodes[1:])]
    for node, fix in zip((nodes[0], nodes[-1]), supports):
        if fix:
            node.fixity = fix
    return m, nodes, elems


PIN = (1, 1, 1, 1, 0, 0)
ROLLER = (0, 1, 1, 0, 0, 0)
FIXED = (1,) * 6


def mid_value(r, e, comp, L):
    w = r["member_loads"].get(str(e.tag))
    xs, v = diagram_along(r["member_forces"][str(e.tag)], comp, w, L, 11)
    return v


def test_simply_supported_udl(tmp_path):
    L, w = 8.0, -12.0
    m, nodes, (e1, e2) = beam(L, (PIN, ROLLER), 2)
    for e in (e1, e2):
        m.add_member_load(e.tag, "Global Z", w)
    r = run(m, tmp_path)
    mid = nodes[1].tag
    assert r["displacements"][str(mid)][2] == pytest.approx(5 * w * L ** 4 / (384 * E * I),
                                                            rel=1e-9)
    assert sum(v[2] for v in r["reactions"].values()) == pytest.approx(-w * L)
    m1 = mid_value(r, e1, "Mz", L / 2)
    assert abs(m1[0]) < 1e-9 and abs(m1[-1]) == pytest.approx(abs(w) * L ** 2 / 8)


def test_simply_supported_one_element_diagram(tmp_path):
    """One element: the midspan value comes from the curve, not from a node."""
    L, w = 6.0, -10.0
    m, _, (e,) = beam(L, (PIN, ROLLER))
    m.add_member_load(e.tag, "Global Z", w)
    r = run(m, tmp_path)
    v = mid_value(r, e, "Mz", L)
    assert abs(v[5]) == pytest.approx(abs(w) * L ** 2 / 8, rel=1e-9)     # station 5 = L/2
    vy = mid_value(r, e, "Vy", L)
    assert abs(vy[0]) == pytest.approx(abs(w) * L / 2) and abs(vy[5]) < 1e-9


def test_fixed_fixed_udl(tmp_path):
    L, w = 6.0, -20.0
    m, nodes, (e1, e2) = beam(L, (FIXED, FIXED), 2)
    for e in (e1, e2):
        m.add_member_load(e.tag, "Global Z", w)
    r = run(m, tmp_path)
    assert r["displacements"][str(nodes[1].tag)][2] == pytest.approx(
        w * L ** 4 / (384 * E * I), rel=1e-9)
    v = mid_value(r, e1, "Mz", L / 2)
    assert abs(v[0]) == pytest.approx(abs(w) * L ** 2 / 12, rel=1e-9)     # support
    assert abs(v[-1]) == pytest.approx(abs(w) * L ** 2 / 24, rel=1e-9)    # midspan
    assert v[0] * v[-1] < 0                                                # opposite signs


def test_cantilever_udl(tmp_path):
    L, w = 4.0, -5.0
    m, nodes, (e,) = beam(L, (FIXED, None))
    m.add_member_load(e.tag, "Global Z", w)
    r = run(m, tmp_path)
    assert r["displacements"][str(nodes[-1].tag)][2] == pytest.approx(
        w * L ** 4 / (8 * E * I), rel=1e-9)
    mz, vy = mid_value(r, e, "Mz", L), mid_value(r, e, "Vy", L)
    assert abs(mz[0]) == pytest.approx(abs(w) * L ** 2 / 2) and abs(mz[-1]) < 1e-9
    assert abs(vy[0]) == pytest.approx(abs(w) * L) and abs(vy[-1]) < 1e-9


def test_inclined_member_and_column(tmp_path):
    """Global Z on a sloping member is per metre of its length: total = w x length.
    A sideways Global X load on a column: base shear w H, base moment w H^2 / 2."""
    m = Model()
    a, b = m.add_node(0, 0, 0, FIXED), m.add_node(3, 0, 4)          # 5 m long, sloping
    s = m.add_section(E=E, G=G, A=A, Iy=I, Iz=I, J=1e-5)
    e = m.add_element(a.tag, b.tag, s.tag)
    m.add_member_load(e.tag, "Global Z", -7.0)
    r = run(m, tmp_path)
    assert r["reactions"][str(a.tag)][2] == pytest.approx(7.0 * 5.0)
    assert r["reactions"][str(a.tag)][0] == pytest.approx(0.0, abs=1e-9)

    m = Model()
    a, b = m.add_node(0, 0, 0, FIXED), m.add_node(0, 0, 3.5)
    e = m.add_element(a.tag, b.tag, m.add_section(E=E, G=G, A=A, Iy=I, Iz=I, J=1e-5).tag)
    m.add_member_load(e.tag, "Global X", 4.0)
    r = run(m, tmp_path, "column.py")
    assert r["reactions"][str(a.tag)][0] == pytest.approx(-4.0 * 3.5)
    my = mid_value(r, e, "My", 3.5)
    assert abs(my[0]) == pytest.approx(4.0 * 3.5 ** 2 / 2) and abs(my[-1]) < 1e-9


def test_diagram_curves_end_at_the_end_forces(tmp_path):
    """A 3D frame with member loads in every direction: for every member and every
    component, the curve from end i reaches exactly the end-j force (sign conventions)."""
    m = build_frame(FrameParameters(bays_x=1, bays_y=1, stories=2))
    for k, (tag, e) in enumerate(sorted(m.elements.items())):
        direction = ["Global Z", "Global X", "Global Y", "Local y", "Local z", "Local x"][k % 6]
        m.add_member_load(tag, direction, (-1) ** k * (3.0 + k))
    r = run(m, tmp_path)
    for tag, e in m.elements.items():
        L = m.element_length(e)
        f = r["member_forces"][str(tag)]
        for comp in COMPONENTS:
            _, values = diagram_along(f, comp, r["member_loads"].get(str(tag)), L)
            assert values[-1] == pytest.approx(diagram_ends(f, comp)[1], rel=1e-6, abs=1e-6)
    force = np.zeros(3)                                   # and everything balances
    for reaction in r["reactions"].values():
        force += reaction[:3]
    for load in m.loads.values():
        force += load.values[:3]
    for ml in m.member_loads.values():
        force += member_load_global(m, ml) * m.element_length(m.elements[ml.member])
    assert np.abs(force).max() < 1e-6


def test_local_direction_equals_its_global_equivalent(tmp_path):
    m, nodes, (e,) = beam(5.0, (FIXED, None))
    x, y, z = local_axes(m, e)
    m.add_member_load(e.tag, "Local y", 6.0)
    r1 = run(m, tmp_path, "local.py")
    assert member_load_local(m, m.member_loads[1]) == pytest.approx((6.0, 0.0, 0.0))
    g = Model.from_dict(m.to_dict())
    g.member_loads.clear()
    for k, axis in enumerate("XYZ"):
        if abs(6.0 * y[k]) > 1e-12:
            g.add_member_load(e.tag, f"Global {axis}", 6.0 * y[k])
    r2 = run(g, tmp_path, "global.py")
    tip = str(nodes[-1].tag)
    assert r2["displacements"][tip] == pytest.approx(r1["displacements"][tip], rel=1e-9,
                                                     abs=1e-15)


def test_masses_save_undo_and_delete():
    m, nodes, (e1, e2) = beam(8.0, (PIN, ROLLER), 2)
    m.add_member_load(e1.tag, "Global Z", -9.81)          # 4 m x 9.81 / 9.81 = 4 t
    masses = m.node_masses()
    assert sum(masses.values()) == pytest.approx(4.0)
    assert masses[nodes[0].tag] == pytest.approx(2.0) and masses[nodes[1].tag] == pytest.approx(2.0)
    assert Model.from_dict(m.to_dict()).member_loads == m.member_loads
    m.remove_element(e1.tag)
    assert not m.member_loads
    with pytest.raises(ValueError):
        m.add_member_load(99)


def test_fiber_beam_with_udl(tmp_path):
    """Steel fiber beam, simply supported, elastic range: 5 w L^4 / (384 E I)."""
    L, w = 6.0, -8.0
    m = Model()
    a, mid, b = m.add_node(0, 0, 0, PIN), m.add_node(L / 2, 0, 0), m.add_node(L, 0, 0, ROLLER)
    s = m.add_fiber_section(shape="Steel I")
    for i, j in ((a, mid), (mid, b)):
        e = m.add_element(i.tag, j.tag, s.tag)
        m.add_member_load(e.tag, "Global Z", w)
    sec = m.sections[s.tag]
    I_strong = (sec.b * sec.d ** 3 - (sec.b - sec.tw) * (sec.d - 2 * sec.tf) ** 3) / 12
    r = run(m, tmp_path)
    assert r["displacements"][str(mid.tag)][2] == pytest.approx(
        5 * w * L ** 4 / (384 * sec.E * I_strong), rel=0.02)


def test_pushover_keeps_gravity_member_loads_only(tmp_path):
    m = build_frame(FrameParameters(bays_x=1, bays_y=1, stories=1))
    beam_tag = next(t for t, e in m.elements.items()
                    if m.nodes[e.node_i].z == m.nodes[e.node_j].z)
    m.add_member_load(beam_tag, "Global Z", -10.0)
    m.add_member_load(beam_tag, "Global X", 5.0)
    m.analysis.kind, m.analysis.target_displacement, m.analysis.pushover_steps = \
        "Pushover", 0.02, 5
    script = generate_script(m)
    assert script.count("ops.eleLoad") == 1 and "1 horizontal member load(s) left out" in script
    r = run(m, tmp_path)
    assert r["pushover"]["steps_done"] == 5
