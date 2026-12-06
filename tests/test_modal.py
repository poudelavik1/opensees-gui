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
