"""The live mode shape viewer's background analysis gives the regular modal results."""

import math

import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import FrameParameters, Model, build_frame
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")
mode_viewer = pytest.importorskip("opensees_gui.gui.mode_viewer")


def test_background_run_equals_modal_analysis(tmp_path):
    m = build_frame(FrameParameters())
    modal, error = mode_viewer.run_modal(m.to_dict(), 6)
    assert error is None and len(modal["modes"]) == 6
    m.analysis.kind, m.analysis.n_modes = "Modal", 6
    script = tmp_path / "modal.py"
    script.write_text(generate_script(m), encoding="utf-8")
    ref = run_script(script).results["modal"]["modes"]
    for a, b in zip(modal["modes"], ref):
        assert a["period"] == pytest.approx(b["period"], rel=1e-12)
        assert a["mass_ratio"] == pytest.approx(b["mass_ratio"], abs=1e-12)


def test_doubling_stiffness_shortens_the_period_by_root_two():
    """One mass on a cantilever: T = 2 pi sqrt(m / k), k = 3 E I / L^3."""
    m = Model()
    base, top = m.add_node(0, 0, 0, (1,) * 6), m.add_node(0, 0, 3.0)
    top.mass = 10.0
    s = m.add_section(E=2e8, G=7.7e7, A=1.0, Iy=2e-5, Iz=1e-3, J=1e-3)
    m.add_element(base.tag, top.tag, s.tag)
    first, _ = mode_viewer.run_modal(m.to_dict(), 1)
    s.Iy *= 2
    second, _ = mode_viewer.run_modal(m.to_dict(), 1)
    t1, t2 = first["modes"][0]["period"], second["modes"][0]["period"]
    assert t1 == pytest.approx(2 * math.pi * math.sqrt(10.0 / (3 * 2e8 * 2e-5 / 27)), rel=1e-9)
    assert t1 / t2 == pytest.approx(math.sqrt(2), rel=1e-9)


def test_model_without_mass_reports_why():
    m = Model()
    a, b = m.add_node(0, 0, 0, (1,) * 6), m.add_node(0, 0, 3.0)
    m.add_element(a.tag, b.tag, m.add_section().tag)
    modal, error = mode_viewer.run_modal(m.to_dict(), 3)
    assert modal is None and "needs mass" in error
