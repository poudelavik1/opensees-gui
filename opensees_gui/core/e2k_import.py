"""Import models from .e2k text files exported by structural analysis software.

Supported: stories, grids, materials (E, Poisson, unit weight), frame sections
(rectangular, circular, I / wide flange, box / tube, pipe, general), beams,
columns and braces, restraints, point loads, uniform and point loads on frames
(lumped to the member ends) and self-weight. Everything is converted to kN and m.

Not imported (listed in the report): walls, slabs and other area objects,
area loads, rigid diaphragms, end releases, insertion points, property
modifiers other than A/I/J, masses and load combinations.

.e2k local axes: for beams and braces local 2 is vertical, so I33 resists
gravity bending (this app's Iz). Columns have local 2 along global X, so I33
resists sway in X, which is this app's Iy: their I values are swapped.
"""

import math
import shlex
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .grid import GridLine, GridSystem, Story
from .model import Model

FORCE_TO_KN = {"KN": 1.0, "N": 1e-3, "MN": 1e3, "KIP": 4.4482216152605,
               "KIPS": 4.4482216152605, "LB": 4.4482216152605e-3, "LBS": 4.4482216152605e-3,
               "TONF": 9.80665, "TON": 9.80665, "KGF": 9.80665e-3, "KG": 9.80665e-3}
LENGTH_TO_M = {"M": 1.0, "MM": 1e-3, "CM": 1e-2, "IN": 0.0254, "INCH": 0.0254,
               "FT": 0.3048, "FEET": 0.3048}

GRAVITY_TYPES = ("dead", "live")   # load patterns ticked by default


@dataclass
class E2kFile:
    """The raw contents of an .e2k file that the importer understands."""
    force: float = 1.0                    # file force unit in kN
    length: float = 1.0                   # file length unit in m
    units_text: str = "KN M"
    stories: List[Tuple[str, float]] = field(default_factory=list)  # (name, elev) bottom first
    grid_x: List[Tuple[str, float]] = field(default_factory=list)
    grid_y: List[Tuple[str, float]] = field(default_factory=list)
    materials: Dict[str, dict] = field(default_factory=dict)
    sections: Dict[str, dict] = field(default_factory=dict)
    points: Dict[str, Tuple[float, float]] = field(default_factory=dict)
    lines: Dict[str, Tuple[str, str, str, int]] = field(default_factory=dict)  # type, i, j, n
    point_assigns: List[Tuple[str, str, dict]] = field(default_factory=list)
    line_assigns: List[Tuple[str, str, dict]] = field(default_factory=list)
    point_loads: List[Tuple[str, str, dict]] = field(default_factory=list)
    line_loads: List[Tuple[str, str, dict]] = field(default_factory=list)
    patterns: Dict[str, dict] = field(default_factory=dict)  # name -> {type, selfweight}
    counts: Dict[str, int] = field(default_factory=lambda: defaultdict(int))
    notes: List[str] = field(default_factory=list)

    def default_patterns(self) -> List[str]:
        """Gravity patterns (Dead, Super Dead, Live...), or all when none look like gravity."""
        names = [n for n, p in self.patterns.items()
                 if any(g in (p.get("type", "") + " " + n).lower() for g in GRAVITY_TYPES)]
        return names or list(self.patterns)


# ---------------------------------------------------------------- parsing
def _tokens(line: str) -> List[str]:
    try:
        return shlex.split(line, posix=True)
    except ValueError:  # unbalanced quotes: fall back to plain splitting
        return line.replace('"', " ").split()


def _keyvalues(tokens: List[str]) -> dict:
    """KEY value KEY value ... -> {KEY: value}; a trailing lone key maps to ""."""
    out = {}
    i = 0
    while i < len(tokens):
        key = tokens[i].upper()
        out[key] = tokens[i + 1] if i + 1 < len(tokens) else ""
        i += 2
    return out


