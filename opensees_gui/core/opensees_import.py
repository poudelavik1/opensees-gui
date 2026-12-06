"""Import an existing OpenSeesPy script (.py) as a model.

Scripts build models with loops and variables, so a copy of the script is run in
a separate Python process (in a temporary folder) with ``openseespy.opensees``
replaced by a recorder. Every OpenSees command is recorded and nothing is analysed:
analyze() and eigen() only pretend to succeed, so staged scripts (gravity first,
then a lateral pattern) are read to the end. Reading stops after 20000 analyze()
calls, for loops that wait for a displacement or a time that never comes.

Supported: 3D (ndm 3, ndf 6) and 2D (ndm 2, ndf 3) models; node, fix,
fixX/fixY/fixZ, geomTransf, mass, elasticBeamColumn (with properties, or with an
Elastic section), forceBeamColumn / dispBeamColumn / nonlinearBeamColumn with
fiber sections (uniaxialMaterial, section Fiber with patch / layer / fiber,
section Aggregator for torsion, beamIntegration), nodal loads and beam uniform
element loads (lumped to the member ends). 2D models are placed in the X-Z plane.

Fiber sections are kept command by command and their fibers are rotated from the
script's local member axes into this app's, for any orientation.

Not imported (listed in the report): other element types (trusses, shells,
zero-length...), nDMaterials, constraints such as rigidDiaphragm / equalDOF,
and analysis settings.
"""

import json
import math
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import List, Tuple

from .subproc import no_window, python_executable
from .grid import GridSystem
from .model import INTEGRATIONS, TRANSF_TYPES, Element, ImportedFiberSection, Model

# Runs in the child process: fake openseespy that records calls.
RECORDER = r'''
import json, runpy, sys, types, os
script, out = sys.argv[1], sys.argv[2]
calls = []

class _Stop(Exception):
    pass

def _plain(v):
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    try:
        return float(v)
    except Exception:
        return str(v)

NODES, ELES, FIXED = [], [], []
ANALYZE_CALLS = [0]

def _command(name):
    def call(*args, **kwargs):
        if name == "analyze":           # pretend to succeed; do not record each step
            ANALYZE_CALLS[0] += 1
            if ANALYZE_CALLS[0] > 20000:
                raise _Stop()
            return 0
        calls.append([name, [_plain(a) for a in args]])
        if name == "node" and args:
            NODES.append(args[0])
        if name == "fix" and args:
            FIXED.append(args[0])
        if name == "getFixedNodes":
            return list(FIXED)
        if name == "element" and len(args) > 1:
            ELES.append(args[1])
        if name == "getNodeTags":
            return list(NODES)
        if name == "getEleTags":
            return list(ELES)
        if name == "eigen":
            n = int(args[-1]) if args else 1
            return [1.0] * n
        if name == "nodeEigenvector":
            return 1.0 if len(args) > 2 else [1.0] * 6
        if name in ("nodeDisp", "nodeReaction", "nodeVel", "nodeAccel", "nodeCoord"):
            return 0.0 if len(args) > 1 else [0.0] * 6
        if name in ("eleForce", "eleResponse"):
            return [0.0] * 12
        if name == "modalProperties":
            return {}
        return 0
    return call

class _Ops(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _command(name)

class _Absorb(types.ModuleType):
    """Any other OpenSees helper package (opsvis, vfo...): every call does nothing."""
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: None

ops = _Ops("openseespy.opensees")
ops.__all__ = """wipe model node fix fixX fixY fixZ mass geomTransf element uniaxialMaterial
nDMaterial section patch layer fiber beamIntegration timeSeries pattern load eleLoad sp
constraints numberer system test algorithm integrator analysis analyze eigen recorder
nodeDisp nodeReaction reactions eleForce eleResponse getNodeTags getEleTags nodeCoord
rigidDiaphragm equalDOF rigidLink loadConst setTime printModel region rayleigh
modalDamping wipeAnalysis remove getTime nodeEigenvector logFile""".split()
pkg = types.ModuleType("openseespy")
pkg.__path__ = []
pkg.opensees = ops
sys.modules["openseespy"] = pkg
sys.modules["openseespy.opensees"] = ops
sys.modules["opensees"] = ops
for name in ("opsvis", "vfo", "vfo.vfo", "openseespy.postprocessing",
             "openseespy.postprocessing.Get_Rendering",
             "openseespy.postprocessing.ops_vis", "opstool", "opseestools"):
    sys.modules[name] = _Absorb(name)
os.environ["MPLBACKEND"] = "Agg"

result = {"calls": calls, "error": None, "stopped_at_analyze": False}
try:
    runpy.run_path(script, run_name="__main__")
except _Stop:
    result["stopped_at_analyze"] = True      # more than 20000 analyze() calls
except SystemExit:
    pass
except BaseException as exc:
    result["error"] = f"{type(exc).__name__}: {exc}"
with open(out, "w", encoding="utf-8") as f:
    json.dump(result, f)
'''


