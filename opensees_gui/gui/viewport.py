"""3D view of the model, built on PyVista (VTK).

Click a node or member to select it, Ctrl+click to add to the selection,
click empty space to clear it. Dragging still rotates the view.
"""

import numpy as np
import pyvista as pv
import vtk
from pyvistaqt import QtInteractor
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..core.model import Model

ELEMENT_COLOR = "#4a6fa5"
SELECTED_COLOR = "#e4572e"
NODE_COLOR = "#222222"
SUPPORT_COLOR = "#2a9d8f"
LOAD_COLOR = "#d62828"
DEFORMED_COLOR = "#f4a261"

GRID_COLOR = "#9cc9ea"   # dashed grid on the three walls
AXIS_COLOR = "#1f6fb5"   # x, y, z axes along the edges of the grid box

CLICK_PIXELS = 5  # mouse moving less than this between press and release is a click
DEG_PER_PIXEL = 0.4  # locked rotation speed

ROTATION_LOCKS = (  # (key, menu text)
    (None, "Free"),
    ("turntable", "Z up (turntable)"),
    ("x", "About X only"),
    ("y", "About Y only"),
    ("z", "About Z only"),
)


def _rotate(v, axis, degrees):
    """Rotate vector v about a unit-ish axis (Rodrigues' formula)."""
    k = np.asarray(axis, float)
    k = k / np.linalg.norm(k)
    a = np.radians(degrees)
    return v * np.cos(a) + np.cross(k, v) * np.sin(a) + k * (k @ v) * (1 - np.cos(a))


GRID_MODES = (  # (key, menu text)
    ("grid", "Grid lines (A, B... / 1, 2... / stories)"),
    ("box", "3D grid box"),
    ("xy", "XY plane"),
    ("yz", "YZ plane"),
    ("zx", "ZX plane"),
)
_PLANE_NORMAL = {"xy": 2, "yz": 0, "zx": 1}  # axis perpendicular to each plane

STORY_GRID_COLOR = "#c9d3dd"   # grid lines on upper stories
BASE_GRID_COLOR = "#7d8b99"    # grid lines on the active / base story
GRID_POINT_COLOR = "#2a9d8f"   # clickable grid intersections in "Draw nodes" mode


def scene_points(model):
    """Node coordinates plus grid intersections: everything the view should fit."""
    pts = [n.coords for n in model.nodes.values()]
    if model.grid is not None:
        pts += model.grid.intersections()
    return np.array(pts, dtype=float).reshape(-1, 3)


def scene_size(model):
    pts = scene_points(model)
    if not len(pts):
        return 1.0
    return max(float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0))), 1.0)

def nice_step(span, divisions=10):
    """Round grid spacing (1, 2 or 5 x 10^n) giving about `divisions` cells over span."""
    if span <= 0:
        return 1.0
    raw = span / divisions
    power = 10 ** np.floor(np.log10(raw))
    for m in (1, 2, 5, 10):
        if m * power >= raw:
            return float(m * power)


def grid_box(model):
    """Corner (lo), far corner (hi) and spacing of the grid box around the model.

    The box snaps to whole grid steps and always contains the origin, so the
    axes start at (0, 0, 0) for models drawn from there.
    """
    pts = scene_points(model)
    lo = np.minimum(pts.min(axis=0), 0.0)
    hi = pts.max(axis=0)
    step = nice_step(float((hi - lo).max()))
    lo = np.floor(lo / step + 1e-9) * step
    hi = (np.ceil(hi / step - 1e-9) + 1) * step  # one spare cell past the model
    return lo, hi, step


def dashed_lines(starts, ends, dash, gap):
    """Split straight lines into dashes. Returns (points, VTK line cells)."""
    points, cells = [], []
    for a, b in zip(starts, ends):
        a, b = np.asarray(a, float), np.asarray(b, float)
        length = np.linalg.norm(b - a)
        if length == 0:
            continue
        d = (b - a) / length
        s = 0.0
        while s < length:
            e = min(s + dash, length)
            cells += [2, len(points), len(points) + 1]
            points += [a + d * s, a + d * e]
            s = e + gap
    return np.array(points), np.array(cells)


