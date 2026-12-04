"""The main application window."""

import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QApplication, QDockWidget, QFileDialog,
                               QMainWindow, QMessageBox, QPlainTextEdit,
                               QTreeWidget, QTreeWidgetItem)

from .. import __version__
from ..codegen import generate_script
from ..core import build_frame, load_model, save_model
from ..core.io import FILE_FILTER
from ..core.model import Model
from ..runner import run_script
from .code_panel import CodePanel
from .dialogs import AddElementDialog, AddNodeDialog, FrameGeneratorDialog
from .property_panel import PropertyPanel
from .viewport import ModelViewport

GROUPS = (("nodes", "Nodes"), ("sections", "Sections"),
          ("elements", "Elements"), ("loads", "Loads"))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.model = Model()
        self.path: Path | None = None
        self.dirty = False
        self.results = None
        self._temp_dir = None

        self.viewport = ModelViewport(self)
        self.setCentralWidget(self.viewport)
        self.viewport.node_clicked.connect(lambda tag: self.select("nodes", tag))

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection)
        self._dock(self.tree, "Model", Qt.LeftDockWidgetArea)

        self.properties = PropertyPanel()
        self.properties.changed.connect(lambda: self.model_changed(keep_selection=True))
        props_dock = self._dock(self.properties, "Properties", Qt.RightDockWidgetArea)

        self.code_panel = CodePanel()
        code_dock = self._dock(self.code_panel, "OpenSeesPy code (live)", Qt.RightDockWidgetArea)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        log_dock = self._dock(self.log, "Output", Qt.BottomDockWidgetArea)

        self._build_actions()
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
        self.act_export = a("&Export OpenSeesPy script...", self.export_script, "Ctrl+E",
                            "Write the model as a Python script")
        for act in (self.act_new, self.act_open, self.act_save, self.act_save_as):
            file_menu.addAction(act)
        file_menu.addSeparator()
        file_menu.addAction(self.act_export)
        file_menu.addSeparator()
        file_menu.addAction(a("&Quit", self.close, QKeySequence.Quit))

        model_menu = self.menuBar().addMenu("&Model")
        self.act_frame = a("Generate 3D &frame...", self.generate_frame,
                           tip="Create a regular building frame")
        self.act_node = a("Add &node...", self.add_node, "N")
        self.act_section = a("Add &section", self.add_section)
        self.act_element = a("Add &element...", self.add_element, "E")
        self.act_load = a("Add &load", self.add_load, "L")
        self.act_delete = a("&Delete selected", self.delete_selected, QKeySequence.Delete)
        self.act_check = a("&Check model", self.check_model)
        for act in (self.act_frame, None, self.act_node, self.act_section, self.act_element,
                    self.act_load, None, self.act_delete, self.act_check):
            model_menu.addSeparator() if act is None else model_menu.addAction(act)

        analysis_menu = self.menuBar().addMenu("&Analysis")
        self.act_run = a("&Run static analysis", self.run_analysis, "F5")
        analysis_menu.addAction(self.act_run)

        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(a("&Reset camera", self.viewport.reset_camera, "R"))
        self.act_labels = a("Node &labels", self._toggle_labels)
        self.act_labels.setCheckable(True)
        self.act_labels.setChecked(True)
        self.act_deformed = a("&Deformed shape", self._toggle_deformed)
        self.act_deformed.setCheckable(True)
        self.act_deformed.setChecked(True)
        view_menu.addAction(self.act_labels)
        view_menu.addAction(self.act_deformed)

        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(a("&About", self.about))

        tb = self.addToolBar("Main")
        tb.setObjectName("MainToolbar")
        for act in (self.act_new, self.act_open, self.act_save, None, self.act_frame,
                    self.act_node, self.act_section, self.act_element, self.act_load,
                    self.act_delete, None, self.act_check, self.act_export, self.act_run):
            tb.addSeparator() if act is None else tb.addAction(act)

    # -------------------------------------------------------------- state
    def model_changed(self, keep_selection=False):
        self.dirty = True
        self.results = None  # old results no longer match the model
        self.refresh(keep_selection=keep_selection)

    def refresh(self, keep_selection=True, reset_camera=False):
        selection = self.current_selection() if keep_selection else None
        self._rebuild_tree()
        if selection:
            self.select(*selection, redraw=False)
        else:
            self.properties.show_object(self.model, None)
        self.viewport.draw(self.model, self.current_selection(), self.results, reset_camera)
        self.code_panel.update_code(self.model, self.current_selection())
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
            return f"{obj.tag}: {obj.name}"
        if key == "elements":
            return f"{obj.tag}: {obj.node_i} -> {obj.node_j}  (sec {obj.section})"
        if key == "loads":
            forces = ", ".join(f"{n}={v:g}" for n, v in
                               zip(("Fx", "Fy", "Fz", "Mx", "My", "Mz"), obj.values) if v)
            return f"{obj.tag}: node {obj.node}  {forces or '(zero)'}"
        return str(obj.tag)

    def current_selection(self):
        items = self.tree.selectedItems()
        if not items:
            return None
        key, tag = items[0].data(0, Qt.UserRole)
        return (key, tag) if tag is not None else None

    def select(self, key, tag, redraw=True):
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            for j in range(group.childCount()):
                child = group.child(j)
                if child.data(0, Qt.UserRole) == (key, tag):
                    self.tree.blockSignals(True)
                    self.tree.setCurrentItem(child)
                    self.tree.blockSignals(False)
                    self.properties.show_object(self.model, getattr(self.model, key)[tag])
                    if redraw:
                        self.viewport.draw(self.model, (key, tag), self.results)
                        self.code_panel.show_selection(self.model, (key, tag))
                    return

    def _on_tree_selection(self):
        sel = self.current_selection()
        obj = getattr(self.model, sel[0])[sel[1]] if sel else None
        self.properties.show_object(self.model, obj)
        self.viewport.draw(self.model, sel, self.results)
        self.code_panel.show_selection(self.model, sel)

    def _toggle_labels(self, on):
        self.viewport.show_labels = on
        self.viewport.draw(self.model, self.current_selection(), self.results)

    def _toggle_deformed(self, on):
        self.viewport.show_deformed = on
        self.viewport.draw(self.model, self.current_selection(), self.results)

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

    def add_element(self):
        if len(self.model.nodes) < 2:
            QMessageBox.information(self, "Add element", "Add at least two nodes first.")
            return
        if not self.model.sections:
            self.model.add_section()
        sel = self.current_selection()
        node_i = sel[1] if sel and sel[0] == "nodes" else None
        dlg = AddElementDialog(self.model, self, node_i=node_i)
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
        sel = self.current_selection()
        node = sel[1] if sel and sel[0] == "nodes" else min(self.model.nodes)
        load = self.model.add_load(node)
        self.model_changed()
        self.select("loads", load.tag)
        self._print(f"Load {load.tag} added at node {node}. Set its values in Properties.")

    def delete_selected(self):
        sel = self.current_selection()
        if not sel:
            return
        key, tag = sel
        try:
            {"nodes": self.model.remove_node, "sections": self.model.remove_section,
             "elements": self.model.remove_element, "loads": self.model.remove_load}[key](tag)
        except ValueError as exc:
            QMessageBox.warning(self, "Delete", str(exc))
            return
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
        if self.path:
            script = self.path.with_name(self.path.name.split(".")[0] + "_analysis.py")
        else:
            if self._temp_dir is None:
                self._temp_dir = tempfile.TemporaryDirectory(prefix="opensees_gui_")
            script = Path(self._temp_dir.name) / "model.py"
        script.write_text(code, encoding="utf-8")
        self._print(f"Running {script} ...")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = run_script(script)
        except Exception as exc:  # timeout, missing Python, ...
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Run analysis", str(exc))
            return
        QApplication.restoreOverrideCursor()
        if result.stdout:
            self._print(result.stdout.rstrip())
        if result.stderr:
            self._print(result.stderr.rstrip())
        if result.ok:
            self.results = result.results
            self.viewport.draw(self.model, self.current_selection(), self.results)
        else:
            QMessageBox.warning(self, "Run analysis",
                                "The analysis did not finish. See the Output panel.")

    # ------------------------------------------------------------ files
    def _confirm_discard(self):
        if not self.dirty:
            return True
        answer = QMessageBox.question(
            self, "Unsaved changes", "Discard unsaved changes?",
            QMessageBox.Discard | QMessageBox.Cancel)
        return answer == QMessageBox.Discard

    def new_project(self):
        if self._confirm_discard():
            self.model, self.path, self.results, self.dirty = Model(), None, None, False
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
        self.path, self.results, self.dirty = Path(path), None, False
        self.refresh(keep_selection=False, reset_camera=True)
        self._print(f"Opened {path}")

    def save_project(self):
        if self.path is None:
            return self.save_project_as()
        save_model(self.model, self.path)
        self.dirty = False
        self.refresh()
        self._print(f"Saved {self.path}")
        return True

    def save_project_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save project", "model.osg.json", FILE_FILTER)
        if not path:
            return False
        self.path = Path(path)
        return self.save_project()

    def about(self):
        QMessageBox.about(self, "About OpenSees GUI", (
            f"<b>OpenSees GUI {__version__}</b><p>Draw a structure, assign properties, "
            "and generate an OpenSeesPy script.</p><p>Released under the MIT License. "
            "OpenSees/OpenSeesPy is separate software with its own license "
            "(UC Berkeley).</p>"))

    def closeEvent(self, event):
        if self._confirm_discard():
            self.viewport.close()
            event.accept()
        else:
            event.ignore()
