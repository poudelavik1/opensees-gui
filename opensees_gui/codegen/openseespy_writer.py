"""Turn a :class:`~opensees_gui.core.Model` into a standalone OpenSeesPy script.

The script runs on its own (``python model.py``) and writes
``<script name>_results.json`` next to itself, which the GUI reads back to
draw the deformed shape.
"""

import math
from datetime import date
from typing import Dict, Tuple

from .. import __version__
from ..core.model import TRANSF_TYPES, Element, FiberSection, ImportedFiberSection, Model
from ..core.results import storey_pairs

Vec = Tuple[float, float, float]


def _num(v: float) -> str:
    return format(float(v), ".10g")


def vecxz_for(model: Model, element: Element) -> Vec:
    """Pick the orientation vector for geomTransf.

    Vertical members: local z = global X.
    Other members: local z horizontal, so local y is vertical and Iz
    resists gravity bending.
    """
    xi, yi, zi = model.nodes[element.node_i].coords
    xj, yj, zj = model.nodes[element.node_j].coords
    dx, dy, dz = xj - xi, yj - yi, zj - zi
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    horizontal = math.hypot(dx, dy)
    if horizontal <= 1e-9 * length:
        return (1.0, 0.0, 0.0)
    return (round(-dy / horizontal, 12) + 0.0, round(dx / horizontal, 12) + 0.0, 0.0)


def control_node(model: Model) -> int:
    """Pushover control node: the one chosen, else the highest (lowest tag first)."""
    chosen = model.analysis.control_node
    if chosen in model.nodes:
        return chosen
    return max(model.nodes.values(), key=lambda n: (n.z, -n.tag)).tag


def _fiber_section(w, s: FiberSection) -> None:
    """Write the materials, fibers and integration of one fiber section."""
    steel, concrete = 1000 + s.tag, 2000 + s.tag
    d2, b2 = s.d / 2, s.b / 2
    w(f"# {s.tag}: {s.name} - fiber section, {s.shape}")
    w(f"ops.uniaxialMaterial('Steel02', {steel}, {_num(s.fy)}, {_num(s.E)}, "
      f"{_num(s.hardening)}, 20.0, 0.925, 0.15)")
    if s.shape == "RC rectangle":
        w(f"ops.uniaxialMaterial('Concrete01', {concrete}, {_num(-s.fc)}, -0.002, "
          f"{_num(-0.2 * s.fc)}, -0.0035)")
    w(f"ops.section('Fiber', {s.tag}, '-GJ', {_num(s.G * s.torsion_constant())})")
    if s.shape == "Steel I":
        web = d2 - s.tf
        w("# patch('rect', material, fibers along y, fibers along z, yI, zI, yJ, zJ)")
        w(f"ops.patch('rect', {steel}, 4, 12, {_num(web)}, {_num(-b2)}, {_num(d2)}, {_num(b2)})")
        w(f"ops.patch('rect', {steel}, 16, 2, {_num(-web)}, {_num(-s.tw / 2)}, "
          f"{_num(web)}, {_num(s.tw / 2)})")
        w(f"ops.patch('rect', {steel}, 4, 12, {_num(-d2)}, {_num(-b2)}, {_num(-web)}, {_num(b2)})")
    else:
        y, z = d2 - s.cover, b2 - s.cover
        w(f"ops.patch('rect', {concrete}, 16, 8, {_num(-d2)}, {_num(-b2)}, {_num(d2)}, {_num(b2)})")
        w("# layer('straight', material, bars, bar area, yStart, zStart, yEnd, zEnd)")
        for yy in (y, -y):
            w(f"ops.layer('straight', {steel}, {s.bars}, {_num(s.bar_area)}, "
              f"{_num(yy)}, {_num(-z)}, {_num(yy)}, {_num(z)})")
    w(f"ops.beamIntegration('Lobatto', {s.tag}, {s.tag}, 5)")