def _num(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_e2k(text: str) -> E2kFile:
    f = E2kFile()
    section = ""
    story_rows = []  # as listed: top first
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("$"):
            section = line.lstrip("$ ").upper()
            continue
        t = _tokens(line)
        if not t:
            continue
        key = t[0].upper()

        if key == "UNITS" and len(t) >= 3:
            force, length = t[1].upper(), t[2].upper()
            if force in FORCE_TO_KN and length in LENGTH_TO_M:
                f.force, f.length = FORCE_TO_KN[force], LENGTH_TO_M[length]
                f.units_text = f"{force} {length}"
            else:
                f.notes.append(f"Unknown units {force} {length}; assumed kN and m.")
        elif key == "STORY" and len(t) >= 2:
            story_rows.append((t[1], _keyvalues(t[2:])))
        elif key == "GRIDSYSTEM":
            kv = _keyvalues(t[2:])
            if (_num(kv.get("ROTATION"), 0) or _num(kv.get("ORIGINX"), 0)
                    or _num(kv.get("ORIGINY"), 0)):
                f.notes.append(f"Grid system {t[1]} is moved or rotated; its lines are "
                               "read as if it were not.")
            if kv.get("TYPE", "CARTESIAN").upper() != "CARTESIAN":
                f.notes.append(f"Grid system {t[1]} is not Cartesian and was skipped.")
        elif key == "GRID" and len(t) >= 2:
            kv = _keyvalues(t[2:])
            coord = _num(kv.get("COORD"))
            if coord is not None and "LABEL" in kv:
                target = f.grid_x if kv.get("DIR", "").upper() == "X" else \
                    f.grid_y if kv.get("DIR", "").upper() == "Y" else None
                if target is not None:
                    target.append((kv["LABEL"], coord * f.length))
        elif key == "MATERIAL" and len(t) >= 2:
            f.materials.setdefault(t[1], {}).update(_keyvalues(t[2:]))
        elif key == "FRAMESECTION" and len(t) >= 2:
            f.sections.setdefault(t[1], {}).update(_keyvalues(t[2:]))
        elif key == "POINT" and "POINT" in section and len(t) >= 4:
            x, y = _num(t[2]), _num(t[3])
            if x is not None and y is not None:
                f.points[t[1]] = (x * f.length, y * f.length)
                if len(t) >= 5 and _num(t[4]):
                    f.counts["points with a level offset (placed on the story)"] += 1
        elif key == "LINE" and len(t) >= 5:
            n = int(_num(t[5], 0)) if len(t) >= 6 else 0
            f.lines[t[1]] = (t[2].upper(), t[3], t[4], n)
        elif key == "AREA" and "AREA" in section:
            f.counts["walls/slabs (area objects)"] += 1
        elif key == "POINTASSIGN" and len(t) >= 3:
            f.point_assigns.append((t[1], t[2], _keyvalues(t[3:])))
        elif key == "LINEASSIGN" and len(t) >= 3:
            f.line_assigns.append((t[1], t[2], _keyvalues(t[3:])))
        elif key == "AREAASSIGN":
            if "DIAPH" in line.upper():
                f.counts["rigid diaphragm assignments"] += 1
        elif key == "POINTLOAD" and len(t) >= 3:
            f.point_loads.append((t[1], t[2], _keyvalues(t[3:])))
        elif key == "LINELOAD" and len(t) >= 3:
            f.line_loads.append((t[1], t[2], _keyvalues(t[3:])))
        elif key == "AREALOAD":
            f.counts["area loads"] += 1
        elif key == "LOADPATTERN" and len(t) >= 2:
            kv = _keyvalues(t[2:])
            f.patterns.setdefault(t[1], {}).update(
                {"type": kv.get("TYPE", ""), "selfweight": _num(kv.get("SELFWEIGHT"), 0.0)})
        elif key == "LOADCASE" and len(t) >= 2 and "STATIC LOAD" in section:
            kv = _keyvalues(t[2:])  # older files: load patterns were "static load cases"
            f.patterns.setdefault(t[1], {}).update(
                {"type": kv.get("TYPE", ""), "selfweight": _num(kv.get("SELFWT"), 0.0)})

    # Stories are listed from the top; elevations build up from the base.
    if story_rows:
        base_name, base_kv = story_rows[-1]
        elevation = _num(base_kv.get("ELEV"), 0.0) * f.length
        stories = [(base_name, elevation)]
        for name, kv in reversed(story_rows[:-1]):
            elevation += (_num(kv.get("HEIGHT"), 0.0) or 0.0) * f.length
            stories.append((name, elevation))
        f.stories = stories

    # Load patterns referenced by loads but never declared
    for _, _, kv in f.point_loads + f.line_loads:
        if "LC" in kv:
            f.patterns.setdefault(kv["LC"], {"type": "", "selfweight": 0.0})
    return f


# ------------------------------------------------------------- sections
def section_properties(sec: dict, length: float) -> Optional[dict]:
    """A, I33, I22, J (in m) from an .e2k frame section, or None if the shape is unknown."""
    def d(key):
        v = _num(sec.get(key))
        return None if v is None else v * length

    shape = sec.get("SHAPE", "").lower()
    D, B, tf, tw = d("D"), d("B"), d("TF"), d("TW")

    explicit = {k: _num(sec.get(k)) for k in ("AREA", "A", "I33", "I22", "J", "TORSION")}
    if "general" in shape or (explicit["I33"] is not None and explicit["I22"] is not None):
        A = explicit["AREA"] if explicit["AREA"] is not None else explicit["A"]
        J = explicit["J"] if explicit["J"] is not None else explicit["TORSION"]
        if None in (A, explicit["I33"], explicit["I22"]):
            return None
        return {"A": A * length ** 2, "I33": explicit["I33"] * length ** 4,
                "I22": explicit["I22"] * length ** 4, "J": (J or 0.0) * length ** 4}

    if "rect" in shape and D and B:
        a, b = max(D, B), min(D, B)
        J = a * b ** 3 * (1 / 3 - 0.21 * b / a * (1 - b ** 4 / (12 * a ** 4)))
        return {"A": B * D, "I33": B * D ** 3 / 12, "I22": D * B ** 3 / 12, "J": J}
    if "pipe" in shape and D and tw:
        di = D - 2 * tw
        I = math.pi * (D ** 4 - di ** 4) / 64
        return {"A": math.pi * (D ** 2 - di ** 2) / 4, "I33": I, "I22": I, "J": 2 * I}
    if "circ" in shape and D:
        I = math.pi * D ** 4 / 64
        return {"A": math.pi * D ** 2 / 4, "I33": I, "I22": I, "J": 2 * I}
    if ("box" in shape or "tube" in shape) and D and B and tf and tw:
        A = B * D - (B - 2 * tw) * (D - 2 * tf)
        I33 = (B * D ** 3 - (B - 2 * tw) * (D - 2 * tf) ** 3) / 12
        I22 = (D * B ** 3 - (D - 2 * tf) * (B - 2 * tw) ** 3) / 12
        J = 2 * tw * tf * (B - tw) ** 2 * (D - tf) ** 2 / (B * tw + D * tf - tw ** 2 - tf ** 2)
        return {"A": A, "I33": I33, "I22": I22, "J": J}
    if ("wide flange" in shape or "i/" in shape or shape.startswith("i ")) and D and B and tf and tw:
        B2, tf2 = d("B2") or B, d("TF2") or tf  # unequal flanges: averaged
        Bm, tfm = (B + B2) / 2, (tf + tf2) / 2
        web = D - 2 * tfm
        return {"A": 2 * Bm * tfm + web * tw,
                "I33": (Bm * D ** 3 - (Bm - tw) * web ** 3) / 12,
                "I22": 2 * tfm * Bm ** 3 / 12 + web * tw ** 3 / 12,
                "J": (2 * Bm * tfm ** 3 + web * tw ** 3) / 3}
    return None


# --------------------------------------------------------------- building
def build_model(f: E2kFile, patterns: Optional[List[str]] = None) -> Tuple[Model, List[str]]:
    """Make a Model from a parsed file, using the given load patterns (factor 1 each).

    Returns the model and a report: one line per thing that was imported or skipped.
    """
    if patterns is None:
        patterns = f.default_patterns()
    patterns = set(patterns)
    report = list(f.notes)
    m = Model()
    m.units = "kN, m"
    F, L = f.force, f.length

    # Grid and stories
    if not f.stories:
        raise ValueError("No stories found. Is this an .e2k file?")
    story_index = {name: k for k, (name, _) in enumerate(f.stories)}
    elevation = dict(f.stories)
    grid = GridSystem(
        x=[GridLine(lbl, v) for lbl, v in f.grid_x],
        y=[GridLine(lbl, v) for lbl, v in f.grid_y],
        stories=[Story(n, z) for n, z in f.stories])
    if not grid.x or not grid.y:  # no grid in the file: draw one through the points
        derived = GridSystem.from_points((x, y, 0.0) for x, y in f.points.values())
        grid.x, grid.y = grid.x or derived.x, grid.y or derived.y
    grid.sort()
    m.grid = grid

    # Materials: E, G and unit weight in kN, m
    materials = {}
    for name, mat in f.materials.items():
        E = _num(mat.get("E"))
        if E is None:
            continue
        nu = _num(mat.get("U"), 0.2)
        G = _num(mat.get("G"))
        weight = _num(mat.get("WEIGHTPERVOLUME"), _num(mat.get("W"), 0.0))
        materials[name] = {"E": E * F / L ** 2,
                           "G": G * F / L ** 2 if G else E * F / L ** 2 / (2 * (1 + nu)),
                           "w": weight * F / L ** 3}

    # Sections are made on demand: one per (.e2k section, swapped?) pair
    section_tags: Dict[Tuple[str, bool], int] = {}
    section_weight: Dict[int, float] = {}  # kN/m of each section, for self-weight
    unknown_sections = set()
    both_ways = set()  # sections used as columns and as beams/braces: names get a suffix
    used = defaultdict(set)
    for line, story, kv in f.line_assigns:
        if line in f.lines:
            used[kv.get("SECTION", "")].add(f.lines[line][0] == "COLUMN")
    both_ways = {name for name, kinds in used.items() if len(kinds) == 2}

    def section_for(name: str, swap: bool) -> Optional[int]:
        if (name, swap) in section_tags:
            return section_tags[name, swap]
        sec = f.sections.get(name)
        if sec is None:
            unknown_sections.add(f"{name} (not defined)")
            return None
        props = section_properties(sec, L)
        mat = materials.get(sec.get("MATERIAL", ""))
        if props is None or mat is None:
            unknown_sections.add(f"{name} ({sec.get('SHAPE', 'no shape')})" if props is None
                                 else f"{name} (material {sec.get('MATERIAL')} has no E)")
            return None
        mods = {k: _num(sec.get(k), 1.0) for k in ("AMOD", "I2MOD", "I3MOD", "JMOD")}
        I33, I22 = props["I33"] * mods["I3MOD"], props["I22"] * mods["I2MOD"]
        Iz, Iy = (I22, I33) if swap else (I33, I22)
        label = name + (" (columns)" if swap and name in both_ways else "")
        s = m.add_section(name=label, E=mat["E"], G=mat["G"], A=props["A"] * mods["AMOD"],
                          Iy=Iy, Iz=Iz, J=props["J"] * mods["JMOD"] or 1e-12)
        section_weight[s.tag] = mat["w"] * props["A"]
        section_tags[name, swap] = s.tag
        return s.tag

    # Nodes are made on demand at (point, story)
    nodes: Dict[Tuple[str, str], int] = {}

    def node_at(point: str, story: str) -> Optional[int]:
        if (point, story) in nodes:
            return nodes[point, story]
        if point not in f.points or story not in elevation:
            return None
        x, y = f.points[point]
        nodes[point, story] = m.add_node(x, y, elevation[story]).tag
        return nodes[point, story]

    # Members
    element_of: Dict[Tuple[str, str], int] = {}
    counts = defaultdict(int)
    for line, story, kv in f.line_assigns:
        if line not in f.lines or story not in story_index:
            continue
        kind, pi, pj, n = f.lines[line]
        if kind not in ("COLUMN", "BEAM", "BRACE"):
            counts[f"{kind.lower()} lines skipped"] += 1
            continue
        k = story_index[story]
        if k - n < 0:
            counts["members reaching below the base skipped"] += 1
            continue
        story_i = f.stories[k - n][0]
        ni, nj = node_at(pi, story_i), node_at(pj, story)
        if ni is None or nj is None or ni == nj:
            counts["members with missing or coincident points skipped"] += 1
            continue
        angle = (_num(kv.get("ANG"), 0.0) or 0.0) % 180
        if angle not in (0.0, 90.0):
            counts["members rotated by an angle other than 0 or 90 deg (read as 0)"] += 1
        swap = (kind == "COLUMN") != (angle == 90.0)
        tag = section_for(kv.get("SECTION", ""), swap)
        if tag is None:
            counts["members with an unsupported section skipped"] += 1
            continue
        e = m.add_element(ni, nj, tag, "PDelta" if kind == "COLUMN" else "Linear")
        element_of[line, story] = e.tag
        counts[kind.lower() + "s"] += 1
        if "RELEASE" in kv:
            counts["end releases ignored (members are fixed-ended)"] += 1
        if any(k_ in kv for k_ in ("CARDINALPT", "OFFSETX1", "RIGIDZONE")):
            counts["insertion points / offsets ignored"] += 1

    # Supports
    dof = ("UX", "UY", "UZ", "RX", "RY", "RZ")
    for point, story, kv in f.point_assigns:
        if "RESTRAINT" in kv and (point, story) in nodes:
            fixed = kv["RESTRAINT"].upper().split()
            m.nodes[nodes[point, story]].fixity = tuple(int(d in fixed) for d in dof)
        if "DIAPH" in kv or "DIAPHRAGM" in kv:
            counts["rigid diaphragm assignments not imported"] += 1
        if "SPRING" in kv:
            counts["point springs ignored"] += 1

    # Loads, summed per node
    totals = defaultdict(lambda: [0.0] * 6)
    for point, story, kv in f.point_loads:
        if kv.get("LC") not in patterns:
            continue
        tag = nodes.get((point, story))
        if tag is None:
            counts["point loads on unconnected points skipped"] += 1
            continue
        for i, key in enumerate(("FX", "FY", "FZ", "MX", "MY", "MZ")):
            totals[tag][i] += (_num(kv.get(key), 0.0) or 0.0) * (F if i < 3 else F * L)
        counts["point loads"] += 1

    directions = {"GRAV": (0, 0, -1), "X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}
    for line, story, kv in f.line_loads:
        if kv.get("LC") not in patterns:
            continue
        etag = element_of.get((line, story))
        direction = directions.get(kv.get("DIR", "").upper().replace("PROJ", ""))
        load_type = kv.get("TYPE", "").upper()
        if etag is None or direction is None or load_type not in ("UNIFF", "POINTF"):
            counts["frame loads not imported (local direction, trapezoidal or missing member)"] += 1
            continue
        e = m.elements[etag]
        length = m.element_length(e)
        value = _num(kv.get("FVAL"), 0.0) or 0.0
        if load_type == "UNIFF":   # uniform: a member load (force per unit length)
            k = [abs(c) for c in direction].index(1)          # GRAV is (0, 0, -1)
            m.add_member_load(etag, f"Global {'XYZ'[k]}", value * F / L * direction[k])
            counts["uniform frame loads (as member loads)"] += 1
            continue
        else:                      # point force at RDIST (0..1) or DIST along the member
            r = _num(kv.get("RDIST"))
            if r is None:
                r = (_num(kv.get("DIST"), 0.0) or 0.0) * L / length
            share_i, share_j = value * F * (1 - r), value * F * r
        for tag, share in ((e.node_i, share_i), (e.node_j, share_j)):
            for i in range(3):
                totals[tag][i] += share * direction[i]
        counts["point loads on frames (lumped to member ends)"] += 1

    for name in patterns:
        factor = f.patterns.get(name, {}).get("selfweight", 0.0) or 0.0
        if factor <= 0:
            continue
        for e in m.elements.values():
            w = section_weight.get(e.section, 0.0) * m.element_length(e) * factor
            for tag in (e.node_i, e.node_j):
                totals[tag][2] -= w / 2
        report.append(f"Self-weight x{factor:g} from pattern '{name}' (lumped to member ends).")

    for tag, values in sorted(totals.items()):
        if any(abs(v) > 0 for v in values):
            m.add_load(tag, **dict(zip(("Fx", "Fy", "Fz", "Mx", "My", "Mz"), values)))

    # Report
    report.insert(0, f"Units in the file: {f.units_text} (converted to kN, m).")
    report.append(f"Load patterns used (factor 1): {', '.join(sorted(patterns)) or 'none'}.")
    for what, n in counts.items():
        if n:
            report.append(f"{n} {what}.")
    for what, n in f.counts.items():
        if n:
            report.append(f"{n} {what} not imported.")
    for s in sorted(unknown_sections):
        report.append(f"Section not imported: {s}.")
    unused = [t for t in m.nodes if not any(t in (e.node_i, e.node_j) for e in m.elements.values())]
    for t in unused:
        m.remove_node(t)
    return m, report


def import_e2k(path, patterns: Optional[List[str]] = None) -> Tuple[Model, List[str]]:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    return build_model(parse_e2k(text), patterns)
