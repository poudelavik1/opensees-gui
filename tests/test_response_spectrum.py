"""Response spectrum analysis, checked three ways: single-mass hand formulas, a
separate numpy calculation (SRSS and CQC), and OpenSees' own responseSpectrumAnalysis."""

import json
import math
import subprocess
import sys

import numpy as np
import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import FrameParameters, Model, build_frame
from opensees_gui.core.spectrum import cqc_coefficient, design_sa, read_spectrum, table_sa
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")

E, G, g = 2.0e8, 7.7e7, 9.81


def run(m, tmp_path):
    script = tmp_path / "model.py"
    script.write_text(generate_script(m), encoding="utf-8")
    result = run_script(script)
    assert result.ok, result.stdout + result.stderr
    return result.results


def test_design_spectrum_shape():
    sds, sd1, tl = 1.0, 0.6, 8.0                      # Ts = 0.6 s, T0 = 0.12 s
    assert design_sa(0.0, sds, sd1, tl) == pytest.approx(0.4)
    assert design_sa(0.06, sds, sd1, tl) == pytest.approx(0.7)
    assert design_sa(0.3, sds, sd1, tl) == pytest.approx(1.0)
    assert design_sa(1.2, sds, sd1, tl) == pytest.approx(0.5)
    assert design_sa(10.0, sds, sd1, tl) == pytest.approx(0.6 * 8 / 100)
    assert cqc_coefficient(5.0, 5.0, 0.05) == pytest.approx(1.0)
    assert cqc_coefficient(5.0, 20.0, 0.05) < 0.01   # well-separated modes


def test_spectrum_file(tmp_path):
    f = tmp_path / "spec.txt"
    f.write_text("# my spectrum\nT Sa\n0.0, 0.5\n0.5 1.0\n2.0 0.25\n")
    table = read_spectrum(f)
    assert table == [(0.0, 0.5), (0.5, 1.0), (2.0, 0.25)]
    assert table_sa(0.25, table) == pytest.approx(0.75)
    assert table_sa(5.0, table) == 0.25


def cantilever(h_list, masses, I=2.0e-5):
    """Masses up a cantilever; sway in X is resisted by Iy (much softer than Iz)."""
    m = Model()
    prev = m.add_node(0, 0, 0, (1,) * 6)
    s = m.add_section(E=E, G=G, A=10.0, Iy=I, Iz=50 * I, J=1.0)
    nodes = []
    for h, mass in zip(h_list, masses):
        n = m.add_node(0, 0, h)
        n.mass = mass
        m.add_element(prev.tag, n.tag, s.tag)
        prev = n
        nodes.append(n)
    a = m.analysis
    a.kind, a.direction, a.masses_from_loads = "Response spectrum", "X", False
    return m, nodes


def test_single_mass_hand_formula(tmp_path):
    """One mass: u = Sa / w^2 and V = m Sa, on the falling branch (T > Ts)."""
    L, I, mass = 4.0, 2.0e-5, 30.0
    m, (top,) = cantilever([L], [mass], I)
    m.analysis.n_modes = 3
    r = run(m, tmp_path)["spectrum"]
    k = 3 * E * I / L ** 3
    w = math.sqrt(k / mass)
    T = 2 * math.pi / w
    sa = design_sa(T, 1.0, 0.6, 8.0) * g
    assert T > 0.6                                     # on the 1/T branch
    assert r["node_displacement"] == pytest.approx(sa / w ** 2, rel=1e-6)
    assert r["base_shear"] == pytest.approx(mass * sa, rel=1e-6)


