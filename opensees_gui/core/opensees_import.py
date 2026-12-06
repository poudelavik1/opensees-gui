"""Import an existing OpenSeesPy script (.py) as a model.

Scripts build models with loops and variables, so the script is run in a
separate Python process with ``openseespy.opensees`` replaced by a recorder.
Every OpenSees command is recorded, nothing is analysed (the run stops at the
first ``analyze``), and the recorded commands are turned into a Model.

Supported: 3D (ndm 3, ndf 6) and 2D (ndm 2, ndf 3) models; node, fix,
fixX/fixY/fixZ, geomTransf, elasticBeamColumn (with properties, or with an
Elastic section), nodal loads and beam uniform element loads (lumped to the
member ends). 2D models are placed in the X-Z plane.

Not imported (listed in the report): other element types (nonlinear beams,
trusses, shells, zero-length...), materials, masses, constraints such as
rigidDiaphragm / equalDOF, and analysis settings.
"""

import json
import math
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import List, Tuple

from .grid import GridSystem
from .model import TRANSF_TYPES, Element, Model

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

NODES, ELES = [], []

def _command(name):
    def call(*args, **kwargs):
        calls.append([name, [_plain(a) for a in args]])
        if name in ("analyze", "eigen"):   # the model is complete by now
            raise _Stop()
        if name == "node" and args:
            NODES.append(args[0])
        if name == "element" and len(args) > 1:
            ELES.append(args[1])
        if name == "getNodeTags":
            return list(NODES)
        if name == "getEleTags":
            return list(ELES)
        if name == "eigen":
            n = int(args[-1]) if args else 1
            return [1.0] * n
        if name in ("nodeDisp", "nodeReaction", "nodeVel", "nodeAccel", "nodeCoord"):
            return 0.0 if len(args) > 1 else [0.0] * 6
        if name in ("eleForce", "eleResponse", "nodeEigenvector"):
            return [0.0] * 12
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
    result["stopped_at_analyze"] = True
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
        proc = subprocess.run([sys.executable, str(runner), str(path), str(out)],
                              cwd=path.parent, capture_output=True, text=True, timeout=timeout)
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
            loads.clear(); ele_loads.clear()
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
        elif name == "section" and args and str(args[0]).lower() == "elastic":
            n = _numbers(args[2:])
            tag = int(args[1])
            if ndm == 3 and len(n) >= 6:   # E A Iz Iy G J
                elastic_sections[tag] = dict(E=n[0], A=n[1], Iz=n[2], Iy=n[3], G=n[4], J=n[5])
            elif len(n) >= 3:              # E A Iz
                elastic_sections[tag] = dict(E=n[0], A=n[1], Iz=n[2], Iy=n[2],
                                             G=n[0] / 2.6, J=2 * n[2])
        elif name == "element" and len(args) >= 4:
            etype = str(args[0])
            if etype.lower() not in ("elasticbeamcolumn", "elasticbeam"):
                skipped[f"'{etype}' elements (only elastic members are imported; "
                        "fiber / nonlinear members are not yet)"] += 1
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
        elif name == "load" and args:
            values = _numbers(args[1:])[:ndf]
            tag = int(args[0])
            if ndm == 2:
                fx, fy, mz = (values + [0.0] * 3)[:3]
                values = [fx, 0.0, fy, 0.0, -mz, 0.0]   # script rz is about -Y here
            for k, v in enumerate((values + [0.0] * 6)[:6]):
                loads[tag][k] += v
        elif name == "eleLoad":
            ele_loads.append(args)
        elif name in ("mass", "rigidDiaphragm", "equalDOF", "rigidLink", "sp"):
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

    # Element loads: beam uniform, lumped as wL/2 to each end (global directions)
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
            raw = next((r for r in raw_elements if r[0] == etag), None)
            if e is None or raw is None:
                continue
            ni, nj = m.nodes[e.node_i].coords, m.nodes[e.node_j].coords
            length = math.dist(ni, nj)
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
            for node in (e.node_i, e.node_j):
                for k in range(3):
                    loads[node][k] += force[k] * length / 2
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

    report.insert(0, f"{len(m.nodes)} nodes, {len(m.elements)} elastic members, "
                     f"{len(m.sections)} sections, {len(m.loads)} nodal loads.")
    if lumped:
        report.append(f"{lumped} element load(s) lumped to member ends.")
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
        report.append("Stopped at the first analyze() or eigen(): analysis commands "
                      "were not run.")
    return model, report
