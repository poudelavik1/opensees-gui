from opensees_gui.core import Model
from opensees_gui.core.history import UndoHistory


def state(m):
    return m.to_dict()


def test_undo_redo_round_trip():
    m = Model()
    h = UndoHistory(state(m))
    assert not h.can_undo and not h.can_redo and h.is_saved

    m.add_node(0, 0, 0)
    assert h.push(state(m))
    m.add_node(1, 0, 0)
    h.push(state(m))
    assert not h.push(state(m))                  # nothing changed: no new step
    assert not h.is_saved

    back = Model.from_dict(h.undo())
    assert len(back.nodes) == 1
    back = Model.from_dict(h.undo())
    assert len(back.nodes) == 0 and h.is_saved   # back at the opened state
    assert h.undo() is None

    again = Model.from_dict(h.redo())
    assert len(again.nodes) == 1
    assert h.can_redo


def test_new_change_drops_redo_steps():
    m = Model()
    h = UndoHistory(state(m))
    m.add_node(0, 0, 0); h.push(state(m))
    m.add_node(1, 0, 0); h.push(state(m))
    m = Model.from_dict(h.undo())                 # 1 node
    m.add_node(5, 5, 5); h.push(state(m))         # different second step
    assert not h.can_redo
    assert [n.x for n in Model.from_dict(h.undo()).nodes.values()] == [0]


def test_saved_state_and_limit():
    m = Model()
    h = UndoHistory(state(m), limit=3)
    for i in range(5):
        m.add_node(i, 0, 0)
        h.push(state(m))
    h.mark_saved()
    assert h.is_saved
    assert sum(1 for _ in iter(h.undo, None)) == 2   # only `limit` states are kept
    assert not h.is_saved


def test_snapshots_are_independent_copies():
    m = Model()
    m.add_node(0, 0, 0)
    s = state(m)
    h = UndoHistory(s)
    s["nodes"][0]["x"] = 99.0                     # changing the caller's dict...
    m.add_node(1, 0, 0); h.push(state(m))
    assert Model.from_dict(h.undo()).nodes[1].x == 0.0   # ...does not change history
