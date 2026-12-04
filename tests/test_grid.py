from opensees_gui.core import FrameParameters, GridSystem, Model, build_frame
from opensees_gui.core.grid import letter_label


def test_letter_labels():
    assert [letter_label(i) for i in (0, 1, 25, 26, 27, 51, 52)] == \
        ["A", "B", "Z", "AA", "AB", "AZ", "BA"]


def test_uniform_grid():
    g = GridSystem.uniform(nx=3, dx=6, ny=2, dy=5, n_stories=2, height=3.5)
    assert [(l.label, l.ordinate) for l in g.x] == [("A", 0), ("B", 6), ("C", 12)]
    assert [(l.label, l.ordinate) for l in g.y] == [("1", 0), ("2", 5)]
    assert [(s.name, s.elevation) for s in g.stories] == \
        [("Base", 0), ("Story1", 3.5), ("Story2", 7.0)]
    assert len(g.intersections()) == 3 * 2 * 3
    assert g.name_of(6, 5, 3.5) == "B-2 @ Story1"
    assert g.name_of(1, 5, 3.5) == ""
    assert g.problems() == []


def test_nodes_at_grid_points():
    m = Model()
    m.grid = GridSystem.uniform(nx=2, dx=4, ny=2, dy=4, n_stories=1, height=3)
    base, created = m.add_node_at_grid(0, 0, 0)
    assert created and base.fixity == (1,) * 6          # Base story nodes are fixed
    top, created = m.add_node_at_grid(4, 4, 3)
    assert created and not top.is_supported
    again, created = m.add_node_at_grid(0, 0, 0)
    assert again is base and not created                 # no duplicates

    new = m.fill_grid_nodes([m.grid.stories[1]])         # top story only
    assert len(new) == 3 and all(n.z == 3 for n in new)
    assert len(m.fill_grid_nodes()) == 3                 # the rest of the base
    assert len(m.nodes) == 8


def test_grid_saved_and_derived():
    m = build_frame(FrameParameters(bays_x=2, bays_y=1, stories=2))
    assert [l.ordinate for l in m.grid.x] == [0, 6, 12]
    assert [s.elevation for s in m.grid.stories] == [0, 3.5, 7.0]

    copy = Model.from_dict(m.to_dict())
    assert copy.grid == m.grid

    old = m.to_dict()
    del old["grid"]                                       # file from before grids
    derived = Model.from_dict(old).grid
    assert [l.ordinate for l in derived.x] == [0, 6, 12]
    assert [l.ordinate for l in derived.y] == [0, 5]
    assert [s.name for s in derived.stories] == ["Base", "Story1", "Story2"]


def test_grid_problems():
    g = GridSystem.uniform(nx=2, ny=2)
    g.x[1].label = "A"
    assert any("unique" in p for p in g.problems())