def normalize_selection(selection):
    """Accept None, one (kind, tag) pair, or a list of pairs."""
    if not selection:
        return []
    if isinstance(selection, tuple) and len(selection) == 2 and isinstance(selection[0], str):
        return [selection]
    return list(selection)


class ModelViewport(QWidget):
    # kind ("nodes" / "elements" / "grid", or None for empty space), tag, additive.
    # For "grid" the tag is the (x, y, z) of the clicked grid intersection.
    picked = Signal(object, object, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.plotter = QtInteractor(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.plotter.interactor)

        self.plotter.set_background("white")
        self.plotter.add_axes()
        self.show_labels = True
        self.show_deformed = True
        self.show_grid = True
        self.grid_mode = "grid"  # one of GRID_MODES
        self.add_node_mode = False  # clicking a grid point adds a node there
        self.active_story = None    # Story to draw nodes on; None = every story
        self._grid_actor = None
        self._grid_points = []
        self._load_meshes = []  # (actor, mesh) of the clickable load arrows

        self._node_actor = None
        self._node_tags = []
        self._element_actor = None
        self._element_tags = []
        self._press_pos = None
        self._last_pos = None
        self._locked_drag = False
        self.rotation_lock = None  # None (free), "turntable", "x", "y" or "z"

        self._node_picker = vtk.vtkPointPicker()
        self._node_picker.SetTolerance(0.012)
        self._node_picker.PickFromListOn()
        self._element_picker = vtk.vtkCellPicker()
        self._element_picker.SetTolerance(0.008)
        self._element_picker.PickFromListOn()
        self._grid_picker = vtk.vtkPointPicker()
        self._grid_picker.SetTolerance(0.015)
        self._grid_picker.PickFromListOn()

        # VTK's camera controls swallow the mouse-release event, so clicks are
        # detected from the Qt events of the 3D widget instead.
        self.plotter.interactor.installEventFilter(self)

    # ------------------------------------------------------------ mouse
    def eventFilter(self, obj, event):
        etype = event.type()
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press_pos = self._last_pos = event.position()
            # Locked rotation: we turn the camera ourselves. Shift+drag still pans.
            self._locked_drag = (self.rotation_lock is not None
                                 and not event.modifiers() & Qt.ShiftModifier)
            return self._locked_drag
        if (etype == QEvent.MouseMove and self._locked_drag
                and event.buttons() & Qt.LeftButton):
            pos = event.position()
            self.rotate_locked(pos.x() - self._last_pos.x(), pos.y() - self._last_pos.y())
            self._last_pos = pos
            return True
        if (etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
                and self._press_pos is not None):
            pos, start = event.position(), self._press_pos
            self._press_pos = None
            consumed, self._locked_drag = self._locked_drag, False
            # Moving less than a few pixels is a click; more is a drag (rotate/pan).
            if abs(pos.x() - start.x()) <= CLICK_PIXELS and abs(pos.y() - start.y()) <= CLICK_PIXELS:
                self._handle_click(pos, event.modifiers())
            return consumed
        return False  # let VTK handle the event too (rotate, zoom, pan)

    def rotate_locked(self, dx, dy):
        """Turn the camera for a mouse drag of (dx, dy) pixels under rotation_lock.

        "x", "y", "z": spin about that global axis only (through the view centre).
        "turntable": left/right spins about Z, up/down tilts, and Z always stays up.
        """
        lock = self.rotation_lock
        if lock is None or (dx == 0 and dy == 0):
            return
        cam = self.plotter.camera
        focal = np.array(cam.GetFocalPoint())
        offset = np.array(cam.GetPosition()) - focal
        up = np.array(cam.GetViewUp())
        z = np.array([0.0, 0.0, 1.0])

        if lock == "turntable":
            offset, up = _rotate(offset, z, -dx * DEG_PER_PIXEL), _rotate(up, z, -dx * DEG_PER_PIXEL)
            right = np.cross(offset, z)
            if np.linalg.norm(right) > 1e-9:
                tilted = _rotate(offset, right, dy * DEG_PER_PIXEL)
                angle = np.degrees(np.arccos(np.clip(
                    tilted @ z / np.linalg.norm(tilted), -1.0, 1.0)))
                if 1.0 < angle < 179.0:      # stop just short of straight up / down
                    offset = tilted
            if np.linalg.norm(np.cross(offset, z)) > 1e-6 * np.linalg.norm(offset):
                up = z
        else:
            axis = np.eye(3)["xyz".index(lock)]
            # Drag along whichever direction moved more; both spin about the same axis.
            amount = dx if abs(dx) >= abs(dy) else dy
            offset = _rotate(offset, axis, -amount * DEG_PER_PIXEL)
            up = _rotate(up, axis, -amount * DEG_PER_PIXEL)

        cam.SetPosition(*(focal + offset))
        cam.SetViewUp(*up)
        cam.OrthogonalizeViewUp()
        self.plotter.renderer.ResetCameraClippingRange()
        self.plotter.render()
    # ------------------------------------------------------------ picking
    def _handle_click(self, pos, modifiers):
        widget = self.plotter.interactor
        ratio = widget.devicePixelRatioF()
        x = int(pos.x() * ratio)
        y = int((widget.height() - pos.y()) * ratio)  # VTK counts y from the bottom
        kind, tag = self.pick(x, y)
        additive = bool(modifiers & (Qt.ControlModifier | Qt.ShiftModifier))
        self.picked.emit(kind, tag, additive)

    def pick(self, x, y):
        """Return (kind, tag) of what is under display position (x, y)."""
        renderer = self.plotter.renderer
        if self.add_node_mode and self._grid_actor is not None:
            self._grid_picker.InitializePickList()
            self._grid_picker.AddPickList(self._grid_actor)
            if self._grid_picker.Pick(x, y, 0, renderer):
                pid = self._grid_picker.GetPointId()
                if 0 <= pid < len(self._grid_points):
                    return "grid", self._grid_points[pid]
        if self._node_actor is not None:
            self._node_picker.InitializePickList()
            self._node_picker.AddPickList(self._node_actor)
            if self._node_picker.Pick(x, y, 0, renderer):
                pid = self._node_picker.GetPointId()
                if 0 <= pid < len(self._node_tags):
                    return "nodes", self._node_tags[pid]
        if self._load_meshes:
            self._element_picker.InitializePickList()
            for actor, _ in self._load_meshes:
                self._element_picker.AddPickList(actor)
            if self._element_picker.Pick(x, y, 0, renderer):
                picked = self._element_picker.GetActor()
                cid = self._element_picker.GetCellId()
                for actor, mesh in self._load_meshes:
                    if actor is picked and 0 <= cid < mesh.n_cells:
                        return "loads", int(mesh.cell_data["load"][cid])
        if self._element_actor is not None:
            self._element_picker.InitializePickList()
            self._element_picker.AddPickList(self._element_actor)
            if self._element_picker.Pick(x, y, 0, renderer):
                cid = self._element_picker.GetCellId()
                if 0 <= cid < len(self._element_tags):
                    return "elements", self._element_tags[cid]
        return None, None

    def display_position(self, xyz):
        """Screen position of a 3D point, in VTK display coordinates."""
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*xyz, 1.0)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        return int(round(x)), int(round(y))

    # ------------------------------------------------------------ drawing
    def draw(self, model: Model, selection=None, results=None, reset_camera=False):
        """Redraw everything. selection: (kind, tag) or a list of them."""
        p = self.plotter
        p.clear_actors()
        self._node_actor = self._element_actor = self._grid_actor = None
        self._node_tags, self._element_tags, self._grid_points = [], [], []
        self._load_meshes = []
        size = scene_size(model)
        selection = normalize_selection(selection)

        has_grid = model.grid is not None and model.grid.x and model.grid.y
        if self.show_grid and has_grid and self.grid_mode == "grid":
            self._draw_story_grid(model, size)
        elif self.show_grid and len(scene_points(model)):
            mode = self.grid_mode
            self._draw_grid(model, _PLANE_NORMAL.values() if mode == "box"
                            else [_PLANE_NORMAL[mode]])
        if self.add_node_mode and has_grid:
            self._draw_grid_points(model, size)

        if not model.nodes:
            if reset_camera:
                self.set_view("3d")
            p.render()
            return

        tags = sorted(model.nodes)
        index = {t: i for i, t in enumerate(tags)}
        points = np.array([model.nodes[t].coords for t in tags], dtype=float)

        # Members
        elems = [e for e in sorted(model.elements.values(), key=lambda e: e.tag)
                 if e.node_i in index and e.node_j in index]
        if elems:
            lines = np.hstack([[2, index[e.node_i], index[e.node_j]] for e in elems])
            self._element_actor = p.add_mesh(
                pv.PolyData(points, lines=lines), color=ELEMENT_COLOR, line_width=4,
                render_lines_as_tubes=True, pickable=True)
            self._element_tags = [e.tag for e in elems]

        # Selection highlight
        sel_elements, sel_nodes = set(), set()
        for kind, tag in selection:
            if kind == "elements":
                sel_elements.add(tag)
            elif kind == "sections":
                sel_elements.update(e.tag for e in elems if e.section == tag)
            elif kind == "nodes":
                sel_nodes.add(tag)
        hl = [e for e in elems if e.tag in sel_elements]
        if hl:
            lines = np.hstack([[2, index[e.node_i], index[e.node_j]] for e in hl])
            p.add_mesh(pv.PolyData(points, lines=lines), color=SELECTED_COLOR, line_width=8,
                       render_lines_as_tubes=True, pickable=False)
        hn = [model.nodes[t].coords for t in sorted(sel_nodes) if t in model.nodes]
        if hn:
            p.add_mesh(pv.PolyData(np.array(hn, dtype=float)), color=SELECTED_COLOR,
                       point_size=18, render_points_as_spheres=True, pickable=False)

        # Nodes
        self._node_actor = p.add_mesh(pv.PolyData(points), color=NODE_COLOR, point_size=9,
                                      render_points_as_spheres=True, pickable=True)
        self._node_tags = tags
        if self.show_labels:
            p.add_point_labels(points, [str(t) for t in tags], font_size=10,
                               point_size=1, shape_opacity=0.0, text_color="#555555",
                               always_visible=True, pickable=False)

        # Supports
        supported = [model.nodes[t].coords for t in tags if model.nodes[t].is_supported]
        if supported:
            cube = pv.Cube(x_length=0.03 * size, y_length=0.03 * size, z_length=0.03 * size)
            glyphs = pv.PolyData(np.array(supported, dtype=float)).glyph(
                geom=cube, scale=False, orient=False)
            p.add_mesh(glyphs, color=SUPPORT_COLOR, pickable=False)

        # Point loads (forces only). Each arrow is clickable and selects its load.
        sel_loads = {tag for kind, tag in selection if kind == "loads"}
        arrows = {False: [], True: []}  # selected? -> arrow meshes
        for load in sorted(model.loads.values(), key=lambda l: l.tag):
            if load.node not in model.nodes:
                continue
            f = np.array([load.Fx, load.Fy, load.Fz])
            norm = np.linalg.norm(f)
            if norm > 0:
                d = f / norm
                length = (0.11 if load.tag in sel_loads else 0.08) * size  # selected: bigger
                start = np.array(model.nodes[load.node].coords) - d * length
                arrow = pv.Arrow(start=start, direction=d, scale=length)
                arrow.cell_data["load"] = np.full(arrow.n_cells, load.tag)
                arrows[load.tag in sel_loads].append(arrow)
        self._load_meshes = []
        for selected, meshes in arrows.items():
            if meshes:
                mesh = pv.merge(meshes) if len(meshes) > 1 else meshes[0]
                actor = p.add_mesh(mesh, color=SELECTED_COLOR if selected else LOAD_COLOR,
                                   pickable=True)
                self._load_meshes.append((actor, mesh))

        # Deformed shape
        if results and self.show_deformed and elems:
            disp = results.get("displacements", {})
            u = np.array([disp.get(str(t), [0.0] * 6)[:3] for t in tags], dtype=float)
            umax = np.abs(u).max()
            if umax > 0:
                scale = 0.1 * size / umax
                lines = np.hstack([[2, index[e.node_i], index[e.node_j]] for e in elems])
                p.add_mesh(pv.PolyData(points + scale * u, lines=lines),
                           color=DEFORMED_COLOR, line_width=3, pickable=False)
                p.add_text(f"Deformed shape x{scale:.3g}", position="lower_left",
                           font_size=9, color=DEFORMED_COLOR)

        if reset_camera:
            self.set_view("3d")
        p.render()

    def _draw_grid(self, model, planes=(0, 1, 2)):
        """Grid box behind the model: dashed grids on the floor and two back walls,
        with x, y, z axes along their shared edges and distances marked on each axis."""
        p = self.plotter
        lo, hi, step = grid_box(model)
        ticks = [np.arange(lo[k], hi[k] + step / 2, step) for k in range(3)]

        # Dashed lines on the three planes: floor (z = lo), wall x = lo, wall y = lo
        starts, ends = [], []
        for plane in planes:                   # axis normal to the plane
            a, b = [k for k in range(3) if k != plane]
            for along, across in ((a, b), (b, a)):
                for v in ticks[across][1:]:    # the first line is an axis, drawn solid
                    s, e = lo.copy(), lo.copy()
                    s[across] = e[across] = v
                    e[along] = hi[along]
                    starts.append(s)
                    ends.append(e)
        dash = step / 5
        points, cells = dashed_lines(starts, ends, dash, dash * 0.6)
        if len(points):
            p.add_mesh(pv.PolyData(points, lines=cells), color=GRID_COLOR,
                       line_width=1.2, pickable=False)

        # Axes with arrowheads, running a little past the grid
        span = float((hi - lo).max())
        overshoot = 0.08 * span
        label_pts, labels = [], []
        for k, name in enumerate("xyz"):
            d = np.zeros(3)
            d[k] = 1.0
            tip = hi[k] - lo[k] + overshoot
            p.add_mesh(pv.Line(lo, lo + d * tip), color=AXIS_COLOR, line_width=3,
                       pickable=False)
            p.add_mesh(pv.Cone(center=lo + d * (tip + 0.02 * span), direction=d,
                               height=0.04 * span, radius=0.012 * span, resolution=24),
                       color=AXIS_COLOR, pickable=False)
            label_pts.append(lo + d * (tip + 0.07 * span))
            labels.append(name)
        p.add_point_labels(np.array(label_pts), labels, font_size=16, bold=True,
                           point_size=1, shape_opacity=0.0, text_color=AXIS_COLOR,
                           always_visible=True, pickable=False)

        # Distances along each axis (every other line when the grid is dense)
        every = 1 if max(len(t) for t in ticks) <= 12 else 2
        tick_pts, tick_labels = [], []
        for k in range(3):
            for v in ticks[k][every::every]:
                pt = lo.copy()
                pt[k] = v
                tick_pts.append(pt)
                tick_labels.append(f"{v:g}")
        if tick_pts:
            p.add_point_labels(np.array(tick_pts), tick_labels, font_size=9,
                               point_size=1, shape_opacity=0.0, text_color=AXIS_COLOR,
                               always_visible=True, pickable=False)
    def _story_levels(self, model):
        """Stories to draw on: the active one, or all of them."""
        stories = model.grid.stories
        if self.active_story is not None:
            stories = [s for s in stories if s.name == self.active_story] or stories
        return stories

    def _draw_story_grid(self, model, size):
        """ETABS-style grid: dashed X and Y grid lines on each story, vertical lines
        at the intersections, grid bubbles (A, B... / 1, 2...) and story names."""
        p, g = self.plotter, model.grid
        xs = [l.ordinate for l in g.x]
        ys = [l.ordinate for l in g.y]
        margin = 0.08 * size
        x0, x1 = min(xs) - margin, max(xs) + margin
        y0, y1 = min(ys) - margin, max(ys) + margin
        dash = size / 90
        base = g.base_elevation
        levels = self._story_levels(model)
        strong = {s.elevation for s in levels} if self.active_story else {base}

        def plan_lines(z):
            return ([(x, y0, z) for x in xs] + [(x0, y, z) for y in ys],
                    [(x, y1, z) for x in xs] + [(x1, y, z) for y in ys])

        for color, width, zs in ((STORY_GRID_COLOR, 1.0,
                                  [s.elevation for s in g.stories if s.elevation not in strong]),
                                 (BASE_GRID_COLOR, 1.6, sorted(strong))):
            starts, ends = [], []
            for z in zs:
                s, e = plan_lines(z)
                starts += s
                ends += e
            points, cells = dashed_lines(starts, ends, dash, dash * 0.7)
            if len(points):
                p.add_mesh(pv.PolyData(points, lines=cells), color=color,
                           line_width=width, pickable=False)

        # Vertical grid lines through every intersection, bottom to top story
        top = max(s.elevation for s in g.stories)
        if top > base:
            starts = [(x, y, base) for x in xs for y in ys]
            ends = [(x, y, top) for x in xs for y in ys]
            points, cells = dashed_lines(starts, ends, dash, dash * 1.5)
            p.add_mesh(pv.PolyData(points, lines=cells), color=STORY_GRID_COLOR,
                       line_width=1.0, pickable=False)

        # Grid bubbles at the outer end of each line, on the lowest drawn story
        z = min(strong)
        pad = 0.035 * size
        bubble_pts = [(l.ordinate, y0 - pad, z) for l in g.x] + \
                     [(x0 - pad, l.ordinate, z) for l in g.y]
        bubbles = [l.label for l in g.x] + [l.label for l in g.y]
        p.add_point_labels(np.array(bubble_pts, float), bubbles, font_size=12, bold=True,
                           point_size=1, shape="rounded_rect", shape_color="white",
                           shape_opacity=1.0, text_color=AXIS_COLOR,
                           always_visible=True, pickable=False)

        # Story names and elevations, at the far corner
        story_pts = [(x1 + pad, y0, s.elevation) for s in g.stories]
        story_txt = [f"{s.name}  {s.elevation:g}" for s in g.stories]
        p.add_point_labels(np.array(story_pts, float), story_txt, font_size=10,
                           point_size=1, shape_opacity=0.0, text_color="#555555",
                           always_visible=True, pickable=False)

    def _draw_grid_points(self, model, size):
        """Clickable grid intersections for "Draw nodes" mode."""
        pts = model.grid.intersections(self._story_levels(model))
        free = [pt for pt in pts if model.find_node(*pt) is None]
        if not free:
            return
        self._grid_points = free
        self._grid_actor = self.plotter.add_mesh(
            pv.PolyData(np.array(free, float)), color=GRID_POINT_COLOR, point_size=11,
            render_points_as_spheres=True, opacity=0.55, pickable=True)
    # ------------------------------------------------------------ camera
    def set_view(self, view):
        """Look straight at a plane ("xy", "yz", "zx") without perspective, or "3d"."""
        p = self.plotter
        if view == "3d":
            p.disable_parallel_projection()
            p.view_isometric()
        else:
            p.enable_parallel_projection()
            {"xy": p.view_xy, "yz": p.view_yz, "zx": p.view_xz}[view]()
        p.reset_camera()
        p.render()

    def reset_camera(self):
        self.set_view("3d")

    def close(self):
        self.plotter.close()
        super().close()
