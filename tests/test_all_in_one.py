"""The all-in-one example: it must be up to date with its builder script, and every
analysis type must run on it with physically sensible results."""

import tempfile
from pathlib import Path

import numpy as np
import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import load_model
from opensees_gui.core.model import FiberSection
from opensees_gui.core.opensees_import import import_opensees_script
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
PROJECT = EXAMPLES / "all_in_one.osg.json"


def run(kind, tmp_path, **settings):
    m = load_model(PROJECT)
    m.analysis.kind = kind
    for k, v in settings.items():
        setattr(m.analysis, k, v)
    script = tmp_path / f"{kind.replace(' ', '_')}.py"
    script.write_text(generate_script(m), encoding="utf-8")
    result = run_script(script)
    assert result.ok, result.stdout[-800:] + result.stderr[-800:]
    return m, result.results


def test_example_file_matches_its_builder():
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_all_in_one",
                                                  EXAMPLES / "make_all_in_one.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.build().to_dict() == load_model(PROJECT).to_dict()


def test_example_uses_every_kind_of_input():
    m = load_model(PROJECT)
    assert m.validate() == []
    kinds = {type(s).__name__ for s in m.sections.values()}
    assert kinds == {"ElasticSection", "FiberSection"}
    assert {s.shape for s in m.sections.values() if isinstance(s, FiberSection)} == \
        {"Steel I", "RC rectangle"}
    assert len(m.grid.stories) == 4 and len({round(b.elevation - a.elevation, 6) for a, b in
                                             zip(m.grid.stories, m.grid.stories[1:])}) == 2
    assert any(n.mass for n in m.nodes.values())                           # roof equipment
    brace = [e for e in m.elements.values() if m.sections[e.section].name.startswith("Brace")]
    assert len(brace) == 1
    assert sum(l.Fx for l in m.loads.values()) == pytest.approx(30 + 54 + 78)
    directions = {ml.direction for ml in m.member_loads.values()}
    assert directions == {"Global Z", "Global Y"}                        # floor load, wind


def test_static(tmp_path):
    m, r = run("Static", tmp_path)
    force = np.zeros(3)
    for reaction in r["reactions"].values():
        force += reaction[:3]
    for load in m.loads.values():
        force += load.values[:3]
    from opensees_gui.core.member_loads import member_load_global
    for ml in m.member_loads.values():                        # floor loads and wind
        force += member_load_global(m, ml) * m.element_length(m.elements[ml.member])
    assert np.abs(force).max() < 1e-6 * 1000                 # reactions balance the loads
    assert [d["story"] for d in r["drifts"]] == ["Story1", "Story2", "Story3"]
    assert len(r["member_forces"]) == len(m.elements)


def test_pushover(tmp_path):
    _, r = run("Pushover", tmp_path)
    p = r["pushover"]
    assert p["steps_done"] == p["steps"] == 60
    peak = max(p["base_shear"])
    assert 700 < peak < 1000                                  # about 870 kN
    assert p["base_shear"][-1] < peak                         # softening after the peak
    ground = r["drifts"][0]
    assert ground["ratio_x"] > 2 * max(d["ratio_x"] for d in r["drifts"][1:])   # soft storey


def test_time_history(tmp_path):
    _, r = run("Time history", tmp_path, duration=3.0)
    h = r["time_history"]
    assert h["steps_done"] == h["steps"] == 300
    assert abs(h["peak_displacement"]) > 0
    assert r["drifts"][0]["drift_x"] > 0


def test_modal_and_response_spectrum(tmp_path):
    m, r = run("Modal", tmp_path)
    modes = r["modal"]["modes"]
    assert len(modes) == 12 and modes[0]["period"] > modes[-1]["period"] > 0
    assert modes[-1]["cumulative_mass_ratio"][0] > 0.9
    total = sum(m.node_masses().values())
    assert r["modal"]["total_mass"] == pytest.approx(total)
    _, rs = run("Response spectrum", tmp_path)
    assert rs["spectrum"]["base_shear"] > 0 and rs["forces_signed"] is False


def test_round_trip_through_a_script(tmp_path):
    m = load_model(PROJECT)
    script = tmp_path / "exported.py"
    script.write_text(generate_script(m), encoding="utf-8")
    first = run_script(script).results["displacements"]
    back, _ = import_opensees_script(script)
    again = tmp_path / "again.py"
    again.write_text(generate_script(back), encoding="utf-8")
    second = run_script(again).results["displacements"]
    # fiber members are solved iteratively to a displacement tolerance of 1e-8, so a
    # re-imported script (sections in another order) agrees to that accuracy
    for tag, disp in first.items():
        assert second[tag] == pytest.approx(disp, rel=1e-6, abs=1e-10)
