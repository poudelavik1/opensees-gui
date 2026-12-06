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
FIBER_SHAPES = ("Steel I", "RC rectangle")
FIBER_ELEMENTS = ("forceBeamColumn", "dispBeamColumn")
INTEGRATIONS = ("Lobatto", "Legendre", "Radau", "NewtonCotes")
LOAD_DIRECTIONS = ("Global Z", "Global X", "Global Y", "Local y", "Local z", "Local x")
ANALYSIS_TYPES = ("Static", "Pushover", "Time history", "Modal", "Response spectrum")
COMBINATIONS = ("CQC", "SRSS")


@dataclass
class Node:
    tag: int
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    # 1 = restrained, 0 = free, in the order of DOF_LABELS
    fixity: Tuple[int, int, int, int, int, int] = (0, 0, 0, 0, 0, 0)
    mass: float = 0.0  # translational mass (kN s2/m = tonnes), for time history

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
class FiberSection:
    """Nonlinear section made of fibers, for forceBeamColumn members.

    "Steel I": an I / wide-flange shape of Steel02 steel.
    "RC rectangle": Concrete01 concrete with Steel02 bars along the top and bottom.

    The depth d lies along local y, so the strong axis is local z: like Iz of an
    elastic section, it takes gravity bending in beams. Units as in the model
    (defaults: kN, m; stresses in kN/m2).
    """

    tag: int
    name: str = "Fiber section"
    shape: str = "Steel I"
    d: float = 0.40          # depth
    b: float = 0.20          # width (flange width for Steel I)
    tf: float = 0.015        # flange thickness (Steel I)
    tw: float = 0.010        # web thickness (Steel I)
    cover: float = 0.04      # to the bar centres (RC)
    bars: int = 3            # bars along the top, and the same along the bottom (RC)
    bar_area: float = 3.14e-4
    E: float = 2.0e8         # steel modulus
    fy: float = 3.45e5       # steel yield stress (345 MPa)
    hardening: float = 0.01  # strain-hardening ratio
    fc: float = 3.0e4        # concrete strength f'c (30 MPa), RC only
    G: float = 7.7e7         # shear modulus for the (elastic) torsion

    def torsion_constant(self) -> float:
        if self.shape == "Steel I":
            return (2 * self.b * self.tf ** 3 + (self.d - 2 * self.tf) * self.tw ** 3) / 3
        a, c = max(self.d, self.b), min(self.d, self.b)
        return a * c ** 3 * (1 / 3 - 0.21 * c / a * (1 - c ** 4 / (12 * a ** 4)))

    def problems(self) -> List[str]:
        out = []
        if self.shape not in FIBER_SHAPES:
            out.append(f"Section {self.tag} has unknown shape '{self.shape}'.")
        if min(self.d, self.b, self.E, self.fy, self.G) <= 0:
            out.append(f"Section {self.tag}: d, b, E, fy and G must be positive.")
        if self.shape == "Steel I" and not (0 < 2 * self.tf < self.d and 0 < self.tw < self.b):
            out.append(f"Section {self.tag}: flanges or web do not fit in the depth/width.")
        if self.shape == "RC rectangle" and not (0 < 2 * self.cover < min(self.d, self.b)
                                                 and self.bars >= 2 and self.bar_area > 0
                                                 and self.fc > 0):
            out.append(f"Section {self.tag}: check cover, bars (2 or more), bar area and fc.")
        return out


@dataclass
class ImportedFiberSection:
    """A fiber section read from an OpenSeesPy script, kept command by command.

    materials: [[tag, type, arg, ...], ...] - uniaxialMaterial commands as written
    (tags renumbered to stay unique). fibers: [["patch" | "layer" | "fiber", arg, ...]]
    in this app's local member axes (the importer rotates them from the script's).
    Any shape and any OpenSees uniaxial material is kept exactly.
    """

    tag: int
    name: str = "Imported fiber"
    element: str = "forceBeamColumn"
    integration: str = "Lobatto"
    points: int = 5
    GJ: float = 1.0e4             # torsional stiffness
    materials: list = field(default_factory=list)
    fibers: list = field(default_factory=list)

    def problems(self) -> List[str]:
        out = []
        if self.element not in FIBER_ELEMENTS:
            out.append(f"Section {self.tag}: unknown element type '{self.element}'.")
        if self.integration not in INTEGRATIONS or self.points < 2:
            out.append(f"Section {self.tag}: integration must be one of {INTEGRATIONS} "
                       "with at least 2 points.")
        if not self.fibers:
            out.append(f"Section {self.tag} has no fibers.")
        tags = {int(m[0]) for m in self.materials}
        for cmd in self.fibers:
            mat = int(cmd[-1]) if cmd[0] == "fiber" else int(cmd[2])
            if mat not in tags:
                out.append(f"Section {self.tag}: material {mat} is not defined.")
                break
        return out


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
class MemberLoad:
    """Uniform distributed load on a member, per unit length of the member.

    direction: a global axis ("Global Z": w < 0 pulls down, e.g. self-weight or floor
    load) or one of the member's local axes ("Local y", "Local z", "Local x", the axes
    the app gives the member; see Conventions in the README).
    """

    tag: int
    member: int
    direction: str = "Global Z"
    w: float = -10.0