def _time_history(w, model: Model) -> None:
    """Gravity, then Rayleigh damping, then the ground motion with Newmark."""
    a = model.analysis
    gm, rec_dt = model.record()
    dt = a.time_step or rec_dt
    duration = a.duration or len(gm.values) * rec_dt
    steps = max(int(round(duration / dt)), 1)
    dof = 1 if a.direction == "X" else 2
    node = control_node(model)
    source = a.record_file or "sample record (synthetic, not a real earthquake)"
    w("# 1. vertical loads, in 10 steps, then held constant")
    w("ops.integrator('LoadControl', 0.1)")
    w("ops.analysis('Static')")
    w("ok = ops.analyze(10)")
    w("ops.loadConst('-time', 0.0)")
    w("ops.wipeAnalysis()")
    w("")
    w(f"# 2. Rayleigh damping: {a.damping:g} of critical in the first two modes")
    w("try:")
    w("    eigenvalues = ops.eigen(2)")
    w("except Exception:")
    w("    eigenvalues = ops.eigen('-fullGenLapack', 1)")
    w("omega = [lam ** 0.5 for lam in eigenvalues if lam > 0]")
    w("w1, w2 = omega[0], (omega[1] if len(omega) > 1 else omega[0])")
    w(f"zeta = {_num(a.damping)}")
    w("ops.rayleigh(zeta * 2 * w1 * w2 / (w1 + w2), 0.0, zeta * 2 / (w1 + w2), 0.0)")
    w("periods = [2 * 3.141592653589793 / x for x in omega]")
    w("")
    w(f"# 3. ground acceleration in {a.direction}: {source}")
    w(f"#    {len(gm.values)} points at dt = {_num(rec_dt)} s, times {_num(a.record_scale)}")
    w("accel = [")
    for i in range(0, len(gm.values), 8):
        w("    " + ", ".join(_num(v) for v in gm.values[i:i + 8]) + ",")
    w("]")
    w(f"ops.timeSeries('Path', 3, '-dt', {_num(rec_dt)}, '-values', *accel, "
      f"'-factor', {_num(a.record_scale)})")
    w(f"ops.pattern('UniformExcitation', 3, {dof}, '-accel', 3)")
    w("ops.constraints('Transformation')")
    w("ops.numberer('RCM')")
    w("ops.system('BandGeneral')")
    w("ops.test('NormDispIncr', 1.0e-8, 50)")
    w("ops.algorithm('Newton')")
    w("ops.integrator('Newmark', 0.5, 0.25)")
    w("ops.analysis('Transient')")
    w(f"control, dof, steps, dt = {node}, {dof}, {steps}, {_num(dt)}")
    w("history = {'node': control, 'direction': '" + a.direction + "', 'periods': periods,")
    w("           'time': [0.0], 'displacement': [0.0], 'base_shear': [0.0],")
    w("           'steps': steps, 'steps_done': 0, 'peak_displacement': 0.0,")
    w("           'peak_time': 0.0, 'peak_shape': None,")
    w("           'drift_envelope': storey_drifts(), 'peak_forces': member_forces()}")
    w("for step in range(steps if ok == 0 else 0):")
    w("    ok = ops.analyze(1, dt)")
    w("    if ok != 0:  # try again in smaller steps with a more robust algorithm")
    w("        ops.algorithm('ModifiedNewton', '-initial')")
    w("        ok = ops.analyze(4, dt / 4)")
    w("        ops.algorithm('Newton')")
    w("    if ok != 0:")
    w("        print('Time history stopped at t =', round(ops.getTime(), 4))")
    w("        break")
    w("    ops.reactions()")
    w("    u = ops.nodeDisp(control, dof)")
    w("    history['time'].append(ops.getTime())")
    w("    history['displacement'].append(u)")
    w("    history['base_shear'].append(-sum(ops.nodeReaction(t, dof)")
    w("                                      for t in ops.getFixedNodes()))")
    w("    history['steps_done'] = step + 1")
    w("    for d, now in zip(history['drift_envelope'], storey_drifts()):   # largest so far")
    w("        for key in ('drift_x', 'drift_y', 'ratio_x', 'ratio_y'):")
    w("            d[key] = max(d[key], now[key])")
    w("    if abs(u) > abs(history['peak_displacement']):")
    w("        history['peak_displacement'], history['peak_time'] = u, ops.getTime()")
    w("        history['peak_shape'] = {str(t): ops.nodeDisp(t) for t in ops.getNodeTags()}")
    w("        history['peak_forces'] = member_forces()")
    w("pushover = None")
    w("modal = None")
    w("spectrum = None")


