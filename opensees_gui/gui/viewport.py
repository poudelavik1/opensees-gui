"""3D view of the model, built on PyVista (VTK).

Click a node or member to select it, Ctrl+click to add to the selection,
click empty space to clear it. Dragging still rotates the view.
"""

import numpy as np
import pyvista as pv
import vtk
from pyvistaqt import QtInteractor
from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QSplitter, QToolButton,
                               QVBoxLayout, QWidget)

from ..core.model import Model
from ..core.member_loads import diagram_along, member_load_global
from ..core.results import COMPONENTS, diagram_ends
from .icons import icon

ELEMENT_COLOR = "#4a6fa5"
SELECTED_COLOR = "#e4572e"
NODE_COLOR = "#222222"
SUPPORT_COLOR = "#2a9d8f"
LOAD_COLOR = "#d62828"
DEFORMED_COLOR = "#f4a261"
MEMBER_LOAD_COLOR = "#7b2cbf"   # distributed loads on members

GRID_COLOR = "#9cc9ea"   # dashed grid on the three walls
AXIS_COLOR = "#1f6fb5"   # x, y, z axes along the edges of the grid box

MAX_NODE_LABELS = 300  # more node numbers than this are unreadable and slow to draw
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
    ("grid", "Grid lines"),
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


_ARROW_TEMPLATE = None


def _arrow_template():
    """Points and triangles of one arrow of length 1 along +X (made once)."""
    global _ARROW_TEMPLATE
    if _ARROW_TEMPLATE is None:
        arrow = pv.Arrow(start=(0.0, 0.0, 0.0), direction=(1.0, 0.0, 0.0), scale=1.0)
        arrow = arrow.triangulate()
        _ARROW_TEMPLATE = (np.asarray(arrow.points, float),
                           np.asarray(arrow.faces).reshape(-1, 4)[:, 1:])
    return _ARROW_TEMPLATE


