import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import GridSystem, Model
from opensees_gui.core.drawing import beam_between, column_below, section_for
from opensees_gui.runner import run_script


def grid_model():
    m = Model()
    m.grid = GridSystem.uniform(nx=2, dx=6, ny=1, n_stories=2, height=3)
    return m


def test_column_goes_down_one_story_with_fixed_base():
    m = grid_model()
    e, msg = column_below(m, 0, 0, 3)
    assert e is not None and "A-1" in msg and "Base to Story1" in msg
    bottom, top = m.nodes[e.node_i], m.nodes[e.node_j]
    assert (bottom.z, top.z) == (0, 3)
    assert bottom.fixity == (1,) * 6 and not top.is_supported
    assert e.transf == "PDelta" and m.sections[e.section].name == "Column"
    e2, _ = column_below(m, 0, 0, 6)              # the story above reuses the node
    assert m.nodes[e2.node_i] is top and len(m.nodes) == 3


def test_column_refusals():
    m = grid_model()
    assert column_below(m, 0, 0, 0)[0] is None     # base: nothing below
    assert column_below(m, 0, 0, 1.5)[0] is None   # not a story
    column_below(m, 6, 0, 3)
    e, msg = column_below(m, 6, 0, 3)              # already there
    assert e is None and "already" in msg
    assert len(m.elements) == 1


def test_beam_between_points_and_sections():
    m = grid_model()
    e, msg = beam_between(m, (0, 0, 3), (6, 0, 3))
    assert e is not None and msg == f"Beam {e.tag}: A-1 @ Story1 to B-1 @ Story1"
    assert e.transf == "Linear" and m.sections[e.section].name == "Beam"
    assert beam_between(m, (6, 0, 3), (0, 0, 3))[0] is None     # same beam reversed
    assert beam_between(m, (0, 0, 3), (0, 0, 3))[0] is None     # same point
    # sections are found by name and only made when missing
    assert section_for(m, "beam") == e.section
    m.add_section(name="C500 col")
    assert m.sections[section_for(m, "column")].name == "C500 col"


def test_drawn_portal_frame_runs(tmp_path):
    pytest.importorskip("openseespy")
    m = grid_model()
    for x in (0, 6):
        column_below(m, x, 0, 3)
    beam_between(m, (0, 0, 3), (6, 0, 3))
    top = m.find_node(0, 0, 3)
    m.add_load(top.tag, Fx=10.0)
    assert m.validate() == []
    script = tmp_path / "portal.py"
    script.write_text(generate_script(m), encoding="utf-8")
    result = run_script(script)
    assert result.ok and result.results["displacements"][str(top.tag)][0] > 0
