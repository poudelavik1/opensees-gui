"""ETABS-style grid system: named grid lines in X and Y, and story levels.

The grid is a drawing aid. Nodes are placed at grid intersections on a story
level; the grid itself never reaches the OpenSeesPy script.
"""

from dataclasses import asdict, dataclass, field
from typing import List, Tuple


def letter_label(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA, ..."""
    label = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        label = chr(65 + r) + label
    return label


@dataclass
class GridLine:
    label: str
    ordinate: float


@dataclass
class Story:
    name: str
    elevation: float


@dataclass
class GridSystem:
    """X lines (A, B, C...), Y lines (1, 2, 3...) and stories, lowest first."""

    x: List[GridLine] = field(default_factory=list)
    y: List[GridLine] = field(default_factory=list)
    stories: List[Story] = field(default_factory=list)

    # ------------------------------------------------------------ building
    @classmethod
    def uniform(cls, nx=4, dx=6.0, ny=4, dy=6.0, n_stories=3, height=3.5,
                base=0.0) -> "GridSystem":
        """Evenly spaced grid, like the ETABS "Uniform grid spacing" quick start."""
        return cls(
            x=[GridLine(letter_label(i), i * dx) for i in range(nx)],
            y=[GridLine(str(j + 1), j * dy) for j in range(ny)],
            stories=[Story("Base", base)]
                    + [Story(f"Story{k}", base + k * height) for k in range(1, n_stories + 1)],
        )

    @classmethod
    def from_points(cls, points, tol=1e-6) -> "GridSystem":
        """Grid through every distinct X, Y and Z of the given points."""
        def distinct(values):
            out = []
            for v in sorted(values):
                if not out or v - out[-1] > tol:
                    out.append(v)
            return out

        points = list(points)
        if not points:
            return cls.uniform()
        xs = distinct(p[0] for p in points)
        ys = distinct(p[1] for p in points)
        zs = distinct(p[2] for p in points)
        return cls(
            x=[GridLine(letter_label(i), v) for i, v in enumerate(xs)],
            y=[GridLine(str(j + 1), v) for j, v in enumerate(ys)],
            stories=[Story("Base" if k == 0 else f"Story{k}", v) for k, v in enumerate(zs)],
        )

    def sort(self) -> None:
        self.x.sort(key=lambda g: g.ordinate)
        self.y.sort(key=lambda g: g.ordinate)
        self.stories.sort(key=lambda s: s.elevation)

    # ------------------------------------------------------------- queries
    @property
    def base_elevation(self) -> float:
        return min((s.elevation for s in self.stories), default=0.0)

    def intersections(self, stories=None) -> List[Tuple[float, float, float]]:
        """(x, y, z) of every grid intersection on the given stories (default: all)."""
        levels = self.stories if stories is None else stories
        return [(gx.ordinate, gy.ordinate, s.elevation)
                for s in levels for gy in self.y for gx in self.x]

    def name_of(self, x, y, z, tol=1e-6) -> str:
        """Readable location such as "B-2 @ Story1", or "" when off the grid."""
        def find(lines, v):
            return next((g.label for g in lines if abs(g.ordinate - v) <= tol), None)
        gx, gy = find(self.x, x), find(self.y, y)
        story = next((s.name for s in self.stories if abs(s.elevation - z) <= tol), None)
        if gx is None or gy is None or story is None:
            return ""
        return f"{gx}-{gy} @ {story}"

    # ------------------------------------------------------------ problems
    def problems(self) -> List[str]:
        out = []
        for name, lines in (("X", self.x), ("Y", self.y)):
            if not lines:
                out.append(f"The grid needs at least one {name} line.")
            labels = [g.label for g in lines]
            if len(set(labels)) != len(labels):
                out.append(f"{name} grid labels must be unique.")
        if not self.stories:
            out.append("The grid needs at least one story level (Base).")
        names = [s.name for s in self.stories]
        if len(set(names)) != len(names):
            out.append("Story names must be unique.")
        return out

    # -------------------------------------------------------- serialisation
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "GridSystem":
        return cls(
            x=[GridLine(str(d["label"]), float(d["ordinate"])) for d in data.get("x", [])],
            y=[GridLine(str(d["label"]), float(d["ordinate"])) for d in data.get("y", [])],
            stories=[Story(str(d["name"]), float(d["elevation"]))
                     for d in data.get("stories", [])],
        )
