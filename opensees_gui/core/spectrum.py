"""Response spectra for response spectrum analysis.

Two sources:

- a design spectrum of the usual two-parameter shape: a rise from 0.4*SDS at T = 0
  to the plateau SDS at T0 = 0.2 Ts, the plateau up to Ts = SD1 / SDS, then SD1 / T,
  and SD1 * TL / T^2 beyond the long period TL. Values in g.
- a file of (period, spectral acceleration) pairs, one pair per line (spaces or
  commas; lines starting with "#" are comments). Values in between are interpolated
  linearly; outside the table the end values are used.
"""

import re
from pathlib import Path
from typing import List, Tuple

Table = List[Tuple[float, float]]


def design_sa(T: float, sds: float, sd1: float, tl: float) -> float:
    """Spectral acceleration (g) of the two-parameter design spectrum at period T."""
    ts = sd1 / sds
    t0 = 0.2 * ts
    if T < t0:
        return sds * (0.4 + 0.6 * T / t0)
    if T <= ts:
        return sds
    if T <= tl:
        return sd1 / T
    return sd1 * tl / T ** 2


def read_spectrum(path) -> Table:
    """(period, Sa) pairs from a spectrum file, sorted by period."""
    pairs = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p for p in re.split(r"[\s,;]+", line) if p]
        try:
            T, sa = float(parts[0]), float(parts[1])
        except (ValueError, IndexError):
            continue                     # a header line
        pairs.append((T, sa))
    if len(pairs) < 2:
        raise ValueError(f"{path}: needs at least two (period, Sa) lines.")
    return sorted(pairs)


def table_sa(T: float, table: Table) -> float:
    """Linear interpolation in a (period, Sa) table; end values outside it."""
    if T <= table[0][0]:
        return table[0][1]
    for (t1, s1), (t2, s2) in zip(table, table[1:]):
        if T <= t2:
            return s1 + (s2 - s1) * (T - t1) / (t2 - t1)
    return table[-1][1]


def cqc_coefficient(w_i: float, w_j: float, zeta: float) -> float:
    """CQC correlation between two modes with the same damping ratio
    (Der Kiureghian): 8 z^2 (1 + r) r^1.5 / ((1 - r^2)^2 + 4 z^2 r (1 + r)^2), r = wj / wi."""
    r = w_j / w_i
    return (8 * zeta ** 2 * (1 + r) * r ** 1.5
            / ((1 - r ** 2) ** 2 + 4 * zeta ** 2 * r * (1 + r) ** 2))
