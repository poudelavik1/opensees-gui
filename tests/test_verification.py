"""Verification of the analysis results with checks that do not rely on the app's
own code: hand formulas, equilibrium, and an independent time integration."""

import math

import numpy as np
import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import FrameParameters, Model, build_frame
from opensees_gui.core.ground_motion import SAMPLE_RECORD, read_record
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")

E, G = 2.0e8, 7.7e7


def solve(m, tmp_path, name="model.py"):
    script = tmp_path / name
    script.write_text(generate_script(m), encoding="utf-8")
    result = run_script(script)
    assert result.ok, result.stdout + result.stderr
    return result.results


# ------------------------------------------------------------------ static
def test_portal_frame_sway_matches_hand_formula(tmp_path):
    """Fixed-base portal with a (nearly) rigid beam: u = P h^3 / (24 E I)."""
    h, span, I, P = 4.0, 6.0, 2.0e-4, 50.0
    m = Model()
    a, b = m.add_node(0, 0, 0, (1,) * 6), m.add_node(span, 0, 0, (1,) * 6)
    c, d = m.add_node(0, 0, h), m.add_node(span, 0, h)
    col = m.add_section(E=E, G=G, A=10.0, Iy=I, Iz=I, J=1e-4)          # Iy: sway in X
    beam = m.add_section(E=E, G=G, A=10.0, Iy=1.0, Iz=1.0e3, J=1.0)    # near rigid
    m.add_element(a.tag, c.tag, col.tag)
    m.add_element(b.tag, d.tag, col.tag)
    m.add_element(c.tag, d.tag, beam.tag)
    m.add_load(c.tag, Fx=P)
    r = solve(m, tmp_path)
    ux = r["displacements"][str(c.tag)][0]
    assert ux == pytest.approx(P * h ** 3 / (24 * E * I), rel=1e-3)


def _imbalance(m, r, deformed):
    """Largest force and moment left over when reactions and loads are added up.
    deformed=True places the loads at their displaced positions."""
    force, moment = np.zeros(3), np.zeros(3)
    for tag, reaction in r["reactions"].items():
        pos = np.array(m.nodes[int(tag)].coords)
        force += reaction[:3]
        moment += np.array(reaction[3:]) + np.cross(pos, reaction[:3])
    for load in m.loads.values():
        pos = np.array(m.nodes[load.node].coords)
        if deformed:
            pos = pos + np.array(r["displacements"][str(load.node)][:3])
        f = np.array(load.values[:3])
        force += f
        moment += np.array(load.values[3:]) + np.cross(pos, f)
    return np.abs(force).max(), np.abs(moment).max()


def test_frame_reactions_balance_all_loads(tmp_path):
    """Linear geometry: reactions + loads = 0 exactly, forces and moments."""
    m = build_frame(FrameParameters())
    for e in m.elements.values():
        e.transf = "Linear"
    force, moment = _imbalance(m, solve(m, tmp_path), deformed=False)
    total = sum(abs(v) for l in m.loads.values() for v in l.values)   # 690 kN here
    assert force < 1e-6 * total and moment < 1e-6 * total


def test_pdelta_frame_balances_in_the_deflected_shape(tmp_path):
    """P-Delta columns (as Generate frame makes them): moments balance with the loads
    at their deflected positions, not the original ones. The gravity loads times the
    sway is the P-Delta effect (about 4 kN m here)."""
    m = build_frame(FrameParameters())
    r = solve(m, tmp_path)
    force, moment_original = _imbalance(m, r, deformed=False)
    _, moment_deflected = _imbalance(m, r, deformed=True)
    assert force < 1e-6 * sum(abs(v) for l in m.loads.values() for v in l.values)
    assert moment_original > 1.0                        # the P-Delta moment is there
    assert moment_deflected < 0.01 * moment_original     # and balances in the deflected shape


