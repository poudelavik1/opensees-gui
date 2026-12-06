"""Build examples/all_in_one.osg.json: one model that uses every feature of the app.

Run it from the project folder:  python examples/make_all_in_one.py

- Grid lines A-C, 1-2 and three storeys of different heights
- Columns and beams drawn on the grid (the same functions as Draw columns / Draw beams)
- Nonlinear fiber sections: RC columns on the ground storey, steel I beams on the
  first floor; elastic columns, beams and a steel brace above
- Gravity loads, triangular lateral loads in X, member (distributed) loads on the
  upper floors and wind on ground-storey columns, and equipment mass on the roof
- Analysis settings ready for every analysis type (static is selected; switch in
  Analysis > Analysis settings)

Units: kN, m, tonnes, s.
"""

import sys
from pathlib import Path

# works without installing the app: use the project folder this file sits in
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from opensees_gui.core import GridSystem, Model, save_model  # noqa: E402
from opensees_gui.core.drawing import beam_between, column_below
from opensees_gui.core.grid import GridLine, Story

OUT = Path(__file__).with_name("all_in_one.osg.json")


def build() -> Model:
    m = Model()
    m.grid = GridSystem(
        x=[GridLine("A", 0.0), GridLine("B", 6.0), GridLine("C", 12.0)],
        y=[GridLine("1", 0.0), GridLine("2", 5.0)],
        stories=[Story("Base", 0.0), Story("Story1", 4.0), Story("Story2", 7.2),
                 Story("Story3", 10.4)])

    # Sections: two nonlinear fiber sections and three elastic ones
    rc_column = m.add_fiber_section(name="RC column 450", shape="RC rectangle", d=0.45, b=0.45,
                                    cover=0.05, bars=4, bar_area=4.9e-4, fy=4.2e5, fc=3.0e4,
                                    G=1.1e7)
    steel_beam = m.add_fiber_section(name="Steel beam I400", shape="Steel I", d=0.40, b=0.20,
                                     tf=0.015, tw=0.010, fy=3.45e5)
    concrete_e = 2.7e7
    column = m.add_section(name="Column 450 (cracked)", E=concrete_e, G=concrete_e / 2.4,
                           A=0.2025, Iy=0.7 * 0.45 ** 4 / 12, Iz=0.7 * 0.45 ** 4 / 12,
                           J=0.0058)
    beam = m.add_section(name="Beam 300x550 (cracked)", E=concrete_e, G=concrete_e / 2.4,
                         A=0.165, Iy=0.35 * 0.55 * 0.3 ** 3 / 12, Iz=0.35 * 0.3 * 0.55 ** 3 / 12,
                         J=0.0029)
    brace = m.add_section(name="Brace tube 150x8", E=2.0e8, G=7.7e7, A=4.5e-3, Iy=1.5e-5,
                          Iz=1.5e-5, J=2.4e-5)

    xs = [g.ordinate for g in m.grid.x]
    ys = [g.ordinate for g in m.grid.y]
    levels = [s.elevation for s in m.grid.stories]

    # Columns: drawn down from each storey (Draw columns)
    for k, z in enumerate(levels[1:], start=1):
        for x in xs:
            for y in ys:
                column_below(m, x, y, z, rc_column.tag if k == 1 else column.tag)

    # Beams: along X and along Y on every floor (Draw beams)
    for k, z in enumerate(levels[1:], start=1):
        section = steel_beam.tag if k == 1 else beam.tag
        for y in ys:
            for x0, x1 in zip(xs, xs[1:]):
                beam_between(m, (x0, y, z), (x1, y, z), section)
        for x in xs:
            beam_between(m, (x, ys[0], z), (x, ys[1], z), section)

    # A steel brace in bay A-B of grid line 1, storey 2
    beam_between(m, (xs[0], ys[0], levels[1]), (xs[1], ys[0], levels[2]), brace.tag)

    # Gravity: edge nodes carry less than the middle line (B)
    for k, z in enumerate(levels[1:], start=1):
        roof = k == len(levels) - 1
        for x in xs:
            for y in ys:
                node = m.find_node(x, y, z)
                fz = -(60.0 if x != xs[1] else 110.0) * (0.8 if roof else 1.0)
                m.add_load(node.tag, Fz=fz)
    # Lateral loads in X, growing with height (triangular), shared by the floor nodes
    total = {1: 30.0, 2: 54.0, 3: 78.0}
    for k, z in enumerate(levels[1:], start=1):
        floor = [m.find_node(x, y, z) for x in xs for y in ys]
        for node in floor:
            m.add_load(node.tag, Fx=total[k] / len(floor))

    # Member loads: floor load along the beams of Story2 and the roof (12 kN/m down),
    # and wind on the ground-storey columns of grid line 1 (2 kN/m in Y)
    for e in list(m.elements.values()):
        zi, zj = m.nodes[e.node_i].z, m.nodes[e.node_j].z
        if zi == zj and zi in levels[2:]:
            m.add_member_load(e.tag, "Global Z", -12.0)
        if zi != zj and max(zi, zj) == levels[1] and m.nodes[e.node_i].y == ys[0] \
                and m.nodes[e.node_i].x == m.nodes[e.node_j].x:
            m.add_member_load(e.tag, "Global Y", 2.0)

    # Equipment on the roof: extra mass (for modal, time history, response spectrum)
    m.find_node(xs[1], ys[0], levels[3]).mass = 5.0

    # Analysis settings for every type; Static is selected
    a = m.analysis
    a.kind, a.load_steps = "Static", 10
    # pushover to 0.09 m: past the peak (about 0.07 m) as the RC ground storey softens.
    # Further on, concrete crushing makes the solution sensitive to the step size.
    a.direction, a.target_displacement, a.pushover_steps = "X", 0.09, 60
    a.damping, a.duration, a.n_modes = 0.05, 10.0, 12
    a.sds, a.sd1, a.tl, a.combination = 0.8, 0.4, 6.0, "CQC"
    return m


if __name__ == "__main__":
    model = build()
    problems = model.validate()
    if problems:
        raise SystemExit("Problems:\n- " + "\n- ".join(problems))
    save_model(model, OUT)
    print(f"Wrote {OUT}: {len(model.nodes)} nodes, {len(model.elements)} members, "
          f"{len(model.sections)} sections, {len(model.loads)} loads")