def arrows_mesh(starts, directions, lengths, tags):
    """Many arrows as one mesh, built with numpy instead of one pv.Arrow each.

    starts, directions: (k, 3); lengths, tags: (k,). Cell data "load" holds each
    arrow's tag, so a picked cell tells which load was clicked.
    """
    pts, tris = _arrow_template()
    starts = np.asarray(starts, float).reshape(-1, 3)
    d = np.asarray(directions, float).reshape(-1, 3)
    d = d / np.linalg.norm(d, axis=1, keepdims=True)
    lengths = np.asarray(lengths, float).reshape(-1)
    # two unit vectors square to each direction
    helper = np.where(np.abs(d[:, 2:3]) < 0.9, [[0.0, 0.0, 1.0]], [[1.0, 0.0, 0.0]])
    u = np.cross(d, helper)
    u /= np.linalg.norm(u, axis=1, keepdims=True)
    v = np.cross(d, u)
    world = (pts[None, :, 0:1] * d[:, None, :] + pts[None, :, 1:2] * u[:, None, :]
             + pts[None, :, 2:3] * v[:, None, :])
    world = starts[:, None, :] + lengths[:, None, None] * world
    k, n = len(starts), len(pts)
    faces = tris[None, :, :] + (np.arange(k) * n)[:, None, None]
    faces = np.hstack([np.full((k * len(tris), 1), 3), faces.reshape(-1, 3)]).ravel()
    mesh = pv.PolyData(world.reshape(-1, 3), faces)
    mesh.cell_data["load"] = np.repeat(np.asarray(tags), len(tris))
    return mesh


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
    activated = Signal(object)  # any mouse press: this view becomes the active one

    def __init__(self, parent=None, home_view="3d"):
        super().__init__(parent)
        self.home_view = home_view  # view that Reset camera (R) returns to
        # 2D view: None (everything, 3D), ("story", name) for one floor
        # plan, or ("x", label) / ("y", label) for an elevation along one grid line.
        self.view_filter = None
        self._pending_camera = None
        self.last_plan = None       # last story plan and grid elevation shown in this view
        self.last_elevation = None
        self.is_2d = False  # straight-on XY / YZ / ZX view: left-drag pans, no rotation
        self.plotter = QtInteractor(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.plotter.interactor)

        self.plotter.set_background("white")
        self.plotter.add_axes()
        self.show_labels = True
        self.show_deformed = True
        self.show_grid = True
        self.result_view = "deformed"   # or a force component: N, Vy, Vz, T, My, Mz
        self.grid_mode = "grid"  # one of GRID_MODES
        self.add_node_mode = False  # clicking a grid point adds a node there
        self.draw_tool = None       # "beam" or "column": clicks pick grid points / nodes
        self.draw_anchor = None     # (x, y, z) where the beam being drawn starts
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
        self._drag_from = None          # any mouse button down: where it started
        self._label_actor = None        # node numbers, hidden while the view moves
        self._labels_hidden = False
        self._wheel_timer = QTimer(self)
        self._wheel_timer.setSingleShot(True)
        self._wheel_timer.setInterval(300)
        self._wheel_timer.timeout.connect(self._show_labels_again)
        self._deformed = None
        self._anim_phase = 0.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(40)            # 25 frames a second
        self._anim_timer.timeout.connect(self._animate_step)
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
    def set_animation(self, on):
        """Swing the deformed shape (e.g. a mode shape) back and forth."""
        if on:
            self._anim_phase = 0.0
            self._anim_timer.start()
        else:
            self._anim_timer.stop()
            if self._deformed is not None:
                mesh, base, delta = self._deformed
                mesh.points = base + delta
                self.plotter.render()

    def _animate_step(self):
        if self._deformed is None:
            return
        mesh, base, delta = self._deformed
        self._anim_phase += 2 * np.pi / 40          # one cycle in 1.6 s
        mesh.points = base + np.sin(self._anim_phase) * delta
        self.plotter.render()

    def _hide_labels_while_moving(self):
        if self._label_actor is not None and not self._labels_hidden:
            self._label_actor.SetVisibility(False)
            self._labels_hidden = True

    def _show_labels_again(self):
        if self._labels_hidden and self._label_actor is not None:
            self._label_actor.SetVisibility(True)
            self.plotter.render()
        self._labels_hidden = False

    def eventFilter(self, obj, event):
        etype = event.type()
        # Smooth motion: node numbers are hidden while dragging or zooming
        if etype == QEvent.MouseButtonPress:
            self._drag_from = event.position()
        elif etype == QEvent.MouseMove and self._drag_from is not None and event.buttons():
            pos = event.position()
            if (abs(pos.x() - self._drag_from.x()) > CLICK_PIXELS
                    or abs(pos.y() - self._drag_from.y()) > CLICK_PIXELS):
                self._hide_labels_while_moving()
        elif etype == QEvent.MouseButtonRelease and not event.buttons():
            self._drag_from = None
            if self._labels_hidden:
                QTimer.singleShot(0, self._show_labels_again)
        elif etype == QEvent.Wheel:
            self._hide_labels_while_moving()
            self._wheel_timer.start()       # shown again 0.3 s after the last scroll
        if etype == QEvent.MouseButtonPress:
            self.activated.emit(self)
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press_pos = self._last_pos = event.position()
            # Locked rotation: we turn the camera ourselves. Shift+drag still pans.
            self._locked_drag = ((self.rotation_lock is not None or self.is_2d)
                                 and not event.modifiers() & Qt.ShiftModifier)
            return self._locked_drag
        if (etype == QEvent.MouseMove and self._locked_drag
                and event.buttons() & Qt.LeftButton):
            pos = event.position()
            dx, dy = pos.x() - self._last_pos.x(), pos.y() - self._last_pos.y()
            if self.is_2d:
                self.pan(dx, dy)          # 2D views never rotate
            else:
                self.rotate_locked(dx, dy)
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

    def pan(self, dx, dy):
        """Move the view with the mouse by (dx, dy) pixels (parallel projection)."""
        cam = self.plotter.camera
        height = max(self.plotter.interactor.height(), 1)
        per_pixel = 2 * cam.GetParallelScale() / height
        focal, pos = np.array(cam.GetFocalPoint()), np.array(cam.GetPosition())
        up = np.array(cam.GetViewUp())
        forward = focal - pos
        forward /= np.linalg.norm(forward)
        up /= np.linalg.norm(up)
        right = np.cross(forward, up)
        shift = (-dx * right + dy * up) * per_pixel
        cam.SetFocalPoint(*(focal + shift))
        cam.SetPosition(*(pos + shift))
        self.plotter.renderer.ResetCameraClippingRange()
        self.plotter.render()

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
        if self.add_node_mode and not self.draw_tool and self._grid_actor is not None:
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
        if self.draw_tool and self._grid_actor is not None:   # drawing: any grid point
            self._grid_picker.InitializePickList()
            self._grid_picker.AddPickList(self._grid_actor)
            if self._grid_picker.Pick(x, y, 0, renderer):
                pid = self._grid_picker.GetPointId()
                if 0 <= pid < len(self._grid_points):
                    return "grid", self._grid_points[pid]
        if self._load_meshes:
            self._element_picker.InitializePickList()
            for actor, _, _ in self._load_meshes:
                self._element_picker.AddPickList(actor)
            if self._element_picker.Pick(x, y, 0, renderer):
                picked = self._element_picker.GetActor()
                cid = self._element_picker.GetCellId()
                for actor, mesh, kind in self._load_meshes:
                    if actor is picked and 0 <= cid < mesh.n_cells:
                        return kind, int(mesh.cell_data["load"][cid])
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
        self._label_actor, self._labels_hidden = None, False
        self._selection_actors = []
        self._scene = None   # (model, index, points, elems, size) of the last full draw
        self._deformed = None  # (mesh, original points, drawn displacement)
        size = scene_size(model)
        selection = normalize_selection(selection)
        plane = self.plane(model)

        has_grid = model.grid is not None and model.grid.x and model.grid.y
        if self.show_grid and has_grid and self.grid_mode == "grid":
            self._draw_story_grid(model, size)
        elif self.show_grid and len(scene_points(model)):
            mode = self.grid_mode
            self._draw_grid(model, _PLANE_NORMAL.values() if mode == "box"
                            else [_PLANE_NORMAL[mode]])
        if (self.add_node_mode or self.draw_tool) and has_grid:
            self._draw_grid_points(model, size)
        if self.draw_anchor is not None and self.in_view(self.draw_anchor, plane):
            p.add_mesh(pv.PolyData(np.array([self.draw_anchor], float)), color=SELECTED_COLOR,
                       point_size=20, render_points_as_spheres=True, pickable=False)

        tags = [t for t in sorted(model.nodes) if self.in_view(model.nodes[t].coords, plane)]
        if not tags:
            if self._pending_camera:
                view, self._pending_camera = self._pending_camera, None
                self.set_view(view)
            elif reset_camera:
                self.set_view(self.home_view)
            p.render()
            return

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

        # Selection highlight and load arrows: redrawn on their own when only the
        # selection changes (see update_selection)
        self._scene = (model, index, points, elems, size)
        self._draw_selection_layer(model, selection)

        # Nodes
        self._node_actor = p.add_mesh(pv.PolyData(points), color=NODE_COLOR, point_size=9,
                                      render_points_as_spheres=True, pickable=True)
        self._node_tags = tags
        if self.show_labels and len(tags) > MAX_NODE_LABELS:
            p.add_text(f"Node numbers hidden ({len(tags)} nodes): use a Plan or "
                       "Elevation view to see them", position="lower_right", font_size=8,
                       color="#777777")
        elif self.show_labels:
            # Kept so they can be hidden while the view moves: drawing hundreds of
            # labels every frame is what makes rotating slow.
            self._label_actor = p.add_point_labels(
                points, [str(t) for t in tags], font_size=10, point_size=1,
                shape_opacity=0.0, text_color="#555555", always_visible=True,
                pickable=False)

        # Supports
        supported = [model.nodes[t].coords for t in tags if model.nodes[t].is_supported]
        if supported:
            cube = pv.Cube(x_length=0.03 * size, y_length=0.03 * size, z_length=0.03 * size)
            glyphs = pv.PolyData(np.array(supported, dtype=float)).glyph(
                geom=cube, scale=False, orient=False)
            p.add_mesh(glyphs, color=SUPPORT_COLOR, pickable=False)

        # Member force diagram, or the deformed shape
        if (results and self.result_view in COMPONENTS and results.get("member_forces")
                and elems):
            self._draw_diagram(model, results, elems, index, points, size)
        elif results and self.show_deformed and elems:
            disp = results.get("displacements", {})
            u = np.array([disp.get(str(t), [0.0] * 6)[:3] for t in tags], dtype=float)
            umax = np.abs(u).max()
            if umax > 0:
                scale = 0.1 * size / umax
                lines = np.hstack([[2, index[e.node_i], index[e.node_j]] for e in elems])
                mesh = pv.PolyData(points + scale * u, lines=lines)
                p.add_mesh(mesh, color=DEFORMED_COLOR, line_width=3, pickable=False)
                self._deformed = (mesh, points.copy(), scale * u)   # for animation
                title = results.get("title") or "Deformed shape"
                p.add_text(f"{title}   (drawn x{scale:.3g})", position="lower_left",
                           font_size=9, color=DEFORMED_COLOR)

        if self._pending_camera:
            view, self._pending_camera = self._pending_camera, None
            self.set_view(view)
        elif reset_camera:
            self.set_view(self.home_view)
        p.render()

    def _draw_diagram(self, model, results, elems, index, points, size):
        """Force diagram of one component along every member: the value at each end,
        drawn sideways along the local axis it acts in; blue positive, red negative."""
        from ..codegen.openseespy_writer import vecxz_for
        component = self.result_view
        forces = results["member_forces"]
        rows = []
        signed = results.get("forces_signed", True)
        member_w = results.get("member_loads") or {}
        for e in elems:
            f = forces.get(str(e.tag))
            if f is None:
                continue
            if signed:                  # values at stations along the member
                w = member_w.get(str(e.tag))
                stations = 11 if w else 2
                L = float(np.linalg.norm(points[index[e.node_j]] - points[index[e.node_i]]))
                _, values = diagram_along(f, component, w, L, stations)
                rows.append((e, list(values)))
            else:                       # combined (e.g. CQC) values: magnitudes only
                k = COMPONENTS[component][0]
                rows.append((e, [abs(f[k]), abs(f[6 + k])]))
        peak = max((max(abs(v) for v in vals) for _, vals in rows), default=0.0)
        title = COMPONENTS[component][1]
        note = results.get("forces_note") or ""
        # rounding noise (e.g. 1e-18 torsion in a frame without any) counts as zero
        largest_force = max((abs(v) for f in forces.values() for v in f), default=0.0)
        if peak <= 1e-9 * largest_force:
            self.plotter.add_text(f"{title}: zero in every member", position="lower_left",
                                  font_size=9, color="#555555")
            return
        scale = 0.10 * size / peak
        polys = {True: [], False: []}               # positive? -> list of polygons
        outline, labels, label_pts = [], [], []
        # moments act about an axis: draw them along the other one
        side = {"N": 1, "Vy": 1, "T": 1, "Mz": 1, "Vz": 2, "My": 2}[component]
        for e, vals in rows:
            pi, pj = points[index[e.node_i]], points[index[e.node_j]]
            x = (pj - pi) / np.linalg.norm(pj - pi)
            vec = np.array(vecxz_for(model, e))
            y = np.cross(vec, x)
            y /= np.linalg.norm(y)
            d = y if side == 1 else np.cross(x, y)
            base = [pi + (pj - pi) * k / (len(vals) - 1) for k in range(len(vals))]
            tips = [b + d * v * scale for b, v in zip(base, vals)]
            for k in range(len(vals) - 1):          # one strip per station interval
                s, t = vals[k], vals[k + 1]
                p0, p1, a, b = base[k], base[k + 1], tips[k], tips[k + 1]
                if s * t >= 0:
                    polys[(s + t) >= 0].append([p0, p1, b, a])
                else:                               # crosses zero in this interval
                    r = s / (s - t)
                    mid = p0 + r * (p1 - p0)
                    polys[s > 0].append([p0, mid, a])
                    polys[t > 0].append([mid, p1, b])
                outline += [a, b]
            k = int(np.argmax(np.abs(vals)))
            labels.append((abs(vals[k]), tips[k], vals[k]))
        for positive, shapes in polys.items():
            if not shapes:
                continue
            pts, faces = [], []
            for shape in shapes:
                faces += [len(shape), *range(len(pts), len(pts) + len(shape))]
                pts += [list(p) for p in shape]
            self.plotter.add_mesh(pv.PolyData(np.array(pts), faces=faces),
                                  color="#3b82c4" if positive else "#d1495b",
                                  opacity=0.55, pickable=False)
        segs = np.hstack([[2, 2 * k, 2 * k + 1] for k in range(len(outline) // 2)])
        self.plotter.add_mesh(pv.PolyData(np.array(outline), lines=segs), color="#333333",
                              line_width=1.5, pickable=False)
        # label the largest values (all members if there are few)
        labels.sort(key=lambda r: -r[0])
        shown = labels if len(labels) <= 40 else labels[:12]
        self.plotter.add_point_labels(
            np.array([p for _, p, _ in shown]), [f"{v:.4g}" for _, _, v in shown],
            font_size=9, point_size=1, shape_opacity=0.6, text_color="#222222",
            always_visible=True, pickable=False)
        self.plotter.add_text(f"{title}   largest {peak:.4g}" + (f"   ({note})" if note else ""),
                              position="lower_left", font_size=9, color="#333333")

    def _draw_member_loads(self, model, selection, index, points, size, add):
        """Member loads: a row of arrows along each loaded member, pointing the way the
        load acts, with tips on the member; clickable, orange when selected."""
        loads = [ml for ml in sorted(model.member_loads.values(), key=lambda ml: ml.tag)
                 if ml.member in model.elements and ml.w
                 and model.elements[ml.member].node_i in index
                 and model.elements[ml.member].node_j in index]
        if not loads:
            return
        biggest = max(abs(ml.w) for ml in loads)
        selected = {t for k, t in selection if k == "member_loads"}
        groups = {False: ([], [], [], []), True: ([], [], [], [])}
        rails = {False: [], True: []}
        for ml in loads:
            e = model.elements[ml.member]
            pi, pj = points[index[e.node_i]], points[index[e.node_j]]
            vec = member_load_global(model, ml)
            d = vec / np.linalg.norm(vec)
            length = size * (0.035 + 0.035 * abs(ml.w) / biggest)
            starts, dirs, lens, tags = groups[ml.tag in selected]
            for s in np.linspace(0.08, 0.92, 6):
                tip = pi + s * (pj - pi)
                starts.append(tip - d * length)
                dirs.append(d)
                lens.append(length)
                tags.append(ml.tag)
            rails[ml.tag in selected].append((pi - d * length, pj - d * length))
        for is_selected, (starts, dirs, lens, tags) in groups.items():
            if not tags:
                continue
            color = SELECTED_COLOR if is_selected else MEMBER_LOAD_COLOR
            mesh = arrows_mesh(starts, dirs, lens, tags)
            actor = add(mesh, color=color, pickable=True)
            self._load_meshes.append((actor, mesh, "member_loads"))
            pts = np.array([p for pair in rails[is_selected] for p in pair])
            segs = np.hstack([[2, 2 * k, 2 * k + 1] for k in range(len(pts) // 2)])
            add(pv.PolyData(pts, lines=segs), color=color, line_width=2, pickable=False)

    def _draw_selection_layer(self, model, selection):
        """Orange highlight of the selection, and the load arrows (a selected load's
        arrow is bigger and orange). Its actors are kept so that a selection change
        can replace just this layer."""
        _, index, points, elems, size = self._scene
        selection = normalize_selection(selection)

        def add(mesh, **kwargs):
            actor = self.plotter.add_mesh(mesh, render=False, **kwargs)
            self._selection_actors.append(actor)
            return actor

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
            add(pv.PolyData(points, lines=lines), color=SELECTED_COLOR, line_width=8,
                render_lines_as_tubes=True, pickable=False)
        hn = [model.nodes[t].coords for t in sorted(sel_nodes) if t in model.nodes]
        if hn:
            add(pv.PolyData(np.array(hn, dtype=float)), color=SELECTED_COLOR,
                point_size=18, render_points_as_spheres=True, pickable=False)

        # Point loads (forces only). Each arrow is clickable and selects its load.
        sel_loads = {tag for kind, tag in selection if kind == "loads"}
        arrows = {False: ([], [], [], []), True: ([], [], [], [])}  # starts, dirs, lengths, tags
        for load in sorted(model.loads.values(), key=lambda l: l.tag):
            if load.node not in index:
                continue
            f = np.array([load.Fx, load.Fy, load.Fz])
            norm = np.linalg.norm(f)
            if norm > 0:
                d = f / norm
                length = (0.11 if load.tag in sel_loads else 0.08) * size  # selected: bigger
                group = arrows[load.tag in sel_loads]
                group[0].append(np.array(model.nodes[load.node].coords) - d * length)
                group[1].append(d)
                group[2].append(length)
                group[3].append(load.tag)
        self._load_meshes = []
        for selected, (starts, dirs, lengths, tags_) in arrows.items():
            if tags_:
                mesh = arrows_mesh(starts, dirs, lengths, tags_)
                actor = add(mesh, color=SELECTED_COLOR if selected else LOAD_COLOR,
                            pickable=True)
                self._load_meshes.append((actor, mesh, "loads"))
        self._draw_member_loads(model, selection, index, points, size, add)


    def update_selection(self, model, selection):
        """Show a new selection without redrawing the whole scene. Returns False when
        the scene must be drawn in full first (nothing drawn yet, or another model)."""
        if self._scene is None or self._scene[0] is not model:
            return False
        for actor in self._selection_actors:
            self.plotter.remove_actor(actor, render=False)
        self._load_meshes = []
        self._selection_actors = []
        self._draw_selection_layer(model, selection)
        self.plotter.render()
        return True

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
        f = self.view_filter
        if f and f[0] == "story":
            return [s for s in stories if s.name == f[1]] or stories
        if self.active_story is not None:
            stories = [s for s in stories if s.name == self.active_story] or stories
        return stories

    def _draw_story_grid(self, model, size):
        """Grid lines: dashed X and Y grid lines on each story, vertical lines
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
        plan_only = bool(self.view_filter and self.view_filter[0] == "story")
        strong = {s.elevation for s in levels} if (self.active_story or plan_only) else {base}

        def plan_lines(z):
            return ([(x, y0, z) for x in xs] + [(x0, y, z) for y in ys],
                    [(x, y1, z) for x in xs] + [(x1, y, z) for y in ys])

        for color, width, zs in ((STORY_GRID_COLOR, 1.0,
                                  [] if plan_only else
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

        # Grid bubbles at the outer end of each line, on the lowest drawn story.
        # In an elevation, only the lines crossing it, below the base.
        z = min(strong)
        pad = 0.035 * size
        plane = self.plane(model)
        if plane is not None and plane[0] == 0:      # elevation on an X line: Y lines
            bubble_pts = [(plane[1], l.ordinate, base - 2 * pad) for l in g.y]
            bubbles = [l.label for l in g.y]
        elif plane is not None and plane[0] == 1:    # elevation on a Y line: X lines
            bubble_pts = [(l.ordinate, plane[1], base - 2 * pad) for l in g.x]
            bubbles = [l.label for l in g.x]
        else:
            bubble_pts = [(l.ordinate, y0 - pad, z) for l in g.x] + \
                         [(x0 - pad, l.ordinate, z) for l in g.y]
            bubbles = [l.label for l in g.x] + [l.label for l in g.y]
        p.add_point_labels(np.array(bubble_pts, float), bubbles, font_size=12, bold=True,
                           point_size=1, shape="rounded_rect", shape_color="white",
                           shape_opacity=1.0, text_color=AXIS_COLOR,
                           always_visible=True, pickable=False)

        # Story names and elevations, beside the building (a plan shows only its own)
        stories = levels if plan_only else g.stories
        if plane is not None and plane[0] == 0:
            story_pts = [(plane[1], y1 + pad, s.elevation) for s in stories]
        elif plane is not None and plane[0] == 1:
            story_pts = [(x1 + pad, plane[1], s.elevation) for s in stories]
        else:
            story_pts = [(x1 + pad, y0, s.elevation) for s in stories]
        story_txt = [f"{s.name}  {s.elevation:g}" for s in stories]
        p.add_point_labels(np.array(story_pts, float), story_txt, font_size=10,
                           point_size=1, shape_opacity=0.0, text_color="#555555",
                           always_visible=True, pickable=False)

    def _draw_grid_points(self, model, size):
        """Clickable grid intersections: free ones for "Draw nodes", all of them
        (small targets) while drawing beams and columns."""
        plane = self.plane(model)
        pts = model.grid.intersections(self._story_levels(model))
        if self.draw_tool:
            targets = [pt for pt in pts if self.in_view(pt, plane)]
            if targets:
                self._grid_points = targets
                self._grid_actor = self.plotter.add_mesh(
                    pv.PolyData(np.array(targets, float)), color=GRID_POINT_COLOR,
                    point_size=8, render_points_as_spheres=True, opacity=0.4, pickable=True)
            return
        free = [pt for pt in pts if model.find_node(*pt) is None and self.in_view(pt, plane)]
        if not free:
            where = f"on {self.active_story} " if self.active_story else ""
            self.plotter.add_text(
                f"Draw nodes: every grid point {where}already has a node.\n"
                "Add grid lines or stories in Grid data (Ctrl+G).",
                position="upper_left", font_size=10, color=GRID_POINT_COLOR)
            return
        self._grid_points = free
        self._grid_actor = self.plotter.add_mesh(
            pv.PolyData(np.array(free, float)), color=GRID_POINT_COLOR, point_size=11,
            render_points_as_spheres=True, opacity=0.55, pickable=True)
    # ------------------------------------------------------------ 2D views
    def plane(self, model):
        """(axis, value) of the 2D plane shown (axis 0 = X, 1 = Y, 2 = Z), or None in 3D."""
        f, g = self.view_filter, model.grid
        if not f or g is None:
            return None
        kind, name = f
        if kind == "story":
            s = next((s for s in g.stories if s.name == name), None)
            return (2, s.elevation) if s else None
        lines = g.x if kind == "x" else g.y
        line = next((l for l in lines if l.label == name), None)
        return (0 if kind == "x" else 1, line.ordinate) if line else None

    @staticmethod
    def in_view(xyz, plane, tol=1e-6):
        return plane is None or abs(xyz[plane[0]] - plane[1]) <= tol

    def view_title(self, model):
        plane = self.plane(model)
        if plane is None:
            return ""
        kind, name = self.view_filter
        axis, value = plane
        if kind == "story":
            return f"Plan View - {name} - Z = {value:g}"
        return f"Elevation View - {name} - {'XY'[axis]} = {value:g}"

    def set_view_filter(self, view_filter, model):
        """Show one story plan, one grid line elevation, or (None) everything in 3D."""
        self.view_filter = view_filter
        plane = self.plane(model)
        if plane is None:
            self.view_filter = None
        elif view_filter[0] == "story":
            self.last_plan = view_filter
        else:
            self.last_elevation = view_filter
        self._pending_camera = {None: self.home_view if self.home_view != "3d" else "3d",
                                0: "yz", 1: "zx", 2: "xy"}[None if plane is None else plane[0]]

    # ------------------------------------------------------------ camera
    def set_view(self, view):
        """Look straight at a plane ("xy", "yz", "zx") without perspective, or "3d"."""
        p = self.plotter
        self.is_2d = view != "3d"
        if view == "3d":
            p.disable_parallel_projection()
            p.view_isometric()
        else:
            p.enable_parallel_projection()
            {"xy": p.view_xy, "yz": p.view_yz, "zx": p.view_xz}[view]()
        p.reset_camera()
        p.render()

    def reset_camera(self):
        self.set_view(self.home_view)

    def close(self):
        self.plotter.close()
        super().close()


SHARED_SETTINGS = ("show_labels", "show_deformed", "show_grid", "grid_mode",
                   "add_node_mode", "active_story", "rotation_lock",
                   "draw_tool", "draw_anchor", "result_view")


class ViewArea(QWidget):
    """One 3D view, or two side by side: a plan (XY) view and a 3D view.

    Display settings apply to every view. The view clicked last is the active
    one (outlined in blue); the view buttons and Reset camera act on it.
    """

    picked = Signal(object, object, bool)
    active_changed = Signal(object)
    step_requested = Signal(object, int)   # view, -1 (up / previous) or +1 (down / next)
    switch_requested = Signal(object)      # view: flip between plan and elevation

    def __init__(self, parent=None):
        super().__init__(parent)
        self._splitter = QSplitter(Qt.Horizontal, self)
        self._splitter.setChildrenCollapsible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._splitter)
        self.views = []
        self._frames = []
        self._last_draw = None
        self.active = self._add_view("3d")

    # ---------------------------------------------------------- views
    def _add_view(self, home_view):
        frame = QFrame()
        frame.setObjectName("viewFrame")
        box = QVBoxLayout(frame)
        box.setContentsMargins(2, 2, 2, 2)
        box.setSpacing(0)
        view = ModelViewport(frame, home_view=home_view)
        view.header = self._header(view)
        box.addWidget(view.header)
        box.addWidget(view)
        if self.views:  # a new view starts with the same display settings
            for name in SHARED_SETTINGS:
                setattr(view, name, getattr(self.views[0], name))
        view.picked.connect(self.picked)
        view.activated.connect(self.set_active)
        self.views.append(view)
        self._frames.append(frame)
        # the plan view goes on the left
        self._splitter.insertWidget(0 if home_view == "xy" else self._splitter.count(), frame)
        return view

    def _header(self, view):
        """Bar above a 2D view: its title, small arrows to the next story or grid
        line, and a button to switch between plan and elevation."""
        bar = QWidget()
        bar.setStyleSheet("QWidget { background: #f2f7fc; } "
                          "QLabel { color: #1f6fb5; font-weight: bold; padding: 2px 6px; }")
        row = QHBoxLayout(bar)
        row.setContentsMargins(2, 1, 2, 1)
        row.setSpacing(1)
        view.header_title = QLabel()
        row.addWidget(view.header_title)
        row.addStretch(1)
        buttons = []
        for step in (-1, 1):
            btn = QToolButton()
            btn.setAutoRaise(True)
            btn.clicked.connect(lambda _=False, s=step: self.step_requested.emit(view, s))
            row.addWidget(btn)
            buttons.append(btn)
        view.header_arrows = buttons
        swap = QToolButton()
        swap.setAutoRaise(True)
        swap.setIcon(icon("mode:swap"))
        swap.setToolTip("Switch between plan and elevation")
        swap.clicked.connect(lambda: self.switch_requested.emit(view))
        row.addWidget(swap)
        bar.hide()
        return bar

    def update_headers(self, model):
        """Show the header bar on 2D views, with arrows that fit plan or elevation."""
        for view in self.views:
            f = view.view_filter
            view.header.setVisible(f is not None)
            if f is None:
                continue
            view.header_title.setText(view.view_title(model))
            up, down = view.header_arrows
            if f[0] == "story":
                up.setArrowType(Qt.UpArrow)
                up.setToolTip("Story above (Page Up)")
                down.setArrowType(Qt.DownArrow)
                down.setToolTip("Story below (Page Down)")
            else:
                up.setArrowType(Qt.LeftArrow)
                up.setToolTip("Previous grid line (Page Up)")
                down.setArrowType(Qt.RightArrow)
                down.setToolTip("Next grid line (Page Down)")

    def visible_views(self):
        return [v for v, f in zip(self.views, self._frames) if not f.isHidden()]

    @property
    def two_views(self):
        return len(self.visible_views()) > 1

    def set_two_views(self, on):
        """Show or hide the plan view next to the 3D view."""
        if on and len(self.views) == 1:
            plan = self._add_view("xy")
            if self._last_draw is not None:
                plan.draw(*self._last_draw, reset_camera=True)
            else:
                plan.set_view("xy")
        elif len(self.views) > 1:
            self._frames[1].setVisible(on)
            if on and self._last_draw is not None:
                self.views[1].draw(*self._last_draw)
        if on:
            sizes = [1] * self._splitter.count()
            self._splitter.setSizes([s * 1000 for s in sizes])
        self.set_active(self.views[1] if on else self.views[0])

    def set_active(self, view):
        changed = view is not getattr(self, "active", None)
        self.active = view
        if changed:
            self.active_changed.emit(view)
        many = self.two_views
        for v, frame in zip(self.views, self._frames):
            color = "#1f6fb5" if many and v is view else "transparent"
            frame.setStyleSheet(f"QFrame#viewFrame {{ border: 2px solid {color}; }}")

    # ---------------------------------------------- same API as one view
    def draw(self, model, selection=None, results=None, reset_camera=False):
        self._last_draw = (model, selection, results)
        for view in self.visible_views():
            view.draw(model, selection, results, reset_camera)
        self.update_headers(model)

    def update_selection(self, model, selection, results=None):
        """A new selection: each view replaces only its highlight layer."""
        self._last_draw = (model, selection, results)
        for view in self.visible_views():
            if not view.update_selection(model, selection):
                view.draw(model, selection, results)

    def set_animation(self, on):
        for view in self.views:
            view.set_animation(on and view in self.visible_views())

    def set_view(self, view):
        self.active.set_view(view)

    def set_view_filter(self, view_filter):
        """2D view (story plan / grid elevation) for the active view; None = 3D."""
        view = self.active
        if self._last_draw is None:
            view.view_filter = view_filter
            return
        model = self._last_draw[0]
        view.set_view_filter(view_filter, model)
        view.draw(*self._last_draw)
        self.update_headers(model)

    def reset_camera(self):
        self.active.reset_camera()

    @property
    def free_grid_points(self):
        """Grid points "Draw nodes" can still place a node on (any visible view)."""
        return max((v._grid_points for v in self.visible_views()), key=len, default=[])

    # The first (3D) view, for code and tests that work with one view
    @property
    def plotter(self):
        return self.views[0].plotter

    def pick(self, x, y):
        return self.views[0].pick(x, y)

    def display_position(self, xyz):
        return self.views[0].display_position(xyz)

    def close(self):
        for view in self.views:
            view.close()
        super().close()


def _shared_setting(name):
    def get(self):
        return getattr(self.views[0], name)

    def set_(self, value):
        for view in self.views:
            setattr(view, name, value)
    return property(get, set_)


for _name in SHARED_SETTINGS:
    setattr(ViewArea, _name, _shared_setting(_name))