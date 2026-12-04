"""Structural model data, independent of any GUI.

Everything the user draws or assigns ends up in a :class:`Model`. The GUI
edits it, :mod:`opensees_gui.core.io` saves it as JSON, and
:mod:`opensees_gui.codegen` turns it into an OpenSeesPy script.

The model is unit-agnostic: use one consistent set (the defaults assume kN, m).
"""

import math
from dataclasses import asdict, dataclass, field, fields
from typing import Dict, List, Optional, Tuple

from .grid import GridSystem

DOF_LABELS = ("Ux", "Uy", "Uz", "Rx", "Ry", "Rz")
TRANSF_TYPES = ("Linear", "PDelta", "Corotational")


@dataclass
class Node:
    tag: int
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    # 1 = restrained, 0 = free, in the order of DOF_LABELS
    fixity: Tuple[int, int, int, int, int, int] = (0, 0, 0, 0, 0, 0)

    @property
    def coords(self) -> Tuple[float, float, float]:
        return (self.x, self.y, self.z)

    @property
    def is_supported(self) -> bool:
        return any(self.fixity)


@dataclass
class ElasticSection:
    """Properties for an elasticBeamColumn element.

    Iz is the strong axis for the automatic orientation the code generator
    uses: for beams it resists vertical (gravity) bending, for columns it
    is bending about global X.
    """

    tag: int
    name: str = "Section"
    E: float = 2.0e8
    G: float = 7.7e7
    A: float = 0.01
    Iy: float = 1.0e-5
    Iz: float = 1.0e-4
    J: float = 1.0e-6


@dataclass
class Element:
    tag: int
    node_i: int
    node_j: int
    section: int
    transf: str = "Linear"


@dataclass
class NodalLoad:
    tag: int
    node: int
    Fx: float = 0.0
    Fy: float = 0.0
    Fz: float = 0.0
    Mx: float = 0.0
    My: float = 0.0
    Mz: float = 0.0

    @property
    def values(self) -> Tuple[float, ...]:
        return (self.Fx, self.Fy, self.Fz, self.Mx, self.My, self.Mz)


@dataclass
class AnalysisSettings:
    load_steps: int = 1


def _coerce(cls, data: dict):
    """Build a dataclass from a dict, converting numbers to the declared type."""
    kwargs = {}
    for f in fields(cls):
        if f.name not in data:
            continue
        value = data[f.name]
        if f.type is float:
            value = float(value)
        elif f.type is int:
            value = int(value)
        elif f.name == "fixity":
            value = tuple(int(v) for v in value)
        kwargs[f.name] = value
    return cls(**kwargs)