def _modal(w, model: Model) -> None:
    """Eigen analysis: periods, mode shapes and modal participation."""
    a = model.analysis
    masses = model.node_masses()
    requested = max(int(a.n_modes), 1)
    # a model has only as many modes as it has mass directions (X, Y, Z per mass)
    n = min(requested, 3 * len(masses)) if masses else requested
    w(f"# Modal analysis: the first {n} modes"
      + (f" (asked for {requested}, but the {len(masses)} node(s) with mass give only {n})"
         if n < requested else ""))
    w("masses = {" + ", ".join(f"{t}: {_num(m)}" for t, m in sorted(masses.items())) + "}")
    w("try:")
    w(f"    eigenvalues = ops.eigen({n})")
    w("except Exception:  # very small models: use the full solver")
    w(f"    eigenvalues = ops.eigen('-fullGenLapack', {n})")
    w("total_mass = sum(masses.values())")
    w("# twisting about the vertical axis through the centre of mass")
    w("xc = sum(m * ops.nodeCoord(t)[0] for t, m in masses.items()) / total_mass")
    w("yc = sum(m * ops.nodeCoord(t)[1] for t, m in masses.items()) / total_mass")
    w("arm = {t: (ops.nodeCoord(t)[0] - xc, ops.nodeCoord(t)[1] - yc) for t in masses}")
    w("polar = sum(m * (arm[t][0] ** 2 + arm[t][1] ** 2) for t, m in masses.items())")
    w("modal = {'total_mass': total_mass, 'centre_of_mass': [xc, yc], 'modes': []}")
    w("cumulative = [0.0, 0.0, 0.0, 0.0]")
    w("for k, lam in enumerate(eigenvalues, start=1):")
    w("    omega = lam ** 0.5 if lam > 0 else 0.0")
    w("    shape = {t: ops.nodeEigenvector(t, k)[:3] for t in ops.getNodeTags()}")
    w("    # generalized mass and participation in X, Y, Z (translational masses)")
    w("    mn = sum(m * sum(c * c for c in shape[t]) for t, m in masses.items())")
    w("    factors = [sum(m * shape[t][d] for t, m in masses.items()) / mn for d in range(3)]")
    w("    ratios = [g * g * mn / total_mass for g in factors]")
    w("    twist = sum(m * (-arm[t][1] * shape[t][0] + arm[t][0] * shape[t][1])")
    w("                for t, m in masses.items()) / mn")
    w("    factors.append(twist)")
    w("    ratios.append(twist * twist * mn / polar if polar else 0.0)   # rotation about Z")
    w("    cumulative = [c + r for c, r in zip(cumulative, ratios)]")
    w("    biggest = max(abs(c) for u in shape.values() for c in u) or 1.0")
    w("    modal['modes'].append({")
    w("        'mode': k, 'period': 2 * 3.141592653589793 / omega if omega else 0.0,")
    w("        'frequency': omega / (2 * 3.141592653589793),")
    w("        'participation_factor': factors, 'mass_ratio': ratios,")
    w("        'cumulative_mass_ratio': list(cumulative),")
    w("        # shape scaled so the largest translation is 1")
    w("        'shape': {str(t): [c / biggest for c in u] for t, u in shape.items()},")
    w("    })")
    w("ok = 0")
    w("pushover = history = spectrum = None")