@pytest.mark.parametrize("combination", ["SRSS", "CQC"])
def test_two_masses_against_numpy(tmp_path, combination):
    h, masses = 3.0, [10.0, 6.0]
    m, nodes = cantilever([h, 2 * h], masses)
    m.analysis.n_modes, m.analysis.combination = 2, combination
    r = run(m, tmp_path)["spectrum"]

    x = [h, 2 * h]
    I = 2.0e-5
    F = np.array([[min(a, b) ** 2 * (3 * max(a, b) - min(a, b)) / (6 * E * I) for b in x]
                  for a in x])
    K, M = np.linalg.inv(F), np.diag(masses)
    w2, vecs = np.linalg.eig(np.linalg.solve(M, K))
    order = np.argsort(w2)
    omegas = np.sqrt(w2[order])
    tops, shears = [], []
    for k in range(2):
        phi = vecs[:, order[k]]
        gamma = (M @ phi).sum() / (phi @ M @ phi)
        sa = design_sa(2 * math.pi / omegas[k], 1.0, 0.6, 8.0) * g
        tops.append(gamma * phi[1] * sa / omegas[k] ** 2)
        shears.append(gamma * sa * (M @ phi).sum())
    rho = (np.eye(2) if combination == "SRSS" else
           np.array([[cqc_coefficient(wi, wj, 0.05) for wj in omegas] for wi in omegas]))
    top = math.sqrt(np.array(tops) @ rho @ np.array(tops))
    shear = math.sqrt(np.array(shears) @ rho @ np.array(shears))
    assert r["node_displacement"] == pytest.approx(top, rel=1e-6)
    assert r["base_shear"] == pytest.approx(shear, rel=1e-6)


def test_each_mode_matches_opensees_responseSpectrumAnalysis(tmp_path):
    """OpenSees' own command applies one mode's spectral displacements at a time;
    the roof displacement of every mode must equal the app's."""
    m = build_frame(FrameParameters())
    a = m.analysis
    a.kind, a.n_modes, a.direction = "Response spectrum", 6, "X"
    script = tmp_path / "frame.py"
    script.write_text(generate_script(m) + '''
import sys
periods = [i / 100 for i in range(1, 801)]
ops.timeSeries('Path', 99, '-time', *periods,
               '-values', *[spectral_acceleration(T) * scale for T in periods])
ops.constraints('Transformation'); ops.numberer('RCM'); ops.system('BandGeneral')
ops.test('NormDispIncr', 1e-8, 10); ops.algorithm('Linear')
ops.integrator('LoadControl', 0.0); ops.analysis('Static')
ops.modalProperties()          # OpenSees' command needs these first
roof = []
for k in range(1, len(modal['modes']) + 1):
    ops.responseSpectrumAnalysis(99, 1, '-mode', k)
    roof.append(ops.nodeDisp(control, 1))
json.dump(roof, open(sys.argv[1], 'w'))
''', encoding="utf-8")
    out = tmp_path / "roof.json"
    proc = subprocess.run([sys.executable, str(script), str(out)], cwd=tmp_path,
                          capture_output=True, text=True)
    assert out.exists(), proc.stderr[-2000:]
    roof = json.loads(out.read_text())
    app = json.loads((tmp_path / "frame_results.json").read_text())
    for md, ref in zip(app["modal"]["modes"], roof):
        # the 0.01 s table of the check interpolates Sa; the app uses the exact value
        assert abs(md["node_displacement"]) == pytest.approx(abs(ref), rel=2e-3, abs=1e-9)