class Model:
    def __init__(self) -> None:
        self.units = "kN, m"
        self.nodes: Dict[int, Node] = {}
        self.sections: Dict[int, ElasticSection] = {}
        self.elements: Dict[int, Element] = {}
        self.loads: Dict[int, NodalLoad] = {}
        self.analysis = AnalysisSettings()
        self.grid = GridSystem.uniform()  # ETABS-style drawing grid

    # ------------------------------------------------------------------ add
    @staticmethod
    def _next_tag(collection: dict) -> int:
        return max(collection, default=0) + 1

    def add_node(self, x=0.0, y=0.0, z=0.0, fixity=None, tag=None) -> Node:
        tag = tag or self._next_tag(self.nodes)
        node = Node(tag, float(x), float(y), float(z), tuple(fixity or (0,) * 6))
        self.nodes[tag] = node
        return node

    def add_section(self, tag=None, **props) -> ElasticSection:
        tag = tag or self._next_tag(self.sections)
        props.setdefault("name", f"Section {tag}")
        section = ElasticSection(tag, **props)
        self.sections[tag] = section
        return section

    def add_element(self, node_i, node_j, section, transf="Linear", tag=None) -> Element:
        if node_i == node_j:
            raise ValueError("An element needs two different nodes.")
        for n in (node_i, node_j):
            if n not in self.nodes:
                raise ValueError(f"Node {n} does not exist.")
        if section not in self.sections:
            raise ValueError(f"Section {section} does not exist.")
        tag = tag or self._next_tag(self.elements)
        element = Element(tag, node_i, node_j, section, transf)
        self.elements[tag] = element
        return element

    def add_load(self, node, tag=None, **forces) -> NodalLoad:
        if node not in self.nodes:
            raise ValueError(f"Node {node} does not exist.")
        tag = tag or self._next_tag(self.loads)
        load = NodalLoad(tag, node, **{k: float(v) for k, v in forces.items()})
        self.loads[tag] = load
        return load

    def find_node(self, x, y, z, tol=1e-6) -> Optional[Node]:
        for node in self.nodes.values():
            if math.dist(node.coords, (x, y, z)) <= tol:
                return node
        return None

    def add_node_at_grid(self, x, y, z, tol=1e-6) -> Tuple[Node, bool]:
        """Node at a grid point; returns (node, created). Base-level nodes are fixed."""
        node = self.find_node(x, y, z, tol)
        if node:
            return node, False
        fixed = abs(z - self.grid.base_elevation) <= tol
        return self.add_node(x, y, z, (1,) * 6 if fixed else None), True

    def fill_grid_nodes(self, stories=None) -> List[Node]:
        """Add a node at every empty grid intersection on the given stories (default all)."""
        created = []
        for point in self.grid.intersections(stories):
            node, new = self.add_node_at_grid(*point)
            if new:
                created.append(node)
        return created
    # --------------------------------------------------------------- remove
    def remove_node(self, tag: int) -> None:
        """Remove a node and every element and load attached to it."""
        self.nodes.pop(tag, None)
        for etag in [t for t, e in self.elements.items() if tag in (e.node_i, e.node_j)]:
            del self.elements[etag]
        for ltag in [t for t, l in self.loads.items() if l.node == tag]:
            del self.loads[ltag]

    def remove_section(self, tag: int) -> None:
        used = [e.tag for e in self.elements.values() if e.section == tag]
        if used:
            raise ValueError(f"Section {tag} is used by element(s) {used}.")
        self.sections.pop(tag, None)

    def remove_element(self, tag: int) -> None:
        self.elements.pop(tag, None)

    def remove_load(self, tag: int) -> None:
        self.loads.pop(tag, None)

    # ------------------------------------------------------------- checking
    def element_length(self, element: Element) -> float:
        return math.dist(self.nodes[element.node_i].coords, self.nodes[element.node_j].coords)

    def validate(self) -> List[str]:
        """Return a list of problems; an empty list means the model can be analysed."""
        problems = []
        if not self.nodes:
            problems.append("The model has no nodes.")
        if not self.elements:
            problems.append("The model has no elements.")
        if self.nodes and not any(n.is_supported for n in self.nodes.values()):
            problems.append("No node is supported, so the structure is unstable.")
        for e in self.elements.values():
            if e.node_i not in self.nodes or e.node_j not in self.nodes:
                problems.append(f"Element {e.tag} refers to a missing node.")
            elif self.element_length(e) < 1e-9:
                problems.append(f"Element {e.tag} has zero length.")
            if e.section not in self.sections:
                problems.append(f"Element {e.tag} refers to missing section {e.section}.")
            if e.transf not in TRANSF_TYPES:
                problems.append(f"Element {e.tag} has unknown transformation '{e.transf}'.")
        connected = {n for e in self.elements.values() for n in (e.node_i, e.node_j)}
        for tag in self.nodes:
            if tag not in connected:
                problems.append(f"Node {tag} is not connected to any element.")
        for l in self.loads.values():
            if l.node not in self.nodes:
                problems.append(f"Load {l.tag} refers to missing node {l.node}.")
        return problems

    def bounds_size(self) -> float:
        """Rough size of the model, used to scale symbols and deformations."""
        if not self.nodes:
            return 1.0
        coords = [n.coords for n in self.nodes.values()]
        lo = [min(c[i] for c in coords) for i in range(3)]
        hi = [max(c[i] for c in coords) for i in range(3)]
        return max(math.dist(lo, hi), 1.0)

    # -------------------------------------------------------- serialisation
    def to_dict(self) -> dict:
        return {
            "format": "opensees-gui",
            "version": 1,
            "units": self.units,
            "nodes": [asdict(n) for n in self.nodes.values()],
            "sections": [asdict(s) for s in self.sections.values()],
            "elements": [asdict(e) for e in self.elements.values()],
            "loads": [asdict(l) for l in self.loads.values()],
            "analysis": asdict(self.analysis),
            "grid": self.grid.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Model":
        model = cls()
        model.units = data.get("units", model.units)
        for d in data.get("nodes", []):
            n = _coerce(Node, d)
            model.nodes[n.tag] = n
        for d in data.get("sections", []):
            s = _coerce(ElasticSection, d)
            model.sections[s.tag] = s
        for d in data.get("elements", []):
            e = _coerce(Element, d)
            model.elements[e.tag] = e
        for d in data.get("loads", []):
            l = _coerce(NodalLoad, d)
            model.loads[l.tag] = l
        model.analysis = _coerce(AnalysisSettings, data.get("analysis", {}))
        if "grid" in data:
            model.grid = GridSystem.from_dict(data["grid"])
        elif model.nodes:  # older files: grid through the existing nodes
            model.grid = GridSystem.from_points(n.coords for n in model.nodes.values())
        return model
