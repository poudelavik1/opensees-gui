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


GRID_MODES = (  # (key, menu text)
    ("box", "3D grid box"),
    ("xy", "XY plane"),
    ("yz", "YZ plane"),
    ("zx", "ZX plane"),
    ("structural", "Structural grid (A, B... / 1, 2...)"),
)
_PLANE_NORMAL = {"xy": 2, "yz": 0, "zx": 1}  # axis perpendicular to each plane


def grid_label(i):
    """0 -> A, 25 -> Z, 26 -> AA, ..."""
    label = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        label = chr(65 + r) + label
    return label


def grid_coordinates(model, tol=1e-6):
    """Distinct X and Y node coordinates and the base level, for the structural grid."""
    def distinct(values):
        out = []
        for v in sorted(values):
            if not out or v - out[-1] > tol:
                out.append(v)
        return out

    nodes = list(model.nodes.values())
    return (distinct(n.x for n in nodes), distinct(n.y for n in nodes),
            min(n.z for n in nodes))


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
    pts = np.array([n.coords for n in model.nodes.values()], dtype=float)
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
    # kind ("nodes" / "elements", or None for empty space), tag, additive (Ctrl held)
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
        self.grid_mode = "box"  # one of GRID_MODES

        self._node_actor = None
        self._node_tags = []
        self._element_actor = None
        self._element_tags = []
        self._press_pos = None

        self._node_picker = vtk.vtkPointPicker()
        self._node_picker.SetTolerance(0.012)
        self._node_picker.PickFromListOn()
        self._element_picker = vtk.vtkCellPicker()
        self._element_picker.SetTolerance(0.008)
        self._element_picker.PickFromListOn()

        # VTK's camera controls swallow the mouse-release event, so clicks are
        # detected from the Qt events of the 3D widget instead.
        self.plotter.interactor.installEventFilter(self)

    # ------------------------------------------------------------ picking
    def eventFilter(self, obj, event):
        etype = event.type()
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press_pos = event.position()
        elif (etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
              and self._press_pos is not None):
            pos, start = event.position(), self._press_pos
            self._press_pos = None
            # Moving less than a few pixels is a click; more is a drag (rotate/pan).
            if abs(pos.x() - start.x()) <= CLICK_PIXELS and abs(pos.y() - start.y()) <= CLICK_PIXELS:
                self._handle_click(pos, event.modifiers())
        return False  # let VTK handle the event too (rotate, zoom, pan)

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
        if self._node_actor is not None:
            self._node_picker.InitializePickList()
            self._node_picker.AddPickList(self._node_actor)
            if self._node_picker.Pick(x, y, 0, renderer):
                pid = self._node_picker.GetPointId()
                if 0 <= pid < len(self._node_tags):
                    return "nodes", self._node_tags[pid]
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
        self._node_actor = self._element_actor = None
        self._node_tags, self._element_tags = [], []
        if not model.nodes:
            p.render()
            return

        tags = sorted(model.nodes)
        index = {t: i for i, t in enumerate(tags)}
        points = np.array([model.nodes[t].coords for t in tags], dtype=float)
        size = model.bounds_size()
        selection = normalize_selection(selection)

        if self.show_grid:
            if self.grid_mode == "structural":
                self._draw_structural_grid(model, size)
            else:
                mode = self.grid_mode
                self._draw_grid(model, _PLANE_NORMAL.values() if mode == "box"
                                else [_PLANE_NORMAL[mode]])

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
            elif kind == "loads" and tag in model.loads:
                sel_nodes.add(model.loads[tag].node)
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

        # Point loads (forces only)
        starts, dirs = [], []
        for load in model.loads.values():
            if load.node not in model.nodes:
                continue
            f = np.array([load.Fx, load.Fy, load.Fz])
            norm = np.linalg.norm(f)
            if norm > 0:
                d = f / norm
                starts.append(np.array(model.nodes[load.node].coords) - d * 0.08 * size)
                dirs.append(d)
        if starts:
            p.add_arrows(np.array(starts), np.array(dirs), mag=0.08 * size,
                         color=LOAD_COLOR, pickable=False)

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
    def _draw_structural_grid(self, model, size):
        """Dashed plan grid through every distinct node X and Y, at the base level.

        Lines of constant X are labelled A, B, C...; lines of constant Y 1, 2, 3...
        """
        p = self.plotter
        xs, ys, z = grid_coordinates(model)
        margin = 0.12 * size
        x0, x1 = xs[0] - margin, xs[-1] + margin
        y0, y1 = ys[0] - margin, ys[-1] + margin
        starts = [(x, y0, z) for x in xs] + [(x0, y, z) for y in ys]
        ends = [(x, y1, z) for x in xs] + [(x1, y, z) for y in ys]
        dash = size / 80
        points, cells = dashed_lines(starts, ends, dash, dash * 0.7)
        if len(points):
            p.add_mesh(pv.PolyData(points, lines=cells), color="#8a8a8a",
                       line_width=1.5, pickable=False)

        # Grid bubbles just past the end of each line, with the coordinate
        pad = 0.04 * size
        label_points, labels = [], []
        for i, x in enumerate(xs):
            label_points.append((x, y0 - pad, z))
            labels.append(f"{grid_label(i)}\nx={x:g}")
        for i, y in enumerate(ys):
            label_points.append((x0 - pad, y, z))
            labels.append(f"{i + 1}\ny={y:g}")
        p.add_point_labels(np.array(label_points, float), labels, font_size=10,
                           point_size=1, shape_color="white", shape_opacity=0.8,
                           text_color="#444444", always_visible=True, pickable=False)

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
