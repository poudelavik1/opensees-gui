# OpenSees GUI

An open-source desktop application for building 3D structural models visually and
turning them into ready-to-run [OpenSeesPy](https://openseespydoc.readthedocs.io/) scripts.

**Draw → assign properties → export `model.py` → run → see the deformed shape.**

> Status: early skeleton (v0.1). Elastic 3D frames with nodal loads and linear static analysis.

## Features

- 3D viewport (PyVista/VTK): rotate, zoom, click nodes to select them
- Model tree and property panel for nodes, sections, elements and loads
- Supports (6 DOF fixity), elastic beam-column sections, nodal forces and moments
- "Generate 3D frame" for regular multi-storey buildings
- Model check (missing supports, zero-length or unconnected members, ...)
- **Live code panel**: the OpenSeesPy script updates as you build. Changed lines
  flash green, and selecting an item highlights its lines
- Export a clean, commented OpenSeesPy script that runs on its own
- Run the analysis from the GUI and view the deformed shape
- Projects saved as readable JSON (`*.osg.json`)

## Installation

Requires Python 3.10 or newer.

```bash
git clone <your-repo-url> opensees-gui
cd opensees-gui
python -m pip install -e .[dev]
```

## Usage

```bash
python -m opensees_gui                       # start the app
python -m opensees_gui examples/three_story_frame.osg.json
```

Quick start: **Model → Generate 3D frame**, then **Analysis → Run** (F5), then
**File → Export OpenSeesPy script** (Ctrl+E).

Building a model by hand: **Add node** (N), **Add section**, **Add element** (E),
**Add load** (L).

Importing an ETABS model:

- In ETABS: **File → Export → ETABS .e2k Text File**. Here: **File → Import ETABS
  model (.e2k)**, then tick the load patterns to include. Try it with
  `examples/etabs_frame.e2k`.
- Imported: stories, grids, materials, frame sections (rectangular, circular,
  I/wide flange, box/tube, pipe, general, with A/I/J modifiers), beams, columns,
  braces, restraints, point loads, uniform and point frame loads (lumped to the
  member ends) and self-weight. Units are converted to kN and m.
- Not imported yet, and listed in the Output panel: walls and slabs, area loads,
  rigid diaphragms, end releases, insertion points, springs, masses and load
  combinations. Check the imported model against ETABS before relying on it.

Drawing on a grid (like ETABS):

- **Model → Grid data** (Ctrl+G) sets the X grid lines (A, B, C...), Y grid lines
  (1, 2, 3...) and stories. Fill them with uniform spacing, then edit any cell.
- **Draw nodes on grid** (D) shows the grid intersections as green points. Click one
  to add a node there. Nodes on the Base story get fixed supports.
- Use the **Story** box to work on one floor at a time (best in the **XY** plan view),
  or **Nodes at all grid points** to fill the chosen story (or every story) at once.

Selecting and assigning properties:

- **Click** a member or node in the 3D view (or an item in the Model tree) to select it.
  Dragging still rotates the view.
- **Ctrl+click** adds or removes items from the selection; click empty space or press
  **Esc** to clear it. The **Select** menu selects all members, nodes or loads.
- Change values in **Properties** and press **Apply**. With several items selected,
  only the fields you change are applied, to all of them. For example, select
  members, pick a different section, Apply.
- Select two nodes, then **Add element** to connect them. Select nodes, then
  **Add load** to load each of them.

### Dev mode (for working on the GUI's own code)

```bash
python -m opensees_gui.dev examples/three_story_frame.osg.json
```

The app restarts automatically every time you save a `.py` file in `opensees_gui/`,
so your change appears within a second. If the app crashes, the error is printed
and dev mode waits for your fix. Close the window or press Ctrl+C to stop.
Restarting discards unsaved model edits, so pass a project file to reopen it each time.

### Conventions

- Z is vertical. Use one consistent unit system (defaults assume kN and m).
- Element orientation is chosen automatically:
  - Beams and braces: local y is vertical, so **Iz resists gravity bending**.
  - Columns: local z = global X, so **Iy resists lateral load in X** and Iz resists lateral load in Y.

## Project layout

```
opensees_gui/
├── core/       model data, JSON save/load, frame generator (no GUI code)
├── codegen/    Model -> OpenSeesPy script
├── gui/        PySide6 windows, 3D viewport, property panel, dialogs
└── runner.py   runs a generated script in a separate process
examples/       sample projects
tests/          pytest suite; checks generated scripts against hand calculations
```

## Running the tests

```bash
python -m pytest
```

## Roadmap

- [ ] Draw elements by clicking two nodes in the viewport; snapping grid
- [ ] Nodal masses and modal (eigen) analysis
- [ ] Distributed (element) loads and load combinations
- [ ] Nonlinear materials (Steel01/02, Concrete01/02) and fiber sections
- [ ] Rigid diaphragms
- [ ] Pushover and time-history analysis
- [ ] Results: force diagrams, reactions table, mode shapes
- [ ] Shell elements for slabs and walls
- [ ] Windows/Mac/Linux installers

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE). This covers the GUI's source code only.
OpenSees and OpenSeesPy are separate software, installed separately, and
distributed under their own license by the Regents of the University of California.
