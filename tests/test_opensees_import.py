"""Importing OpenSeesPy scripts: the imported model must behave like the script."""

import json
import subprocess
import sys

import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import FrameParameters, build_frame
from opensees_gui.core.opensees_import import import_opensees_script
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")


def solve(model, tmp_path, name="solve.py"):
    script = tmp_path / name
    script.write_text(generate_script(model), encoding="utf-8")
    result = run_script(script)
    assert result.ok, result.stderr
    return result.results["displacements"]


def test_round_trip_of_generated_script(tmp_path):
    original = build_frame(FrameParameters(bays_x=2, bays_y=1, stories=2))
    script = tmp_path / "frame.py"
    script.write_text(generate_script(original), encoding="utf-8")
    imported, report = import_opensees_script(script)
    assert len(imported.nodes) == len(original.nodes)
    assert len(imported.elements) == len(original.elements)
    assert len(imported.loads) == len(original.loads)
    assert any("read to the end" in r for r in report)
    a, b = solve(original, tmp_path, "a.py"), solve(imported, tmp_path, "b.py")
    for tag, disp in a.items():
        assert b[tag] == pytest.approx(disp, rel=1e-9, abs=1e-12)


SCRIPT_3D = '''
import openseespy.opensees as ops
ops.wipe()
ops.model("basic", "-ndm", 3, "-ndf", 6)
H, P = 4.0, 10.0
for k in range(2):
    ops.node(k + 1, 0.0, 0.0, k * H)
ops.fix(1, 1, 1, 1, 1, 1, 1)
ops.geomTransf("Linear", 7, 0.0, 1.0, 0.0)   # local z along Y (turned vs. the app)
A, E, G, J, Iy, Iz = 0.02, 2e8, 8e7, 1e-5, 3e-5, 9e-5
ops.element("elasticBeamColumn", 1, 1, 2, A, E, G, J, Iy, Iz, 7)
ops.element("forceBeamColumn", 2, 1, 2, 7, 1)
ops.timeSeries("Linear", 1)
ops.pattern("Plain", 1, 1)
ops.load(2, P, 0.0, 0.0, 0.0, 0.0, 0.0)
ops.constraints("Plain"); ops.numberer("RCM"); ops.system("BandGeneral")
ops.analysis("Static")
ok = ops.analyze(1)
print(ops.nodeDisp(2, 1) * 1000)
'''


def test_turned_column_keeps_script_orientation(tmp_path):
    script = tmp_path / "column.py"
    script.write_text(SCRIPT_3D, encoding="utf-8")
    m, report = import_opensees_script(script)
    assert len(m.elements) == 1
    assert any("beamIntegration was not understood" in r for r in report)   # no integration 1
    ux = solve(m, tmp_path)["2"][0]
    # their local y = global X, so sway in X bends about their local z: their Iz
    assert ux == pytest.approx(10 * 4 ** 3 / (3 * 2e8 * 9e-5), rel=1e-6)


SCRIPT_2D = '''
import json, sys
import openseespy.opensees as ops
ops.wipe()
ops.model("basic", "-ndm", 2, "-ndf", 3)
coords = {1: (0, 0), 2: (6, 0), 3: (0, 4), 4: (6, 4)}
for tag, (x, y) in coords.items():
    ops.node(tag, x, y)
ops.fix(1, 1, 1, 1)
ops.fix(2, 1, 1, 0)                     # pinned
ops.geomTransf("Linear", 1)
for tag, (i, j, I) in enumerate([(1, 3, 2e-4), (2, 4, 2e-4), (3, 4, 4e-4)], start=1):
    ops.element("elasticBeamColumn", tag, i, j, 0.01, 2e8, I, 1)
ops.timeSeries("Linear", 1)
ops.pattern("Plain", 1, 1)
ops.load(3, 25.0, -10.0, 0.0)
ops.load(4, 0.0, -10.0, 3.0)
ops.constraints("Plain"); ops.numberer("RCM"); ops.system("BandGeneral")
ops.test("NormDispIncr", 1e-10, 10); ops.algorithm("Linear")
ops.integrator("LoadControl", 1.0); ops.analysis("Static")
ops.analyze(1)
out = {t: ops.nodeDisp(t) for t in coords}
if len(sys.argv) > 1:
    json.dump(out, open(sys.argv[1], "w"))
'''


def test_2d_script_matches_real_opensees(tmp_path):
    script = tmp_path / "portal2d.py"
    script.write_text(SCRIPT_2D, encoding="utf-8")
    truth_file = tmp_path / "truth.json"
    subprocess.run([sys.executable, str(script), str(truth_file)], check=True, cwd=tmp_path)
    truth = json.loads(truth_file.read_text())

    m, report = import_opensees_script(script)
    assert any("2D model" in r for r in report)
    assert m.nodes[2].fixity == (1, 1, 1, 1, 0, 1)        # pinned in plane
    d = solve(m, tmp_path)
    for tag, (ux, uy, rz) in truth.items():
        x3, y3, z3, rx3, ry3, rz3 = d[tag]
        assert x3 == pytest.approx(ux, abs=1e-12, rel=1e-8)
        assert z3 == pytest.approx(uy, abs=1e-12, rel=1e-8)
        assert ry3 == pytest.approx(-rz, abs=1e-12, rel=1e-8)   # 2D rz is about -Y
        assert y3 == pytest.approx(0, abs=1e-12)


def test_uniform_element_load_is_a_member_load(tmp_path):
    """eleLoad -beamUniform becomes a real member load: the imported model gives the
    same displacements as running the original 2D script in OpenSees."""
    script = tmp_path / "beam.py"
    script.write_text(SCRIPT_2D.replace(
        'ops.load(4, 0.0, -10.0, 3.0)',
        'ops.eleLoad("-ele", 3, "-type", "-beamUniform", -5.0)'), encoding="utf-8")
    truth_file = tmp_path / "truth.json"
    subprocess.run([sys.executable, str(script), str(truth_file)], check=True, cwd=tmp_path)
    truth = json.loads(truth_file.read_text())
    m, report = import_opensees_script(script)
    assert [(ml.member, ml.direction, ml.w) for ml in m.member_loads.values()] == \
        [(3, "Global Z", pytest.approx(-5.0))]          # beam 3: local y is up in 2D
    assert any("member loads" in r for r in report)
    d = solve(m, tmp_path)
    for tag, (ux, uy, rz) in truth.items():
        assert d[tag][0] == pytest.approx(ux, rel=1e-8, abs=1e-12)
        assert d[tag][2] == pytest.approx(uy, rel=1e-8, abs=1e-12)


def test_script_error_keeps_what_was_read(tmp_path):
    script = tmp_path / "broken.py"
    script.write_text(SCRIPT_2D.replace("ops.timeSeries", "undefined_name()\nops.timeSeries"),
                      encoding="utf-8")
    m, report = import_opensees_script(script)
    assert len(m.elements) == 3 and not m.loads
    assert any("NameError" in r for r in report)
