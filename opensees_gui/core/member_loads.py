"""Member (distributed) loads: local axes, local/global conversion, and the internal
force diagrams along a loaded member.

A member's local axes are the ones the app gives it (codegen.vecxz_for): x along the
member from node i to node j, y = vecxz x x, z = x x y, as OpenSees builds them.
OpenSees' eleLoad -beamUniform takes the load in local axes (Wy, Wz, Wx), per unit
length of the member.
"""

from typing import Dict, List, Tuple

import numpy as np

from .results import diagram_ends


def local_axes(model, element) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Unit vectors (x, y, z) of a member's local axes, in global coordinates."""
    from ..codegen.openseespy_writer import vecxz_for   # codegen imports core
    pi = np.array(model.nodes[element.node_i].coords, float)
    pj = np.array(model.nodes[element.node_j].coords, float)
    x = (pj - pi) / np.linalg.norm(pj - pi)
    y = np.cross(np.array(vecxz_for(model, element), float), x)
    y /= np.linalg.norm(y)
    return x, y, np.cross(x, y)


def member_load_global(model, load) -> np.ndarray:
    """The load per unit length as a global vector (wX, wY, wZ)."""
    d = load.direction
    if d.startswith("Global"):
        v = np.zeros(3)
        v["XYZ".index(d[-1])] = load.w
        return v
    x, y, z = local_axes(model, model.elements[load.member])
    return load.w * {"Local x": x, "Local y": y, "Local z": z}[d]


def member_load_local(model, load) -> Tuple[float, float, float]:
    """The load per unit length in the member's local axes, as OpenSees wants it:
    (Wy, Wz, Wx)."""
    x, y, z = local_axes(model, model.elements[load.member])
    v = member_load_global(model, load)
    return float(v @ y), float(v @ z), float(v @ x)


def local_loads_by_member(model, include=lambda load: True) -> Dict[int, List[float]]:
    """Total local (Wy, Wz, Wx) on each loaded member."""
    out = {}
    for load in model.member_loads.values():
        if load.member in model.elements and include(load):
            w = member_load_local(model, load)
            total = out.setdefault(load.member, [0.0, 0.0, 0.0])
            for k in range(3):
                total[k] += w[k]
    return out


def diagram_along(local_force, component: str, w_local, length: float, points: int = 11):
    """Internal force at `points` stations along a member carrying uniform local load
    w_local = (Wy, Wz, Wx), from its end forces. Beam theory with the sign convention
    of results.diagram_ends:

        N(x)  = N0 - Wx x
        Vy(x) = Vy0 + Wy x,   Mz(x) = Mz0 + Vy0 x + Wy x^2 / 2      (dMz/dx = Vy)
        Vz(x) = Vz0 + Wz x,   My(x) = My0 - Vz0 x - Wz x^2 / 2      (dMy/dx = -Vz)
        T(x)  = T0

    (from the member's equilibrium: end shears plus the total load add up to zero,
    so in this convention dV/dx = +W, while dN/dx = -Wx)

    Returns (stations, values). The last value equals the end-j value of the member's
    end forces: tests use that as a check of the conventions.
    """
    wy, wz, wx = w_local if w_local is not None else (0.0, 0.0, 0.0)
    xs = np.linspace(0.0, length, points)
    start = lambda comp: diagram_ends(local_force, comp)[0]
    if component == "N":
        return xs, start("N") - wx * xs
    if component == "T":
        return xs, np.full(points, start("T"))
    if component == "Vy":
        return xs, start("Vy") + wy * xs
    if component == "Vz":
        return xs, start("Vz") + wz * xs
    if component == "Mz":
        return xs, start("Mz") + start("Vy") * xs + wy * xs ** 2 / 2
    if component == "My":
        return xs, start("My") - start("Vz") * xs - wz * xs ** 2 / 2
    raise KeyError(component)
