"""Modal analysis: periods, mode shapes and participation, checked two ways:
against a separate numpy solution, and against OpenSees' own modalProperties."""

import json
import subprocess
import sys

import numpy as np
import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import FrameParameters, Model, build_frame
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")

E, G = 2.0e8, 7.7e7


def run(m, tmp_path):
    script = tmp_path / "model.py"
    script.write_text(generate_script(m), encoding="utf-8")
    result = run_script(script)
    assert result.ok, result.stdout + result.stderr
    return result.results["modal"]


def test_two_mass_cantilever_against_numpy(tmp_path):
    """Masses at heights h and 2h on a cantilever. Lateral flexibility from beam
    theory, f_ij = x_i^2 (3 x_j - x_i) / (6 E I) for x_i <= x_j, then the eigen
    problem K phi = w^2 M phi solved with numpy."""
    h, I, m1, m2 = 3.0, 2.0e-5, 10.0, 6.0
    m = Model()
    n0 = m.add_node(0, 0, 0, (1,) * 6)
    n1, n2 = m.add_node(0, 0, h), m.add_node(0, 0, 2 * h)
    n1.mass, n2.mass = m1, m2
    s = m.add_section(E=E, G=G, A=10.0, Iy=I, Iz=50 * I, J=1.0)   # X sway: Iy, softest
    m.add_element(n0.tag, n1.tag, s.tag)
    m.add_element(n1.tag, n2.tag, s.tag)
    m.analysis.kind, m.analysis.n_modes = "Modal", 2
    modal = run(m, tmp_path)

    x = [h, 2 * h]
    F = np.array([[min(a, b) ** 2 * (3 * max(a, b) - min(a, b)) / (6 * E * I) for b in x]
                  for a in x])
    K, M = np.linalg.inv(F), np.diag([m1, m2])
    w2, vecs = np.linalg.eig(np.linalg.solve(M, K))
    order = np.argsort(w2)
    periods = 2 * np.pi / np.sqrt(w2[order])
    for k, mode in enumerate(modal["modes"]):
        assert mode["period"] == pytest.approx(periods[k], rel=1e-6)
        phi = vecs[:, order[k]]
        ratio = (M @ phi).sum() ** 2 / (phi @ M @ phi) / (m1 + m2)
        assert mode["mass_ratio"][0] == pytest.approx(ratio, rel=1e-6)
        shape = mode["shape"]
        assert shape[str(n1.tag)][0] / shape[str(n2.tag)][0] == pytest.approx(phi[0] / phi[1],
                                                                              rel=1e-6)
    assert modal["modes"][1]["cumulative_mass_ratio"][0] == pytest.approx(1.0, rel=1e-9)


def test_frame_matches_opensees_modal_properties(tmp_path):
    """The example building: periods and mass ratios (X, Y, rotation about Z) equal
    those OpenSees computes itself with modalProperties."""
    m = build_frame(FrameParameters())
    m.analysis.kind, m.analysis.n_modes = "Modal", 8
    script = tmp_path / "frame.py"
    script.write_text(generate_script(m) + "\nimport sys\n"
                      "props = ops.modalProperties('-return')\n"
                      "json.dump(props, open(sys.argv[1], 'w'))\n", encoding="utf-8")
    ref_file = tmp_path / "ref.json"
    subprocess.run([sys.executable, str(script), str(ref_file)], check=True, cwd=tmp_path,
                   capture_output=True)
    ref = json.loads(ref_file.read_text())
    modal = json.loads((tmp_path / "frame_results.json").read_text())["modal"]
    for k, mode in enumerate(modal["modes"]):
        assert mode["period"] == pytest.approx(ref["eigenPeriod"][k], rel=1e-9)
        # OpenSees gives the ratios in percent
        for d, key in enumerate(("MX", "MY", "MZ", "RMZ")):
            assert 100 * mode["mass_ratio"][d] == pytest.approx(
                ref[f"partiMassRatios{key}"][k], abs=1e-6)
    twisting = [md["mode"] for md in modal["modes"] if md["mass_ratio"][3] > 0.3]
    assert twisting == [2, 5]


def test_modal_needs_mass():
    m = Model()
    a, b = m.add_node(0, 0, 0, (1,) * 6), m.add_node(0, 0, 3)
    m.add_element(a.tag, b.tag, m.add_section().tag)
    m.analysis.kind = "Modal"
    assert any("needs mass" in p for p in m.validate())
    b.mass = 5.0
    assert m.validate() == []


