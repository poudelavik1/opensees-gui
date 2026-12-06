"""Helpers for result output: member force diagrams and storey drifts.

Member end forces come from OpenSees' eleResponse(tag, 'localForce'):
[N, Vy, Vz, T, My, Mz] at end i, then the same at end j, as forces the element
receives from its nodes, in local member axes. Internal (diagram) values follow
the usual convention: tension and sagging positive, i.e.

    N(x) = -N_i at i and +N_j at j     (likewise T, My, Mz)
    V(x) = +V_i at i and -V_j at j     (Vy, Vz)

With nodal loads only (element loads are lumped to the nodes), shear and axial
force are constant along a member and moments vary linearly, so the two end
values describe each diagram exactly.
"""

from collections import defaultdict
from typing import Dict, List, Tuple

COMPONENTS = {             # key: (index in localForce, title)
    "N": (0, "Axial force N"),
    "Vy": (1, "Shear force Vy"),
    "Vz": (2, "Shear force Vz"),
    "T": (3, "Torsion T"),
    "My": (4, "Bending moment My"),
    "Mz": (5, "Bending moment Mz"),
}


def diagram_ends(local_force, component: str) -> Tuple[float, float]:
    """Internal force at end i and end j of a member for one component."""
    k = COMPONENTS[component][0]
    fi, fj = local_force[k], local_force[6 + k]
    if component in ("Vy", "Vz"):
        return fi, -fj
    return -fi, fj


def storey_pairs(model, tol: float = 1e-6) -> List[Tuple[str, float, float, List[Tuple[int, int]]]]:
    """For each storey above the lowest level: (name, elevation, height, pairs), where
    pairs are (node on this storey, node directly below on the storey under it).
    Uses the model's stories; a storey with no such pair is left out."""
    levels = sorted(model.grid.stories, key=lambda s: s.elevation)
    at = defaultdict(dict)                       # level index -> (x, y) -> node tag
    for tag, n in sorted(model.nodes.items()):
        for k, s in enumerate(levels):
            if abs(n.z - s.elevation) <= tol:
                at[k].setdefault((round(n.x / tol), round(n.y / tol)), tag)
                break
    out = []
    for k in range(1, len(levels)):
        pairs = [(top, at[k - 1][xy]) for xy, top in sorted(at[k].items()) if xy in at[k - 1]]
        if pairs:
            height = levels[k].elevation - levels[k - 1].elevation
            out.append((levels[k].name, levels[k].elevation, height, pairs))
    return out


def drift_summary(drifts: List[Dict]) -> str:
    """One line naming the largest drift ratio."""
    if not drifts:
        return "No storey drifts (no nodes stacked on the stories)."
    worst = max(drifts, key=lambda d: max(d["ratio_x"], d["ratio_y"]))
    direction = "X" if worst["ratio_x"] >= worst["ratio_y"] else "Y"
    ratio = worst[f"ratio_{direction.lower()}"]
    one_in = f" (1/{1 / ratio:.0f})" if ratio > 0 else ""
    return (f"Largest storey drift ratio {ratio:.5f}{one_in} in {direction}, "
            f"at {worst['story']}.")
