"""Load arrows are built in one go; they must match pyvista's own arrows."""

import numpy as np
import pytest

pv = pytest.importorskip("pyvista")
viewport = pytest.importorskip("opensees_gui.gui.viewport")


@pytest.mark.parametrize("direction", [(1, 0, 0), (0, 0, -1), (0, 0, 1), (0.3, -0.5, 0.8),
                                       (0, 1, 0)])
def test_arrow_matches_pyvista(direction):
    d = np.array(direction, float) / np.linalg.norm(direction)
    start, length = np.array([2.0, -1.0, 3.5]), 0.7
    fast = viewport.arrows_mesh([start], [d], [length], [42])
    ref = pv.Arrow(start=start, direction=d, scale=length)
    # Same shape: the same positions along the arrow and distances from its axis.
    # (Arrows are 20-sided, so a copy turned about its own axis has slightly
    # different bounds but looks identical; that is not compared.)
    def profile(points):
        rel = np.asarray(points) - start
        along = rel @ d
        radius = np.linalg.norm(rel - np.outer(along, d), axis=1)
        return (np.unique(np.round(along, 6)), np.unique(np.round(radius, 6)))
    for a, b in zip(profile(fast.points), profile(ref.points)):
        assert a.shape == b.shape and np.allclose(a, b, atol=1e-6)
    assert np.isclose((np.asarray(fast.points) - start) @ d, 0).any()       # starts at start
    assert np.isclose(((np.asarray(fast.points) - start) @ d).max(), length)  # tip at length
    assert set(fast.cell_data["load"]) == {42}


def test_many_arrows_keep_their_load_tags():
    starts = np.random.default_rng(1).normal(size=(50, 3))
    dirs = np.tile([0.0, 0.0, -1.0], (50, 1))
    mesh = viewport.arrows_mesh(starts, dirs, np.full(50, 0.5), np.arange(100, 150))
    per_arrow = mesh.n_cells // 50
    tags = mesh.cell_data["load"].reshape(50, per_arrow)
    assert (tags == np.arange(100, 150)[:, None]).all()
