"""Drawing members on the grid: a column below a clicked point, a beam between
two clicked points. Used by the Draw beam / Draw column tools; no GUI code.
"""

from typing import Optional, Tuple

from .builders import FrameParameters
from .model import Element, Model

ROLE_WORDS = {"beam": ("beam", "bm", "girder"), "column": ("col",)}


def find_element(model: Model, node_a: int, node_b: int) -> Optional[Element]:
    """The member joining two nodes (either direction), if there is one."""
    for e in model.elements.values():
        if {e.node_i, e.node_j} == {node_a, node_b}:
            return e
    return None


def section_for(model: Model, role: str) -> int:
    """Section for a new beam or column: the first one whose name fits the role
    ("Beam", "B300x550", "Column", "C1 col"...). If none fits, a default
    "Beam" or "Column" section is added."""
    words = ROLE_WORDS[role]
    for tag in sorted(model.sections):
        if any(w in model.sections[tag].name.lower() for w in words):
            return tag
    d = FrameParameters()
    if role == "column":
        s = model.add_section(name="Column", E=d.E, G=d.G, A=d.column_A, Iy=d.column_Iy,
                              Iz=d.column_Iz, J=d.column_J)
    else:
        s = model.add_section(name="Beam", E=d.E, G=d.G, A=d.beam_A, Iy=d.beam_Iy,
                              Iz=d.beam_Iz, J=d.beam_J)
    return s.tag


def column_below(model: Model, x: float, y: float, z: float, section: Optional[int] = None,
                 tol: float = 1e-6) -> Tuple[Optional[Element], str]:
    """Column from the point (x, y) on the story at elevation z down to the story
    below. Returns (element or None, message)."""
    stories = sorted(model.grid.stories, key=lambda s: s.elevation)
    k = next((i for i, s in enumerate(stories) if abs(s.elevation - z) <= tol), None)
    if k is None:
        return None, f"Z = {z:g} is not a story level: click a point on a story."
    if k == 0:
        return None, (f"{stories[0].name} is the lowest level: click a point on a story "
                      "above it, the column goes down from there.")
    top, _ = model.add_node_at_grid(x, y, z, tol)
    bottom, _ = model.add_node_at_grid(x, y, stories[k - 1].elevation, tol)
    existing = find_element(model, top.tag, bottom.tag)
    if existing:
        return None, f"There is already a member there (element {existing.tag})."
    e = model.add_element(bottom.tag, top.tag, section or section_for(model, "column"),
                          "PDelta")
    where = model.grid.name_of(x, y, z) or f"({x:g}, {y:g})"
    return e, (f"Column {e.tag} at {where.split(' @ ')[0]}: "
               f"{stories[k - 1].name} to {stories[k].name}")


def beam_between(model: Model, a, b, section: Optional[int] = None,
                 tol: float = 1e-6) -> Tuple[Optional[Element], str]:
    """Beam from point a to point b (x, y, z). Returns (element or None, message)."""
    if max(abs(p - q) for p, q in zip(a, b)) <= tol:
        return None, "Click a different point for the other end of the beam."
    na, _ = model.add_node_at_grid(*a, tol)
    nb, _ = model.add_node_at_grid(*b, tol)
    existing = find_element(model, na.tag, nb.tag)
    if existing:
        return None, f"There is already a member there (element {existing.tag})."
    e = model.add_element(na.tag, nb.tag, section or section_for(model, "beam"), "Linear")
    names = [model.grid.name_of(*p) or f"({p[0]:g}, {p[1]:g}, {p[2]:g})" for p in (a, b)]
    return e, f"Beam {e.tag}: {names[0]} to {names[1]}"