@dataclass
class AnalysisSettings:
    """Static: all loads in load_steps steps (Newton), which also follows nonlinear
    members. Pushover: the vertical loads first, then the control node is pushed
    sideways to target_displacement in pushover_steps steps, in proportion to the
    horizontal loads (or at the control node alone if there are none).
    Time history: the vertical loads first, then a ground acceleration record in X
    or Y (Newmark, Rayleigh damping); control_node is the node whose response is
    plotted."""

    kind: str = "Static"
    load_steps: int = 1
    control_node: int = 0            # 0 = the highest node
    direction: str = "X"
    target_displacement: float = 0.1
    pushover_steps: int = 100
    record_file: str = ""            # "" = the sample record that comes with the app
    record_dt: float = 0.0           # 0 = from the file
    record_scale: float = 9.81       # record units -> model accelerations (g -> m/s2)
    damping: float = 0.05            # damping ratio of the first two modes
    time_step: float = 0.0           # 0 = the record's time step
    duration: float = 0.0            # 0 = the whole record
    masses_from_loads: bool = True   # add mass |Fz| / gravity at each loaded node
    gravity: float = 9.81
    n_modes: int = 6                 # modal analysis: number of modes
    spectrum_file: str = ""          # response spectrum: "" = the design spectrum below
    sds: float = 1.0                 # design spectrum plateau (g)
    sd1: float = 0.6                 # design spectrum at T = 1 s (g)
    tl: float = 8.0                  # long period (s)
    spectrum_scale: float = 9.81     # spectrum units -> model accelerations (g -> m/s2)
    combination: str = "CQC"         # how the modal responses are combined


