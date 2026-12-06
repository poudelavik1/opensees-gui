"""The main application window."""

import tempfile
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QComboBox,
                               QDockWidget, QFileDialog, QInputDialog, QLabel,
                               QToolButton,
                               QMainWindow, QMessageBox, QPlainTextEdit,
                               QTreeWidget, QTreeWidgetItem)

from .. import __version__
from ..codegen import generate_script
from ..core import build_frame, load_model, save_model
from ..core.io import FILE_FILTER
from ..core.e2k_import import build_model, parse_e2k
from ..core.opensees_import import import_opensees_script
from ..core.drawing import beam_between, column_below
from ..core.history import UndoHistory
from ..core.script_apply import apply_script
from ..core.model import FIBER_SHAPES, FiberSection, Model
from ..runner import run_script
from .analysis_dialogs import (AnalysisSettingsDialog, DriftDialog, ModalDialog,
                               PushoverDialog, SpectrumDialog, TimeHistoryDialog)
from ..core.results import COMPONENTS, drift_summary
from .code_panel import CodePanel
from .mode_viewer import ModeShapeViewer
from .dialogs import (AddElementDialog, AddNodeDialog, FrameGeneratorDialog,
                      ImportPatternsDialog)
from .grid_dialog import GridDialog
from .icons import icon
from .property_panel import PropertyPanel
from .viewport import GRID_MODES, ROTATION_LOCKS, ViewArea

