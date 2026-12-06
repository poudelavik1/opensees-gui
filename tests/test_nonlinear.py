"""Nonlinear members (fiber sections) and pushover, checked against hand calculations."""

import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import Model
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")

L = 3.0
D, B, TF, TW = 0.40, 0.20, 0.015, 0.010
E, FY = 2.0e8, 3.45e5
I_STRONG = (B * D ** 3 - (B - TW) * (D - 2 * TF) ** 3) / 12
Z_STRONG = B * TF * (D - TF) + TW * (D - 2 * TF) ** 2 / 4      # plastic modulus


def cantilever(**section):
    """Fiber column, fixed at the base. Its strong axis (local z) takes sway in Y."""
    m = Model()
    base = m.add_node(0, 0, 0, (1,) * 6)
    top = m.add_node(0, 0, L)
    s = m.add_fiber_section(name="W", **section)
    m.add_element(base.tag, top.tag, s.tag, "Linear")
    return m, top.tag


def solve(m, tmp_path):
    script = tmp_path / "model.py"
    script.write_text(generate_script(m), encoding="utf-8")
    result = run_script(script)
    assert result.results is not None, result.stderr
    return result


def test_steel_fiber_column_elastic_range(tmp_path):
    m, top = cantilever(shape="Steel I", d=D, b=B, tf=TF, tw=TW, E=E, fy=FY)
    P = 5.0                                                    # far below yield
    m.add_load(top, Fy=P)
    r = solve(m, tmp_path)
    assert r.ok
    uy = r.results["displacements"][str(top)][1]
    assert abs(uy) == pytest.approx(P * L ** 3 / (3 * E * I_STRONG), rel=0.02)


def test_steel_pushover_reaches_plastic_moment(tmp_path):
    m, top = cantilever(shape="Steel I", d=D, b=B, tf=TF, tw=TW, E=E, fy=FY,
                        hardening=0.001)
    a = m.analysis
    a.kind, a.direction, a.target_displacement, a.pushover_steps = "Pushover", "Y", 0.15, 150
    r = solve(m, tmp_path)
    assert r.ok, r.stdout + r.stderr
    curve = r.results["pushover"]
    assert curve["steps_done"] == 150 and curve["node"] == top
    disp, shear = curve["displacement"], curve["base_shear"]
    assert disp[-1] == pytest.approx(0.15, rel=1e-6)
    # first step is elastic: stiffness 3EI/L^3
    assert shear[1] / disp[1] == pytest.approx(3 * E * I_STRONG / L ** 3, rel=0.03)
    # it levels off at the plastic capacity Mp / L = fy Z / L
    vp = FY * Z_STRONG / L
    assert 0.97 * vp < max(shear) < 1.10 * vp
    assert shear[-1] - shear[len(shear) // 2] < 0.05 * vp      # plateau, not still rising


def test_rc_column_pushover(tmp_path):
    m, top = cantilever(shape="RC rectangle", d=0.5, b=0.3, cover=0.05, bars=3,
                        bar_area=4.9e-4, fc=3.0e4, fy=4.2e5)
    m.add_load(top, Fz=-200.0)                                 # some axial load
    a = m.analysis
    a.kind, a.direction, a.target_displacement, a.pushover_steps = "Pushover", "Y", 0.08, 80
    r = solve(m, tmp_path)
    curve = r.results["pushover"]
    assert curve["steps_done"] > 40, r.stdout
    # rough capacity: tension bars times lever arm between the bar layers
    mn = 3 * 4.9e-4 * 4.2e5 * (0.5 - 2 * 0.05)
    assert 0.7 * mn / L < max(curve["base_shear"]) < 1.6 * mn / L


def test_fiber_sections_save_and_validate():
    m, _ = cantilever(shape="RC rectangle", d=0.5, b=0.3)
    copy = Model.from_dict(m.to_dict())
    assert copy.sections[1] == m.sections[1]
    m.sections[1].cover = 0.3                                  # bars outside the section
    assert any("cover" in p for p in m.validate())
    m.analysis.kind = "Pushover"
    m.analysis.control_node = 99
    assert any("control node 99" in p for p in m.validate())