def record_script(path, timeout: float = 60) -> dict:
    """Run a script with the recorder; returns {"calls": [[name, args]...], "error", ...}."""
    path = Path(path).resolve()
    with tempfile.TemporaryDirectory(prefix="opensees_gui_import_") as tmp:
        runner = Path(tmp) / "record.py"
        out = Path(tmp) / "calls.json"
        runner.write_text(RECORDER, encoding="utf-8")
        # a copy, so files the script writes next to itself land in the temp folder
        copy = Path(tmp) / path.name
        copy.write_bytes(path.read_bytes())
        proc = subprocess.run([python_executable(), str(runner), str(copy), str(out)],
                              cwd=path.parent, capture_output=True, text=True, timeout=timeout,
                              **no_window())
        if not out.exists():
            raise RuntimeError("The script could not be read:\n" + (proc.stderr or proc.stdout)[-2000:])
        return json.loads(out.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ building
def _numbers(args):
    out = []
    for a in args:
        if isinstance(a, (int, float)) and not isinstance(a, bool):
            out.append(float(a))
        else:
            break
    return out


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    return [c / n for c in v] if n > 1e-12 else None


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


MATERIAL_OFFSET = 50000        # imported material tags: 50000 + the script's tag
# materials whose first argument(s) after the tag are other material tags
_WRAPPERS = {"minmax": 1, "fatigue": 1, "initstressmaterial": 1, "initstrainmaterial": 1}
_LISTS = {"parallel", "series"}


def _material_refs(mtype, args):
    """Material tags a uniaxialMaterial refers to (wrappers such as MinMax)."""
    kind = str(mtype).lower()
    if kind in _WRAPPERS:
        return [int(a) for a in args[:_WRAPPERS[kind]]]
    if kind in _LISTS:
        refs = []
        for a in args:
            if not isinstance(a, (int, float)) or isinstance(a, bool):
                break
            refs.append(int(a))
        return refs
    return []


def _material_command(tag, mtype, args):
    """[new tag, type, args...] with every material tag renumbered."""
    refs = len(_material_refs(mtype, args))
    new_args = [MATERIAL_OFFSET + int(a) if k < refs else a for k, a in enumerate(args)]
    return [MATERIAL_OFFSET + int(tag), str(mtype), *new_args]


def _fiber_material(cmd):
    return int(cmd[-1]) if cmd[0] == "fiber" else int(cmd[2])


def _with_material(cmd, mat):
    cmd = list(cmd)
    if cmd[0] == "fiber":
        cmd[-1] = mat
    else:
        cmd[2] = mat
    return cmd


def _rotate_fiber(cmd, R):
    """A patch / layer / fiber command moved into rotated section axes:
    (y', z') = R (y, z). Rect patches become quads unless R is the identity."""
    def rot(y, z):
        return [R[0][0] * y + R[0][1] * z, R[1][0] * y + R[1][1] * z]
    identity = abs(R[0][0] - 1) < 1e-12 and abs(R[1][1] - 1) < 1e-12
    if identity:
        return list(cmd)
    phi = math.degrees(math.atan2(R[1][0], R[0][0]))
    kind, shape = cmd[0], str(cmd[1]).lower() if len(cmd) > 1 else ""
    if kind == "fiber":                       # fiber y z A mat
        return ["fiber", *rot(cmd[1], cmd[2]), *cmd[3:]]
    if kind == "patch" and shape == "rect":   # mat ny nz yI zI yJ zJ
        mat, ny, nz, yi, zi, yj, zj = cmd[2:9]
        return ["patch", "quad", mat, ny, nz, *rot(yi, zi), *rot(yj, zi), *rot(yj, zj),
                *rot(yi, zj)]
    if kind == "patch" and shape == "quad":   # mat nIJ nJK yI zI yJ zJ yK zK yL zL
        pts = cmd[5:13]
        out = []
        for k in range(0, 8, 2):
            out += rot(pts[k], pts[k + 1])
        return ["patch", "quad", *cmd[2:5], *out]
    if kind == "patch" and shape == "circ":   # mat nc nr yc zc ri ro [a0 a1]
        a0, a1 = (list(cmd[9:11]) + [0.0, 360.0])[:2] if len(cmd) >= 11 else (0.0, 360.0)
        return ["patch", "circ", *cmd[2:5], *rot(cmd[5], cmd[6]), cmd[7], cmd[8],
                a0 + phi, a1 + phi]
    if kind == "layer" and shape == "straight":   # mat n A ys zs ye ze
        return ["layer", "straight", *cmd[2:5], *rot(cmd[5], cmd[6]), *rot(cmd[7], cmd[8])]
    if kind == "layer" and shape == "circ":       # mat n A yc zc r [a0 a1]
        n = int(cmd[3])
        a0, a1 = (cmd[9], cmd[10]) if len(cmd) >= 11 else (0.0, 360.0 - 360.0 / n)
        return ["layer", "circ", *cmd[2:5], *rot(cmd[5], cmd[6]), cmd[7], a0 + phi, a1 + phi]
    raise ValueError(f"fiber command not understood: {cmd}")


def _polar_moment(cmds):
    """Rough polar moment of area of the fibers (for a torsional stiffness estimate)."""
    total = 0.0
    for c in cmds:
        kind, shape = c[0], str(c[1]).lower() if len(c) > 1 else ""
        if kind == "fiber":
            total += c[3] * (c[1] ** 2 + c[2] ** 2)
        elif kind == "patch" and shape == "rect":
            yi, zi, yj, zj = c[5:9]
            area, (yc, zc) = abs((yj - yi) * (zj - zi)), ((yi + yj) / 2, (zi + zj) / 2)
            total += area * (yc ** 2 + zc ** 2 + ((yj - yi) ** 2 + (zj - zi) ** 2) / 12)
        elif kind == "patch" and shape == "quad":
            ys, zs = c[5:13:2], c[6:13:2]
            area = 0.5 * abs(sum(ys[k] * zs[(k + 1) % 4] - ys[(k + 1) % 4] * zs[k] for k in range(4)))
            yc, zc = sum(ys) / 4, sum(zs) / 4
            span = (max(ys) - min(ys)) ** 2 + (max(zs) - min(zs)) ** 2
            total += area * (yc ** 2 + zc ** 2 + span / 12)
        elif kind == "patch" and shape == "circ":
            ri, ro = c[7], c[8]
            a0, a1 = (c[9], c[10]) if len(c) >= 11 else (0.0, 360.0)
            area = math.radians(a1 - a0) / 2 * (ro ** 2 - ri ** 2)
            total += area * ((ro ** 2 + ri ** 2) / 2 + c[5] ** 2 + c[6] ** 2)
        elif kind == "layer" and shape == "straight":
            n, a = int(c[3]), c[4]
            for k in range(n):
                s = k / max(n - 1, 1)
                y, z = c[5] + s * (c[7] - c[5]), c[6] + s * (c[8] - c[6])
                total += a * (y * y + z * z)
        elif kind == "layer" and shape == "circ":
            total += int(c[3]) * c[4] * (c[7] ** 2 + c[5] ** 2 + c[6] ** 2)
    return total


def _modulus(mat):
    """Elastic modulus of a uniaxialMaterial, where it can be read from its arguments."""
    kind, args = str(mat[1]).lower(), mat[2:]
    try:
        if kind in ("elastic", "elasticpp", "elasticbilin"):
            return float(args[0])
        if kind in ("steel01", "steel02", "steel4", "steelmpf", "reinforcingsteel"):
            return float(args[1])
        if kind in ("concrete01", "concrete02", "concrete04"):
            return abs(2 * float(args[0]) / float(args[1]))
    except (IndexError, TypeError, ValueError, ZeroDivisionError):
        pass
    return None


def build_model_from_calls(calls) -> Tuple[Model, List[str]]:
    """Turn recorded OpenSees commands into a Model. Returns (model, report)."""
    from ..codegen.openseespy_writer import vecxz_for  # local: codegen imports core

    m = Model()
    m.units = "as in the script"
    report = []
    skipped = defaultdict(int)
    ndm, ndf = 3, 6
    transfs = {}           # tag -> (type, vecxz or None)
    elastic_sections = {}  # tag -> dict(E, A, Iz, Iy, G, J)
    raw_elements = []      # (tag, i, j, props dict, transf tag)
    materials = {}         # script tag -> (type, args)
    fiber_defs = {}        # section tag -> {"gj": value or None, "cmds": [...]}
    aggregators = {}       # section tag -> (base section tag, torsion material tag)
    integrations = {}      # integration tag -> (type, section tag, points)
    raw_fibers = []        # (tag, i, j, section, transf, integration, points, element type)
    masses = {}            # node -> (mx, my, mz)
    current_fiber = None
    patterns_with_loads = {}
    current_pattern = None
    loads = defaultdict(lambda: [0.0] * 6)
    ele_loads = []         # (element tags, values)

    def to3d(coords):
        if ndm == 3:
            return coords[:3] + [0.0] * (3 - len(coords[:3]))
        x, y = (coords + [0.0, 0.0])[:2]
        return [x, 0.0, y]  # 2D models go in the X-Z plane

    for name, args in calls:
        if name == "wipe":
            m = Model()
            m.units = "as in the script"
            transfs.clear(); elastic_sections.clear(); raw_elements.clear()
            loads.clear(); ele_loads.clear(); materials.clear(); fiber_defs.clear()
            aggregators.clear(); integrations.clear(); raw_fibers.clear(); masses.clear()
            current_fiber = None
        elif name == "model":
            for flag, value in zip(args, args[1:]):
                if flag == "-ndm":
                    ndm = int(value)
                elif flag == "-ndf":
                    ndf = int(value)
            if ndm == 2:
                report.append("2D model: placed in the X-Z plane (script x -> X, y -> Z), "
                              "with out-of-plane movement held at the supports.")
            elif ndm != 3:
                raise ValueError(f"Unsupported model dimension -ndm {ndm}.")
        elif name == "node" and args:
            coords = _numbers(args[1:])[:ndm]
            m.add_node(*to3d(coords), tag=int(args[0]))
        elif name == "fix" and args:
            flags = [int(v) for v in _numbers(args[1:])[:ndf]]
            node = m.nodes.get(int(args[0]))
            if node is None:
                continue
            if ndm == 2:
                ux, uy, rz = (flags + [0, 0, 0])[:3]
                # in-plane: Ux, Uz, Ry; out of plane held at supports
                node.fixity = (ux, 1, uy, 1, rz, 1)
            else:
                node.fixity = tuple((flags + [0] * 6)[:6])
        elif name in ("fixX", "fixY", "fixZ") and args:
            value = float(args[0])
            flags = [int(v) for v in _numbers(args[1:])[:ndf]]
            axis = {"fixX": 0, "fixY": 1, "fixZ": 2}[name]
            if ndm == 2:
                axis = {0: 0, 1: 2}.get(axis, 2)
                ux, uy, rz = (flags + [0, 0, 0])[:3]
                fixity = (ux, 1, uy, 1, rz, 1)
            else:
                fixity = tuple((flags + [0] * 6)[:6])
            for node in m.nodes.values():
                if abs(node.coords[axis] - value) <= 1e-10:
                    node.fixity = fixity
        elif name == "geomTransf" and len(args) >= 2:
            vec = _numbers(args[2:])[:3]
            transfs[int(args[1])] = (str(args[0]), vec if len(vec) == 3 else None)
        elif name == "uniaxialMaterial" and len(args) >= 2:
            materials[int(args[1])] = (str(args[0]), list(args[2:]))
        elif name == "section" and len(args) >= 2 and str(args[0]).lower() == "fiber":
            current_fiber = int(args[1])
            opts = list(args[2:])
            gj = float(opts[opts.index("-GJ") + 1]) if "-GJ" in opts else None
            torsion = int(opts[opts.index("-torsion") + 1]) if "-torsion" in opts else None
            fiber_defs[current_fiber] = {"gj": gj, "torsion": torsion, "cmds": []}
        elif name in ("patch", "layer", "fiber") and current_fiber is not None:
            fiber_defs[current_fiber]["cmds"].append([name, *args])
        elif name == "section" and len(args) >= 2 and str(args[0]).lower() == "aggregator":
            opts = list(args[2:])
            base = int(opts[opts.index("-section") + 1]) if "-section" in opts else None
            torsion = None
            for k in range(0, len(opts) - 1, 2):
                if opts[k] == "-section":
                    break
                if str(opts[k + 1]) == "T":
                    torsion = int(opts[k])
            aggregators[int(args[1])] = (base, torsion)
        elif name == "beamIntegration" and len(args) >= 4:
            n = _numbers(args[1:])
            if len(n) >= 3:
                integrations[int(n[0])] = (str(args[0]), int(n[1]), int(n[2]))
            else:
                skipped[f"'{args[0]}' beam integrations (plastic-hinge types)"] += 1
        elif name == "mass" and len(args) >= 2:
            v = _numbers(args[1:])
            masses[int(args[0])] = (v + [0.0, 0.0, 0.0])[:3] if ndm == 3 else \
                [v[0], v[0], (v + [0.0, 0.0])[1]]
        elif name == "section" and args and str(args[0]).lower() == "elastic":
            n = _numbers(args[2:])
            tag = int(args[1])
            if ndm == 3 and len(n) >= 6:   # E A Iz Iy G J
                elastic_sections[tag] = dict(E=n[0], A=n[1], Iz=n[2], Iy=n[3], G=n[4], J=n[5])
            elif len(n) >= 3:              # E A Iz
                elastic_sections[tag] = dict(E=n[0], A=n[1], Iz=n[2], Iy=n[2],
                                             G=n[0] / 2.6, J=2 * n[2])
        elif (name == "element" and len(args) >= 4 and str(args[0]).lower() in
              ("forcebeamcolumn", "dispbeamcolumn", "nonlinearbeamcolumn")):
            etype = str(args[0]).lower()
            tag, i, j = int(args[1]), int(args[2]), int(args[3])
            n = _numbers(args[4:])
            kind = "dispBeamColumn" if etype.startswith("disp") else "forceBeamColumn"
            if len(n) == 2:                    # transfTag integrationTag
                transf, integ = int(n[0]), int(n[1])
                if integ not in integrations:
                    skipped["fiber members whose beamIntegration was not understood"] += 1
                    continue
                itype, sec, points = integrations[integ]
            elif len(n) >= 3:                  # numIntgrPts secTag transfTag
                points, sec, transf = int(n[0]), int(n[1]), int(n[2])
                extra = list(args[4 + 3:])
                itype = str(extra[extra.index("-integration") + 1]) \
                    if "-integration" in extra else "Lobatto"
            else:
                skipped[f"'{args[0]}' elements with arguments that were not understood"] += 1
                continue
            raw_fibers.append((tag, i, j, sec, transf, itype, points, kind))
        elif name == "element" and len(args) >= 4:
            etype = str(args[0])
            if etype.lower() not in ("elasticbeamcolumn", "elasticbeam"):
                skipped[f"'{etype}' elements"] += 1
                continue
            tag, i, j = int(args[1]), int(args[2]), int(args[3])
            n = _numbers(args[4:])
            props = None
            if ndm == 3 and len(n) >= 7:      # A E G J Iy Iz transf
                props = dict(A=n[0], E=n[1], G=n[2], J=n[3], Iy=n[4], Iz=n[5])
                transf = int(n[6])
            elif ndm == 2 and len(n) >= 4:    # A E Iz transf
                props = dict(A=n[0], E=n[1], Iz=n[2], Iy=n[2], G=n[1] / 2.6, J=2 * n[2])
                transf = int(n[3])
            elif len(n) >= 2 and int(n[0]) in elastic_sections:   # secTag transf
                props = dict(elastic_sections[int(n[0])])
                transf = int(n[1])
            if props is None:
                skipped["elastic elements with arguments that were not understood"] += 1
                continue
            raw_elements.append((tag, i, j, props, transf))
        elif name == "pattern" and len(args) >= 2:
            patterns_with_loads.setdefault(int(args[1]), False)
            current_pattern = int(args[1])
        elif name == "load" and args:
            if current_pattern is not None:
                patterns_with_loads[current_pattern] = True
            values = _numbers(args[1:])[:ndf]
            tag = int(args[0])
            if ndm == 2:
                fx, fy, mz = (values + [0.0] * 3)[:3]
                values = [fx, 0.0, fy, 0.0, -mz, 0.0]   # script rz is about -Y here
            for k, v in enumerate((values + [0.0] * 6)[:6]):
                loads[tag][k] += v
        elif name == "eleLoad":
            ele_loads.append(args)
        elif name in ("rigidDiaphragm", "equalDOF", "rigidLink", "sp"):
            skipped[f"'{name}' commands"] += 1

    # Elements: keep the script's orientation by swapping Iy / Iz where needed
    section_tags = {}
    turned = 0
    for tag, i, j, props, transf_tag in raw_elements:
        if i not in m.nodes or j not in m.nodes:
            skipped["elements with missing nodes"] += 1
            continue
        ttype, vec = transfs.get(transf_tag, ("Linear", None))
        ttype = next((t for t in TRANSF_TYPES if t.lower() == ttype.lower()), "Linear")
        Iy, Iz = props["Iy"], props["Iz"]
        if ndm == 3 and vec is not None:
            ni, nj = m.nodes[i].coords, m.nodes[j].coords
            x = _unit([b - a for a, b in zip(ni, nj)])
            ours = list(vecxz_for(m, Element(tag, i, j, 0)))

            def local_z(v):
                return _unit([c - _dot(v, x) * xc for c, xc in zip(v, x)]) if x else None
            z_theirs, z_ours = local_z(vec), local_z(ours)
            if z_theirs and z_ours:
                c = abs(_dot(z_theirs, z_ours))
                if c < 0.5:      # local axes turned by 90 degrees: swap
                    Iy, Iz = Iz, Iy
                if 0.01 < c < 0.99:
                    turned += 1
        key = (props["A"], props["E"], props["G"], props["J"], Iy, Iz)
        if key not in section_tags:
            section_tags[key] = m.add_section(
                name=f"Elastic {len(section_tags) + 1}", E=props["E"], G=props["G"],
                A=props["A"], Iy=Iy, Iz=Iz, J=props["J"]).tag
        m.add_element(i, j, section_tags[key], ttype, tag=tag)
    if turned:
        report.append(f"{turned} member(s) have local axes at an angle other than 0 or 90 "
                      "degrees to this app's convention; the nearest was used.")

    # Fiber members: elastic-section ones become elastic members; fiber sections are
    # copied with their fibers rotated into this app's local axes
    fiber_sections = {}
    n_fiber, estimated_gj, unknown_integration = 0, set(), set()
    for tag, i, j, sec, transf_tag, itype, points, kind in raw_fibers:
        if i not in m.nodes or j not in m.nodes:
            skipped["elements with missing nodes"] += 1
            continue
        gj_material = None
        if sec in aggregators:
            sec, gj_material = aggregators[sec]
        if sec in elastic_sections:
            raw_elements.append((tag, i, j, dict(elastic_sections[sec]), transf_tag))
            props = elastic_sections[sec]
            key = (props["A"], props["E"], props["G"], props["J"], props["Iy"], props["Iz"])
            if key not in section_tags:
                section_tags[key] = m.add_section(
                    name=f"Elastic {len(section_tags) + 1}", E=props["E"], G=props["G"],
                    A=props["A"], Iy=props["Iy"], Iz=props["Iz"], J=props["J"]).tag
            ttype = transfs.get(transf_tag, ("Linear", None))[0]
            m.add_element(i, j, section_tags[key],
                          next((t for t in TRANSF_TYPES if t.lower() == ttype.lower()), "Linear"),
                          tag=tag)
            continue
        if sec not in fiber_defs:
            skipped["fiber members whose section is not a fiber section"] += 1
            continue
        ttype, vec = transfs.get(transf_tag, ("Linear", None))
        ttype = next((t for t in TRANSF_TYPES if t.lower() == ttype.lower()), "Linear")
        ni, nj = m.nodes[i].coords, m.nodes[j].coords
        x = _unit([b - a for a, b in zip(ni, nj)])
        if x is None:
            skipped["zero-length elements"] += 1
            continue
        if ndm == 2:                  # script local y: x turned +90 degrees in its plane
            y_t = [-x[2], 0.0, x[0]]
        elif vec is not None:
            y_t = _unit(_cross(vec, x))
        else:
            skipped["fiber members without an orientation vector"] += 1
            continue
        z_t = _cross(x, y_t)
        ours = list(vecxz_for(m, Element(tag, i, j, 0)))
        y_o = _unit(_cross(ours, x))
        z_o = _cross(x, y_o)
        R = [[_dot(y_t, y_o), _dot(z_t, y_o)], [_dot(y_t, z_o), _dot(z_t, z_o)]]
        itype_ok = next((k for k in INTEGRATIONS if k.lower() == itype.lower()), None)
        if itype_ok is None:
            unknown_integration.add(itype)
            itype_ok = "Lobatto"
        key = (sec, itype_ok, points, kind, tuple(round(v, 9) for row in R for v in row))
        if key not in fiber_sections:
            definition = fiber_defs[sec]
            used = {_fiber_material(c) for c in definition["cmds"]}
            todo, needed = list(used), []
            while todo:                         # materials and the ones they wrap
                mt = todo.pop()
                if mt in needed or mt not in materials:
                    continue
                needed.append(mt)
                todo += _material_refs(*materials[mt])
            mats = [_material_command(mt, *materials[mt]) for mt in sorted(needed)]
            fibers = [_with_material(_rotate_fiber(c, R), MATERIAL_OFFSET + _fiber_material(c))
                      for c in definition["cmds"]]
            gj = definition["gj"]
            gj_material = gj_material if gj_material is not None else definition.get("torsion")
            if gj_material is not None and gj_material in materials and \
                    str(materials[gj_material][0]).lower() == "elastic":
                gj = float(materials[gj_material][1][0])
            if gj is None:                      # estimate: G * polar moment of the fibers
                e = next((_modulus((0, *materials[mt])) for mt in sorted(used)
                          if mt in materials and _modulus((0, *materials[mt]))), 2.0e8)
                gj = e / 2.6 * _polar_moment(definition["cmds"])
                estimated_gj.add(sec)
            turned_note = "" if abs(R[0][0] - 1) < 1e-9 else ", rotated to this app's axes"
            name = f"Fiber section {sec}{turned_note}"
            same = sum(1 for x in m.sections.values() if x.name.split(" (")[0] == name)
            if same:                    # the same script section used another way
                name += f" ({same + 1})"
            s = ImportedFiberSection(tag=m._next_tag(m.sections),
                                     name=name, element=kind,
                                     integration=itype_ok, points=int(points), GJ=gj,
                                     materials=mats, fibers=fibers)
            m.sections[s.tag] = s
            fiber_sections[key] = s.tag
        m.add_element(i, j, fiber_sections[key], ttype, tag=tag)
        n_fiber += 1
    if estimated_gj:
        report.append(f"Torsional stiffness estimated (G x polar moment of the fibers) for "
                      f"section(s) {sorted(estimated_gj)}: the script gave no -GJ.")
    if unknown_integration:
        report.append(f"Integration {sorted(unknown_integration)} replaced by Lobatto.")
    mass_differs = 0
    for tag, (mx, my, mz) in masses.items():
        if tag in m.nodes:
            m.nodes[tag].mass = mx
            mass_differs += not (abs(mx - my) < 1e-12 * max(abs(mx), 1) and
                                 (ndm == 2 or abs(mx - mz) < 1e-12 * max(abs(mx), 1)))
    if mass_differs:
        report.append(f"{mass_differs} node(s) have different masses in X, Y, Z: the X "
                      "mass is used in all directions.")
    if any(m.nodes[t].mass for t in masses if t in m.nodes):
        m.analysis.masses_from_loads = False
        report.append("The script defines masses, so 'masses from loads' is switched off "
                      "(it would count them twice).")
    loaded = [p for p, has in patterns_with_loads.items() if has]
    if len(loaded) > 1:
        report.append(f"Loads of {len(loaded)} load patterns ({', '.join(map(str, loaded))}) "
                      "were added together into one set of nodal loads.")

    # Element loads: beam uniform -> member loads, converted from the script's local
    # axes to global directions (exact whatever axes the script used)
    lumped = 0
    for args in ele_loads:
        args = list(args)
        tags = []
        if "-ele" in args:
            k = args.index("-ele") + 1
            while k < len(args) and isinstance(args[k], (int, float)):
                tags.append(int(args[k])); k += 1
        if "-range" in args:
            k = args.index("-range")
            tags += list(range(int(args[k + 1]), int(args[k + 2]) + 1))
        if "-beamUniform" not in args:
            skipped["element loads other than -beamUniform"] += 1
            continue
        w = _numbers(args[args.index("-beamUniform") + 1:])
        for etag in tags:
            e = m.elements.get(etag)
            raw = next((r for r in raw_elements if r[0] == etag), None) or \
                next(((f[0], f[1], f[2], None, f[4]) for f in raw_fibers if f[0] == etag), None)
            if e is None or raw is None:
                continue
            ni, nj = m.nodes[e.node_i].coords, m.nodes[e.node_j].coords
            x = _unit([b - a for a, b in zip(ni, nj)])
            if ndm == 2:     # local y: x turned +90 degrees in the script's x-y plane
                wy, wx = (w + [0.0, 0.0])[:2]
                y = [-x[2], 0.0, x[0]]
                force = [wx * x[k] + wy * y[k] for k in range(3)]
            else:
                wy, wz, wx = (w + [0.0, 0.0, 0.0])[:3]
                vec = transfs.get(raw[4], ("Linear", None))[1] or list(vecxz_for(m, e))
                y = _unit(_cross(vec, x))
                z = _cross(x, y)
                force = [wx * x[k] + wy * y[k] + wz * z[k] for k in range(3)]
            biggest = max(abs(c) for c in force) or 1.0
            for k, axis in enumerate("XYZ"):
                if abs(force[k]) > 1e-12 * biggest:
                    m.add_member_load(etag, f"Global {axis}", force[k])
            lumped += 1

    for tag, values in sorted(loads.items()):
        if tag in m.nodes and any(abs(v) > 0 for v in values):
            m.add_load(tag, **dict(zip(("Fx", "Fy", "Fz", "Mx", "My", "Mz"), values)))

    connected = {n for e in m.elements.values() for n in (e.node_i, e.node_j)}
    unused = [t for t in m.nodes if t not in connected]
    for t in unused:
        m.remove_node(t)
    if m.nodes:
        m.grid = GridSystem.from_points(n.coords for n in m.nodes.values())

    report.insert(0, f"{len(m.nodes)} nodes, {len(m.elements) - n_fiber} elastic and "
                     f"{n_fiber} fiber members, {len(m.sections)} sections, "
                     f"{len(m.loads)} nodal loads, {len(m.member_loads)} member loads, "
                     f"{sum(1 for n in m.nodes.values() if n.mass)} nodes with mass.")
    if lumped:
        report.append(f"{lumped} uniform element load(s) imported as member loads.")
    if unused:
        report.append(f"{len(unused)} node(s) not connected to an imported member were left out.")
    for what, n in skipped.items():
        report.append(f"{n} {what} not imported.")
    return m, report


def import_opensees_script(path, timeout: float = 60) -> Tuple[Model, List[str]]:
    recorded = record_script(path, timeout)
    model, report = build_model_from_calls(recorded["calls"])
    if recorded.get("error"):
        report.append(f"The script stopped with an error (model read up to that point): "
                      f"{recorded['error']}")
    if recorded.get("stopped_at_analyze"):
        report.append("Stopped reading after 20000 analyze() calls (a loop that waits for "
                      "a result); everything defined before that was read.")
    else:
        report.append("The script was read to the end; its analysis commands were not run.")
    return model, report