# ---------------------------------------------------------- cross-checks
def test_spectrum_of_the_sample_record_reproduces_time_history(tmp_path):
    """Build the elastic spectrum of the sample record with a separate Newmark
    solver, then run response spectrum analysis with it on a one-mass column: the
    peak displacement must equal the time-history peak (one mode, so exact)."""
    from opensees_gui.core.ground_motion import SAMPLE_RECORD, read_record
    from test_verification import newmark_sdof

    L, I, mass, zeta = 3.0, 2.0e-5, 12.0, 0.05
    k = 3 * E * I / L ** 3
    gm = read_record(SAMPLE_RECORD)
    ag = np.array(gm.values) * g
    T_structure = 2 * math.pi * math.sqrt(mass / k)
    periods = sorted({round(T, 4) for T in np.linspace(0.05, 3.0, 60)} | {T_structure})
    rows = []
    for T in periods:
        w = 2 * math.pi / T
        u = newmark_sdof(1.0, w * w, 2 * zeta * w, ag, gm.dt)
        rows.append(f"{float(T)!r} {float(np.abs(u).max() * w * w)!r}")   # pseudo-acceleration
    spec = tmp_path / "sample_spectrum.txt"
    spec.write_text("# elastic spectrum of the sample record, 5%\n" + "\n".join(rows))

    m, (top,) = cantilever([L], [mass], I)
    a = m.analysis
    a.spectrum_file, a.spectrum_scale, a.damping, a.n_modes = str(spec), 1.0, zeta, 3
    rsa = run(m, tmp_path)["spectrum"]["node_displacement"]

    th = Model.from_dict(m.to_dict())
    t = th.analysis
    t.kind, t.record_file, t.record_scale = "Time history", "", 9.81
    history = run(th, tmp_path)["time_history"]
    assert rsa == pytest.approx(abs(history["peak_displacement"]), rel=2e-3)


def test_scale_direction_and_file_equivalence(tmp_path):
    base = build_frame(FrameParameters())
    base.analysis.kind, base.analysis.n_modes = "Response spectrum", 9
    r1 = run(base, tmp_path)["spectrum"]

    double = Model.from_dict(base.to_dict())
    double.analysis.spectrum_scale = 2 * 9.81                 # results scale linearly
    r2 = run(double, tmp_path)["spectrum"]
    assert r2["base_shear"] == pytest.approx(2 * r1["base_shear"], rel=1e-9)
    assert r2["node_displacement"] == pytest.approx(2 * r1["node_displacement"], rel=1e-9)

    sampled = tmp_path / "design.txt"                         # same spectrum as a file
    sampled.write_text("\n".join(f"{T / 1000!r} {design_sa(T / 1000, 1.0, 0.6, 8.0)!r}"
                                 for T in range(0, 10001)))
    as_file = Model.from_dict(base.to_dict())
    as_file.analysis.spectrum_file = str(sampled)
    r3 = run(as_file, tmp_path)["spectrum"]
    assert r3["base_shear"] == pytest.approx(r1["base_shear"], rel=1e-4)

    y = Model.from_dict(base.to_dict())                       # Y picks up the Y modes
    y.analysis.direction = "Y"
    ry = run(y, tmp_path)
    shears = {md["mode"]: md["base_shear"] for md in ry["modal"]["modes"]}
    assert abs(shears[4]) > 0.8 * ry["spectrum"]["base_shear"]   # mode 4 is the Y sway
    assert abs(shears[1]) < 1e-6 * ry["spectrum"]["base_shear"]  # mode 1 (X) gives nothing

    srss = Model.from_dict(base.to_dict())                    # well-separated modes
    srss.analysis.combination = "SRSS"
    r4 = run(srss, tmp_path)["spectrum"]
    assert r4["base_shear"] == pytest.approx(r1["base_shear"], rel=0.01)


def test_settings_survive_save_load_and_undo(tmp_path):
    from opensees_gui.core import load_model, save_model
    from opensees_gui.core.history import UndoHistory
    m = build_frame(FrameParameters())
    a = m.analysis
    a.kind, a.sds, a.sd1, a.tl, a.combination, a.n_modes = "Response spectrum", 0.8, 0.4, 6.0, "SRSS", 7
    a.spectrum_scale, a.damping, a.direction = 4.9, 0.03, "Y"
    m.nodes[10].mass = 1.5
    path = tmp_path / "p.osg.json"
    save_model(m, path)
    back = load_model(path)
    assert back.analysis == m.analysis and back.nodes[10].mass == 1.5
    h = UndoHistory(m.to_dict())
    m.analysis.kind = "Static"
    h.push(m.to_dict())
    assert Model.from_dict(h.undo()).analysis.kind == "Response spectrum"