def test_shear_building_matches_hand_formulas(tmp_path):
    """Two storeys, rigid beams, fixed columns: w^2 = (k/m)(3 -/+ sqrt5)/2, the first
    mode moves 1/2 + 1/sqrt5 of the mass and its shape ratio is the golden ratio phi.
    (Shape [1, phi]: share = (1 + phi)^2 / (2 (1 + phi^2)) = 1/2 + 1/sqrt5 = 0.9472.)"""
    import math
    h, I, mass, span = 3.0, 1.0e-4, 20.0, 5.0
    m = Model()
    nodes = {}
    for x in (0.0, span):
        nodes[x, 0] = m.add_node(x, 0, 0, (1,) * 6)
        for k in (1, 2):
            nodes[x, k] = m.add_node(x, 0, k * h)
            nodes[x, k].mass = mass / 2
    col = m.add_section(E=E, G=G, A=100.0, Iy=I, Iz=100 * I, J=1.0)
    beam = m.add_section(E=E, G=G, A=100.0, Iy=1.0, Iz=1.0e4, J=1.0)
    for x in (0.0, span):
        for k in (1, 2):
            m.add_element(nodes[x, k - 1].tag, nodes[x, k].tag, col.tag)
    for k in (1, 2):
        m.add_element(nodes[0.0, k].tag, nodes[span, k].tag, beam.tag)
    m.analysis.kind, m.analysis.n_modes, m.analysis.masses_from_loads = "Modal", 4, False
    x_modes = [md for md in run(m, tmp_path)["modes"] if md["mass_ratio"][0] > 0.01]
    k_story = 2 * 12 * E * I / h ** 3
    golden = (1 + math.sqrt(5)) / 2
    for mode, sign in zip(x_modes, (-1, 1)):
        w2 = k_story / mass * (3 + sign * math.sqrt(5)) / 2
        assert mode["period"] == pytest.approx(2 * math.pi / math.sqrt(w2), rel=1e-5)
    assert x_modes[0]["mass_ratio"][0] == pytest.approx(0.5 + 1 / math.sqrt(5), rel=1e-5)
    shape = x_modes[0]["shape"]
    top, first = shape[str(nodes[0.0, 2].tag)][0], shape[str(nodes[0.0, 1].tag)][0]
    assert top / first == pytest.approx(golden, rel=1e-5)


def test_all_modes_add_up_and_are_orthogonal(tmp_path):
    """Every mode of a small frame: mass shares add to 100% in X, Y and Z, and the
    mode shapes are mass-orthogonal (phi_i' M phi_j = 0)."""
    m = build_frame(FrameParameters(bays_x=1, bays_y=1, stories=1))
    masses = m.node_masses()
    m.analysis.kind, m.analysis.n_modes = "Modal", 3 * len(masses)
    modes = run(m, tmp_path)["modes"]
    assert modes[-1]["cumulative_mass_ratio"][:3] == pytest.approx([1.0, 1.0, 1.0], rel=1e-9)
    tags = sorted(masses)
    phi = np.array([sum((md["shape"][str(t)] for t in tags), []) for md in modes])
    M = np.diag(np.repeat([masses[t] for t in tags], 3))
    gram = phi @ M @ phi.T
    off = np.abs(gram - np.diag(np.diag(gram))).max()
    assert off < 1e-9 * np.abs(np.diag(gram)).max()


def test_first_period_agrees_with_rayleigh_method(tmp_path):
    """Rayleigh's method from a separate static run (forces m*g in X) gives a period
    slightly shorter than, and within 2% of, the first X period."""
    import math
    f = build_frame(FrameParameters())
    masses = f.node_masses()
    f.analysis.kind, f.analysis.n_modes = "Modal", 6
    first_x = next(md for md in run(f, tmp_path)["modes"] if md["mass_ratio"][0] > 0.5)
    s = build_frame(FrameParameters())
    s.loads.clear()
    for t, mm in masses.items():
        s.add_load(t, Fx=mm * 9.81)
    script = tmp_path / "static.py"
    script.write_text(generate_script(s), encoding="utf-8")
    d = run_script(script).results["displacements"]
    u = np.array([d[str(t)][0] for t in sorted(masses)])
    mv = np.array([masses[t] for t in sorted(masses)])
    t_rayleigh = 2 * math.pi / math.sqrt(9.81 * (mv * u).sum() / (mv * u * u).sum())
    assert t_rayleigh <= first_x["period"]
    assert t_rayleigh == pytest.approx(first_x["period"], rel=0.02)


def test_more_modes_than_masses_allow(tmp_path):
    """One mass has 3 modes (X, Y, Z): asking for 12 gives those 3, not a failure."""
    m = Model()
    a, b = m.add_node(0, 0, 0, (1,) * 6), m.add_node(0, 0, 3.0)
    b.mass = 10.0
    m.add_element(a.tag, b.tag, m.add_section().tag)
    m.analysis.kind, m.analysis.n_modes = "Modal", 12
    assert "asked for 12" in generate_script(m)
    modes = run(m, tmp_path)["modes"]
    assert len(modes) == 3
    assert modes[-1]["cumulative_mass_ratio"][:3] == pytest.approx([1.0, 1.0, 1.0])
