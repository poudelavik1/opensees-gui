"""Importing fiber (nonlinear) members from OpenSeesPy scripts: the imported model,
analysed by the app's own script, must give the same answers as running the
original script in OpenSees."""

import json
import subprocess
import sys

import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import Model
from opensees_gui.core.model import ImportedFiberSection
from opensees_gui.core.opensees_import import import_opensees_script
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")

ANALYSIS = '''
ops.constraints('Transformation'); ops.numberer('RCM'); ops.system('BandGeneral')
ops.test('NormDispIncr', 1.0e-8, 50); ops.algorithm('Newton')
ops.integrator('LoadControl', 0.1); ops.analysis('Static')
ok = ops.analyze(10)
if len(sys.argv) > 1:
    json.dump({'ok': ok, 'disp': {t: ops.nodeDisp(t) for t in ops.getNodeTags()}},
              open(sys.argv[1], 'w'))
'''


def truth(tmp_path, script_text):
    """Run the original script in OpenSees; its own analysis writes the answers."""
    script = tmp_path / "original.py"
    script.write_text(script_text, encoding="utf-8")
    out = tmp_path / "truth.json"
    proc = subprocess.run([sys.executable, str(script), str(out)], cwd=tmp_path,
                          capture_output=True, text=True)
    assert out.exists(), proc.stderr[-1500:]
    data = json.loads(out.read_text())
    assert data["ok"] == 0
    return script, {int(k): v for k, v in data["disp"].items()}


def app_static(model, tmp_path, steps=10):
    model.analysis.kind, model.analysis.load_steps = "Static", steps
    script = tmp_path / "app.py"
    script.write_text(generate_script(model), encoding="utf-8")
    result = run_script(script)
    assert result.ok, result.stdout + result.stderr
    return {int(k): v for k, v in result.results["displacements"].items()}


RC_COLUMN_3D = '''
import json, sys, math
import openseespy.opensees as ops
ops.wipe()
ops.model('basic', '-ndm', 3, '-ndf', 6)
ops.node(1, 0.0, 0.0, 0.0); ops.node(2, 0.0, 0.0, 3.5)
ops.fix(1, 1, 1, 1, 1, 1, 1)
a = math.radians(30.0)                            # local axes turned by 30 degrees
ops.geomTransf('PDelta', 1, math.cos(a), math.sin(a), 0.0)
ops.uniaxialMaterial('Concrete02', 1, -30000.0, -0.002, -6000.0, -0.006, 0.1, 2500.0, 2.0e6)
ops.uniaxialMaterial('Steel02', 2, 420000.0, 2.0e8, 0.01, 18.0, 0.925, 0.15)
ops.uniaxialMaterial('MinMax', 3, 2, '-min', -0.05, '-max', 0.05)   # a wrapper material
ops.uniaxialMaterial('Elastic', 9, 2.0e5)                            # torsion GJ
ops.section('Fiber', 10, '-torsion', 9)
ops.patch('rect', 1, 8, 6, -0.25, -0.2, 0.25, 0.2)                   # unsymmetric on purpose:
ops.patch('quad', 1, 2, 6, 0.25, -0.2, 0.32, -0.2, 0.32, 0.1, 0.25, 0.1)   # a flange on one side
ops.layer('straight', 3, 3, 4.9e-4, 0.20, -0.15, 0.20, 0.15)
ops.layer('straight', 2, 2, 3.1e-4, -0.20, -0.15, -0.20, 0.15)
ops.layer('circ', 2, 4, 2.0e-4, 0.0, 0.05, 0.08, 10.0, 280.0)
ops.fiber(0.28, -0.05, 6.0e-4, 2)
ops.beamIntegration('Lobatto', 5, 10, 5)
ops.element('forceBeamColumn', 1, 1, 2, 1, 5)
ops.timeSeries('Linear', 1); ops.pattern('Plain', 1, 1)
ops.load(2, 48.0, 28.0, -320.0, 0.0, 0.0, 0.0)  # biaxial push + axial load, well past cracking
# (80% of the load that collapses this column: at 100% OpenSees returns nonsense)
''' + ANALYSIS