def _coerce(cls, data: dict):
    """Build a dataclass from a dict, converting numbers to the declared type."""
    kwargs = {}
    for f in fields(cls):
        if f.name not in data:
            continue
        value = data[f.name]
        if f.type is bool:
            value = bool(value)
        elif f.type is float:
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
        self.sections: Dict[int, "ElasticSection | FiberSection"] = {}
        self.elements: Dict[int, Element] = {}
        self.loads: Dict[int, NodalLoad] = {}
        self.member_loads: Dict[int, MemberLoad] = {}
        self.analysis = AnalysisSettings()
        self.grid = GridSystem.uniform()  # drawing grid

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

    def add_fiber_section(self, tag=None, **props) -> FiberSection:
        tag = tag or self._next_tag(self.sections)
        props.setdefault("name", f"Fiber {tag}")
        section = FiberSection(tag, **props)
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

    def add_member_load(self, member, direction="Global Z", w=-10.0, tag=None) -> MemberLoad:
        if member not in self.elements:
            raise ValueError(f"Element {member} does not exist.")
        if direction not in LOAD_DIRECTIONS:
            raise ValueError(f"Unknown load direction '{direction}'.")
        tag = tag or self._next_tag(self.member_loads)
        load = MemberLoad(tag, member, direction, float(w))
        self.member_loads[tag] = load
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
            self.remove_element(etag)
        for ltag in [t for t, l in self.loads.items() if l.node == tag]:
            del self.loads[ltag]

    def remove_section(self, tag: int) -> None:
        used = [e.tag for e in self.elements.values() if e.section == tag]
        if used:
            raise ValueError(f"Section {tag} is used by element(s) {used}.")
        self.sections.pop(tag, None)

    def remove_element(self, tag: int) -> None:
        """Remove a member and the loads on it."""
        self.elements.pop(tag, None)
        for ltag in [t for t, l in self.member_loads.items() if l.member == tag]:
            del self.member_loads[ltag]

    def remove_member_load(self, tag: int) -> None:
        self.member_loads.pop(tag, None)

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
        for s in self.sections.values():
            if isinstance(s, (FiberSection, ImportedFiberSection)):
                problems.extend(s.problems())
        a = self.analysis
        if a.kind not in ANALYSIS_TYPES:
            problems.append(f"Unknown analysis type '{a.kind}'.")
        if a.kind == "Pushover":
            if a.direction not in ("X", "Y"):
                problems.append("Pushover direction must be X or Y.")
            if a.control_node and a.control_node not in self.nodes:
                problems.append(f"Pushover control node {a.control_node} does not exist.")
            if a.target_displacement == 0 or a.pushover_steps < 1:
                problems.append("Pushover needs a target displacement and at least 1 step.")
        if a.kind == "Time history":
            problems.extend(self._time_history_problems())
        if a.kind == "Response spectrum":
            problems.extend(self._spectrum_problems())
        if a.kind == "Modal":
            if not self.node_masses():
                problems.append("Modal analysis needs mass: give nodes a mass, or loads "
                                "with Fz and 'masses from loads' on.")
            if a.n_modes < 1:
                problems.append("Modal analysis needs at least 1 mode.")
        connected = {n for e in self.elements.values() for n in (e.node_i, e.node_j)}
        for tag in self.nodes:
            if tag not in connected:
                problems.append(f"Node {tag} is not connected to any element.")
        for l in self.loads.values():
            if l.node not in self.nodes:
                problems.append(f"Load {l.tag} refers to missing node {l.node}.")
        for l in self.member_loads.values():
            if l.member not in self.elements:
                problems.append(f"Member load {l.tag} refers to missing element {l.member}.")
            if l.direction not in LOAD_DIRECTIONS:
                problems.append(f"Member load {l.tag} has unknown direction '{l.direction}'.")
        return problems

    def node_masses(self) -> Dict[int, float]:
        """Mass at each node: its own mass, plus |Fz| / gravity of its loads when
        analysis.masses_from_loads is on. Only nodes with mass are listed."""
        masses = {t: n.mass for t, n in self.nodes.items() if n.mass > 0}
        a = self.analysis
        if a.masses_from_loads and a.gravity > 0:
            for load in self.loads.values():
                if load.node in self.nodes and load.Fz:
                    masses[load.node] = masses.get(load.node, 0.0) + abs(load.Fz) / a.gravity
            from .member_loads import member_load_global
            for load in self.member_loads.values():   # half of each member load per end
                e = self.elements.get(load.member)
                if e is None or e.node_i not in self.nodes or e.node_j not in self.nodes:
                    continue
                vertical = abs(member_load_global(self, load)[2]) * self.element_length(e)
                for node in (e.node_i, e.node_j):
                    masses[node] = masses.get(node, 0.0) + vertical / 2 / a.gravity
        return masses

    def record(self):
        """The ground motion record and its time step, or raise ValueError."""
        from .ground_motion import SAMPLE_RECORD, read_record
        path = self.analysis.record_file or SAMPLE_RECORD
        try:
            gm = read_record(path)
        except OSError:
            raise ValueError(f"Ground motion file not found: {path}")
        dt = self.analysis.record_dt or gm.dt
        if not dt or dt <= 0:
            raise ValueError("The ground motion record needs a time step (dt).")
        return gm, dt

    def spectrum_table(self):
        """The (period, Sa) table of a spectrum file, or None for the design spectrum."""
        from .spectrum import read_spectrum
        if not self.analysis.spectrum_file:
            return None
        try:
            return read_spectrum(self.analysis.spectrum_file)
        except OSError:
            raise ValueError(f"Spectrum file not found: {self.analysis.spectrum_file}")

    def _spectrum_problems(self) -> List[str]:
        a = self.analysis
        out = []
        try:
            table = self.spectrum_table()
        except ValueError as exc:
            out.append(str(exc))
            table = []
        if table is None and not (a.sds > 0 and a.sd1 > 0 and a.tl > 0):
            out.append("The design spectrum needs SDS, SD1 and TL above zero.")
        if not self.node_masses():
            out.append("Response spectrum analysis needs mass: give nodes a mass, or loads "
                       "with Fz and 'masses from loads' on.")
        if a.direction not in ("X", "Y"):
            out.append("Response spectrum direction must be X or Y.")
        if a.combination not in COMBINATIONS:
            out.append(f"Unknown modal combination '{a.combination}'.")
        if a.n_modes < 1:
            out.append("Response spectrum analysis needs at least 1 mode.")
        return out

    def _time_history_problems(self) -> List[str]:
        out = []
        a = self.analysis
        try:
            self.record()
        except ValueError as exc:
            out.append(str(exc))
        if not self.node_masses():
            out.append("Time history needs mass: give nodes a mass, or loads with Fz "
                       "and 'masses from loads' on.")
        if a.direction not in ("X", "Y"):
            out.append("Time history direction must be X or Y.")
        if not 0 <= a.damping < 1:
            out.append("Damping ratio must be between 0 and 1.")
        return out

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
            "sections": [dict(asdict(s), type="fiber") if isinstance(s, FiberSection) else
                         dict(asdict(s), type="imported_fiber")
                         if isinstance(s, ImportedFiberSection) else asdict(s)
                         for s in self.sections.values()],
            "elements": [asdict(e) for e in self.elements.values()],
            "loads": [asdict(l) for l in self.loads.values()],
            "member_loads": [asdict(l) for l in self.member_loads.values()],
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
            cls = {"fiber": FiberSection, "imported_fiber": ImportedFiberSection}.get(
                d.get("type"), ElasticSection)
            s = _coerce(cls, {k: v for k, v in d.items() if k != "type"})
            model.sections[s.tag] = s
        for d in data.get("elements", []):
            e = _coerce(Element, d)
            model.elements[e.tag] = e
        for d in data.get("loads", []):
            l = _coerce(NodalLoad, d)
            model.loads[l.tag] = l
        for d in data.get("member_loads", []):
            l = _coerce(MemberLoad, d)
            model.member_loads[l.tag] = l
        model.analysis = _coerce(AnalysisSettings, data.get("analysis", {}))
        if "grid" in data:
            model.grid = GridSystem.from_dict(data["grid"])
        elif model.nodes:  # older files: grid through the existing nodes
            model.grid = GridSystem.from_points(n.coords for n in model.nodes.values())
        return model
