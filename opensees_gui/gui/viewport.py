"""3D view of the model, built on PyVista (VTK)."""

import numpy as np
import pyvista as pv
from pyvistaqt import QtInteractor
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..core.model import Model

ELEMENT_COLOR = "#4a6fa5"
SELECTED_COLOR = "#e4572e"
NODE_COLOR = "#222222"
SUPPORT_COLOR = "#2a9d8f"
LOAD_COLOR = "#d62828"
DEFORMED_COLOR = "#f4a261"


class ModelViewport(QWidget):
    node_clicked = Signal(int)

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
        self._model: Model | None = None
        try:
            self.plotter.enable_point_picking(
                callback=self._on_pick, left_clicking=True, show_message=False,
                show_point=False, pickable_window=False)
        except TypeError:  # older/newer PyVista signature
            self.plotter.enable_point_picking(callback=self._on_pick, show_message=False)

    # ------------------------------------------------------------------
    def _on_pick(self, point, *args):
        if self._model is None or point is None:
            return
        tol = 0.03 * self._model.bounds_size()
        best = min(self._model.nodes.values(),
                   key=lambda n: np.linalg.norm(np.subtract(n.coords, point)), default=None)
        if best is not None and np.linalg.norm(np.subtract(best.coords, point)) <= tol:
            self.node_clicked.emit(best.tag)

    def draw(self, model: Model, selection=None, results=None, reset_camera=False):
        """Redraw everything. selection is (kind, tag) from the model tree."""
        self._model = model
        p = self.plotter
        p.clear_actors()
        if not model.nodes:
            p.render()
            return

        tags = sorted(model.nodes)
        index = {t: i for i, t in enumerate(tags)}
        points = np.array([model.nodes[t].coords for t in tags], dtype=float)
        size = model.bounds_size()
        kind, sel_tag = selection or (None, None)

        # Elements
        elems = [e for e in model.elements.values()
                 if e.node_i in index and e.node_j in index]
        if elems:
            lines = np.hstack([[2, index[e.node_i], index[e.node_j]] for e in elems])
            p.add_mesh(pv.PolyData(points, lines=lines), color=ELEMENT_COLOR,
                       line_width=4, render_lines_as_tubes=True, pickable=False)

        # Highlight selection
        highlight = None
        if kind == "elements" and sel_tag in model.elements:
            e = model.elements[sel_tag]
            highlight = pv.Line(model.nodes[e.node_i].coords, model.nodes[e.node_j].coords)
        elif kind == "nodes" and sel_tag in model.nodes:
            highlight = pv.PolyData(np.array([model.nodes[sel_tag].coords], dtype=float))
        elif kind == "loads" and sel_tag in model.loads:
            highlight = pv.PolyData(np.array([model.nodes[model.loads[sel_tag].node].coords], dtype=float))
        elif kind == "sections" and sel_tag in model.sections:
            sel = [e for e in elems if e.section == sel_tag]
            if sel:
                lines = np.hstack([[2, index[e.node_i], index[e.node_j]] for e in sel])
                highlight = pv.PolyData(points, lines=lines)
        if highlight is not None:
            p.add_mesh(highlight, color=SELECTED_COLOR, line_width=7, point_size=16,
                       render_lines_as_tubes=True, render_points_as_spheres=True,
                       pickable=False)

        # Nodes
        p.add_mesh(pv.PolyData(points), color=NODE_COLOR, point_size=9,
                   render_points_as_spheres=True, pickable=True)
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
                arrow_len = 0.08 * size
                starts.append(np.array(model.nodes[load.node].coords) - d * arrow_len)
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
