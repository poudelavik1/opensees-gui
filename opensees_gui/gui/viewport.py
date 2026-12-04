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

CLICK_PIXELS = 5  # mouse moving less than this between press and release is a click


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
            p.view_isometric()
            p.reset_camera()
        p.render()

    def reset_camera(self):
        self.plotter.view_isometric()
        self.plotter.reset_camera()

    def close(self):
        self.plotter.close()
        super().close()
