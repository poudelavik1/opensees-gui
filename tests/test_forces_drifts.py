"""Member force diagrams and storey drifts, checked against hand formulas, beam
theory (dM/dx = V) and a separate numpy response spectrum calculation."""

import math

import numpy as np
import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import GridSystem, Model
from opensees_gui.core.results import diagram_ends, storey_pairs
from opensees_gui.core.spectrum import cqc_coefficient, design_sa
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")

E, G, g = 2.0e8, 7.7e7, 9.81


def run(m, tmp_path, name="model.py"):
    script = tmp_path / name
    script.write_text(generate_script(m), encoding="utf-8")
    result = run_script(script)
    assert result.ok, result.stdout + result.stderr
    return result.results


def ends(r, tag, comp):
    return diagram_ends(r["member_forces"][str(tag)], comp)


def test_cantilever_column_and_beam_theory(tmp_path):
    """Column fixed at the base, sideways load P in X and axial load: the base moment
    is P L, the tip moment 0, the shear P along the column, N the axial load. Every
    diagram obeys dMz/dx = Vy and dMy/dx = -Vz."""
    L, P, N = 4.0, 30.0, -200.0
    m = Model()
    base, top = m.add_node(0, 0, 0, (1,) * 6), m.add_node(0, 0, L)
    s = m.add_section(E=E, G=G, A=0.02, Iy=2e-4, Iz=3e-4, J=1e-4)
    e = m.add_element(base.tag, top.tag, s.tag)
    m.add_load(top.tag, Fx=P, Fy=0.4 * P, Fz=N)
    r = run(m, tmp_path)
    n_i, n_j = ends(r, e.tag, "N")
    assert n_i == pytest.approx(N) and n_j == pytest.approx(N)        # compression < 0
    my_i, my_j = ends(r, e.tag, "My")         # columns: X load bends about local y
    assert abs(my_i) == pytest.approx(P * L, rel=1e-9) and abs(my_j) < 1e-9
    vz_i, vz_j = ends(r, e.tag, "Vz")
    assert abs(vz_i) == pytest.approx(P) and vz_i == pytest.approx(vz_j)
    mz_i, mz_j = ends(r, e.tag, "Mz")
    vy_i, _ = ends(r, e.tag, "Vy")
    assert abs(mz_i) == pytest.approx(0.4 * P * L, rel=1e-9)
    assert mz_j - mz_i == pytest.approx(vy_i * L, rel=1e-9)       # dMz/dx = Vy
    assert my_j - my_i == pytest.approx(-vz_i * L, rel=1e-9)      # dMy/dx = -Vz


def test_simply_supported_beam_midspan_load(tmp_path):
    """Beam on pins, point load at midspan: M = P L / 4 there, 0 at the supports;
    shear P / 2 on each half."""
    L, P = 8.0, 40.0
    m = Model()
    a = m.add_node(0, 0, 0, (1, 1, 1, 1, 0, 0))     # pin (torsion held)
    mid = m.add_node(L / 2, 0, 0)
    b = m.add_node(L, 0, 0, (0, 1, 1, 0, 0, 0))     # roller
    s = m.add_section(E=E, G=G, A=0.01, Iy=1e-5, Iz=2e-4, J=1e-6)
    e1 = m.add_element(a.tag, mid.tag, s.tag)
    e2 = m.add_element(mid.tag, b.tag, s.tag)
    m.add_load(mid.tag, Fz=-P)
    r = run(m, tmp_path)
    m1, m2 = ends(r, e1.tag, "Mz"), ends(r, e2.tag, "Mz")
    assert abs(m1[0]) < 1e-9 and abs(m2[1]) < 1e-9
    assert abs(m1[1]) == pytest.approx(P * L / 4) and m1[1] == pytest.approx(m2[0])
    v1, v2 = ends(r, e1.tag, "Vy"), ends(r, e2.tag, "Vy")
    assert abs(v1[0]) == pytest.approx(P / 2) and v1[0] == pytest.approx(-v2[0])


def shear_building(h=3.0, I=1e-4, span=5.0):
    """Two storeys, two columns each, rigid beams: storey stiffness 2 x 12EI/h^3."""
    m = Model()
    m.grid = GridSystem.uniform(nx=2, dx=span, ny=1, n_stories=2, height=h)
    nodes = {}
    for x in (0.0, span):
        nodes[x, 0] = m.add_node(x, 0, 0, (1,) * 6)
        for k in (1, 2):
            nodes[x, k] = m.add_node(x, 0, k * h)
    col = m.add_section(E=E, G=G, A=100.0, Iy=I, Iz=100 * I, J=1.0)
    beam = m.add_section(E=E, G=G, A=100.0, Iy=1.0, Iz=1.0e4, J=1.0)
    cols = []
    for x in (0.0, span):
        for k in (1, 2):
            cols.append(m.add_element(nodes[x, k - 1].tag, nodes[x, k].tag, col.tag))
    for k in (1, 2):
        m.add_element(nodes[0.0, k].tag, nodes[span, k].tag, beam.tag)
    return m, nodes, cols, 2 * 12 * E * I / h ** 3


