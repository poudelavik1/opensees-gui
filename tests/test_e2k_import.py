""".e2k import: parsing, unit conversion, and member orientation checked
by solving cantilevers in OpenSeesPy against PL^3/3EI."""

import pytest

from opensees_gui.codegen import generate_script
from opensees_gui.core.e2k_import import build_model, parse_e2k, section_properties
from opensees_gui.runner import run_script

FRAME = """
$ Sample .e2k text model
$ CONTROLS
  UNITS  "KN"  "M"  "C"

$ STORIES - IN SEQUENCE FROM TOP
  STORY "Story2"  HEIGHT 3 MASTERSTORY "Yes"
  STORY "Story1"  HEIGHT 4 SIMILARTO "Story2"
  STORY "Base"  ELEV 0

$ GRIDS
  GRIDSYSTEM "G1"  TYPE "CARTESIAN"  BUBBLESIZE 1.25
  GRID "G1"  LABEL "A"  DIR "X"  COORD 0 VISIBLE "Yes"  BUBBLELOC "End"
  GRID "G1"  LABEL "B"  DIR "X"  COORD 6 VISIBLE "Yes"  BUBBLELOC "End"
  GRID "G1"  LABEL "1"  DIR "Y"  COORD 0 VISIBLE "Yes"  BUBBLELOC "Start"

$ MATERIAL PROPERTIES
  MATERIAL  "C30"  TYPE "Concrete"  WEIGHTPERVOLUME 25
  MATERIAL  "C30"  SYMTYPE "Isotropic"  E 30000000  U 0.2  A 1E-05
  MATERIAL  "C30"  FC 30000

$ FRAME SECTIONS
  FRAMESECTION  "COL"  MATERIAL "C30"  SHAPE "Concrete Rectangular"  D 0.6  B 0.3
  FRAMESECTION  "BM"  MATERIAL "C30"  SHAPE "Concrete Rectangular"  D 0.5  B 0.3
  FRAMESECTION  "BM"  I2MOD 0.35  I3MOD 0.35

$ POINT COORDINATES
  POINT "1"  0 0
  POINT "2"  6 0

$ LINE CONNECTIVITIES
  LINE  "C1"  COLUMN  "1"  "1"  1
  LINE  "C2"  COLUMN  "2"  "2"  1
  LINE  "B1"  BEAM  "1"  "2"  0

$ AREA CONNECTIVITIES
  AREA "F1"  FLOOR  4  "1"  "2"  "2"  "1"  0  0  0  0

$ POINT ASSIGNS
  POINTASSIGN  "1"  "Base"  RESTRAINT "UX UY UZ RX RY RZ"
  POINTASSIGN  "2"  "Base"  RESTRAINT "UX UY UZ"

$ LINE ASSIGNS
  LINEASSIGN  "C1"  "Story1"  SECTION "COL"  MINNUMSTA 3
  LINEASSIGN  "C2"  "Story1"  SECTION "COL"
  LINEASSIGN  "C1"  "Story2"  SECTION "COL"
  LINEASSIGN  "C2"  "Story2"  SECTION "COL"
  LINEASSIGN  "B1"  "Story1"  SECTION "BM"  RELEASE "M3J"
  LINEASSIGN  "B1"  "Story2"  SECTION "BM"

$ LOAD PATTERNS
  LOADPATTERN "Dead"  TYPE  "Dead"  SELFWEIGHT  1
  LOADPATTERN "Live"  TYPE  "Live"  SELFWEIGHT  0
  LOADPATTERN "EQX"  TYPE  "Seismic"  SELFWEIGHT  0

$ POINT OBJECT LOADS
  POINTLOAD  "1"  "Story2"  TYPE "FORCE"  LC "EQX"  FX 50
  POINTLOAD  "2"  "Story2"  TYPE "FORCE"  LC "Live"  FZ -10

$ FRAME OBJECT LOADS
  LINELOAD  "B1"  "Story1"  TYPE "UNIFF"  DIR "GRAV"  LC "Dead"  FVAL 12
  LINELOAD  "B1"  "Story2"  TYPE "POINTF"  DIR "GRAV"  LC "Live"  FVAL 30  RDIST 0.25

$ AREA OBJECT LOADS
  AREALOAD  "F1"  "Story1"  TYPE "UNIFF"  DIR "GRAV"  LC "Live"  FVAL 2
"""


def test_frame_geometry_and_report():
    f = parse_e2k(FRAME)
    assert f.stories == [("Base", 0.0), ("Story1", 4.0), ("Story2", 7.0)]
    assert f.default_patterns() == ["Dead", "Live"]          # seismic left out
    m, report = build_model(f)
    assert len(m.nodes) == 6 and len(m.elements) == 6
    assert sorted(n.z for n in m.nodes.values()) == [0, 0, 4, 4, 7, 7]
    assert [l.label for l in m.grid.x] == ["A", "B"]
    assert [s.name for s in m.grid.stories] == ["Base", "Story1", "Story2"]
    supports = sorted(n.fixity for n in m.nodes.values() if n.is_supported)
    assert supports == [(1, 1, 1, 0, 0, 0), (1, 1, 1, 1, 1, 1)]
    text = "\n".join(report)
    assert "1 walls/slabs" in text and "1 area loads" in text and "end releases" in text
    assert m.validate() == []


def test_sections_and_column_axes():
    m, _ = build_model(parse_e2k(FRAME))
    col = next(s for s in m.sections.values() if s.name == "COL")
    beam = next(s for s in m.sections.values() if s.name == "BM")
    I33, I22 = 0.3 * 0.6 ** 3 / 12, 0.6 * 0.3 ** 3 / 12
    assert col.Iy == pytest.approx(I33) and col.Iz == pytest.approx(I22)   # swapped
    assert beam.Iz == pytest.approx(0.35 * 0.3 * 0.5 ** 3 / 12)            # I3MOD
    assert col.G == pytest.approx(30e6 / 2.4)