# ---------------------------------------------------------------- pushover
def test_pushover_base_shear_equals_reactions(tmp_path):
    m = Model()
    base, top = m.add_node(0, 0, 0, (1,) * 6), m.add_node(0, 0, 3.0)
    s = m.add_fiber_section(shape="Steel I")
    m.add_element(base.tag, top.tag, s.tag)
    m.add_load(top.tag, Fz=-100.0)
    a = m.analysis
    a.kind, a.direction, a.target_displacement, a.pushover_steps = "Pushover", "Y", 0.1, 50
    r = solve(m, tmp_path)
    curve = r["pushover"]
    # the last point of the curve is the final state: compare with the reactions
    reactions_y = sum(v[1] for v in r["reactions"].values())
    assert curve["base_shear"][-1] == pytest.approx(-reactions_y, rel=1e-9)
    vertical = sum(v[2] for v in r["reactions"].values())
    assert vertical == pytest.approx(100.0, rel=1e-6)          # gravity still carried


# ------------------------------------------------------------ time history
def newmark_sdof(m, k, c, ag, dt):
    """Independent average-acceleration Newmark for m u'' + c u' + k u = -m ag."""
    beta, gamma = 0.25, 0.5
    u = v = 0.0
    a = (-m * ag[0] - c * v - k * u) / m
    out = [u]
    k_eff = k + gamma / (beta * dt) * c + m / (beta * dt ** 2)
    for i in range(1, len(ag)):
        p = (-m * ag[i]
             + m * (u / (beta * dt ** 2) + v / (beta * dt) + (1 / (2 * beta) - 1) * a)
             + c * (gamma / (beta * dt) * u + (gamma / beta - 1) * v
                    + dt * (gamma / (2 * beta) - 1) * a))
        u_new = p / k_eff
        v_new = (gamma / (beta * dt) * (u_new - u) + (1 - gamma / beta) * v
                 + dt * (1 - gamma / (2 * beta)) * a)
        a = (u_new - u) / (beta * dt ** 2) - v / (beta * dt) - (1 / (2 * beta) - 1) * a
        u, v = u_new, v_new
        out.append(u)
    return np.array(out)


def test_time_history_matches_independent_newmark(tmp_path):
    """Cantilever with a top mass under the sample record: the whole displacement
    history must match a separate single-degree-of-freedom Newmark solution."""
    L, Iy, Iz, mass, zeta = 3.0, 2.0e-5, 8.0e-5, 12.0, 0.05
    m = Model()
    base, top = m.add_node(0, 0, 0, (1,) * 6), m.add_node(0, 0, L)
    top.mass = mass
    s = m.add_section(E=E, G=G, A=0.01, Iy=Iy, Iz=Iz, J=1e-5)
    m.add_element(base.tag, top.tag, s.tag)
    a = m.analysis
    a.kind, a.direction, a.damping, a.duration = "Time history", "X", zeta, 10.0
    h = solve(m, tmp_path)["time_history"]

    k = 3 * E * Iy / L ** 3                 # columns: Iy takes sway in X
    omega = math.sqrt(k / mass)
    c = 2 * zeta * mass * omega             # Rayleigh damping is exact at this mode
    gm = read_record(SAMPLE_RECORD)
    ag = np.array(gm.values[:1001]) * 9.81    # record value i is at t = i dt (from t = 0)
    ref = newmark_sdof(mass, k, c, ag, 0.01)
    app = np.array(h["displacement"])
    assert len(app) == len(ref)
    peak = np.abs(ref).max()
    assert np.abs(app - ref).max() < 0.01 * peak          # same history, step by step
    assert abs(h["peak_displacement"]) == pytest.approx(peak, rel=0.01)


# ----------------------------------------------------------------- imports
def test_both_importers_round_trip_to_the_same_results(tmp_path):
    """.e2k sample -> model -> script -> OpenSeesPy import -> model: same answers."""
    from pathlib import Path
    from opensees_gui.core.e2k_import import import_e2k
    from opensees_gui.core.opensees_import import import_opensees_script
    sample = Path(__file__).resolve().parent.parent / "examples" / "sample_frame.e2k"
    first, _ = import_e2k(sample, ["Dead", "SDL", "Live", "EQX"])
    script = tmp_path / "exported.py"
    script.write_text(generate_script(first), encoding="utf-8")
    second, _ = import_opensees_script(script)
    d1 = solve(first, tmp_path, "a.py")["displacements"]
    d2 = solve(second, tmp_path, "b.py")["displacements"]
    for tag, disp in d1.items():
        assert d2[tag] == pytest.approx(disp, rel=1e-9, abs=1e-12)
