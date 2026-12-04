"""Edits the properties of whichever object is selected in the model tree.

The form is built from the object's dataclass fields, so new fields added to
the core model show up here automatically.
"""

from dataclasses import fields

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout,
                               QLabel, QLineEdit, QMessageBox, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

from ..core.model import DOF_LABELS, TRANSF_TYPES, Model
from .widgets import NumberEdit

# Fields that point to other objects in the model, shown as drop-downs.
REFERENCE_FIELDS = {"node_i": "nodes", "node_j": "nodes", "node": "nodes", "section": "sections"}
CHOICE_FIELDS = {"transf": TRANSF_TYPES}


class PropertyPanel(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.model: Model | None = None
        self.obj = None
        self.editors = {}

        self.title = QLabel("Nothing selected")
        self.title.setStyleSheet("font-weight: bold; padding: 4px 0;")
        self.form_host = QWidget()
        self.form = QFormLayout(self.form_host)
        self.apply_button = QPushButton("Apply")
        self.apply_button.clicked.connect(self.apply)
        self.apply_button.setEnabled(False)

        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addWidget(self.form_host)
        layout.addWidget(self.apply_button)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    def show_object(self, model: Model, obj) -> None:
        self.model, self.obj = model, obj
        while self.form.rowCount():
            self.form.removeRow(0)
        self.editors.clear()

        if obj is None:
            self.title.setText("Nothing selected")
            self.apply_button.setEnabled(False)
            return

        self.title.setText(f"{type(obj).__name__} {obj.tag}")
        for f in fields(obj):
            if f.name == "tag":
                continue
            editor = self._make_editor(f, getattr(obj, f.name))
            self.editors[f.name] = editor
            self.form.addRow(f.name, editor)
        self.apply_button.setEnabled(True)

    def _make_editor(self, f, value):
        if f.name == "fixity":
            host = QWidget()
            grid = QGridLayout(host)
            grid.setContentsMargins(0, 0, 0, 0)
            boxes = []
            for i, label in enumerate(DOF_LABELS):
                box = QCheckBox(label)
                box.setChecked(bool(value[i]))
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
            return combo
        if f.name in CHOICE_FIELDS:
            combo = QComboBox()
            combo.addItems(CHOICE_FIELDS[f.name])
            combo.setCurrentText(value)
            return combo
        if f.type is float:
            return NumberEdit(value)
        if f.type is int:
            spin = QSpinBox()
            spin.setRange(1, 10_000_000)
            spin.setValue(value)
            return spin
        return QLineEdit(str(value))

    @staticmethod
    def _read_editor(name, editor):
        if name == "fixity":
            return tuple(int(b.isChecked()) for b in editor.boxes)
        if isinstance(editor, QComboBox):
            data = editor.currentData()
            return data if data is not None else editor.currentText()
        if isinstance(editor, NumberEdit):
            return editor.value()
        if isinstance(editor, QSpinBox):
            return editor.value()
        return editor.text()

    def apply(self) -> None:
        if self.obj is None:
            return
        new = {name: self._read_editor(name, ed) for name, ed in self.editors.items()}
        if "node_i" in new and new["node_i"] == new["node_j"]:
            QMessageBox.warning(self, "Invalid element", "Node i and node j must differ.")
            return
        for name, value in new.items():
            setattr(self.obj, name, value)
        self.changed.emit()
