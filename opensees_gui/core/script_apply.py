"""Apply an edited OpenSeesPy script back to the model (the code panel's Done button).

Three-way comparison: the script the app generates for the current model (baseline)
and the edited script are both read with the OpenSeesPy importer, and only the
differences between the two are applied to the current model. So:

- an unedited script gives back exactly the same model, even though scripts leave
  things out (e.g. horizontal loads in a pushover's gravity stage, names, the grid);
- an edit changes just what was edited: a node's position or supports, a member's
  nodes, section or transformation, a section's values, the loads on a node or a
  member, a mass; added and removed nodes, members and loads come across too.
"""

import copy
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import List, Tuple

import numpy as np

from .member_loads import member_load_global
from .model import Model
from .opensees_import import import_opensees_script


def _read(text: str) -> Tuple[Model, List[str]]:
    with tempfile.TemporaryDirectory(prefix="opensees_gui_apply_") as tmp:
        path = Path(tmp) / "script.py"
        path.write_text(text, encoding="utf-8")
        return import_opensees_script(path)


def _same(a, b, tol=1e-9) -> bool:
    a, b = np.asarray(a, float), np.asarray(b, float)
    if a.shape != b.shape:
        return False
    return bool(np.allclose(a, b, rtol=tol, atol=tol * max(1.0, float(np.abs(b).max(initial=0)))))


def _content(section) -> str:
    """A section's content without its tag and name (names are not in scripts)."""
    d = asdict(section)
    d.pop("tag", None)
    d.pop("name", None)
    return type(section).__name__ + repr(sorted(d.items()))


def _load_totals(model):
    out = {}
    for l in model.loads.values():
        out[l.node] = out.get(l.node, np.zeros(6)) + np.array(l.values, float)
    return out


def _member_totals(model):
    out = {}
    for ml in model.member_loads.values():
        if ml.member in model.elements:
            out[ml.member] = out.get(ml.member, np.zeros(3)) + member_load_global(model, ml)
    return out


def apply_script(text: str, current: Model) -> Tuple[Model, List[str]]:
    """The current model with the edits made in the script. Raises ValueError when the
    script has no members the app can read."""
    from ..codegen import generate_script          # codegen imports core
    edited, report = _read(text)
    if not edited.elements:
        raise ValueError("The script defines no members this app can read.\n\n"
                         + "\n".join(report))
    baseline, _ = _read(generate_script(current, strict=False))
    new = copy.deepcopy(current)
    changes = []

    # ---- nodes: position and supports
    for tag in sorted(set(edited.nodes) | set(baseline.nodes)):
        e, b = edited.nodes.get(tag), baseline.nodes.get(tag)
        if e is None:
            new.remove_node(tag)
            changes.append(f"node {tag} removed")
        elif b is None:
            new.add_node(e.x, e.y, e.z, e.fixity, tag=tag)
            changes.append(f"node {tag} added")
        elif not (_same(e.coords, b.coords) and e.fixity == b.fixity):
            n = new.nodes[tag]
            n.x, n.y, n.z, n.fixity = e.x, e.y, e.z, e.fixity
            changes.append(f"node {tag}")

    # ---- sections: what each baseline section is in the current model
    to_current = {}
    for tag, be in baseline.elements.items():
        if tag in current.elements:
            to_current.setdefault(baseline.sections[be.section].__class__.__name__ +
                                  _content(baseline.sections[be.section]),
                                  current.elements[tag].section)
    added_sections = {}

    def section_for(edited_section):
        key = edited_section.__class__.__name__ + _content(edited_section)
        if key in to_current:
            return to_current[key]
        if key not in added_sections:                     # a new or edited section
            s = copy.deepcopy(edited_section)
            s.tag = new._next_tag(new.sections)
            new.sections[s.tag] = s
            added_sections[key] = s.tag
            changes.append(f"section {s.tag} ({s.name})")
        return added_sections[key]

    # ---- members
    for tag in sorted(set(edited.elements) | set(baseline.elements)):
        e, b = edited.elements.get(tag), baseline.elements.get(tag)
        if e is None:
            if tag in new.elements:
                new.remove_element(tag)
                changes.append(f"member {tag} removed")
            continue
        es = edited.sections[e.section]
        same = (b is not None and (e.node_i, e.node_j, e.transf) == (b.node_i, b.node_j, b.transf)
                and _content(es) == _content(baseline.sections[b.section]))
        if same:
            continue
        section = section_for(es)
        if tag in new.elements:
            m = new.elements[tag]
            m.node_i, m.node_j, m.section, m.transf = e.node_i, e.node_j, section, e.transf
            changes.append(f"member {tag}")
        else:
            new.add_element(e.node_i, e.node_j, section, e.transf, tag=tag)
            changes.append(f"member {tag} added")
    # sections no member uses any more (replaced by an edit) are left in the model

    # ---- nodal loads: per node, by their total
    et, bt = _load_totals(edited), _load_totals(baseline)
    for node in sorted(set(et) | set(bt)):
        if node in et and node in bt and _same(et[node], bt[node]):
            continue
        for ltag in [t for t, l in new.loads.items() if l.node == node]:
            del new.loads[ltag]
        if node in et and node in new.nodes and np.abs(et[node]).max() > 0:
            new.add_load(node, **dict(zip(("Fx", "Fy", "Fz", "Mx", "My", "Mz"), et[node])))
        changes.append(f"loads on node {node}")

    # ---- member loads: per member, by their total (as global vectors)
    em, bm = _member_totals(edited), _member_totals(baseline)
    for member in sorted(set(em) | set(bm)):
        if member in em and member in bm and _same(em[member], bm[member]):
            continue
        for ltag in [t for t, l in new.member_loads.items() if l.member == member]:
            del new.member_loads[ltag]
        if member in em and member in new.elements:
            for k, axis in enumerate("XYZ"):
                if abs(em[member][k]) > 1e-12 * max(np.abs(em[member]).max(), 1e-300):
                    new.add_member_load(member, f"Global {axis}", em[member][k])
        changes.append(f"member loads on member {member}")

    # ---- masses: a script's masses include the ones from loads, so an edit there
    # replaces all masses (and "masses from loads" is switched off)
    edited_mass = {t: n.mass for t, n in edited.nodes.items() if n.mass}
    baseline_mass = {t: n.mass for t, n in baseline.nodes.items() if n.mass}
    if set(edited_mass) != set(baseline_mass) or not _same(
            [edited_mass[t] for t in sorted(edited_mass)],
            [baseline_mass[t] for t in sorted(baseline_mass)]):
        for t, n in new.nodes.items():
            n.mass = edited_mass.get(t, 0.0)
        new.analysis.masses_from_loads = False
        changes.append("masses (now set per node; 'masses from loads' switched off)")

    # members and loads must refer to things that exist
    problems = new.validate()
    if any("missing" in p for p in problems):
        raise ValueError("After the edit the model refers to missing items:\n- "
                         + "\n- ".join(p for p in problems if "missing" in p))
    report.append("Changed: " + ("; ".join(changes) if changes else "nothing") + ".")
    return new, report
