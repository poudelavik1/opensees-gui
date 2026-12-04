"""The generated scripts must actually run in OpenSeesPy and give correct answers."""

import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import FrameParameters, Model, build_frame
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")

E, G, A, IY, IZ, J = 2.0e8, 7.7e7, 0.01, 2.0e-5, 1.0e-4, 1.0e-6
L, P = 4.0, 10.0


def cantilever(direction):
    """Fixed at the origin, free end at L along `direction` (unit vector)."""
    m = Model()
    a = m.add_node(0, 0, 0, (1,) * 6)
    b = m.add_node(*(L * d for d in direction))
    s = m.add_section(E=E, G=G, A=A, Iy=IY, Iz=IZ, J=J)
    m.add_element(a.tag, b.tag, s.tag)
    return m, b.tag


def solve(model, tmp_path):
    script = tmp_path / "model.py"
    script.write_text(generate_script(model))
    result = run_script(script)
    assert result.ok, result.stderr
    return result.results


def test_script_refuses_invalid_model():
    with pytest.raises(ValueError):
        generate_script(Model())


def test_preview_of_incomplete_model_lists_problems():
    m = Model()
    a = m.add_node(0, 0, 0)
    b = m.add_node(0, 0, 0)  # same place -> zero-length element
    m.add_element(a.tag, b.tag, m.add_section().tag)
    code = generate_script(m, strict=False)
    assert "NOT READY TO RUN" in code
    assert "zero length" in code
    assert "beam_column(1," not in code  # invalid element left out
    compile(code, "preview.py", "exec")  # still valid Python


def test_horizontal_beam_gravity_uses_iz(tmp_path):
    m, tip = cantilever((1, 0, 0))
    m.add_load(tip, Fz=-P)
    uz = solve(m, tmp_path)["displacements"][str(tip)][2]
    assert uz == pytest.approx(-P * L**3 / (3 * E * IZ), rel=1e-6)


def test_column_lateral_x_uses_iy(tmp_path):
    m, tip = cantilever((0, 0, 1))
    m.add_load(tip, Fx=P)
    ux = solve(m, tmp_path)["displacements"][str(tip)][0]
    assert ux == pytest.approx(P * L**3 / (3 * E * IY), rel=1e-6)


def test_axial(tmp_path):
    m, tip = cantilever((0, 1, 0))
    m.add_load(tip, Fy=P)
    uy = solve(m, tmp_path)["displacements"][str(tip)][1]
    assert uy == pytest.approx(P * L / (E * A), rel=1e-6)


def test_frame_runs_and_reactions_balance(tmp_path):
    p = FrameParameters(bays_x=2, bays_y=1, stories=2,
                        lateral_load_per_floor=60.0, gravity_per_node=10.0)
    m = build_frame(p)
    res = solve(m, tmp_path)
    rx = sum(r[0] for r in res["reactions"].values())
    rz = sum(r[2] for r in res["reactions"].values())
    floor_nodes = (p.bays_x + 1) * (p.bays_y + 1) * p.stories
    assert rx == pytest.approx(-p.lateral_load_per_floor * p.stories, rel=1e-6)
    assert rz == pytest.approx(p.gravity_per_node * floor_nodes, rel=1e-6)


def test_run_script_with_relative_path(tmp_path, monkeypatch):
    """A project opened as examples/x.osg.json gives a relative script path."""
    model, _ = cantilever((1, 0, 0))
    folder = tmp_path / "examples"
    folder.mkdir()
    (folder / "model.py").write_text(generate_script(model), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    result = run_script("examples/model.py")
    assert result.ok, result.stderr