def test_loads_add_up():
    """Uniform frame loads become member loads; self-weight and point loads on frames
    go to the nodes. Together they add up to the same total."""
    m, _ = build_model(parse_e2k(FRAME))                     # Dead + Live
    nodal_z = sum(l.Fz for l in m.loads.values())
    member_z = sum(ml.w * m.element_length(m.elements[ml.member])
                   for ml in m.member_loads.values() if ml.direction == "Global Z")
    assert [ml.w for ml in m.member_loads.values()] == [-12.0]   # the UNIFF on B1, Story1
    weight = 25 * (4 * 0.18 * 3.5 + 2 * 0.15 * 6)             # columns 3.5 m avg, beams
    expected = -(12 * 6 + weight) - 30 - 10
    assert nodal_z + member_z == pytest.approx(expected)
    assert sum(l.Fx for l in m.loads.values()) == 0          # EQX not chosen
    m2, _ = build_model(parse_e2k(FRAME), ["EQX"])
    assert sum(l.Fx for l in m2.loads.values()) == pytest.approx(50)


def test_kip_inch_units():
    text = FRAME.replace('UNITS  "KN"  "M"  "C"', 'UNITS  "KIP"  "IN"  "F"')
    m, report = build_model(parse_e2k(text), ["EQX"])
    assert max(n.z for n in m.nodes.values()) == pytest.approx(7 * 0.0254)
    assert sum(l.Fx for l in m.loads.values()) == pytest.approx(50 * 4.4482216)
    assert "KIP IN" in report[0]


def test_shapes():
    i = section_properties({"SHAPE": "Steel I/Wide Flange", "D": "0.4", "B": "0.2",
                            "TF": "0.02", "TW": "0.01"}, 1.0)
    assert i["A"] == pytest.approx(2 * 0.2 * 0.02 + 0.36 * 0.01)
    assert i["I33"] == pytest.approx((0.2 * 0.4 ** 3 - 0.19 * 0.36 ** 3) / 12)
    assert section_properties({"SHAPE": "Concrete Circle", "D": "0.5"}, 1.0)["A"] == \
        pytest.approx(3.14159265 * 0.0625)
    assert section_properties({"SHAPE": "Steel Angle", "D": "0.1"}, 1.0) is None


# ------------------------------------------------- solved in OpenSeesPy
CANTILEVER = """
$ CONTROLS
  UNITS  "KN"  "M"  "C"
$ STORIES - IN SEQUENCE FROM TOP
  STORY "Story1"  HEIGHT 4
  STORY "Base"  ELEV 0
$ MATERIAL PROPERTIES
  MATERIAL  "S"  SYMTYPE "Isotropic"  E 200000000  U 0.3
$ FRAME SECTIONS
  FRAMESECTION  "R"  MATERIAL "S"  SHAPE "Rectangular"  D 0.4  B 0.2
$ POINT COORDINATES
  POINT "1"  0 0
  POINT "2"  5 0
$ LINE CONNECTIVITIES
  LINE  "C1"  COLUMN  "1"  "1"  1
  LINE  "B1"  BEAM  "1"  "2"  0
$ POINT ASSIGNS
  POINTASSIGN  "1"  "Base"  RESTRAINT "UX UY UZ RX RY RZ"
$ LINE ASSIGNS
  LINEASSIGN  "C1"  "Story1"  SECTION "R"  {col}
$ POINT OBJECT LOADS
  POINTLOAD  "1"  "Story1"  TYPE "FORCE"  LC "L"  FX 10
"""


def solve(m, tmp_path):
    pytest.importorskip("openseespy")
    script = tmp_path / "m.py"
    script.write_text(generate_script(m), encoding="utf-8")
    result = run_script(script)
    assert result.ok, result.stderr
    return result.results["displacements"]


@pytest.mark.parametrize("angle, inertia", [("", 0.2 * 0.4 ** 3 / 12),      # D along X
                                            ("ANG 90", 0.4 * 0.2 ** 3 / 12)])
def test_column_sway_uses_e2k_axes(tmp_path, angle, inertia):
    """Column with D along global X: sway in X bends about local 3 (I33 = B D^3/12)."""
    m, _ = build_model(parse_e2k(CANTILEVER.format(col=angle)), ["L"])
    top = next(n.tag for n in m.nodes.values() if n.z == 4)
    ux = solve(m, tmp_path)[str(top)][0]
    assert ux == pytest.approx(10 * 4 ** 3 / (3 * 2e8 * inertia), rel=1e-6)


def test_beam_gravity_uses_i33(tmp_path):
    """Cantilever beam under a tip gravity load bends about local 3 (I33)."""
    text = CANTILEVER.format(col="").replace(
        'POINTASSIGN  "1"  "Base"', 'POINTASSIGN  "1"  "Story1"').replace(
        'LINEASSIGN  "C1"  "Story1"  SECTION "R"', 'LINEASSIGN  "B1"  "Story1"  SECTION "R"'
    ).replace('LC "L"  FX 10', 'LC "L"  FZ 0').replace(
        "$ POINT OBJECT LOADS", '$ POINT OBJECT LOADS\n  POINTLOAD  "2"  "Story1"  TYPE "FORCE"  LC "L"  FZ -10')
    m, _ = build_model(parse_e2k(text), ["L"])
    assert len(m.elements) == 1
    tip = next(n.tag for n in m.nodes.values() if n.x == 5)
    uz = solve(m, tmp_path)[str(tip)][2]
    assert uz == pytest.approx(-10 * 5 ** 3 / (3 * 2e8 * 0.2 * 0.4 ** 3 / 12), rel=1e-6)