def test_rc_column_turned_30_degrees(tmp_path):
    script, ref = truth(tmp_path, RC_COLUMN_3D)
    m, report = import_opensees_script(script)
    assert len(m.elements) == 1
    section = m.sections[m.elements[1].section]
    assert isinstance(section, ImportedFiberSection)
    assert section.GJ == pytest.approx(2.0e5)                    # from -torsion
    assert {mat[1] for mat in section.materials} == {"Concrete02", "Steel02", "MinMax"}
    assert any(c[:2] == ["patch", "quad"] for c in section.fibers)   # rect -> quad when turned
    got = app_static(m, tmp_path)
    for k in range(6):
        assert got[2][k] == pytest.approx(ref[2][k], rel=1e-6, abs=1e-12)
    assert abs(ref[2][0]) > 0.02            # strongly nonlinear: ~3.6x the elastic deflection


PORTAL_2D = '''
import json, sys
import openseespy.opensees as ops
ops.wipe()
ops.model('basic', '-ndm', 2, '-ndf', 3)
for tag, x, y in ((1, 0, 0), (2, 6, 0), (3, 0, 4), (4, 6, 4)):
    ops.node(tag, float(x), float(y))
ops.fix(1, 1, 1, 1); ops.fix(2, 1, 1, 1)
ops.mass(3, 8.0, 8.0, 0.0); ops.mass(4, 8.0, 8.0, 0.0)
ops.geomTransf('PDelta', 1); ops.geomTransf('Linear', 2)
ops.uniaxialMaterial('Steel01', 1, 3.45e5, 2.0e8, 0.02)
ops.section('Fiber', 1)                                       # W-shape from patches
ops.patch('rect', 1, 2, 8, 0.185, -0.10, 0.2, 0.10)
ops.patch('rect', 1, 10, 1, -0.185, -0.005, 0.185, 0.005)
ops.patch('rect', 1, 2, 8, -0.2, -0.10, -0.185, 0.10)
ops.element('nonlinearBeamColumn', 1, 1, 3, 5, 1, 1)         # old syntax: nIP secTag transf
ops.element('nonlinearBeamColumn', 2, 2, 4, 5, 1, 1)
ops.beamIntegration('Legendre', 7, 1, 4)
ops.element('dispBeamColumn', 3, 3, 4, 2, 7)                 # new syntax: transf, integration
ops.timeSeries('Linear', 1); ops.pattern('Plain', 1, 1)
ops.load(3, 140.0, -100.0, 0.0); ops.load(4, 0.0, -100.0, 0.0)  # beyond first yield
''' + ANALYSIS


def test_2d_steel_portal_old_syntax(tmp_path):
    script, ref = truth(tmp_path, PORTAL_2D)
    m, report = import_opensees_script(script)
    assert len(m.elements) == 3
    kinds = {m.sections[e.section].element for e in m.elements.values()}
    assert kinds == {"forceBeamColumn", "dispBeamColumn"}
    beam = m.sections[m.elements[3].section]
    assert beam.integration == "Legendre" and beam.points == 4
    assert m.nodes[3].mass == 8.0
    assert any("Torsional stiffness estimated" in r for r in report)
    got = app_static(m, tmp_path)
    for node in (3, 4):
        ux, uy, rz = ref[node]
        assert got[node][0] == pytest.approx(ux, rel=1e-6, abs=1e-12)
        assert got[node][2] == pytest.approx(uy, rel=1e-6, abs=1e-12)
        assert got[node][4] == pytest.approx(-rz, rel=1e-6, abs=1e-12)   # 2D rz is about -Y
        assert abs(got[node][1]) < 1e-12                                  # stays in its plane
    assert abs(ref[3][0]) > 0.01