def _response_spectrum(w, model: Model) -> None:
    """Spectral responses of the modes found by _modal, combined by SRSS or CQC."""
    a = model.analysis
    table = model.spectrum_table()
    dof = 0 if a.direction == "X" else 1
    node = control_node(model)
    w("")
    w(f"# ---------------------------------------------- response spectrum in {a.direction}")
    if table is None:
        w(f"# design spectrum: SDS = {_num(a.sds)} g, SD1 = {_num(a.sd1)} g, TL = {_num(a.tl)} s")
        w("def spectral_acceleration(T):")
        w(f"    sds, sd1, tl = {_num(a.sds)}, {_num(a.sd1)}, {_num(a.tl)}")
        w("    ts = sd1 / sds")
        w("    t0 = 0.2 * ts")
        w("    if T < t0:")
        w("        return sds * (0.4 + 0.6 * T / t0)")
        w("    if T <= ts:")
        w("        return sds")
        w("    if T <= tl:")
        w("        return sd1 / T")
        w("    return sd1 * tl / T ** 2")
    else:
        w(f"# spectrum from {a.spectrum_file}: (period, Sa), interpolated linearly")
        w("table = [" + ", ".join(f"({_num(T)}, {_num(s)})" for T, s in table) + "]")
        w("def spectral_acceleration(T):")
        w("    if T <= table[0][0]:")
        w("        return table[0][1]")
        w("    for (t1, s1), (t2, s2) in zip(table, table[1:]):")
        w("        if T <= t2:")
        w("            return s1 + (s2 - s1) * (T - t1) / (t2 - t1)")
        w("    return table[-1][1]")
    w(f"scale, direction, control = {_num(a.spectrum_scale)}, {dof}, {node}")
    w("# each mode: u = gamma * phi * Sa / omega^2, base shear = gamma * Sa * sum(m phi)")
    w("modal_u, modal_shear, omegas = [], [], []")
    w("for md in modal['modes']:")
    w("    omega = 2 * 3.141592653589793 / md['period'] if md['period'] else 0.0")
    w("    shape = md['shape']")
    w("    mn = sum(m * sum(c * c for c in shape[str(t)]) for t, m in masses.items())")
    w("    gamma = sum(m * shape[str(t)][direction] for t, m in masses.items()) / mn")
    w("    sa = spectral_acceleration(md['period']) * scale")
    w("    md['spectral_acceleration'] = sa")
    w("    u = {t: [gamma * c * sa / omega ** 2 for c in v] for t, v in shape.items()} if omega else {}")
    w("    md['base_shear'] = gamma * sa * sum(m * shape[str(t)][direction] for t, m in masses.items())")
    w("    md['node_displacement'] = u[str(control)][direction] if u else 0.0")
    w("    modal_u.append(u)")
    w("    modal_shear.append(md['base_shear'])")
    w("    omegas.append(omega)")
    w(f"zeta, combination = {_num(a.damping)}, '{a.combination}'")
    w("def correlation(i, j):")
    w("    if combination == 'SRSS':")
    w("        return 1.0 if i == j else 0.0")
    w("    r = omegas[j] / omegas[i]   # CQC, equal damping (Der Kiureghian)")
    w("    return (8 * zeta ** 2 * (1 + r) * r ** 1.5")
    w("            / ((1 - r ** 2) ** 2 + 4 * zeta ** 2 * r * (1 + r) ** 2))")
    w("used = [i for i, w_ in enumerate(omegas) if w_ > 0]")
    w("def combine(values):")
    w("    return max(sum(correlation(i, j) * values[i] * values[j]")
    w("                   for i in used for j in used), 0.0) ** 0.5")
    w("spectrum = {'direction': '" + a.direction + "', 'combination': combination,")
    w("            'node': control, 'scale': scale,")
    w("            'base_shear': combine(modal_shear),")
    w("            'displacements': {t: [combine([u[t][k] if u else 0.0 for u in modal_u])")
    w("                                  for k in range(3)] + [0.0, 0.0, 0.0]")
    w("                              for t in modal_u[used[0]]} if used else {},")
    w("            'curve': [(T / 20, spectral_acceleration(T / 20) * scale) for T in range(0, 81)]}")
    w("spectrum['node_displacement'] = spectrum['displacements'][str(control)][direction] if used else 0.0")
    w("")
    w("# member forces and storey drifts of each mode (OpenSees applies one mode's")
    w("# spectral displacements at a time), then combined the same way")
    w("periods = sorted({md['period'] for md in modal['modes'] if md['period'] > 0})")
    w("times = [0.0] + periods + [2 * periods[-1] + 10.0] if periods else [0.0, 1.0]")
    w("ops.timeSeries('Path', 900, '-time', *times,")
    w("               '-values', *[spectral_acceleration(T) * scale for T in times])")
    w("ops.constraints('Transformation'); ops.numberer('RCM'); ops.system('BandGeneral')")
    w("ops.test('NormDispIncr', 1.0e-8, 10); ops.algorithm('Linear')")
    w("ops.integrator('LoadControl', 0.0); ops.analysis('Static')")
    w("ops.modalProperties()")
    w("mode_forces, mode_drifts = [], []")
    w("for k in range(1, len(modal['modes']) + 1):")
    w("    ops.responseSpectrumAnalysis(900, direction + 1, '-mode', k)")
    w("    mode_forces.append(member_forces())")
    w("    mode_drifts.append([[[ops.nodeDisp(t)[d] - ops.nodeDisp(b)[d] for d in (0, 1)]")
    w("                         for t, b in pairs] for _, _, pairs in storeys])")
    w("spectrum['member_forces'] = {e: [combine([mf[e][c] for mf in mode_forces]) for c in range(12)]")
    w("                             for e in mode_forces[0]} if mode_forces else {}")
    w("spectrum['drifts'] = []")
    w("for s, (name, h, pairs) in enumerate(storeys):")
    w("    dx = max(combine([md[s][p][0] for md in mode_drifts]) for p in range(len(pairs)))")
    w("    dy = max(combine([md[s][p][1] for md in mode_drifts]) for p in range(len(pairs)))")
    w("    spectrum['drifts'].append({'story': name, 'height': h, 'drift_x': dx, 'drift_y': dy,")
    w("                               'ratio_x': dx / h, 'ratio_y': dy / h})")


