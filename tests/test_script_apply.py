"""The code panel's Done button: an unedited script gives back exactly the same model;
an edit changes only what was edited."""

import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import FrameParameters, Model, build_frame, load_model
from opensees_gui.core.script_apply import apply_script

pytest.importorskip("openseespy")


def all_in_one():
    from pathlib import Path
    return load_model(Path(__file__).resolve().parent.parent / "examples" / "all_in_one.osg.json")


@pytest.mark.parametrize("kind", ["Static", "Pushover", "Time history", "Modal",
                                  "Response spectrum"])
def test_unedited_script_gives_the_same_model(kind):
    """The all-in-one example (fiber and elastic sections, a brace, nodal and member
    loads in several directions, masses): Done without edits changes nothing."""
    m = all_in_one()
    m.analysis.kind = kind
    new, report = apply_script(generate_script(m), m)
    assert new.to_dict() == m.to_dict(), report


def test_unedited_frame_with_local_member_loads():
    m = build_frame(FrameParameters(bays_x=1, bays_y=1, stories=2))
    beam = next(t for t, e in m.elements.items() if m.nodes[e.node_i].z == m.nodes[e.node_j].z)
    m.add_member_load(beam, "Local y", 7.5)
    m.add_load(5, Fx=3.0)                 # a second load on a node that already has one
    m.nodes[6].mass = 2.0
    new, _ = apply_script(generate_script(m), m)
    assert new.to_dict() == m.to_dict()


def test_editing_one_load_changes_only_that_load():
    m = build_frame(FrameParameters(bays_x=1, bays_y=1, stories=1))
    text = generate_script(m)
    first = min(m.loads)
    node = m.loads[first].node
    old_line = next(l for l in text.splitlines() if l.startswith(f"ops.load({node},"))
    edited = text.replace(old_line, f"ops.load({node}, 99.0, 0.0, -20.0, 0.0, 0.0, 0.0)")
    new, _ = apply_script(edited, m)
    assert sum(l.Fx for l in new.loads.values() if l.node == node) == pytest.approx(99.0)
    others = [l for l in new.loads.values() if l.node != node]
    assert all(l.Fz == pytest.approx(-20.0) for l in others)
    assert new.sections.keys() == m.sections.keys()
    assert [s.name for s in new.sections.values()] == [s.name for s in m.sections.values()]


def test_editing_a_section_value_and_adding_a_member():
    m = build_frame(FrameParameters(bays_x=1, bays_y=1, stories=1))
    text = generate_script(m)
    text = text.replace("sec1 = dict(E=200000000,", "sec1 = dict(E=210000000,")
    text = text.replace("ops.analysis('Static')",
                        "ops.element('elasticBeamColumn', 99, 1, 6, 0.01, 2e8, 7.7e7, 1e-6,"
                        " 1e-5, 1e-5, 1)\nops.analysis('Static')")
    new, report = apply_script(text, m)
    assert 99 in new.elements
    assert any(s.E == 2.1e8 for s in new.sections.values())


def test_script_without_members_is_refused():
    with pytest.raises(ValueError):
        apply_script("import openseespy.opensees as ops\nops.wipe()\n", Model())
