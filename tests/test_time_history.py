"""Time-history analysis, checked against single-degree-of-freedom solutions."""

import math

import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core import Model
from opensees_gui.core.ground_motion import SAMPLE_RECORD, read_record
from opensees_gui.runner import run_script

pytest.importorskip("openseespy")

L, E, A, G, J = 3.0, 2.0e8, 0.01, 7.7e7, 1.0e-5
IY, IZ = 2.0e-5, 8.0e-5        # columns: Iy resists sway in X
MASS = 12.0                    # tonnes at the top
K_X = 3 * E * IY / L ** 3


def column(tmp_path, record_values, dt=0.002, **settings):
    """Elastic cantilever with a mass at the top, shaken in X by the given record."""
    rec = tmp_path / "record.txt"
    rec.write_text(f"# dt = {dt}\n" + "\n".join(str(v) for v in record_values))
    m = Model()
    base = m.add_node(0, 0, 0, (1,) * 6)
    top = m.add_node(0, 0, L)
    top.mass = MASS
    s = m.add_section(E=E, G=G, A=A, Iy=IY, Iz=IZ, J=J)
    m.add_element(base.tag, top.tag, s.tag)
    a = m.analysis
    a.kind, a.record_file, a.direction, a.record_scale = "Time history", str(rec), "X", 1.0
    for k, v in settings.items():
        setattr(a, k, v)
    return m, top.tag


def run(m, tmp_path):
    script = tmp_path / "model.py"
    script.write_text(generate_script(m), encoding="utf-8")
    result = run_script(script)
    assert result.ok, result.stdout + result.stderr
    return result.results["time_history"]


def test_period_matches_sdof(tmp_path):
    m, _ = column(tmp_path, [0.0] * 50, damping=0.0)
    h = run(m, tmp_path)
    assert h["periods"][0] == pytest.approx(2 * math.pi * math.sqrt(MASS / K_X), rel=1e-6)


@pytest.mark.parametrize("zeta", [0.0, 0.05])
def test_sudden_ground_acceleration(tmp_path, zeta):
    """A constant ground acceleration a0 starting at t = 0: the peak relative
    displacement is (1 + exp(-pi zeta / sqrt(1 - zeta^2))) times m a0 / k."""
    a0 = 2.0
    period = 2 * math.pi * math.sqrt(MASS / K_X)
    n = int(1.5 * period / 0.002) + 1
    m, top = column(tmp_path, [a0] * n, dt=0.002, damping=zeta)
    h = run(m, tmp_path)
    static = MASS * a0 / K_X
    factor = 1 + math.exp(-math.pi * zeta / math.sqrt(1 - zeta ** 2))
    assert abs(h["peak_displacement"]) == pytest.approx(factor * static, rel=0.01)
    assert h["node"] == top and h["steps_done"] == h["steps"]
    # the base shear follows the column's stiffness: V = k u at every step
    for u, v in zip(h["displacement"][::25], h["base_shear"][::25]):
        assert abs(v) == pytest.approx(K_X * abs(u), rel=1e-6, abs=1e-9)


def test_masses_from_loads_and_checks(tmp_path):
    m, top = column(tmp_path, [0.0] * 10)
    m.nodes[top].mass = 0.0
    assert any("needs mass" in p for p in m.validate())
    m.add_load(top, Fz=-98.1)                     # 98.1 kN / 9.81 = 10 t
    assert m.node_masses() == {top: pytest.approx(10.0)}
    assert m.validate() == []
    assert f"ops.mass({top}, 10, 10, 10," in generate_script(m)
    m.analysis.record_file = str(tmp_path / "missing.txt")
    assert any("not found" in p for p in m.validate())


def test_record_files(tmp_path):
    at2 = tmp_path / "rec.AT2"
    at2.write_text("PEER NGA STRONG MOTION DATABASE RECORD\n"
                   "Some earthquake, station, component\n"
                   "ACCELERATION TIME SERIES IN UNITS OF G\n"
                   "NPTS=    5, DT=   .0050 SEC\n"
                   "  .1000000E-02  .2000000E-02 -.3000000E-02\n  .4000000E-02  .0000000E+00\n")
    gm = read_record(at2)
    assert gm.dt == 0.005 and gm.values == [0.001, 0.002, -0.003, 0.004, 0.0]
    sample = read_record(SAMPLE_RECORD)
    assert sample.dt == 0.01 and len(sample.values) == 2000
    assert sample.peak == pytest.approx(0.3, rel=1e-4)


def test_sample_record_on_a_frame(tmp_path):
    from opensees_gui.core import FrameParameters, build_frame
    m = build_frame(FrameParameters(bays_x=1, bays_y=1, stories=2))
    a = m.analysis
    a.kind, a.duration = "Time history", 4.0     # first 4 s of the sample record
    h = run(m, tmp_path)
    assert h["steps_done"] == 400 and all(T > 0 for T in h["periods"])
    assert h["peak_displacement"] != 0
