"""Edits the properties of the selected object(s).

The form is built from the object's dataclass fields, so new fields added to
the core model show up here automatically.

With several objects of the same kind selected, only the fields you change
are applied, to all of them; for example, select ten members, pick a new
section and press Apply.
"""

from dataclasses import fields

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout,
                               QLabel, QLineEdit, QMessageBox, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

from ..core.model import (DOF_LABELS, FIBER_ELEMENTS, FIBER_SHAPES, INTEGRATIONS,
                          LOAD_DIRECTIONS, TRANSF_TYPES, Model)
from .widgets import NumberEdit

# Fields that point to other objects in the model, shown as drop-downs.
REFERENCE_FIELDS = {"node_i": "nodes", "node_j": "nodes", "node": "nodes", "section": "sections",
                    "member": "elements"}
CHOICE_FIELDS = {"transf": TRANSF_TYPES, "shape": FIBER_SHAPES, "element": FIBER_ELEMENTS,
                 "integration": INTEGRATIONS, "direction": LOAD_DIRECTIONS}
# Kept as read from a script; shown as a summary, not edited here
LIST_FIELDS = {"materials", "fibers"}
# Fields that make no sense to set to one value on many objects at once.
SINGLE_ONLY_FIELDS = {"x", "y", "z", "node_i", "node_j", "node", "name"}

KIND_NAMES = {"Node": "nodes", "ElasticSection": "sections", "FiberSection": "sections",
              "ImportedFiberSection": "sections", "MemberLoad": "member loads",
              "Element": "members",
              "NodalLoad": "loads"}


class PropertyPanel(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.model: Model | None = None
        self.objs = []
        self.editors = {}
        self.touched = set()

        self.title = QLabel()
        self.title.setStyleSheet("font-weight: bold; padding: 4px 0;")
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #6b7280;")
        self.form_host = QWidget()
        self.form = QFormLayout(self.form_host)
        self.apply_button = QPushButton("Apply")
        self.apply_button.clicked.connect(self.apply)

        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addWidget(self.hint)
        layout.addWidget(self.form_host)
        layout.addWidget(self.apply_button)
        layout.addStretch(1)
        self.show_objects(None, [])

    # ------------------------------------------------------------------
    def show_object(self, model: Model, obj) -> None:
        self.show_objects(model, [obj] if obj is not None else [])

    def show_objects(self, model: Model, objs) -> None:
        self.model, self.objs = model, list(objs)
        while self.form.rowCount():
            self.form.removeRow(0)
        self.editors.clear()
        self.touched.clear()

        if not self.objs:
            self.title.setText("Nothing selected")
            self.hint.setText("Click a member or node in the 3D view, or pick an item in "
                              "the Model tree. Ctrl+click to select several.")
            self.apply_button.setEnabled(False)
            return

        kinds = {type(o) for o in self.objs}
        if len(kinds) > 1:
            self.title.setText(f"{len(self.objs)} items of different kinds")
            self.hint.setText("Select items of one kind (only members, or only nodes) "
                              "to edit them together.")
            self.apply_button.setEnabled(False)
            return

        first = self.objs[0]
        multi = len(self.objs) > 1
        if multi:
            kind = KIND_NAMES.get(type(first).__name__, "items")
            self.title.setText(f"{len(self.objs)} {kind} selected")
            self.hint.setText("Change a field and press Apply to set it on all of them. "
                              "Fields you leave alone are not changed.")
        else:
            self.title.setText(f"{type(first).__name__} {first.tag}")
            self.hint.setText("")

        for f in fields(first):
            if f.name == "tag" or (multi and f.name in SINGLE_ONLY_FIELDS):
                continue
            if f.name in LIST_FIELDS:
                value = getattr(first, f.name)
                kinds = sorted({str(v[1] if f.name == "materials" else v[0]) for v in value})
                self.form.addRow(f.name, QLabel(f"{len(value)}: {', '.join(kinds)}"))
                continue
            editor = self._make_editor(f, getattr(first, f.name))
            self.editors[f.name] = editor
            self.form.addRow(f.name, editor)
        self.apply_button.setEnabled(True)

    def _touch(self, name):
        return lambda *_: self.touched.add(name)

    def _make_editor(self, f, value):
        touch = self._touch(f.name)
        if f.name == "fixity":
            host = QWidget()
            grid = QGridLayout(host)
            grid.setContentsMargins(0, 0, 0, 0)
            boxes = []
            for i, label in enumerate(DOF_LABELS):
                box = QCheckBox(label)
                box.setChecked(bool(value[i]))
                box.toggled.connect(touch)
                grid.addWidget(box, i // 3, i % 3)
                boxes.append(box)
            host.boxes = boxes
            return host
        if f.name in REFERENCE_FIELDS:
            combo = QComboBox()
            collection = getattr(self.model, REFERENCE_FIELDS[f.name])
            for tag, item in sorted(collection.items()):
                name = getattr(item, "name", "")
                combo.addItem(f"{tag}  {name}".strip(), tag)
            combo.setCurrentIndex(max(combo.findData(value), 0))
            combo.currentIndexChanged.connect(touch)
            return combo
        if f.name in CHOICE_FIELDS:
            combo = QComboBox()
            combo.addItems(CHOICE_FIELDS[f.name])
            combo.setCurrentText(value)
            combo.currentIndexChanged.connect(touch)
            return combo
        if f.type is float:
            edit = NumberEdit(value)
            edit.textEdited.connect(touch)
            return edit
        if f.type is int:
            spin = QSpinBox()
            spin.setRange(1, 10_000_000)
            spin.setValue(value)
            spin.valueChanged.connect(touch)
            return spin
        edit = QLineEdit(str(value))
        edit.textEdited.connect(touch)
        return edit

    @staticmethod
    def _read_editor(name, editor):
        if name == "fixity":
            return tuple(int(b.isChecked()) for b in editor.boxes)
        if isinstance(editor, QComboBox):
            data = editor.currentData()
            return data if data is not None else editor.currentText()
        if isinstance(editor, (NumberEdit, QSpinBox)):
            return editor.value()
        return editor.text()

    def apply(self) -> None:
        if not self.objs:
            return
        names = self.touched if len(self.objs) > 1 else self.editors.keys()
        new = {name: self._read_editor(name, self.editors[name]) for name in names}
        if not new:
            QMessageBox.information(self, "Apply", "Nothing was changed.")
            return
        node_i = new.get("node_i", getattr(self.objs[0], "node_i", None))
        node_j = new.get("node_j", getattr(self.objs[0], "node_j", None))
        if node_i is not None and node_i == node_j:
            QMessageBox.warning(self, "Invalid member", "Node i and node j must differ.")
            return
        for obj in self.objs:
            for name, value in new.items():
                setattr(obj, name, value)
        self.changed.emit()