def _imported_fiber_section(w, s: ImportedFiberSection, written: set) -> None:
    """Replay a fiber section read from a script: its materials, fibers, integration."""
    w(f"# {s.tag}: {s.name} - fiber section read from a script")
    for mat in s.materials:
        if int(mat[0]) in written:          # shared with an earlier section
            continue
        written.add(int(mat[0]))
        w(f"ops.uniaxialMaterial({_arg(mat[1])}, {', '.join(_arg(v) for v in [mat[0], *mat[2:]])})")
    w(f"ops.section('Fiber', {s.tag}, '-GJ', {_num(s.GJ)})")
    for cmd in s.fibers:
        w(f"ops.{cmd[0]}({', '.join(_arg(v) for v in cmd[1:])})")
    w(f"ops.beamIntegration('{s.integration}', {s.tag}, {s.tag}, {int(s.points)})")


def _arg(v) -> str:
    """A command argument as Python source: numbers as numbers, text quoted."""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return _num(v)
    return repr(str(v))


def _result_helpers(w, model: Model) -> None:
    """Storey drift and member force helpers used after the analysis."""
    w("")
    w("# ------------------------------------------------ storey drifts, member forces")
    w("# each storey: (name, height, [(node on it, node directly below), ...])")
    w("storeys = [")
    for name, _, height, pairs in storey_pairs(model):
        w(f"    ({name!r}, {_num(height)}, {pairs!r}),")
    w("]")
    w("def storey_drifts(disp=ops.nodeDisp):")
    w("    \"\"\"Largest drift between stacked nodes on each storey, in X and Y.\"\"\"")
    w("    out = []")
    w("    for name, h, pairs in storeys:")
    w("        dx = max(abs(disp(t)[0] - disp(b)[0]) for t, b in pairs)")
    w("        dy = max(abs(disp(t)[1] - disp(b)[1]) for t, b in pairs)")
    w("        out.append({'story': name, 'height': h, 'drift_x': dx, 'drift_y': dy,")
    w("                    'ratio_x': dx / h, 'ratio_y': dy / h})")
    w("    return out")
    w("def member_forces():")
    w("    \"\"\"End forces of every member in local axes: N Vy Vz T My Mz at i, then at j.\"\"\"")
    w("    return {str(t): list(ops.eleResponse(t, 'localForce')) for t in ops.getEleTags()}")


def _element_is_valid(model: Model, e: Element) -> bool:
    return (e.node_i in model.nodes and e.node_j in model.nodes
            and e.section in model.sections and e.transf in TRANSF_TYPES
            and model.element_length(e) > 1e-9)