def test_portal_column_forces_and_storey_drifts(tmp_path):
    """Loads F at both floors: storey shears 2F and F, drifts V / k, column moments
    V/2 x h/2 at both ends (inflection at mid-height), shears V/2."""
    h, F = 3.0, 25.0
    m, nodes, cols, k = shear_building(h)
    for x in (0.0,):
        m.add_load(nodes[x, 1].tag, Fx=F)
        m.add_load(nodes[x, 2].tag, Fx=F)
    r = run(m, tmp_path)
    drifts = {d["story"]: d for d in r["drifts"]}
    assert drifts["Story1"]["drift_x"] == pytest.approx(2 * F / k, rel=1e-3)
    assert drifts["Story2"]["drift_x"] == pytest.approx(F / k, rel=1e-3)
    assert drifts["Story1"]["ratio_x"] == pytest.approx(2 * F / k / h, rel=1e-3)
    assert drifts["Story2"]["drift_y"] == pytest.approx(0.0, abs=1e-12)
    first_storey_col = cols[0]
    my = ends(r, first_storey_col.tag, "My")
    assert abs(my[0]) == pytest.approx(F * h / 2, rel=1e-3)      # (2F / 2) x h / 2
    assert abs(my[1]) == pytest.approx(F * h / 2, rel=1e-3)
    assert abs(ends(r, first_storey_col.tag, "Vz")[0]) == pytest.approx(F, rel=1e-3)


def test_storey_pairs():
    m, nodes, _, _ = shear_building()
    pairs = storey_pairs(m)
    assert [p[0] for p in pairs] == ["Story1", "Story2"]
    assert pairs[0][3] == [(nodes[0.0, 1].tag, nodes[0.0, 0].tag),
                           (nodes[5.0, 1].tag, nodes[5.0, 0].tag)]


def test_time_history_drift_envelope_is_the_peak(tmp_path):
    """One storey, one mass: the drift envelope is the largest displacement."""
    m = Model()
    m.grid = GridSystem.uniform(nx=1, ny=1, n_stories=1, height=3.0)
    base, top = m.add_node(0, 0, 0, (1,) * 6), m.add_node(0, 0, 3.0)
    top.mass = 12.0
    s = m.add_section(E=E, G=G, A=0.01, Iy=2e-5, Iz=8e-5, J=1e-5)
    m.add_element(base.tag, top.tag, s.tag)
    a = m.analysis
    a.kind, a.duration = "Time history", 6.0
    r = run(m, tmp_path)
    h = r["time_history"]
    assert r["drifts"][0]["drift_x"] == pytest.approx(max(abs(u) for u in h["displacement"]))
    assert "peak response" in r["forces_note"]
    base_moment = abs(ends(r, 1, "My")[0])
    assert base_moment == pytest.approx(3 * E * 2e-5 / 9.0 * abs(h["peak_displacement"]),
                                        rel=1e-6)   # M = k u L = 3EI/L^2 u


def test_response_spectrum_drifts_and_forces_against_numpy(tmp_path):
    """Two-storey shear building: per-mode drifts and base column moments from a
    separate numpy modal calculation, combined by CQC, equal the app's."""
    h, mass = 3.0, 20.0
    m, nodes, cols, k = shear_building(h)
    for x in (0.0, 5.0):
        for lvl in (1, 2):
            nodes[x, lvl].mass = mass / 2
    a = m.analysis
    a.kind, a.n_modes, a.direction, a.masses_from_loads = "Response spectrum", 6, "X", False
    r = run(m, tmp_path)

    K = np.array([[2 * k, -k], [-k, k]])
    M = np.diag([mass, mass])
    w2, vecs = np.linalg.eig(np.linalg.solve(M, K))
    order = np.argsort(w2)
    omegas = np.sqrt(w2[order])
    drift1, drift2, moments = [], [], []
    for n in range(2):
        phi = vecs[:, order[n]]
        gamma = (M @ phi).sum() / (phi @ M @ phi)
        sa = design_sa(2 * math.pi / omegas[n], 1.0, 0.6, 8.0) * g
        u = gamma * phi * sa / omegas[n] ** 2
        drift1.append(u[0])
        drift2.append(u[1] - u[0])
        moments.append(k * u[0] / 2 * h / 2)      # storey shear / 2 columns x h / 2
    rho = np.array([[cqc_coefficient(wi, wj, 0.05) for wj in omegas] for wi in omegas])

    def cqc(v):
        v = np.array(v)
        return math.sqrt(v @ rho @ v)
    drifts = {d["story"]: d for d in r["drifts"]}
    assert drifts["Story1"]["drift_x"] == pytest.approx(cqc(drift1), rel=1e-4)
    assert drifts["Story2"]["drift_x"] == pytest.approx(cqc(drift2), rel=1e-4)
    assert abs(ends(r, cols[0].tag, "My")[0]) == pytest.approx(cqc(moments), rel=1e-3)
    assert "no sign" in r["forces_note"]


def test_spectrum_forces_are_marked_unsigned(tmp_path):
    m, nodes, cols, k = shear_building()
    for x in (0.0, 5.0):
        for lvl in (1, 2):
            nodes[x, lvl].mass = 10.0
    a = m.analysis
    a.kind, a.n_modes, a.masses_from_loads = "Response spectrum", 4, False
    r = run(m, tmp_path)
    assert r["forces_signed"] is False
    assert all(v >= 0 for f in r["member_forces"].values() for v in f)
    static = Model.from_dict(m.to_dict())
    static.analysis.kind = "Static"
    static.add_load(nodes[0.0, 2].tag, Fx=10.0)
    assert run(static, tmp_path, "static.py")["forces_signed"] is True
