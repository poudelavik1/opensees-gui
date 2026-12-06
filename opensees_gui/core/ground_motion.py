"""Ground motion records for time-history analysis.

A record is a list of ground accelerations at a constant time step. Supported files:

- plain text: numbers separated by spaces, commas or new lines. Lines starting with
  "#" are comments; a comment such as "dt = 0.01" gives the time step.
- PEER NGA ".AT2" files: four header lines, the fourth giving "NPTS=..., DT=...".

The app ships a synthetic sample record (not a real earthquake), so time-history
analysis can be tried without finding a record first.
"""

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

SAMPLE_RECORD = Path(__file__).resolve().parent.parent / "data" / "sample_ground_motion.txt"
_NUMBER = re.compile(r"^[\s,;+\-0-9.eEdD]+$")
_DT = re.compile(r"\bDT\s*[=:]?\s*([0-9.]+(?:[eE][+\-]?\d+)?)", re.IGNORECASE)


@dataclass
class GroundMotion:
    values: List[float]
    dt: Optional[float]          # time step found in the file, if any

    @property
    def duration(self) -> float:
        return len(self.values) * (self.dt or 0.0)

    @property
    def peak(self) -> float:
        return max((abs(v) for v in self.values), default=0.0)


def read_record(path) -> GroundMotion:
    """Read accelerations (and the time step, if given) from a record file."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    values, dt = [], None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#") or not _NUMBER.match(stripped):
            match = _DT.search(stripped)
            if match and dt is None:
                dt = float(match.group(1))
            continue
        for token in re.split(r"[\s,;]+", stripped):
            if token:
                values.append(float(token.replace("D", "E").replace("d", "e")))
    if not values:
        raise ValueError(f"No accelerations found in {path}.")
    return GroundMotion(values, dt)


def make_sample_record(path=SAMPLE_RECORD, dt=0.01, duration=20.0, pga=0.3, seed=7) -> None:
    """Write the synthetic sample record (in g): a few sine waves with random phases
    under a build-up / strong / decay envelope, scaled to the given peak. Not a
    real earthquake; for trying the app and for tests."""
    import random
    rng = random.Random(seed)
    waves = [(rng.uniform(0.5, 8.0), rng.uniform(0, 2 * math.pi), rng.uniform(0.3, 1.0))
             for _ in range(12)]
    n = int(round(duration / dt))
    acc = []
    for k in range(n):
        t = k * dt
        env = (t / 2) ** 2 if t < 2 else 1.0 if t < 10 else math.exp(-0.35 * (t - 10))
        acc.append(env * sum(a * math.sin(2 * math.pi * f * t + ph) for f, ph, a in waves))
    scale = pga / max(abs(a) for a in acc)
    lines = ["# Synthetic ground motion for trying time-history analysis.",
             "# Not a real earthquake. Accelerations in g.",
             f"# dt = {dt}", f"# points = {n}, peak = {pga} g"]
    for i in range(0, n, 8):
        lines.append(" ".join(f"{a * scale:.6f}" for a in acc[i:i + 8]))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