def generate_script(model: Model, strict: bool = True) -> str:
    """Return the OpenSeesPy script for ``model``.

    strict=True (export/run) refuses a model with problems. strict=False
    (the live preview) lists the problems at the top and leaves out the
    elements and loads that cannot be written yet.
    """
    problems = model.validate()
    if problems and strict:
        raise ValueError("The model has problems:\n- " + "\n- ".join(problems))

    out = []
    w = out.append

    w(f'"""OpenSeesPy model generated by OpenSees GUI {__version__} on {date.today()}.')
    w("")
    w(f"Units: {model.units}")
    w(f"Nodes: {len(model.nodes)}, elements: {len(model.elements)}, loads: {len(model.loads)}")
    w('"""')
    if problems:
        w("# NOT READY TO RUN - fix these first:")
        for p in problems:
            w(f"#   - {p}")
    w("import json")
    w("from pathlib import Path")
    w("")
    w("import openseespy.opensees as ops")
    w("")
    w("ops.wipe()")
    w("ops.model('basic', '-ndm', 3, '-ndf', 6)")

    w("")
    w("# ---------------------------------------------------------------- nodes")
    for n in sorted(model.nodes.values(), key=lambda n: n.tag):
        w(f"ops.node({n.tag}, {_num(n.x)}, {_num(n.y)}, {_num(n.z)})")

    w("")
    w("# ------------------------------------------------------------- supports")
    w("# fix(node, Ux, Uy, Uz, Rx, Ry, Rz)   1 = restrained")
    for n in sorted(model.nodes.values(), key=lambda n: n.tag):
        if n.is_supported:
            w(f"ops.fix({n.tag}, {', '.join(str(int(f)) for f in n.fixity)})")

    a = model.analysis
    history = a.kind == "Time history"
    modal = a.kind in ("Modal", "Response spectrum")
    if history or modal:
        w("")
        w("# --------------------------------------------------------------- masses")
        w("# mass(node, mX, mY, mZ, 0, 0, 0)" + ("   own mass + |Fz| / g of its loads"
                                                if a.masses_from_loads else ""))
        for tag, m in sorted(model.node_masses().items()):
            w(f"ops.mass({tag}, {_num(m)}, {_num(m)}, {_num(m)}, 0.0, 0.0, 0.0)")

    # One geomTransf per unique (type, orientation) pair.
    transf_tags: Dict[Tuple[str, Vec], int] = {}
    element_transf: Dict[int, int] = {}
    elements = [e for e in sorted(model.elements.values(), key=lambda e: e.tag)
                if _element_is_valid(model, e)]
    for e in elements:
        key = (e.transf, vecxz_for(model, e))
        if key not in transf_tags:
            transf_tags[key] = len(transf_tags) + 1
        element_transf[e.tag] = transf_tags[key]

    w("")
    w("# --------------------------------------------- geometric transformations")
    for (kind, vec), tag in transf_tags.items():
        w(f"ops.geomTransf('{kind}', {tag}, {', '.join(_num(v) for v in vec)})")

    w("")
    w("# ------------------------------------------------------------- sections")
    written_materials = set()
    for s in sorted(model.sections.values(), key=lambda s: s.tag):
        if isinstance(s, FiberSection):
            _fiber_section(w, s)
            continue
        if isinstance(s, ImportedFiberSection):
            _imported_fiber_section(w, s, written_materials)
            continue
        w(f"# {s.tag}: {s.name}")
        w(f"sec{s.tag} = dict(E={_num(s.E)}, G={_num(s.G)}, A={_num(s.A)}, "
          f"J={_num(s.J)}, Iy={_num(s.Iy)}, Iz={_num(s.Iz)})")

    w("")
    w("# ------------------------------------------------------------- elements")
    w("# elasticBeamColumn(tag, iNode, jNode, A, E, G, J, Iy, Iz, transfTag)")
    w("def beam_column(tag, i, j, s, transf):")
    w("    ops.element('elasticBeamColumn', tag, i, j,")
    w("                s['A'], s['E'], s['G'], s['J'], s['Iy'], s['Iz'], transf)")
    w("")
    fiber_types = (FiberSection, ImportedFiberSection)
    if any(isinstance(model.sections[e.section], fiber_types) for e in elements):
        w("# Members with a fiber section are nonlinear:")
        w("# forceBeamColumn / dispBeamColumn(tag, iNode, jNode, transfTag, integrationTag)")
    for e in elements:
        section = model.sections[e.section]
        if isinstance(section, fiber_types):
            kind = getattr(section, "element", "forceBeamColumn")
            w(f"ops.element('{kind}', {e.tag}, {e.node_i}, {e.node_j}, "
              f"{element_transf[e.tag]}, {e.section})")
        else:
            w(f"beam_column({e.tag}, {e.node_i}, {e.node_j}, sec{e.section}, "
              f"{element_transf[e.tag]})")

    loads = [l for l in sorted(model.loads.values(), key=lambda l: l.tag) if l.node in model.nodes]
    w("")
    w("# ---------------------------------------------------------------- loads")
    w("ops.timeSeries('Linear', 1)")
    w("ops.pattern('Plain', 1, 1)")
    w("# load(node, Fx, Fy, Fz, Mx, My, Mz)")
    pushover = a.kind == "Pushover"
    if pushover:
        w("# Pushover: this pattern holds the vertical loads (and moments) only;")
        w("# the horizontal loads give the shape of the push below.")
    if history:
        w("# Time history: the vertical loads (and moments) act during the shaking;")
        w("# horizontal loads are left out, the ground motion moves the structure.")
    for l in loads:
        values = list(l.values)
        if pushover or history:
            values[0] = values[1] = 0.0
            if not any(values):
                continue
        w(f"# load {l.tag}")
        w(f"ops.load({l.node}, {', '.join(_num(v) for v in values)})")

    # member (distributed) loads, in each member's local axes, per unit length
    from ..core.member_loads import member_load_local
    written = {e.tag for e in elements}
    staged = pushover or history
    used_member_loads = {}
    member_loads = [ml for ml in sorted(model.member_loads.values(), key=lambda ml: ml.tag)
                    if ml.member in written
                    and not (staged and ml.direction in ("Global X", "Global Y"))]
    if member_loads:
        w("# eleLoad(-ele, member, -type, -beamUniform, Wy, Wz, Wx): local axes, per unit length")
    for ml in member_loads:
        wy, wz, wx = member_load_local(model, ml)
        total = used_member_loads.setdefault(ml.member, [0.0, 0.0, 0.0])
        for k, v in enumerate((wy, wz, wx)):
            total[k] += v
        w(f"# member load {ml.tag}: w = {_num(ml.w)} along {ml.direction}")
        w(f"ops.eleLoad('-ele', {ml.member}, '-type', '-beamUniform', "
          f"{_num(wy)}, {_num(wz)}, {_num(wx)})")
    skipped = len([ml for ml in model.member_loads.values() if ml.member in written]) - \
        len(member_loads)
    if skipped:
        w(f"# {skipped} horizontal member load(s) left out: the push / ground motion "
          "acts sideways here")
    _result_helpers(w, model)
    w("")
    w("# ------------------------------------------------------------- analysis")
    w("ops.constraints('Transformation')")
    w("ops.numberer('RCM')")
    w("ops.system('BandGeneral')")
    w("ops.test('NormDispIncr', 1.0e-8, 50)")
    w("ops.algorithm('Newton')")
    if history:
        _time_history(w, model)
    elif modal:
        _modal(w, model)
        if a.kind == "Response spectrum":
            _response_spectrum(w, model)
    elif not pushover:
        steps = max(int(a.load_steps), 1)
        w(f"ops.integrator('LoadControl', {_num(1.0 / steps)})")
        w("ops.analysis('Static')")
        w(f"ok = ops.analyze({steps})")
        w("pushover = None")
        w("history = None")
        w("modal = None")
        w("spectrum = None")
    else:
        dof = 1 if a.direction == "X" else 2
        node = control_node(model)
        steps = max(int(a.pushover_steps), 1)
        index = dof - 1
        lateral = [l for l in loads if l.values[index]]
        w("# 1. vertical loads, in 10 steps, then held constant")
        w("ops.integrator('LoadControl', 0.1)")
        w("ops.analysis('Static')")
        w("ok = ops.analyze(10)")
        w("ops.loadConst('-time', 0.0)")
        w("")
        w(f"# 2. push node {node} in {a.direction} to {_num(a.target_displacement)} "
          f"in {steps} steps")
        w("ops.timeSeries('Linear', 2)")
        w("ops.pattern('Plain', 2, 2)")
        if lateral:
            w(f"# in proportion to the {a.direction} loads")
            for l in lateral:
                v = [0.0] * 6
                v[index] = l.values[index]
                w(f"ops.load({l.node}, {', '.join(_num(x) for x in v)})")
        else:
            w("# no horizontal loads in the model: push the control node alone")
            v = [0.0] * 6
            v[index] = 1.0
            w(f"ops.load({node}, {', '.join(_num(x) for x in v)})")
        w(f"control, dof, steps = {node}, {dof}, {steps}")
        w(f"increment = {_num(a.target_displacement / steps)}")
        w("ops.integrator('DisplacementControl', control, dof, increment)")
        w("pushover = {'node': control, 'direction': '" + a.direction + "', "
          "'displacement': [0.0], 'base_shear': [0.0], 'steps_done': 0, 'steps': steps}")
        w("def hard_step():")
        w("    \"\"\"A step that Newton could not solve: other algorithms, then 10 small steps.\"\"\"")
        w("    ok = -1")
        w("    for algorithm in (('ModifiedNewton', '-initial'), ('KrylovNewton',),")
        w("                      ('NewtonLineSearch', 0.8)):")
        w("        ops.algorithm(*algorithm)")
        w("        ok = ops.analyze(1)")
        w("        if ok == 0:")
        w("            break")
        w("    if ok != 0:")
        w("        ops.integrator('DisplacementControl', control, dof, increment / 10)")
        w("        ops.algorithm('KrylovNewton')")
        w("        ok = ops.analyze(10)")
        w("        ops.integrator('DisplacementControl', control, dof, increment)")
        w("    ops.algorithm('Newton')")
        w("    return ok")
        w("")
        w("for step in range(steps if ok == 0 else 0):")
        w("    ok = ops.analyze(1)")
        w("    if ok != 0:")
        w("        ok = hard_step()")
        w("    if ok != 0:")
        w("        print('Pushover stopped at step', step + 1, 'of', steps)")
        w("        break")
        w("    ops.reactions()")
        w("    pushover['displacement'].append(ops.nodeDisp(control, dof))")
        w("    pushover['base_shear'].append(-sum(ops.nodeReaction(t, dof)")
        w("                                       for t in ops.getFixedNodes()))")
        w("    pushover['steps_done'] = step + 1")
        w("history = None")
        w("modal = None")
        w("spectrum = None")

    w("")
    w("# -------------------------------------------------------------- results")
    w("ops.reactions()")
    w("if spectrum:")
    w("    drifts, forces = spectrum['drifts'], spectrum['member_forces']")
    w("    forces_note = 'combined over the modes (no sign)'")
    w("elif history:")
    w("    drifts, forces = history['drift_envelope'], history['peak_forces']")
    w("    forces_note = f\"at the peak response, t = {history['peak_time']:.3f} s\"")
    w("elif modal:")
    w("    drifts = forces = forces_note = None")
    w("else:")
    w("    drifts, forces, forces_note = storey_drifts(), member_forces(), 'final state'")
    w("results = {")
    w("    'ok': ok == 0,")
    w("    # time history: the deformed shape at the largest response")
    w("    'displacements': (history or {}).get('peak_shape') or")
    w("                     (spectrum or {}).get('displacements') or")
    w("                     ({t: u + [0.0, 0.0, 0.0] for t, u in modal['modes'][0]['shape'].items()}")
    w("                      if modal and modal['modes'] else None) or")
    w("                     {str(t): ops.nodeDisp(t) for t in ops.getNodeTags()},")
    w("    'reactions': {str(t): ops.nodeReaction(t) for t in ops.getFixedNodes()},")
    w("    'pushover': pushover,")
    w("    'time_history': history,")
    w("    'modal': modal,")
    w("    'spectrum': spectrum,")
    w("    'drifts': drifts,          # time history: the largest values during the shaking")
    w("    'member_forces': forces,")
    w("    'forces_note': forces_note,")
    w("    'forces_signed': not spectrum,   # combined spectrum values have no sign")
    w("    # member loads (local Wy, Wz, Wx) acting with the forces above, for the diagrams")
    w("    'member_loads': {} if spectrum or modal else "
      + repr({str(k): v for k, v in used_member_loads.items()}) + ",")
    w("}")
    w("out = Path(__file__).with_name(Path(__file__).stem + '_results.json')")
    w("out.write_text(json.dumps(results, indent=2))")
    w("")
    w("max_node = max(results['displacements'],")
    w("               key=lambda t: sum(u * u for u in results['displacements'][t][:3]))")
    w("print('Analysis', 'succeeded' if ok == 0 else 'FAILED')")
    w("print('Largest translation at node', max_node, ':',")
    w("      [round(u, 6) for u in results['displacements'][max_node][:3]])")
    w("if spectrum:")
    w("    print(f\"Response spectrum ({spectrum['combination']}): base shear \"")
    w("          f\"{spectrum['base_shear']:.4g}, displacement of node {spectrum['node']} \"")
    w("          f\"{spectrum['node_displacement']:.4g}\")")
    w("if modal:")
    w("    for m in modal['modes']:")
    w("        print(f\"Mode {m['mode']}: T = {m['period']:.4f} s, mass X/Y/Z/RZ = \"")
    w("              + ' / '.join(f'{100 * r:.1f}%' for r in m['mass_ratio']))")
    w("if history:")
    w("    print('Time history: periods', [round(T, 4) for T in history['periods']],")
    w("          's | peak displacement', round(history['peak_displacement'], 6),")
    w("          'at t =', round(history['peak_time'], 3), 's |',")
    w("          history['steps_done'], 'of', history['steps'], 'steps')")
    w("if pushover:")
    w("    print('Pushover: largest base shear', round(max(pushover['base_shear'], key=abs), 3),")
    w("          'at', pushover['steps_done'], 'of', pushover['steps'], 'steps')")
    w("if drifts:")
    w("    worst = max(drifts, key=lambda d: max(d['ratio_x'], d['ratio_y']))")
    w("    print('Largest storey drift ratio', round(max(worst['ratio_x'], worst['ratio_y']), 6),")
    w("          'at', worst['story'])")
    w("print('Results written to', out)")
    w("")
    return "\n".join(out)
