import pytest

from opensees_gui.core import FrameParameters, Model, build_frame, load_model, save_model


def test_add_and_remove_cascades():
    m = Model()
    a = m.add_node(0, 0, 0, (1,) * 6)
    b = m.add_node(0, 0, 3)
    s = m.add_section()
    e = m.add_element(a.tag, b.tag, s.tag)
    m.add_load(b.tag, Fx=10)

    with pytest.raises(ValueError):
        m.remove_section(s.tag)  # still used

    m.remove_node(b.tag)
    assert e.tag not in m.elements
    assert not m.loads


def test_element_needs_distinct_existing_nodes():
    m = Model()
    a = m.add_node()
    s = m.add_section()
    with pytest.raises(ValueError):
        m.add_element(a.tag, a.tag, s.tag)
    with pytest.raises(ValueError):
        m.add_element(a.tag, 99, s.tag)


def test_validate_reports_unstable_model():
    m = Model()
    a, b = m.add_node(0, 0, 0), m.add_node(1, 0, 0)
    m.add_element(a.tag, b.tag, m.add_section().tag)
    assert any("unstable" in p for p in m.validate())


def test_frame_builder_counts():
    p = FrameParameters(bays_x=2, bays_y=1, stories=3)
    m = build_frame(p)
    assert len(m.nodes) == 3 * 2 * 4
    columns = 3 * 2 * 3
    beams_x = 2 * 2 * 3
    beams_y = 3 * 1 * 3
    assert len(m.elements) == columns + beams_x + beams_y
    assert m.validate() == []


def test_json_round_trip(tmp_path):
    m = build_frame(FrameParameters(stories=2))
    path = tmp_path / "frame.osg.json"
    save_model(m, path)
    m2 = load_model(path)
    assert m2.to_dict() == m.to_dict()
