# OpenSees GUI

An open-source desktop application for building 3D structural models visually and
turning them into ready-to-run [OpenSeesPy](https://openseespydoc.readthedocs.io/) scripts.

**Draw → assign properties → see the Python code write itself → run → see the deformed shape.**

> **Status: early development (v0.1).** 3D frames with elastic or nonlinear (fiber)
> members, nodal loads, static, pushover, time-history, modal and response spectrum
> analysis work today. There is a lot still to build, and
> **everyone is welcome to contribute**: see [Contributing](#contributing).

## Why

[OpenSees](https://opensees.berkeley.edu/) is a powerful, free structural analysis
engine, but models are written as scripts. This project gives it a visual front end:
you build the model on screen, and the app writes a clean, commented OpenSeesPy script
that you can read, learn from, edit and run anywhere. The script is the output, so
nothing is hidden or locked in.

## Features

**Modelling**
- 3D viewport: rotate, pan, zoom; click members, nodes and load arrows to select them
- Grid lines and stories, as in structural analysis software: X grid lines (A, B, C...),
  Y grid lines (1, 2, 3...), edited in a **Grid data** table
- **Draw beams** and **Draw columns** by clicking grid points, and **Draw nodes** on the grid
- **Generate 3D frame** for regular multi-storey buildings in one step
- Supports (6-DOF fixity), elastic sections, nodal forces and moments
- **Member (distributed) loads**: uniform loads along members, in a global direction
  (floor load, wind) or along the member's local axes
- **Nonlinear fiber sections**: steel I-shapes (Steel02) and reinforced-concrete
  rectangles (Concrete01 + Steel02 bars), for members that can yield
- Select many items at once and assign properties to all of them
- **Undo / redo** every change (Ctrl+Z, Ctrl+Y)
- Model check: missing supports, zero-length or unconnected members, and more

**Import**
- **`.e2k` models** (text export of structural analysis software): stories, grids, materials, frame
  sections, beams, columns, braces, supports, loads and self-weight
- **OpenSeesPy scripts** (`.py`): 3D and 2D frames with elastic **and fiber (nonlinear)**
  members, any uniaxial materials, masses and loads

**Code and analysis**
- **Live code panel**: the OpenSeesPy script updates as you build. Changed lines
  flash green, and selecting an item highlights its lines
- **Edit the script in the app**: Edit, then **Done** applies your edits to the model
  (undoable), **Cancel** throws them away, **Execute** runs the script as written
- Export a standalone OpenSeesPy script (Ctrl+E)
- Run the analysis from the app (F5) and view the deformed shape
- **Pushover analysis**: vertical loads first, then a control node is pushed sideways;
  the base shear against displacement curve is shown and can be saved as CSV
- **Time-history analysis**: a ground acceleration record (plain text or PEER `.AT2`)
  shakes the structure in X or Y with Rayleigh damping; displacement and base shear
  against time are plotted, with the periods and peak values
- **Modal analysis**: periods, mode shapes (shown and animated in the 3D view) and the
  share of the mass each mode moves in X, Y, Z and in twisting about Z
- **Live mode shape viewer**: animated mode shapes in their own window, re-analysed in
  the background every time you change the model, with an optional soothing sound
- **Response spectrum analysis**: a design spectrum (SDS, SD1, TL) or a spectrum file;
  modal responses combined by CQC or SRSS; base shear and displacements
- **Member force diagrams** (N, Vy, Vz, T, My, Mz) drawn on the 3D model, and **storey
  drifts** (table and chart), for static, pushover, time-history and response spectrum
  analysis
- Results verified against hand formulas, equilibrium and an independent time
  integration (see [How the results are checked](#how-the-results-are-checked))

**Viewing**
- **Two views** side by side, as in structural analysis software: a plan view and a 3D view (Ctrl+2)
- **Plan** views of one story and **Elevation** views of one grid line, with small
  arrows (and Page Up / Page Down) to step between stories and grid lines
- Grid options: grid lines, a 3D grid box, or a single XY / YZ / ZX plane
- Straight-on **XY, YZ, ZX** views and the **3D** view; 2D views pan instead of rotating
- Lock mouse rotation: free, Z up (turntable), or about X, Y or Z only
- Toolbar icons next to every dropdown, kept in sync
- Smooth on large models: node numbers are hidden while you rotate, pan or zoom and come
  back when you stop; load arrows are drawn in one batch; selecting only redraws the
  highlight. Above 300 nodes in a view the numbers are left out (use a Plan or
  Elevation view to see them)

**Files**
- Projects saved as readable JSON (`*.osg.json`)
- Closing (or opening another model) with unsaved changes asks Save / Don't save / Cancel

## Installation

Requires Python 3.10 or newer.

```bash
git clone https://github.com/poudelavik1/opensees-gui.git
cd opensees-gui
python -m pip install -e .[dev]
```

This installs PySide6 (Qt), PyVista (VTK) and OpenSeesPy.

## Usage

```bash
python -m opensees_gui                                     # start with an empty model
python -m opensees_gui examples/three_story_frame.osg.json # open a sample project
```

On Windows, no console window stays open next to the app: you can also double-click
`start_opensees_gui.pyw` in the project folder, or run `opensees-gui` after installing.
Analyses and script imports run in a separate Python process in the background,
without a window of their own.

**Quick start:** **Model → Generate 3D frame**, then **Analysis → Run** (F5), then
**File → Export OpenSeesPy script** (Ctrl+E). To see everything at once, open the
[all-in-one example](#all-in-one-example).

### All-in-one example

`examples/all_in_one.osg.json` uses every feature in one model (built by
`examples/make_all_in_one.py`, which shows how to script the app in Python):

- grid lines A–C, 1–2 and three storeys of different heights (4.0, 3.2, 3.2 m)
- columns and beams drawn on the grid, plus a steel brace
- **nonlinear fiber sections**: RC columns on the ground storey, steel I beams on the
  first floor; elastic (cracked) concrete columns and beams above
- gravity loads, triangular lateral loads in X, **member loads** (12 kN/m floor load on
  the upper floors, 2 kN/m wind on ground-storey columns), and 5 t of equipment mass on
  the roof
- analysis settings for every analysis type

Try it:

```bash
python -m opensees_gui examples/all_in_one.osg.json
```

1. **Run** (F5): static analysis. Set **Show:** to *Bending moment My* for the diagrams,
   and open **Storey drifts**.
2. **Analysis settings → Pushover**, Run: the curve rises, peaks at about 870 kN near
   0.07 m and starts to soften as the RC ground storey yields; the drifts show the
   ground storey taking most of the movement.
3. **Time history**, **Modal** (12 modes, click a mode and tick Animate) and
   **Response spectrum**: each runs in a second or two.
4. Switch on **2 views** and step through the **Plan** and **Elevation** views.

The test suite runs every analysis type on this example (`tests/test_all_in_one.py`).

### Drawing on a grid: nodes, beams and columns

- **Model → Grid data** (Ctrl+G) sets the X grid lines, Y grid lines and stories.
  Fill them with uniform spacing, then edit any cell.
- **Draw nodes on grid** (D) shows the grid intersections as green points. Click one
  to add a node there. Nodes on the Base story get fixed supports.
- Use the **Story** box to work on one floor at a time (best in the **XY** plan view),
  or **Nodes at all grid points** to fill the chosen story (or every story) at once.
- **Draw columns** (C): click a point on a story and a column is drawn from there down
  to the story below. Nodes are made as needed; a node on the Base story gets a fixed
  support.
- **Draw beams** (B): click the start point, then each next point; every click adds a
  beam from the previous point, so a whole floor can be drawn in one go. The start point
  is marked in orange. **Esc** (or a click on empty space) finishes the line; Esc again
  leaves the tool.
- Click grid points or existing nodes. Work in a **Plan** view to draw one floor at a
  time, or in an **Elevation** for a frame line.
- The **Section** box chooses the section for new members. **Auto** uses a section named
  like *Beam* / *Column* and creates one if there is none.
- You can also select two nodes and use **Add element** (E).

### Building a model by hand

**Add node** (N), **Add section**, **Add element** (E), **Add load** (L).
Select two nodes before **Add element** to connect them; select nodes before
**Add load** to load each of them.

### Member loads (distributed loads on beams)

Select members (click them, or **Select → All members**), then **Model → Add member
load** (Shift+L; also on the toolbar): each gets a uniform load of 10 per unit length
downwards. In **Properties** set:

- **w**: the load per unit length of the member (kN/m with the default units)
- **direction**: *Global Z* (w < 0 pulls down: floor and self-weight), *Global X* or
  *Global Y* (wind, earth pressure), or along the member's own axes *Local y*, *Local z*,
  *Local x* (see Conventions). A Global Z load on a sloping member is per metre of the
  member's length.

The loads are drawn as purple arrows along the members (click them to select; orange
when selected) and listed under **Member loads** in the Model tree. They become
`eleLoad -beamUniform` commands in the script (converted to the member's local axes),
so the analysis is exact, not lumped at the nodes. Shear and moment diagrams follow:
shear varies linearly and moments are curved along loaded members. "Masses from loads"
counts member loads too (half of each member's load at each end). In pushover and
time-history analysis, horizontal (Global X / Y) member loads are left out of the
gravity stage, like horizontal point loads.

### Editing the script in the app

The **OpenSeesPy code (live)** panel has four buttons:

- **Edit**: the script becomes editable (cream background). Live updates pause, so your
  typing is not overwritten when the model changes.
- **Done**: applies the edited script to the model. Only what you changed is taken
  over: node positions and supports, members (nodes, section, transformation), section
  values, the loads on a node or a member, masses; added and removed nodes, members and
  loads too. Everything else (section names, fiber shapes, member load directions, the
  grid, analysis settings) stays, so Done on an unedited script changes nothing. It is
  one undo step: **Ctrl+Z** goes back. If the script cannot be read, the model is left
  unchanged and you stay in editing.
- **Cancel**: throws the edits away and shows the live script again.
- **Execute**: runs the script exactly as it is in the panel, edited or not, and shows
  its output and results like Run (the deformed shape, diagrams, drifts and result
  windows). Executing an edited script does not change the model until you press Done.

How Done works: the script the app would write for the current model and your edited
script are both read with the OpenSeesPy importer, and only their differences are
applied. Scripts leave some things out on purpose (for example horizontal loads in a
pushover's gravity stage); those are kept as they are.

### Undo and redo

**Edit → Undo** (Ctrl+Z) reverses the last change: adding or deleting items, Properties,
grid data, drawing nodes, loads. **Edit → Redo** (Ctrl+Y or Ctrl+Shift+Z) brings it back.
Undoing back to the saved state clears the unsaved-changes mark. New, Open, Generate
frame and imports start a fresh history.

### Selecting and assigning properties

- **Click** a member, node or load arrow in the 3D view (or an item in the Model tree)
  to select it. Dragging still rotates the view.
- **Ctrl+click** adds or removes items; click empty space or press **Esc** to clear.
- The **Select** menu selects all members, nodes or loads, or only the loads on one
  node (**Loads on one node...**) or on the selected nodes (Ctrl+L).
- Change values in **Properties** and press **Apply**. With several items selected,
  only the fields you change are applied, to all of them.

### Importing an `.e2k` model

- Export the model from your structural analysis software as an `.e2k` text file. Here:
  **File → Import .e2k model**, then tick the load patterns to include. Try it with
  `examples/sample_frame.e2k`.
- Imported: stories, grids, materials, frame sections (rectangular, circular,
  I/wide flange, box/tube, pipe, general, with A/I/J modifiers), beams, columns,
  braces, restraints, point loads, uniform frame loads (as member loads), point loads
  on frames (lumped to the member ends) and self-weight. Units are converted to kN and m.
- Not imported yet, and listed in the Output panel: walls and slabs, area loads,
  rigid diaphragms, end releases, insertion points, springs, masses and load
  combinations. **Check the imported model against the original before relying on it.**

### Nonlinear analysis: fiber sections and pushover

1. **Model → Add fiber section (nonlinear)** and pick **Steel I** or **RC rectangle**.
   Set its sizes and materials in **Properties**: depth `d`, width `b`, flange and web
   thickness `tf`, `tw` (steel), cover, bars and bar area (RC), steel `E`, `fy` and
   strain-hardening ratio, concrete `fc`. Units follow the model (kN, m, kN/m²).
2. Assign it to members: select them (e.g. **Select → All members**), pick the section in
   Properties, **Apply**. These members become `forceBeamColumn` elements with fibers.
3. **Analysis → Analysis settings**:
   - **Static**: all loads in a number of load steps (Newton). Use more steps when
     members may yield.
   - **Pushover**: the vertical loads are applied and held, then the control node
     (default: the highest node) is pushed in X or Y to the target displacement, in
     proportion to the horizontal loads in that direction.
4. **Analysis → Run** (F5). The pushover curve (base shear against the control node's
   displacement) opens in its own window, also when the push stopped early, and can be
   saved as CSV. The 3D view shows the deformed shape at the end.

The depth `d` lies along the member's local y axis, so the strong axis takes gravity
bending in beams and sway in Y in columns (as `Iz` does for elastic sections). Tests
check the fiber members against `PL³/3EI` and the pushover plateau against the plastic
moment `fy·Z/L`.

### Time-history analysis

1. Give the structure mass. By default each loaded node gets mass |Fz| / g from its
   vertical loads; nodes can also have their own `mass` (Properties).
2. **Analysis → Analysis settings → Time history**:
   - **Ground motion**: a record file (numbers in a text file, or a PEER `.AT2` file),
     or the built-in **Sample** record (synthetic, not a real earthquake: 20 s,
     peak 0.3 g). The time step is read from the file or entered.
   - **Scale factor** turns the record into model units (9.81 turns g into m/s²).
   - Direction X or Y, damping (% of critical, applied to the first two modes as
     Rayleigh damping), analysis time step and duration, and the response node.
3. **Analysis → Run** (F5). The vertical loads act first, then the ground shakes
   (Newmark average acceleration). A window shows the response node's displacement
   (relative to the ground) and the base shear against time, the periods, and the
   peaks; it can be saved as CSV. The 3D view shows the deformed shape at the peak.

Members with fiber sections respond nonlinearly in time history too.

### Modal analysis

1. Give the structure mass, as for time history (own node masses, and/or |Fz| / g from
   the vertical loads).
2. **Analysis → Analysis settings → Modal**, and set the number of modes.
3. **Analysis → Run** (F5). A table lists each mode's period and frequency and the
   **effective modal mass** in X, Y, Z and in rotation about Z (twisting, about the
   centre of mass), with running totals. Each mode's main direction is highlighted;
   codes often ask for modes that together move 90% of the mass.
4. Click a mode to draw its shape in the 3D view; tick **Animate** to see it swing.
   **Save as CSV** exports the table.

A model has only as many modes as it has mass directions (X, Y and Z at each node with
mass); asking for more gives those, with a note in the script.

### Live mode shape viewer

**Analysis → Mode shape viewer (live)** (Ctrl+Shift+M, also on the toolbar) opens a
window with the modes listed (period and main direction) and the chosen mode animated
in its own 3D view. Controls: Play / Pause, previous / next mode, amplitude, speed,
the undeformed shape, and the number of modes.

**Soothing sound** (off by default, with a volume slider) plays a soft tone while the
mode swings: each mode has its own note from a pentatonic scale (mode 1 lowest, so
stepping through the modes plays a gentle melody), sounded as a chord that swells with
the swing. It stops when you pause, hide or close the viewer.

With **Live** on, every change to the model (a section, a member, a mass, undo...)
starts a new modal analysis in the background half a second after you stop editing;
the app stays responsive and the animation switches to the new modes when they are
ready, so you can see straight away how an edit changes the periods and shapes.

### How the results are checked

The test suite (`python -m pytest`) checks the analysis results with methods that do
not depend on the app's own code:

| Analysis | Check |
|---|---|
| Static, elastic | Cantilevers against PL³/3EI and PL/EA; a portal frame against P·h³/(24EI); all reactions balance all loads (forces and moments) |
| Static, P-Delta | Moments balance in the deflected shape, as P-Delta requires |
| Fiber members | Elastic range against PL³/3EI; steel pushover levels off at the plastic moment fy·Z/L; RC column reaches its bending capacity |
| Pushover | Base shear equals the sum of the support reactions; gravity still carried |
| Time history | Period against 2π√(m/k); sudden ground acceleration gives exactly 2× the static displacement (and 1.855× with 5% damping); the whole response to the sample record matches a separate single-degree-of-freedom Newmark solution step by step |
| Modal | Two-storey shear building against the hand formulas (periods, mass share ½ + 1/√5, golden-ratio mode shape); a two-mass cantilever against a separate numpy eigen solution; a 3D building against OpenSees' own `modalProperties`; all modes add up to 100% of the mass; mode shapes are mass-orthogonal; the first period agrees with Rayleigh's method from a static run |
| Response spectrum | One mass: u = Sa/ω² and V = m·Sa; two masses against a separate numpy calculation with SRSS and CQC; every mode of a 3D building against OpenSees' own `responseSpectrumAnalysis`; a spectrum built from the sample record (by a separate solver) reproduces the time-history peak; doubling the spectrum doubles the results; a spectrum file equals the design spectrum it samples; X and Y pick up their own modes |
| Forces and drifts | Cantilever base moment P·L and constant shear; simply supported beam P·L/4 at midspan; every diagram obeys dM/dx = V; a portal with a rigid beam has column moments P·h/4 and shears P/2; a two-storey shear building's drifts equal storey shear / storey stiffness; the time-history drift envelope equals the peak and the base moment equals k·u·L; response spectrum drifts and column moments equal a separate numpy CQC calculation |
| Member loads | Simply supported beam 5wL⁴/384EI and wL²/8; fixed-fixed wL⁴/384EI, wL²/12 and wL²/24; cantilever wL⁴/8EI, wL²/2, wL; a sloping member's reactions equal w × its length; a column under wind gives wH and wH²/2; on a 3D frame with member loads in every direction, every diagram curve ends exactly at the member's end force and all loads balance the reactions; a local load equals its global equivalent; a fiber beam matches 5wL⁴/384EI; an imported `eleLoad` gives the same results as the original script |
| Script editing (Done) | For all five analysis types on the all-in-one example, Done on the unedited script gives back exactly the same model; editing one load, a section value or adding a member changes only that; a script without members is refused |
| Every analysis type | Exported scripts run on their own with plain `python`, and read back with the OpenSeesPy importer |
| Fiber import | A 3D RC column with every kind of fiber command, Concrete02 / Steel02 / MinMax, `-torsion`, local axes turned 30° and biaxial loads, analysed by the app after import, equals running the original script in OpenSees (to 6 digits, deep in the nonlinear range); a 2D steel portal in the old argument style likewise; periods from imported masses equal the original's; every analysis type exported, re-imported and run again gives identical results |
| Live mode viewer | The background run gives exactly the regular modal results; doubling a column's stiffness shortens the period by exactly √2 when the viewer updates itself; undo brings the period back; after several quick edits the last one is shown |
| Imports | An `.e2k` model exported to a script and imported back gives identical results; a 2D script matches running it in OpenSees directly |

### Response spectrum analysis

1. Give the structure mass (as for modal analysis).
2. **Analysis → Analysis settings → Response spectrum**:
   - **Spectrum**: the **Design** spectrum, set by SDS (plateau, g), SD1 (at 1 s, g) and
     TL (long period, s): it rises from 0.4·SDS at T = 0 to SDS at T0 = 0.2·SD1/SDS,
     stays at SDS up to Ts = SD1/SDS, then falls as SD1/T, and as SD1·TL/T² after TL.
     Or **Browse** for a file of (period, Sa) pairs, interpolated linearly.
   - **Scale factor** turns the spectrum into model units (9.81 turns g into m/s²);
     divide it by a behaviour / response modification factor if you use one.
   - Direction X or Y, **CQC** or **SRSS** combination, damping for CQC, number of modes,
     and the node whose displacement is reported.
3. **Analysis → Run** (F5). Each mode responds with its participation × shape ×
   Sa(T)/ω²; the modes are combined. A window shows the spectrum with every mode marked
   on it, a table per mode (period, Sa, mass share, base shear, displacement) and the
   combined base shear and displacement; it can be saved as CSV. The 3D view shows the
   combined displacements. Combined values have no sign.

### Member forces and storey drifts

After a static, pushover, time-history or response spectrum run:

- **Show:** (main toolbar) switches the 3D view from the deformed shape to a force
  diagram: axial force N, shears Vy and Vz, torsion T, bending moments My and Mz. Each
  diagram is drawn along the member, sideways in the plane it acts in, blue for positive
  and red for negative (tension and sagging positive), with the largest values labelled.
  Internal forces follow from the members' end forces: with nodal loads only, shear and
  axial force are constant along a member and moments vary linearly.
- **Analysis → Storey drifts** (toolbar: *Storey drifts*): for each storey, the largest
  difference in movement in X and Y between a node and the node directly below it, and
  the drift ratio (drift / storey height, also shown as 1/n), as a table and a bar chart,
  with CSV export. The largest ratio is named in the Output panel after every run.

Which state they describe: static and pushover show the final state. Time history shows
the forces at the moment of the peak response and the **largest drifts during the
shaking** (envelope). Response spectrum combines each mode's forces and drifts (applied
mode by mode by OpenSees' own `responseSpectrumAnalysis`) with CQC or SRSS; those values
have no sign and are drawn as magnitudes.

### Importing an OpenSeesPy script

**File → Import OpenSeesPy script (.py)** reads the model an existing script builds:

- 3D and 2D models (2D models are placed in the X-Z plane), nodes, supports, masses
- `elasticBeamColumn` members
- **fiber members**: `forceBeamColumn`, `dispBeamColumn` and `nonlinearBeamColumn` (new
  and old argument styles) with `section Fiber` (`patch rect / quad / circ`,
  `layer straight / circ`, `fiber`), torsion from `-GJ`, `-torsion` or an `Aggregator`
  section, `beamIntegration`, and **any `uniaxialMaterial`** (kept exactly as written,
  including wrappers such as `MinMax`). The fibers are rotated from the script's local
  member axes into this app's, for any orientation; the imported section can be edited
  (element type, integration, points, GJ) in Properties.
- nodal loads, and `-beamUniform` element loads as member loads (converted from the
  script's member axes to global directions); loads of several load patterns are added
  together

A copy of the script runs in a separate process (in a temporary folder) with OpenSees
replaced by a recorder: every command is recorded and nothing is analysed, so staged
scripts (gravity first, then a lateral pattern) are read to the end. Only import
scripts you trust. When the script defines masses, "masses from loads" is switched off
so they are not counted twice. Not imported (listed in the report): other element types
(trusses, shells, zero-length), nDMaterials and constraints such as rigidDiaphragm.

### Viewing

- **2 views** (Ctrl+2) shows a plan view next to the 3D view, as in structural analysis software. Click a view
  to make it active; the view buttons act on the active view.
- **3D | Plan | Elevation** switches the active view between the whole model, one
  story, and one grid line. The dropdown next to it lists only stories in Plan mode
  and only grid lines in Elevation mode (it is greyed out in 3D).
- With **2 views** on, the new left view opens as a plan of the current story.
- Small arrows step to the next story (▲ ▼) or grid line (◀ ▶): on the toolbar, in the
  bar above each 2D view, or with **Page Up / Page Down**. The ⇄ button in that bar
  flips the view between plan and elevation.
- In 2D views, dragging moves the drawing (no rotation) and the wheel zooms.
- For the smoothest 3D on a laptop with two graphics chips, set Python to use the
  dedicated GPU (Windows: Settings → System → Display → Graphics → add `python.exe` →
  High performance) and keep the graphics driver up to date.
- **Grid** checkbox (G) and the grid dropdown choose which grid is shown.
- **XY / YZ / ZX** look straight at a plane; **3D** (R) returns to the 3D view.
- **Rotate** locks mouse rotation. Shift+drag pans, the wheel zooms.

### Conventions

- Z is vertical. Use one consistent unit system (defaults assume kN and m).
- Element orientation is chosen automatically:
  - Beams and braces: local y is vertical, so **Iz resists gravity bending**. For
    horizontal members local y points **down**, so a *Local y* member load with w > 0
    pulls down.
  - Columns: local z = global X, so **Iy resists lateral load in X** and Iz resists
    lateral load in Y.

## Project layout

```
opensees_gui/
├── core/       model data, grid, JSON save/load, frame generator, .e2k and
│               OpenSeesPy import (no GUI code)
├── codegen/    Model -> OpenSeesPy script
├── gui/        PySide6 windows, 3D views, property panel, code panel, dialogs, icons
├── runner.py   runs a generated script in a separate process
└── dev.py      dev mode: restarts the app when you save a file
examples/       sample projects (including the all-in-one example and its builder
                script) and a sample .e2k file
tests/          pytest suite; checks generated scripts against hand calculations
```

## Roadmap

Done so far:

- [x] 3D modelling, selection and multi-assign
- [x] Live OpenSeesPy code panel, export and run
- [x] Grid lines and stories; click grid points to add nodes
- [x] `.e2k` import (frames)
- [x] OpenSeesPy script import (elastic 3D and 2D frames)
- [x] Two views, story plans and grid line elevations
- [x] Undo / redo
- [x] Draw beams and columns by clicking grid points
- [x] Nonlinear fiber sections (steel I, RC rectangle) and pushover analysis
- [x] Time-history analysis with ground motion records
- [x] Modal analysis: periods, animated mode shapes, modal participation
- [x] Response spectrum analysis (design spectrum or file, CQC / SRSS)
- [x] Import fiber (nonlinear) members and masses from OpenSeesPy scripts
- [x] Member force diagrams and storey drifts
- [x] Live mode shape viewer
- [x] Member (distributed) loads, with curved force diagrams
- [x] Edit, apply and execute the script in the app

Next (good places to help):

- [ ] Point loads part-way along members, and trapezoidal member loads
- [ ] Distributed (element) loads and load combinations
- [ ] Rigid diaphragms and end releases (also for the .e2k import)
- [ ] More fiber shapes and materials (confined concrete, Concrete02, circular sections)
- [ ] Results: force diagrams, reactions table, mode shapes
- [ ] Shell elements for slabs and walls
- [ ] Windows / Mac / Linux installers

## Contributing

**Everyone is welcome to contribute**, whatever your background: structural
engineers, students, researchers, and Python or Qt developers. You don't need to be
an expert in both engineering and programming. Ways to help:

- **Try it and report what breaks**: open an
  [issue](https://github.com/poudelavik1/opensees-gui/issues) with the steps and, if
  you can, the project file.
- **Share test models**: `.e2k` files that don't import correctly are
  especially useful (remove anything confidential first).
- **Check the engineering**: compare results with hand calculations, other
  structural analysis software or plain OpenSees, and tell us where they differ.
- **Write code**: pick an item from the roadmap or an open issue.
- **Improve the docs**: tutorials, screenshots, translations, or fixing anything
  unclear in this README.

New to open source? Small pull requests and questions are welcome. Open an issue and
ask. See [CONTRIBUTING.md](CONTRIBUTING.md) for how to set up, test and send changes.

### Dev mode (for working on the app's own code)

```bash
python -m opensees_gui.dev examples/three_story_frame.osg.json
```

The app restarts automatically every time you save a `.py` file in `opensees_gui/`,
so your change appears within a second. If the app crashes, the error is printed
and dev mode waits for your fix. Close the window or press Ctrl+C to stop.
Restarting discards unsaved model edits, so pass a project file to reopen it each time.

### Running the tests

```bash
python -m pytest
```

## License

MIT, see [LICENSE](LICENSE). This covers the GUI's source code only.
OpenSees and OpenSeesPy are separate software, installed separately, and
distributed under their own license by the Regents of the University of California.