GROUPS = (("nodes", "Nodes"), ("sections", "Sections"),
          ("elements", "Elements"), ("loads", "Loads"), ("member_loads", "Member loads"))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.model = Model()
        self.history = UndoHistory(self.model.to_dict())  # Ctrl+Z / Ctrl+Y
        self.path: Path | None = None
        self.dirty = False
        self.results = None
        self._temp_dir = None

        self.viewport = ViewArea(self)  # one 3D view, or plan + 3D
        self.setCentralWidget(self.viewport)
        self.viewport.picked.connect(self._on_viewport_pick)
        self.viewport.active_changed.connect(lambda _v: self._sync_plane_combo())
        self.viewport.step_requested.connect(self._step_view)
        self.viewport.switch_requested.connect(self._switch_view)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection)
        self._dock(self.tree, "Model", Qt.LeftDockWidgetArea)

        self.properties = PropertyPanel()
        self.properties.changed.connect(lambda: self.model_changed(keep_selection=True))
        props_dock = self._dock(self.properties, "Properties", Qt.RightDockWidgetArea)

        self.code_panel = CodePanel()
        self.code_panel.apply_requested.connect(self.apply_edited_script)
        self.code_panel.execute_requested.connect(self.execute_script)
        code_dock = self._dock(self.code_panel, "OpenSeesPy code (live)", Qt.RightDockWidgetArea)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        log_dock = self._dock(self.log, "Output", Qt.BottomDockWidgetArea)

        self._build_actions()
        self._update_undo_actions()
        self.resize(1500, 900)
        self.resizeDocks([code_dock], [560], Qt.Horizontal)
        self.resizeDocks([props_dock, code_dock], [270, 700], Qt.Vertical)
        self.resizeDocks([log_dock], [120], Qt.Vertical)
        self.refresh(reset_camera=True)

    # ------------------------------------------------------------- layout
    def _dock(self, widget, title, area):
        dock = QDockWidget(title, self)
        dock.setObjectName(title)
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _action(self, text, slot, shortcut=None, tip=None):
        act = QAction(text, self)
        act.triggered.connect(slot)
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
        if tip:
            act.setStatusTip(tip)
        return act

    def _build_actions(self):
        a = self._action
        file_menu = self.menuBar().addMenu("&File")
        self.act_new = a("&New", self.new_project, QKeySequence.New)
        self.act_open = a("&Open...", self.open_project, QKeySequence.Open)
        self.act_save = a("&Save", self.save_project, QKeySequence.Save)
        self.act_save_as = a("Save &As...", self.save_project_as, QKeySequence.SaveAs)
        self.act_import_e2k = a("&Import .e2k model...", self.import_e2k,
                                  tip="Read an .e2k text model exported from structural analysis software")
        self.act_import_ops = a("Import &OpenSeesPy script (.py)...", self.import_opensees,
                                tip="Read the model from an existing OpenSeesPy script")
        self.act_export = a("&Export OpenSeesPy script...", self.export_script, "Ctrl+E",
                            "Write the model as a Python script")
        for act in (self.act_new, self.act_open, self.act_save, self.act_save_as):
            file_menu.addAction(act)
        file_menu.addSeparator()
        file_menu.addAction(self.act_import_e2k)
        file_menu.addAction(self.act_import_ops)
        file_menu.addAction(self.act_export)
        file_menu.addSeparator()
        file_menu.addAction(a("&Quit", self.close, QKeySequence.Quit))

        edit_menu = self.menuBar().addMenu("&Edit")
        self.act_undo = a("&Undo", self.undo, QKeySequence.Undo, "Undo the last change (Ctrl+Z)")
        self.act_redo = a("&Redo", self.redo, QKeySequence.Redo, "Redo what was undone (Ctrl+Y)")
        self.act_redo.setShortcuts([QKeySequence.Redo, QKeySequence("Ctrl+Shift+Z")])
        edit_menu.addAction(self.act_undo)
        edit_menu.addAction(self.act_redo)

        model_menu = self.menuBar().addMenu("&Model")
        self.act_frame = a("Generate 3D &frame...", self.generate_frame,
                           tip="Create a regular building frame")
        self.act_grid_data = a("&Grid data...", self.edit_grid, "Ctrl+G",
                               "Grid lines and stories")
        self.act_draw_nodes = a("&Draw nodes on grid", lambda: None, "D",
                                "Click grid intersections to add nodes")
        self.act_draw_beam = a("Draw &beams", lambda: None, "B",
                               "Click a start point, then each next point; Esc to finish")
        self.act_draw_column = a("Draw c&olumns", lambda: None, "C",
                                 "Click a point on a story: column down to the story below")
        self.draw_group = QActionGroup(self)
        self.draw_group.setExclusionPolicy(QActionGroup.ExclusionPolicy.ExclusiveOptional)
        for act in (self.act_draw_nodes, self.act_draw_beam, self.act_draw_column):
            act.setCheckable(True)
            self.draw_group.addAction(act)
        # toggled (not triggered): switching one tool on switches the others off
        self.act_draw_nodes.toggled.connect(self._toggle_draw_nodes)
        self.act_draw_beam.toggled.connect(lambda on: self._toggle_draw_tool("beam", on))
        self.act_draw_column.toggled.connect(lambda on: self._toggle_draw_tool("column", on))
        self.act_fill_grid = a("Nodes at all grid &points", self.fill_grid_nodes,
                               tip="Add a node at every empty grid intersection")
        self.act_node = a("Add &node...", self.add_node, "N")
        self.act_section = a("Add &section", self.add_section, tip="Elastic section")
        self.act_fiber = a("Add &fiber section (nonlinear)...", self.add_fiber_section,
                           tip="Steel I or RC rectangle made of fibers: members can yield")
        self.act_element = a("Add &element...", self.add_element, "E")
        self.act_load = a("Add &load", self.add_load, "L")
        self.act_member_load = a("Add &member load", self.add_member_load, "Shift+L",
                                 "Uniform load along each selected member")
        self.act_delete = a("&Delete selected", self.delete_selected, QKeySequence.Delete)
        self.act_check = a("&Check model", self.check_model)
        for act in (self.act_frame, None, self.act_grid_data, self.act_draw_nodes,
                    self.act_draw_beam, self.act_draw_column, self.act_fill_grid, None, self.act_node, self.act_section, self.act_fiber,
                    self.act_element, self.act_load, self.act_member_load, None,
                    self.act_delete, self.act_check):
            model_menu.addSeparator() if act is None else model_menu.addAction(act)

        select_menu = self.menuBar().addMenu("&Select")
        select_menu.addAction(a("All &members", lambda: self.select_all("elements"), "Ctrl+M"))
        select_menu.addAction(a("All &nodes", lambda: self.select_all("nodes"), "Ctrl+Shift+N"))
        select_menu.addAction(a("All &loads", lambda: self.select_all("loads")))
        select_menu.addAction(a("All membe&r loads", lambda: self.select_all("member_loads")))
        select_menu.addAction(a("Loads on &one node...", self.select_loads_of_one_node,
                                tip="Pick a node and select only its load(s)"))
        select_menu.addAction(a("Loads on selected &node(s)", self.select_loads_of_nodes,
                                "Ctrl+L", "Select only the loads acting on the selected nodes"))
        select_menu.addSeparator()
        select_menu.addAction(a("&Clear selection", self._escape, "Esc"))

        analysis_menu = self.menuBar().addMenu("&Analysis")
        self.act_settings = a("Analysis &settings...", self.edit_analysis_settings,
                              tip="Static, pushover, time-history, modal or response "
                                  "spectrum analysis")
        self.act_run = a("&Run analysis", self.run_analysis, "F5")
        self.act_drifts = a("Storey &drifts...", self.show_drifts, tip="Drift of each storey")
        self.act_modes = a("&Mode shape viewer (live)...", self.show_mode_viewer, "Ctrl+Shift+M",
                           "Animated mode shapes that update as you edit the model")
        analysis_menu.addAction(self.act_settings)
        analysis_menu.addAction(self.act_run)
        analysis_menu.addSeparator()
        analysis_menu.addAction(self.act_drifts)
        analysis_menu.addAction(self.act_modes)

        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(a("&Reset camera", self.viewport.reset_camera, "R"))
        self.act_labels = a("Node &labels", self._toggle_labels)
        self.act_labels.setCheckable(True)
        self.act_labels.setChecked(True)
        self.act_deformed = a("&Deformed shape", self._toggle_deformed)
        self.act_deformed.setCheckable(True)
        self.act_deformed.setChecked(True)
        self.act_grid = QAction("&Grid", self)
        self.act_grid.setShortcut(QKeySequence("G"))
        self.act_grid.setCheckable(True)
        self.act_grid.setChecked(True)
        self.act_grid.toggled.connect(self._toggle_grid)
        self.act_two_views = QAction("&Two views (plan + 3D)", self)
        self.act_two_views.setShortcut(QKeySequence("Ctrl+2"))
        self.act_two_views.setCheckable(True)
        self.act_two_views.setStatusTip("Show a plan view next to the 3D view")
        self.act_two_views.toggled.connect(self._toggle_two_views)
        view_menu.addAction(self.act_two_views)
        view_menu.addSeparator()
        view_menu.addAction(self.act_grid)
        view_menu.addAction(self.act_labels)
        view_menu.addAction(self.act_deformed)

        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(a("&About", self.about))

        tb = self.addToolBar("Main")
        tb.setObjectName("MainToolbar")
        for act in (self.act_new, self.act_open, self.act_save, None, self.act_undo,
                    self.act_redo, None, self.act_frame,
                    self.act_node, self.act_section, self.act_element, self.act_load,
                    self.act_member_load, self.act_delete, None, self.act_check, self.act_export, self.act_settings,
                    self.act_run):
            tb.addSeparator() if act is None else tb.addAction(act)
        # what the 3D view shows after an analysis
        self.result_combo = QComboBox()
        self.result_combo.setToolTip("Show the deformed shape or a member force diagram")
        self.result_combo.addItem("Show: deformed shape", "deformed")
        for key, (_, title) in COMPONENTS.items():
            self.result_combo.addItem(f"Show: {title}", key)
        self.result_combo.currentIndexChanged.connect(self._result_view_changed)

        # Second row: grid and view controls
        self.addToolBarBreak()
        tb = self.addToolBar("Grid and view")
        tb.setObjectName("GridToolbar")
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)  # grid tools: icon + text
        tb.setIconSize(QSize(24, 24))
        tb.setStyleSheet("QToolButton:checked { background: #dcebf8; color: #16324f; border: 1px solid #1f6fb5; "
                         "border-radius: 4px; }")

        # Grid on/off checkbox, kept in step with View > Grid
        self.grid_check = QCheckBox("Grid")
        self.grid_check.setToolTip("Show the dashed grid coordinate system (G)")
        self.grid_check.setChecked(True)
        self.grid_check.toggled.connect(self.act_grid.setChecked)
        self.act_grid.toggled.connect(self.grid_check.setChecked)
        tb.addWidget(self.grid_check)

        # Which grid to show: dropdown, plus one icon button per option
        self.grid_combo = QComboBox()
        self.grid_combo.setToolTip("Which grid to show")
        tb.addWidget(self.grid_combo)
        self.grid_buttons = self._option_buttons(
            tb, self.grid_combo, "grid", GRID_MODES, self._grid_mode_changed)

        # Straight-on views (no perspective), and back to 3D
        tb.addSeparator()
        for view, tip in (("xy", "XY view: look straight down at the plan"),
                          ("yz", "YZ view: look straight along X"),
                          ("zx", "ZX view: look straight along Y"),
                          ("3d", "3D view (R)")):
            btn = self._icon_button(f"view:{view}", tip)
            btn.clicked.connect(lambda _=False, v=view: self._view_button(v))
            tb.addWidget(btn)

        two = QToolButton()
        two.setDefaultAction(self.act_two_views)
        self.act_two_views.setIcon(icon("view:two"))
        self.act_two_views.setText("2 views")
        self.act_two_views.setToolTip("Two views: plan and 3D side by side (Ctrl+2)")
        two.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        two.setIconSize(QSize(24, 24))
        two.setAutoRaise(True)
        tb.addWidget(two)

        # 3D / Plan / Elevation switch for the active view
        tb.addSeparator()
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons = {}
        for mode, text, tip in (("3d", "3D", "3D view of everything"),
                                ("plan", "Plan", "Plan view of one story"),
                                ("elevation", "Elevation", "Elevation view of one grid line")):
            btn = QToolButton()
            btn.setIcon(icon(f"mode:{mode}"))
            btn.setText(text)
            btn.setToolTip(tip)
            btn.setCheckable(True)
            btn.setAutoRaise(True)
            btn.setIconSize(QSize(22, 22))
            btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            btn.clicked.connect(lambda _=False, m=mode: self.set_view_mode(m))
            self.mode_group.addButton(btn)
            self.mode_buttons[mode] = btn
            tb.addWidget(btn)
        self.mode_buttons["3d"].setChecked(True)

        # 2D view of the active view: one story plan or one grid line elevation
        self.plane_combo = QComboBox()
        self.plane_combo.setToolTip("2D view: show one story (plan) or one grid line "
                                    "(elevation) in the active view")
        self.plane_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.plane_combo.currentIndexChanged.connect(self._plane_changed)
        tb.addWidget(self.plane_combo)
        self.plane_arrows = []
        for step in (-1, 1):
            btn = QToolButton()
            btn.setAutoRaise(True)
            btn.clicked.connect(lambda _=False, s=step: self._step_plane(s))
            tb.addWidget(btn)
            self.plane_arrows.append(btn)
        for key, step in (("PgUp", -1), ("PgDown", 1)):
            shortcut = QAction(self)
            shortcut.setShortcut(QKeySequence(key))
            shortcut.triggered.connect(lambda _=False, s=step: self._step_plane(s))
            self.addAction(shortcut)

        # Lock mouse rotation of the structure to one axis: dropdown + icons
        tb.addSeparator()
        self.rotate_combo = QComboBox()
        self.rotate_combo.setToolTip("Mouse rotation. Shift+drag still pans, the wheel zooms.")
        tb.addWidget(self.rotate_combo)
        self.rotate_buttons = self._option_buttons(
            tb, self.rotate_combo, "rotate", ROTATION_LOCKS, self._rotation_lock_changed,
            tip_prefix="Rotate: ")

        # Third row: grid tools (edit it, draw nodes on it, choose the story)
        self.addToolBarBreak()
        tb = self.addToolBar("Grid tools")
        tb.setObjectName("GridToolsToolbar")
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        tb.setIconSize(QSize(24, 24))
        tb.setStyleSheet("QToolButton:checked { background: #dcebf8; color: #16324f; "
                         "border: 1px solid #1f6fb5; border-radius: 4px; }")
        self.act_grid_data.setIcon(icon("tool:grid_data"))
        self.act_draw_nodes.setIcon(icon("tool:draw_nodes"))
        self.act_fill_grid.setIcon(icon("tool:fill_grid"))
        self.act_draw_beam.setIcon(icon("tool:draw_beam"))
        self.act_draw_column.setIcon(icon("tool:draw_column"))
        tb.addAction(self.act_grid_data)
        tb.addSeparator()
        tb.addAction(self.act_draw_nodes)
        tb.addAction(self.act_draw_beam)
        tb.addAction(self.act_draw_column)
        self.draw_section_combo = QComboBox()
        self.draw_section_combo.setToolTip("Section for the beams / columns you draw. "
                                           "Auto: a section named like Beam / Column "
                                           "(made if missing).")
        self.draw_section_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.draw_section_combo.currentIndexChanged.connect(self._draw_section_changed)
        tb.addWidget(self.draw_section_combo)
        self._draw_sections = {"beam": None, "column": None}   # None = Auto
        tb.addSeparator()
        self.story_combo = QComboBox()
        self.story_combo.setToolTip("Story to draw nodes on (and to highlight in the grid)")
        self.story_combo.currentIndexChanged.connect(self._story_changed)
        tb.addWidget(self.story_combo)
        tb.addAction(self.act_fill_grid)

        # Results, on the same row: what the 3D view shows, drifts, mode shapes
        rb = self.addToolBar("Results")
        rb.setObjectName("ResultsToolbar")
        rb.addWidget(self.result_combo)
        rb.addAction(self.act_drifts)
        rb.addAction(self.act_modes)

    def _icon_button(self, icon_name, tip, checkable=False):
        btn = QToolButton()
        btn.setIcon(icon(icon_name))
        btn.setIconSize(QSize(24, 24))
        btn.setToolTip(tip)
        btn.setCheckable(checkable)
        btn.setAutoRaise(True)
        return btn

    def _option_buttons(self, tb, combo, prefix, options, on_change, tip_prefix=""):
        """Fill `combo` with icon items and add a matching exclusive icon button for
        each option. Picking either one updates the other."""
        group = QButtonGroup(self)
        group.setExclusive(True)
        buttons = []
        for i, (key, text) in enumerate(options):
            combo.addItem(icon(f"{prefix}:{key}"), text, key)
            btn = self._icon_button(f"{prefix}:{key}", tip_prefix + text, checkable=True)
            btn.clicked.connect(lambda _=False, i=i: combo.setCurrentIndex(i))
            group.addButton(btn, i)
            buttons.append(btn)
            tb.addWidget(btn)
        combo.setIconSize(QSize(20, 20))
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(14)
        buttons[0].setChecked(True)

        def changed(index):
            if 0 <= index < len(buttons):
                buttons[index].setChecked(True)
            on_change(index)
        combo.currentIndexChanged.connect(changed)
        return buttons
    # -------------------------------------------------------------- state
    def model_changed(self, keep_selection=False):
        self._record()
        self.results = None  # old results no longer match the model
        self.refresh(keep_selection=keep_selection)

    # ------------------------------------------------------- undo / redo
    def _record(self):
        """Add the current model to the undo history (after a change)."""
        if self.history.push(self.model.to_dict()):
            self.dirty = True
        self._update_undo_actions()

    def _new_history(self, saved):
        """A new, opened, generated or imported model starts a fresh history."""
        self.history.reset(self.model.to_dict(), saved=saved)
        self._update_undo_actions()

    def _update_undo_actions(self):
        self.act_undo.setEnabled(self.history.can_undo)
        self.act_redo.setEnabled(self.history.can_redo)

    def undo(self):
        self._restore(self.history.undo(), "Undo")

    def redo(self):
        self._restore(self.history.redo(), "Redo")

    def _restore(self, state, what):
        if state is None:
            self.statusBar().showMessage(f"Nothing to {what.lower()}")
            return
        self.model = Model.from_dict(state)
        self.results = None
        self.dirty = not self.history.is_saved
        self.refresh(keep_selection=True)
        self._update_undo_actions()
        self.statusBar().showMessage(f"{what}: {len(self.model.nodes)} nodes, "
                                     f"{len(self.model.elements)} elements, "
                                     f"{len(self.model.loads)} loads")

    def refresh(self, keep_selection=True, reset_camera=False):
        viewer = getattr(self, "_mode_viewer", None)
        if viewer is not None and viewer.isVisible():   # live mode shapes follow edits
            viewer.update_model(self.model.to_dict())
        selection = self.selected_items() if keep_selection else []
        self._refresh_story_combo()
        self._refresh_plane_combo()
        self._refresh_draw_sections()
        self._rebuild_tree()
        self.set_selection(selection, redraw=False)
        self.viewport.draw(self.model, self.selected_items(), self.results, reset_camera)
        self.code_panel.update_code(self.model, self.selected_items())
        name =self.path.name if self.path else "Untitled"
        self.setWindowTitle(f"{name}{' *' if self.dirty else ''} - OpenSees GUI")
        self.statusBar().showMessage(
            f"{len(self.model.nodes)} nodes, {len(self.model.elements)} elements, "
            f"{len(self.model.loads)} loads   |   units: {self.model.units}")

    def _rebuild_tree(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        for key, label in GROUPS:
            collection = getattr(self.model, key)
            group = QTreeWidgetItem([f"{label} ({len(collection)})"])
            group.setData(0, Qt.UserRole, (key, None))
            self.tree.addTopLevelItem(group)
            for tag, obj in sorted(collection.items()):
                group.addChild(QTreeWidgetItem([self._describe(key, obj)]))
                group.child(group.childCount() - 1).setData(0, Qt.UserRole, (key, tag))
        self.tree.blockSignals(False)

    @staticmethod
    def _describe(key, obj):
        if key == "nodes":
            sup = "  [support]" if obj.is_supported else ""
            return f"{obj.tag}: ({obj.x:g}, {obj.y:g}, {obj.z:g}){sup}"
        if key == "sections":
            kind = f"  (fiber, {obj.shape})" if isinstance(obj, FiberSection) else ""
            return f"{obj.tag}: {obj.name}{kind}"
        if key == "elements":
            return f"{obj.tag}: {obj.node_i} -> {obj.node_j}  (sec {obj.section})"
        if key == "member_loads":
            return f"{obj.tag}: member {obj.member}  w={obj.w:g}  ({obj.direction})"
        if key == "loads":
            forces = ", ".join(f"{n}={v:g}" for n, v in
                               zip(("Fx", "Fy", "Fz", "Mx", "My", "Mz"), obj.values) if v)
            return f"{obj.tag}: node {obj.node}  {forces or '(zero)'}"
        return str(obj.tag)

    # ---------------------------------------------------------- selection
    def selected_items(self):
        """All selected (kind, tag) pairs, in model-tree order."""
        out = []
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            for j in range(group.childCount()):
                child = group.child(j)
                if child.isSelected():
                    out.append(child.data(0, Qt.UserRole))
        return out

    def current_selection(self):
        items = self.selected_items()
        return items[0] if items else None

    def _tree_item(self, key, tag):
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            for j in range(group.childCount()):
                child = group.child(j)
                if child.data(0, Qt.UserRole) == (key, tag):
                    return child
        return None

    def set_selection(self, items, redraw=True):
        self.tree.blockSignals(True)
        self.tree.clearSelection()
        first = None
        for key, tag in items:
            child = self._tree_item(key, tag)
            if child is not None:
                child.setSelected(True)
                child.parent().setExpanded(True)
                first = first or child
        if first is not None:
            self.tree.scrollToItem(first)
        self.tree.blockSignals(False)
        self._selection_changed(redraw)

    def select(self, key, tag, add=False):
        """Select one item; with add=True toggle it in the current selection."""
        items = self.selected_items() if add else []
        if (key, tag) in items:
            items.remove((key, tag))
        else:
            items.append((key, tag))
        self.set_selection(items)

    def select_all(self, key):
        self.set_selection([(key, tag) for tag in sorted(getattr(self.model, key))])

    def select_loads_of_one_node(self):
        """Ask for one node and select only the loads acting on it."""
        loaded = sorted({l.node for l in self.model.loads.values() if l.node in self.model.nodes})
        if not loaded:
            QMessageBox.information(self, "Select loads", "The model has no loads.")
            return
        items = []
        for tag in loaded:
            n = self.model.nodes[tag]
            count = sum(1 for l in self.model.loads.values() if l.node == tag)
            where = self.model.grid.name_of(n.x, n.y, n.z)
            items.append(f"Node {tag}  ({n.x:g}, {n.y:g}, {n.z:g})"
                         + (f"  {where}" if where else "") + f"  - {count} load(s)")
        current = next((t for k, t in self.selected_items() if k == "nodes"), None)
        start = loaded.index(current) if current in loaded else 0
        choice, ok = QInputDialog.getItem(self, "Loads on one node",
                                          "Select the load(s) of node:", items, start, False)
        if ok:
            tag = loaded[items.index(choice)]
            self.set_selection([("loads", l.tag) for l in
                                sorted(self.model.loads.values(), key=lambda l: l.tag)
                                if l.node == tag])

    def select_loads_of_nodes(self):
        """Replace a node selection with the loads acting on those nodes."""
        nodes = {t for k, t in self.selected_items() if k == "nodes"}
        if not nodes:
            self._print("Select one or more nodes first, then Select > Loads on selected node(s).")
            return
        loads = [("loads", l.tag) for l in sorted(self.model.loads.values(), key=lambda l: l.tag)
                 if l.node in nodes]
        if not loads:
            self._print(f"No loads on node(s) {sorted(nodes)}.")
            return
        self.set_selection(loads)

    def _selection_changed(self, redraw=True):
        items = self.selected_items()
        objs = [getattr(self.model, k)[t] for k, t in items]
        self.properties.show_objects(self.model, objs)
        if redraw:  # only the highlight layer is redrawn, not the whole scene
            self.viewport.update_selection(self.model, items, self.results)
            self.code_panel.show_selection(self.model, items)
        if items:
            kinds = {k for k, _ in items}
            self.statusBar().showMessage(
                f"{len(items)} selected" + ("" if len(kinds) == 1 else " (mixed kinds)"))

    def _on_tree_selection(self):
        self._selection_changed()

    def _on_viewport_pick(self, kind, tag, additive):
        if self.viewport.draw_tool:
            return self._draw_click(kind, tag)
        if kind == "grid":
            self.add_node_at_grid(*tag)
            return
        if kind is None:
            if not additive:
                self.set_selection([])
            return
        self.select(kind, tag, add=additive)

    # ------------------------------------------------------- draw members
    def _toggle_draw_tool(self, tool, on):
        if on:
            self.viewport.draw_tool = tool
        elif self.viewport.draw_tool == tool:
            self.viewport.draw_tool = None
        self.viewport.draw_anchor = None
        self._refresh_draw_sections()
        self.viewport.draw(self.model, self.selected_items(), self.results)
        if on:
            self._print("Draw beams: click the start point, then each next point (grid point "
                        "or node). Esc or a click on empty space finishes the beam line."
                        if tool == "beam" else
                        "Draw columns: click a point on a story; the column goes down to "
                        "the story below. Use a Plan view to work one floor at a time.")

    def _refresh_draw_sections(self):
        """Fill the section picker: Auto, then every section; show the active tool's choice."""
        combo = self.draw_section_combo
        tool = self.viewport.draw_tool
        role = tool or "beam"
        chosen = self._draw_sections.get(role)
        if chosen not in self.model.sections:
            chosen = self._draw_sections[role] = None
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(f"Section: Auto ({'Column' if role == 'column' else 'Beam'})", None)
        for tag, s in sorted(self.model.sections.items()):
            combo.addItem(f"Section: {s.name}", tag)
        combo.setCurrentIndex(max(combo.findData(chosen), 0))
        combo.setEnabled(tool in ("beam", "column"))
        combo.blockSignals(False)

    def _draw_section_changed(self, _index):
        tool = self.viewport.draw_tool
        if tool in self._draw_sections:
            self._draw_sections[tool] = self.draw_section_combo.currentData()

    def _draw_click(self, kind, tag):
        """A click while Draw beams / Draw columns is on."""
        if kind == "nodes":
            xyz = self.model.nodes[tag].coords
        elif kind == "grid":
            xyz = tuple(tag)
        else:                       # empty space or a member: finish the beam line
            if self.viewport.draw_anchor is not None:
                self.viewport.draw_anchor = None
                self.viewport.draw(self.model, self.selected_items(), self.results)
                self.statusBar().showMessage("Beam line finished")
            return
        tool = self.viewport.draw_tool
        section = self._draw_sections.get(tool)
        if tool == "column":
            element, message = column_below(self.model, *xyz, section)
        elif self.viewport.draw_anchor is None:
            self.viewport.draw_anchor = xyz
            self.viewport.draw(self.model, self.selected_items(), self.results)
            where = self.model.grid.name_of(*xyz) or f"({xyz[0]:g}, {xyz[1]:g}, {xyz[2]:g})"
            self.statusBar().showMessage(f"Beam from {where}: click the end point")
            return
        else:
            element, message = beam_between(self.model, self.viewport.draw_anchor, xyz, section)
            self.viewport.draw_anchor = xyz          # the next beam continues from here
        self._print(message)
        self.statusBar().showMessage(message)
        if element is not None:
            self.model_changed()
            self.select("elements", element.tag)
        else:
            self.viewport.draw(self.model, self.selected_items(), self.results)

    def _escape(self):
        """Esc: finish the beam line, else leave the drawing tool, else clear the selection."""
        if self.viewport.draw_anchor is not None:
            self.viewport.draw_anchor = None
            self.viewport.draw(self.model, self.selected_items(), self.results)
        elif self.draw_group.checkedAction() is not None:
            self.draw_group.checkedAction().setChecked(False)
        else:
            self.set_selection([])

    # ------------------------------------------------------------ grid
    def _refresh_story_combo(self):
        current = self.story_combo.currentData()
        self.story_combo.blockSignals(True)
        self.story_combo.clear()
        self.story_combo.addItem("All stories", None)
        for s in reversed(self.model.grid.stories):  # top first
            self.story_combo.addItem(f"{s.name}  ({s.elevation:g})", s.name)
        index = self.story_combo.findData(current)
        self.story_combo.setCurrentIndex(max(index, 0))
        self.story_combo.blockSignals(False)
        self.viewport.active_story = self.story_combo.currentData()

    def _story_changed(self, _index):
        self.viewport.active_story = self.story_combo.currentData()
        self.viewport.draw(self.model, self.selected_items(), self.results)

    # ------------------------------------------------------- 2D views
    # The dropdown stores "story:Story1" / "x:A" / "y:1" (Qt cannot look up tuples).
    @staticmethod
    def _plane_key(view_filter):
        return "" if view_filter is None else f"{view_filter[0]}:{view_filter[1]}"

    @staticmethod
    def _plane_filter(key):
        return tuple(key.split(":", 1)) if key else None

    def _view_mode(self, view=None):
        f = (view or self.viewport.active).view_filter
        return "3d" if f is None else "plan" if f[0] == "story" else "elevation"

    def _plane_items(self, mode):
        """(text, filter) for the 2D dropdown: only plans in Plan mode (top story
        first), only grid lines in Elevation mode."""
        g = self.model.grid
        if mode == "plan":
            return [(f"Plan: {s.name} (Z = {s.elevation:g})", ("story", s.name))
                    for s in reversed(g.stories)]
        if mode == "elevation":
            return ([(f"Elevation: {l.label} (X = {l.ordinate:g})", ("x", l.label)) for l in g.x]
                    + [(f"Elevation: {l.label} (Y = {l.ordinate:g})", ("y", l.label))
                       for l in g.y])
        return [("3D view (everything)", None)]

    def _refresh_plane_combo(self):
        # a view whose story or grid line was deleted goes back to 3D
        for view in self.viewport.views:
            if view.view_filter is not None and view.plane(self.model) is None:
                view.view_filter = None
        self._sync_plane_combo()

    def _sync_plane_combo(self):
        """Fill the dropdown for the active view's mode and select its story / grid line."""
        mode = self._view_mode()
        items = self._plane_items(mode)
        keys = [self._plane_key(f) for _, f in items]
        self.plane_combo.blockSignals(True)
        if [self.plane_combo.itemData(i) for i in range(self.plane_combo.count())] != keys:
            self.plane_combo.clear()
            for (text, _), key in zip(items, keys):
                self.plane_combo.addItem(text, key)
        index = self.plane_combo.findData(self._plane_key(self.viewport.active.view_filter))
        self.plane_combo.setCurrentIndex(max(index, 0))
        self.plane_combo.blockSignals(False)
        in_2d = mode != "3d"
        self.plane_combo.setEnabled(in_2d)
        self.mode_buttons[mode].setChecked(True)
        up, down = self.plane_arrows
        for arrow in self.plane_arrows:
            arrow.setEnabled(in_2d)
        if mode == "elevation":
            up.setArrowType(Qt.LeftArrow)
            up.setToolTip("Previous grid line (Page Up)")
            down.setArrowType(Qt.RightArrow)
            down.setToolTip("Next grid line (Page Down)")
        else:
            up.setArrowType(Qt.UpArrow)
            up.setToolTip("Story above (Page Up)")
            down.setArrowType(Qt.DownArrow)
            down.setToolTip("Story below (Page Down)")

    def _show_plane(self, view_filter):
        """Show a story plan / grid elevation (or None: 3D) in the active view."""
        self.viewport.set_view_filter(view_filter)
        if view_filter and view_filter[0] == "story":  # nodes are drawn on the story you see
            self.story_combo.setCurrentIndex(max(self.story_combo.findData(view_filter[1]), 0))
        self.statusBar().showMessage(self.viewport.active.view_title(self.model) or "3D view")
        self._sync_plane_combo()

    def _plane_changed(self, _index):
        f = self._plane_filter(self.plane_combo.currentData())
        if f is not None:
            self._show_plane(f)

    def set_view_mode(self, mode):
        """3D, Plan or Elevation in the active view. Plan opens the story in the Story
        box (or the last plan shown); Elevation the last elevation (or grid line A)."""
        view, g = self.viewport.active, self.model.grid
        if mode == "3d":
            target = None
        elif mode == "plan":
            story = self.story_combo.currentData()
            target = (("story", story) if story else view.last_plan
                      or ("story", g.stories[-1].name) if g.stories else None)
        else:
            target = view.last_elevation or (("x", g.x[0].label) if g.x else
                                             ("y", g.y[0].label) if g.y else None)
        self._show_plane(target)
        if mode == "3d":
            view.set_view("3d")

    def _switch_view(self, view):
        """Header button: flip that view between plan and elevation."""
        self.viewport.set_active(view)
        f = view.view_filter
        self.set_view_mode("elevation" if f and f[0] == "story" else "plan")

    def _step_view(self, view, step):
        """Header arrows: step that view to the next story or grid line."""
        self.viewport.set_active(view)
        self._sync_plane_combo()
        self._step_plane(step)

    def _step_plane(self, step):
        """Arrows / Page Up, Page Down: the next story or grid line in the dropdown."""
        if self._view_mode() == "3d":
            return
        index = self.plane_combo.currentIndex() + step
        if 0 <= index < self.plane_combo.count():
            self.plane_combo.setCurrentIndex(index)

    def _view_button(self, view):
        if view == "3d" and self.viewport.active.view_filter is not None:
            return self.set_view_mode("3d")   # back to 3D shows everything again
        self.viewport.set_view(view)

    def _toggle_two_views(self, on):
        self.viewport.set_two_views(on)
        if on and self.viewport.active.view_filter is None:
            self.set_view_mode("plan")  # the left view opens as a story plan
        self._sync_plane_combo()
        self.statusBar().showMessage("Two views: click a view to make it active; "
                                     "the view buttons act on the active view." if on else "One view")

    def _toggle_draw_nodes(self, on):
        self.viewport.add_node_mode = on
        self.viewport.draw(self.model, self.selected_items(), self.results)
        if not on:
            return
        if self.viewport.free_grid_points:
            self._print("Draw nodes: click a green grid point to add a node there "
                        "(nodes on the Base story are fixed). Pick a story to work on one "
                        "floor at a time. Press D again to stop.")
        else:
            total = len(self.model.grid.intersections())
            self._print(f"Draw nodes: all {total} grid points already have nodes, so there "
                        "are no green points to click. Add grid lines or stories with "
                        "Model > Grid data (Ctrl+G), delete some nodes, or start a new "
                        "model (File > New).")

    def edit_grid(self):
        dlg = GridDialog(self.model.grid, self)
        if dlg.exec():
            self.model.grid = dlg.grid()
            self._record()
            self.refresh(reset_camera=not self.model.nodes)
            g = self.model.grid
            self._print(f"Grid: {len(g.x)} X lines, {len(g.y)} Y lines, "
                        f"{len(g.stories) - 1} stories above Base.")

    def add_node_at_grid(self, x, y, z):
        node, created = self.model.add_node_at_grid(x, y, z)
        where = self.model.grid.name_of(x, y, z)
        if created:
            self.model_changed()
            self._print(f"Node {node.tag} at {where} ({x:g}, {y:g}, {z:g})"
                        + ("  [fixed support]" if node.is_supported else ""))
        self.select("nodes", node.tag)

    def fill_grid_nodes(self):
        story = self.story_combo.currentData()
        stories = [s for s in self.model.grid.stories if s.name == story] if story else None
        created = self.model.fill_grid_nodes(stories)
        self.model_changed()
        self._print(f"Added {len(created)} node(s) at grid points"
                    + (f" on {story}." if story else " on every story."))
    def _toggle_labels(self, on):
        self.viewport.show_labels = on
        self.viewport.draw(self.model, self.selected_items(), self.results)

    def _toggle_grid(self, on):
        if self.viewport.show_grid == on:
            return
        self.viewport.show_grid = on
        self.viewport.draw(self.model, self.selected_items(), self.results)

    def _grid_mode_changed(self, _index):
        if self.grid_combo.currentData() is None:   # nothing chosen: keep the current grid
            return
        self.viewport.grid_mode = self.grid_combo.currentData()
        if not self.act_grid.isChecked():
            self.act_grid.setChecked(True)  # picking a grid turns the grid on
        else:
            self.viewport.draw(self.model, self.selected_items(), self.results)

    def _rotation_lock_changed(self, _index):
        self.viewport.rotation_lock = self.rotate_combo.currentData()
        self.statusBar().showMessage(f"Mouse rotation: {self.rotate_combo.currentText()}")

    def _result_view_changed(self, _index):
        self.viewport.result_view = self.result_combo.currentData()
        if self.result_combo.currentData() != "deformed" and not (
                self.results and self.results.get("member_forces")):
            self.statusBar().showMessage("Run a static, pushover, time-history or response "
                                         "spectrum analysis to see member forces")
        self.viewport.draw(self.model, self.selected_items(), self.results)

    def show_mode_viewer(self):
        if getattr(self, "_mode_viewer", None) is None:
            self._mode_viewer = ModeShapeViewer(self)
        self._mode_viewer.show()
        self._mode_viewer.raise_()
        self._mode_viewer.update_model(self.model.to_dict(), force=True)

    def show_drifts(self):
        drifts = (self.results or {}).get("drifts")
        if not drifts:
            QMessageBox.information(self, "Storey drifts",
                                    "No storey drifts yet: run a static, pushover, time-history "
                                    "or response spectrum analysis of a model with stories.")
            return
        self._drift_window = DriftDialog(drifts, self.results.get("forces_note") or "",
                                         self.model.units, self)
        self._drift_window.show()

    def _toggle_deformed(self, on):
        self.viewport.show_deformed = on
        self.viewport.draw(self.model, self.selected_items(), self.results)

    def _print(self, text):
        self.log.appendPlainText(text)

    # ------------------------------------------------------------ editing
    def generate_frame(self):
        if not self._confirm_discard():
            return
        dlg = FrameGeneratorDialog(self)
        if dlg.exec():
            self.model = build_frame(dlg.parameters())
            self.path, self.results = None, None
            self.dirty = True
            self._new_history(saved=False)
            self.refresh(keep_selection=False, reset_camera=True)
            self._print(f"Generated frame: {len(self.model.nodes)} nodes, "
                        f"{len(self.model.elements)} elements.")

    def add_node(self):
        dlg = AddNodeDialog(self)
        if dlg.exec():
            x, y, z = dlg.values()
            if self.model.find_node(x, y, z):
                QMessageBox.information(self, "Add node", "A node already exists there.")
                return
            node = self.model.add_node(x, y, z)
            first = len(self.model.nodes) == 1
            self.model_changed()
            self.select("nodes", node.tag)
            if first:
                self.viewport.reset_camera()

    def add_section(self):
        section = self.model.add_section()
        self.model_changed()
        self.select("sections", section.tag)

    def add_fiber_section(self):
        """A nonlinear fiber section; its sizes and materials are edited in Properties."""
        shape, ok = QInputDialog.getItem(self, "Add fiber section", "Shape:",
                                         list(FIBER_SHAPES), 0, False)
        if not ok:
            return
        if shape == "RC rectangle":
            section = self.model.add_fiber_section(
                name="RC column", shape=shape, d=0.5, b=0.5, cover=0.05, bars=4,
                bar_area=4.9e-4, fy=4.2e5, fc=3.0e4)
        else:
            section = self.model.add_fiber_section(name="Steel I", shape=shape)
        self.model_changed()
        self.select("sections", section.tag)
        self._print(f"Added fiber section {section.tag} ({shape}). Set its sizes and "
                    "materials in Properties, assign it to members, then choose "
                    "Analysis > Analysis settings > Pushover.")

    def edit_analysis_settings(self):
        dlg = AnalysisSettingsDialog(self.model, self)
        if dlg.exec():
            self.model.analysis = dlg.settings()
            self.model_changed(keep_selection=True)
            a = self.model.analysis
            if a.kind == "Pushover":
                detail = (f", push in {a.direction} to {a.target_displacement:g} in "
                          f"{a.pushover_steps} steps")
            elif a.kind == "Modal":
                detail = f", {a.n_modes} modes"
            elif a.kind == "Response spectrum":
                detail = (f", {a.spectrum_file or 'design spectrum'} in {a.direction}, "
                          f"{a.n_modes} modes, {a.combination}")
            elif a.kind == "Time history":
                detail = (f", {a.record_file or 'sample record'} in {a.direction}, "
                          f"{a.damping * 100:g}% damping")
            else:
                detail = f", {a.load_steps} load step(s)"
            self._print(f"Analysis: {a.kind}{detail}")

    def add_element(self):
        if len(self.model.nodes) < 2:
            QMessageBox.information(self, "Add element", "Add at least two nodes first.")
            return
        if not self.model.sections:
            self.model.add_section()
        nodes = [t for k, t in self.selected_items() if k == "nodes"]
        dlg = AddElementDialog(self.model, self,
                               node_i=nodes[0] if nodes else None,
                               node_j=nodes[1] if len(nodes) > 1 else None)
        if dlg.exec():
            try:
                element = self.model.add_element(*dlg.values())
            except ValueError as exc:
                QMessageBox.warning(self, "Add element", str(exc))
                return
            self.model_changed()
            self.select("elements", element.tag)

    def add_load(self):
        if not self.model.nodes:
            QMessageBox.information(self, "Add load", "Add a node first.")
            return
        nodes = [t for k, t in self.selected_items() if k == "nodes"] or [min(self.model.nodes)]
        loads = [self.model.add_load(n) for n in nodes]
        self.model_changed()
        self.set_selection([("loads", l.tag) for l in loads])
        self._print(f"{len(loads)} load(s) added at node(s) {nodes}. "
                    "Set their values in Properties and press Apply.")

    def add_member_load(self):
        """A uniform load (default 10 down per unit length) on each selected member."""
        members = [t for k, t in self.selected_items() if k == "elements"]
        if not members:
            QMessageBox.information(self, "Add member load",
                                    "Select one or more members first (click them, or "
                                    "Select > All members), then Add member load.")
            return
        loads = [self.model.add_member_load(t) for t in members]
        self.model_changed()
        self.set_selection([("member_loads", l.tag) for l in loads])
        self._print(f"{len(loads)} member load(s) added: 10 per unit length downwards "
                    "(Global Z = -10). Change the value or direction in Properties.")

    def delete_selected(self):
        items = self.selected_items()
        if not items:
            return
        remove = {"nodes": self.model.remove_node, "sections": self.model.remove_section,
                  "elements": self.model.remove_element, "loads": self.model.remove_load,
                  "member_loads": self.model.remove_member_load}
        order = {"loads": 0, "member_loads": 0, "elements": 1, "nodes": 2, "sections": 3}
        errors = []
        for key, tag in sorted(items, key=lambda kt: order[kt[0]]):
            try:
                remove[key](tag)
            except ValueError as exc:
                errors.append(str(exc))
        if errors:
            QMessageBox.warning(self, "Delete", "\n".join(errors))
        self.model_changed()

    def check_model(self):
        problems = self.model.validate()
        if problems:
            self._print("Model check found problems:\n  - " + "\n  - ".join(problems))
            QMessageBox.warning(self, "Check model", "\n".join(problems[:20]))
        else:
            self._print("Model check passed.")
            QMessageBox.information(self, "Check model", "No problems found.")
        return not problems

    # ------------------------------------------------------- code + solve
    def import_e2k(self, path=None, patterns=None):
        """File > Import .e2k model: read an .e2k file into a new model."""
        if not self._confirm_discard():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Import .e2k model", "",
                                                  ".e2k text model (*.e2k *.$et);;All files (*)")
        if not path:
            return
        try:
            data = parse_e2k(Path(path).read_text(encoding="utf-8", errors="replace"))
            if patterns is None:
                summary = (f"{Path(path).name}: {len(data.stories) - 1} stories, "
                           f"{len(data.points)} points, {len(data.line_assigns)} frame members.")
                dlg = ImportPatternsDialog(data.patterns, data.default_patterns(), summary, self)
                if not dlg.exec():
                    return
                patterns = dlg.patterns()
            model, report = build_model(data, patterns)
        except Exception as exc:
            QMessageBox.critical(self, "Import .e2k model", f"Could not import {path}:\n{exc}")
            return
        self.model, self.path, self.results, self.dirty = model, None, None, True
        self._new_history(saved=False)
        self.refresh(keep_selection=False, reset_camera=True)
        self._print(f"Imported .e2k model {path}\n  - " + "\n  - ".join(report))
        problems = self.model.validate()
        self._print("Model check: " + ("passed." if not problems else
                                       f"{len(problems)} problem(s), see Model > Check model."))
        QMessageBox.information(
            self, "Import .e2k model",
            f"Imported {len(model.nodes)} nodes, {len(model.elements)} members, "
            f"{len(model.sections)} sections and {len(model.loads)} nodal loads.\n\n"
            "Details, including anything not imported, are in the Output panel. "
            "Save the project to keep it.")

    def import_opensees(self, path=None, ask=True):
        """File > Import OpenSeesPy script: read the model an existing script builds."""
        if not self._confirm_discard():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Import OpenSeesPy script", "",
                                                  "Python script (*.py);;All files (*)")
        if not path:
            return
        if ask and QMessageBox.question(
                self, "Import OpenSeesPy script",
                "To read the model, the script is run in a separate Python process with "
                "OpenSees replaced by a recorder. It stops at the first analyze(), so no "
                "analysis is run, but any other Python code in the script does run.\n\n"
                "Only import scripts you trust. Continue?",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Yes) != QMessageBox.Yes:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            model, report = import_opensees_script(path)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Import OpenSeesPy script", f"Could not import {path}:\n{exc}")
            return
        QApplication.restoreOverrideCursor()
        if not model.elements:
            QMessageBox.warning(self, "Import OpenSeesPy script",
                                "No elastic beam-column elements were found.\n\n"
                                + "\n".join(report))
            return
        self.model, self.path, self.results, self.dirty = model, None, None, True
        self._new_history(saved=False)
        self.refresh(keep_selection=False, reset_camera=True)
        self._print(f"Imported OpenSeesPy script {path}\n  - " + "\n  - ".join(report))
        problems = self.model.validate()
        self._print("Model check: " + ("passed." if not problems else
                                       f"{len(problems)} problem(s), see Model > Check model."))
        QMessageBox.information(self, "Import OpenSeesPy script",
                                report[0] + "\n\nDetails, including anything not imported, "
                                "are in the Output panel. Save the project to keep it.")

    def export_script(self):
        try:
            code = generate_script(self.model)
        except ValueError as exc:
            QMessageBox.warning(self, "Export", str(exc))
            return
        default = str(self.path.with_suffix("").with_suffix(".py")) if self.path else "model.py"
        path, _ = QFileDialog.getSaveFileName(self, "Export OpenSeesPy script", default,
                                              "Python (*.py)")
        if path:
            Path(path).write_text(code, encoding="utf-8")
            self._print(f"Exported OpenSeesPy script to {path}")

    def run_analysis(self):
        try:
            code = generate_script(self.model)
        except ValueError as exc:
            QMessageBox.warning(self, "Run analysis", str(exc))
            return
        self._run_code(code, "_analysis", "Run analysis")

    def execute_script(self, code):
        """Code panel's Execute: run the script exactly as it is in the panel."""
        if self.code_panel.editing:
            self._print("Executing the edited script (the model itself is not changed "
                        "until you press Done).")
        self._run_code(code, "_edited", "Execute script")

    def apply_edited_script(self, code):
        """Code panel's Done: apply the edits in the script to the model."""
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            model, report = apply_script(code, self.model)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Apply the edited script",
                                f"The script could not be applied, so the model is "
                                f"unchanged (you are still editing):\n\n{exc}")
            return
        QApplication.restoreOverrideCursor()
        self.model = model
        self.code_panel.finish_editing()
        self.model_changed(keep_selection=True)   # an undo step: Ctrl+Z goes back
        self._print("Applied the edited script to the model.\n  - " + "\n  - ".join(report))

    def _run_code(self, code, suffix, title):
        """Write a script next to the project (or in a temp folder), run it, show results."""
        if self.path:
            script = self.path.with_name(self.path.name.split(".")[0] + suffix + ".py")
        else:
            if self._temp_dir is None:
                self._temp_dir = tempfile.TemporaryDirectory(prefix="opensees_gui_")
            script = Path(self._temp_dir.name) / f"model{suffix}.py"
        script.write_text(code, encoding="utf-8")
        self._print(f"Running {script} ...")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = run_script(script)
        except Exception as exc:  # timeout, missing Python, ...
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, title, str(exc))
            return
        QApplication.restoreOverrideCursor()
        if result.stdout:
            self._print(result.stdout.rstrip())
        if result.stderr:
            self._print(result.stderr.rstrip())
        if result.results and result.results.get("drifts"):
            self._print(drift_summary(result.results["drifts"])
                        + " (Analysis > Storey drifts for every storey.)")
        pushover = (result.results or {}).get("pushover")
        history = (result.results or {}).get("time_history")
        partial = pushover or history
        if result.ok or (partial and partial.get("steps_done")):
            self.results = result.results
            self.viewport.draw(self.model, self.selected_items(), self.results)
        if pushover:   # show the curve, also when the push stopped early
            self._pushover_window = PushoverDialog(pushover, self.model.units, self)
            self._pushover_window.show()
        if history and history.get("steps_done"):
            self._history_window = TimeHistoryDialog(history, self.model.units, self)
            self._history_window.show()
        modal = (result.results or {}).get("modal")
        spectrum = (result.results or {}).get("spectrum")
        if result.ok and spectrum:
            self.results["title"] = (f"Response spectrum in {spectrum['direction']} "
                                     f"({spectrum['combination']}): combined displacements")
            self.viewport.draw(self.model, self.selected_items(), self.results)
            self._spectrum_window = SpectrumDialog(spectrum, modal, self.model.units, self)
            self._spectrum_window.show()
        elif result.ok and modal and modal.get("modes"):
            self._modal_window = ModalDialog(modal, self)
            self._modal_window.mode_selected.connect(self.show_mode)
            self._modal_window.animate.connect(self.viewport.set_animation)
            self._modal_window.show()
            self._modal_window.table.selectRow(0)
        if not result.ok:
            QMessageBox.warning(self, title,
                                "The analysis did not finish. See the Output panel."
                                + ("\nThe plot shows the steps that did finish." if
                                   partial and partial.get("steps_done") else ""))

    def show_mode(self, index):
        """Draw mode index+1 of the last modal analysis as the deformed shape."""
        modal = (self.results or {}).get("modal")
        if not modal or not 0 <= index < len(modal["modes"]):
            return
        m = modal["modes"][index]
        self.results["displacements"] = {t: u + [0.0, 0.0, 0.0] for t, u in m["shape"].items()}
        main = max(range(4), key=lambda d: m["mass_ratio"][d])
        what = ("X", "Y", "Z", "rotation about Z")[main]
        self.results["title"] = (f"Mode {m['mode']}: T = {m['period']:.4g} s, "
                                 f"{100 * m['mass_ratio'][main]:.0f}% of the mass in {what}")
        animating = getattr(self, "_modal_window", None) and self._modal_window.animate_box.isChecked()
        self.viewport.draw(self.model, self.selected_items(), self.results)
        if animating:
            self.viewport.set_animation(True)
        self.statusBar().showMessage(self.results["title"])

    # ------------------------------------------------------------ files
    def _confirm_discard(self):
        """Before closing or replacing the model: offer to save unsaved changes.

        Returns True when it is fine to continue (saved, or the user chose not to).
        """
        if not self.dirty:
            return True
        name = self.path.name if self.path else "this model"
        answer = QMessageBox.question(
            self, "Save changes?", f"Do you want to save the changes to {name}?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return bool(self.save_project())  # cancelled Save As: stay open
        return answer == QMessageBox.Discard

    def new_project(self):
        if self._confirm_discard():
            self.model, self.path, self.results, self.dirty = Model(), None, None, False
            self._new_history(saved=True)
            self.refresh(keep_selection=False, reset_camera=True)

    def open_project(self, path=None):
        if not self._confirm_discard():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open project", "", FILE_FILTER)
        if not path:
            return
        try:
            self.model = load_model(path)
        except Exception as exc:
            QMessageBox.critical(self, "Open", f"Could not open {path}:\n{exc}")
            return
        self.path, self.results, self.dirty = Path(path).resolve(), None, False
        self._new_history(saved=True)
        self.refresh(keep_selection=False, reset_camera=True)
        self._print(f"Opened {path}")

    def save_project(self):
        if self.path is None:
            return self.save_project_as()
        save_model(self.model, self.path)
        self.dirty = False
        self.history.mark_saved()
        self.refresh()
        self._print(f"Saved {self.path}")
        return True

    def save_project_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save project", "model.osg.json", FILE_FILTER)
        if not path:
            return False
        self.path = Path(path).resolve()
        return self.save_project()

    def about(self):
        QMessageBox.about(self, "About OpenSees GUI", (
            f"<b>OpenSees GUI {__version__}</b><p>Draw a structure, assign properties, "
            "and generate an OpenSeesPy script.</p><p>Released under the MIT License. "
            "OpenSees/OpenSeesPy is separate software with its own license "
            "(UC Berkeley).</p>"))

    def closeEvent(self, event):
        if self._confirm_discard():
            if getattr(self, "_mode_viewer", None) is not None:
                self._mode_viewer.close()
                self._mode_viewer.plotter.close()
            self.viewport.close()
            event.accept()
        else:
            event.ignore()