def test_masses_give_the_same_periods(tmp_path):
    """Eigen analysis of the original 2D portal vs the app's modal analysis of the
    imported model (masses and fiber stiffness both come across)."""
    text = PORTAL_2D.split("ops.timeSeries")[0] + '''
lam = ops.eigen('-fullGenLapack', 2)
json.dump({'ok': 0, 'disp': {}, 'periods': [2 * math.pi / l ** 0.5 for l in lam]},
          open(sys.argv[1], 'w'))
'''
    text = text.replace("import json, sys", "import json, sys, math")
    script = tmp_path / "eig.py"
    script.write_text(text, encoding="utf-8")
    out = tmp_path / "eig.json"
    subprocess.run([sys.executable, str(script), str(out)], cwd=tmp_path, check=True,
                   capture_output=True)
    ref = json.loads(out.read_text())["periods"]
    m, _ = import_opensees_script(script)
    m.analysis.kind, m.analysis.n_modes, m.analysis.masses_from_loads = "Modal", 6, False
    app = tmp_path / "modal.py"
    app.write_text(generate_script(m), encoding="utf-8")
    modes = run_script(app).results["modal"]["modes"]
    in_plane = [md["period"] for md in modes if md["mass_ratio"][0] + md["mass_ratio"][2] > 1e-6]
    for T_ref, T_app in zip(ref, in_plane):
        assert T_app == pytest.approx(T_ref, rel=1e-6)


def test_app_fiber_model_round_trip(tmp_path):
    """An app-made fiber model: export, import, pushover again - the same curve."""
    m = Model()
    base, top = m.add_node(0, 0, 0, (1,) * 6), m.add_node(0, 0, 3.0)
    s = m.add_fiber_section(shape="Steel I")
    m.add_element(base.tag, top.tag, s.tag, "PDelta")
    m.add_load(top.tag, Fz=-150.0)
    a = m.analysis
    a.kind, a.direction, a.target_displacement, a.pushover_steps = "Pushover", "Y", 0.12, 40
    first = tmp_path / "first.py"
    first.write_text(generate_script(m), encoding="utf-8")
    curve1 = run_script(first).results["pushover"]
    back, _ = import_opensees_script(first)
    back.analysis = a
    second = tmp_path / "second.py"
    second.write_text(generate_script(back), encoding="utf-8")
    curve2 = run_script(second).results["pushover"]
    assert curve2["steps_done"] == curve1["steps_done"] == 40
    assert curve2["base_shear"] == pytest.approx(curve1["base_shear"], rel=1e-9, abs=1e-9)


def test_staged_script_keeps_lateral_loads_and_masses(tmp_path):
    """Gravity analysis first, then a lateral pattern: loads defined after the first
    analyze() must be read too. Script masses switch off 'masses from loads'."""
    from opensees_gui.core import FrameParameters, build_frame
    m = build_frame(FrameParameters(bays_x=1, bays_y=1, stories=2))
    a = m.analysis
    a.kind, a.target_displacement, a.pushover_steps = "Pushover", 0.05, 10
    script = tmp_path / "staged.py"
    script.write_text(generate_script(m), encoding="utf-8")
    back, report = import_opensees_script(script)
    assert sum(l.Fx for l in back.loads.values()) == pytest.approx(
        sum(l.Fx for l in m.loads.values()))
    assert any("2 load patterns" in r for r in report)

    m.analysis.kind = "Modal"                   # the script now contains ops.mass
    script.write_text(generate_script(m), encoding="utf-8")
    back, report = import_opensees_script(script)
    assert back.analysis.masses_from_loads is False
    assert back.node_masses() == pytest.approx(m.node_masses())     # counted once


def test_endless_analysis_loop_still_imports(tmp_path):
    """A loop waiting for a time that never comes in the recorder stops safely."""
    script = tmp_path / "loop.py"
    script.write_text('''
import openseespy.opensees as ops
ops.wipe(); ops.model('basic', '-ndm', 2, '-ndf', 3)
ops.node(1, 0.0, 0.0); ops.node(2, 0.0, 3.0); ops.fix(1, 1, 1, 1)
ops.geomTransf('Linear', 1)
ops.element('elasticBeamColumn', 1, 1, 2, 0.01, 2e8, 1e-4, 1)
ops.timeSeries('Linear', 1); ops.pattern('Plain', 1, 1); ops.load(2, 1.0, 0.0, 0.0)
ops.analysis('Static')
while ops.getTime() < 10.0:
    ops.analyze(1)
''', encoding="utf-8")
    m, report = import_opensees_script(script)
    assert len(m.elements) == 1 and len(m.loads) == 1
    assert any("20000 analyze()" in r for r in report)
