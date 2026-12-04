"""Dialogs for creating model objects."""

from dataclasses import fields

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QSpinBox, QVBoxLayout)

from ..core.builders import FrameParameters
from ..core.model import TRANSF_TYPES, Model
from .widgets import NumberEdit


def _buttons(dialog: QDialog) -> QDialogButtonBox:
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


class FrameGeneratorDialog(QDialog):
    """Collects FrameParameters for a regular 3D frame."""

    GEOMETRY = ("bays_x", "bays_y", "stories", "bay_width_x", "bay_width_y", "story_height")
    MATERIAL = ("E", "G")
    COLUMN = ("column_A", "column_Iy", "column_Iz", "column_J")
    BEAM = ("beam_A", "beam_Iy", "beam_Iz", "beam_J")
    LOADS = ("lateral_load_per_floor", "gravity_per_node")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Generate 3D frame")
        defaults = FrameParameters()
        types = {f.name: f.type for f in fields(FrameParameters)}
        self.editors = {}

        def group(title, names):
            box = QGroupBox(title)
            form = QFormLayout(box)
            for name in names:
                value = getattr(defaults, name)
                if types[name] is int:
                    ed = QSpinBox()
                    ed.setRange(1, 100)
                    ed.setValue(value)
                else:
                    ed = NumberEdit(value)
                self.editors[name] = ed
                label = name.replace("column_", "").replace("beam_", "").replace("_", " ")
                form.addRow(label, ed)
            return box

        left = QVBoxLayout()
        left.addWidget(group("Geometry", self.GEOMETRY))
        left.addWidget(group("Material", self.MATERIAL))
        left.addWidget(group("Loads", self.LOADS))
        right = QVBoxLayout()
        right.addWidget(group("Column section", self.COLUMN))
        right.addWidget(group("Beam section", self.BEAM))
        right.addStretch(1)

        cols = QHBoxLayout()
        cols.addLayout(left)
        cols.addLayout(right)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Creates a regular moment frame with fixed bases. Z is up."))
        layout.addLayout(cols)
        layout.addWidget(_buttons(self))

    def parameters(self) -> FrameParameters:
        return FrameParameters(**{name: ed.value() for name, ed in self.editors.items()})


class AddElementDialog(QDialog):
    def __init__(self, model: Model, parent=None, node_i=None, node_j=None):
        super().__init__(parent)
        self.setWindowTitle("Add element")
        self.node_i = QComboBox()
        self.node_j = QComboBox()
        for tag, n in sorted(model.nodes.items()):
            label = f"{tag}  ({n.x:g}, {n.y:g}, {n.z:g})"
            self.node_i.addItem(label, tag)
            self.node_j.addItem(label, tag)
        if node_i is not None:
            self.node_i.setCurrentIndex(self.node_i.findData(node_i))
        if node_j is not None:
            self.node_j.setCurrentIndex(self.node_j.findData(node_j))
        elif self.node_j.count() > 1:
            self.node_j.setCurrentIndex(1)
        self.section = QComboBox()
        for tag, s in sorted(model.sections.items()):
            self.section.addItem(f"{tag}  {s.name}", tag)
        self.transf = QComboBox()
        self.transf.addItems(TRANSF_TYPES)

        form = QFormLayout(self)
        form.addRow("Node i", self.node_i)
        form.addRow("Node j", self.node_j)
        form.addRow("Section", self.section)
        form.addRow("Transformation", self.transf)
        form.addRow(_buttons(self))

    def values(self):
        return (self.node_i.currentData(), self.node_j.currentData(),
                self.section.currentData(), self.transf.currentText())


class ImportPatternsDialog(QDialog):
    """Choose which ETABS load patterns to add up (factor 1) into the nodal loads."""

    def __init__(self, patterns: dict, checked, summary: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import ETABS model")
        self.list = QListWidget()
        for name, info in patterns.items():
            sw = info.get("selfweight") or 0
            text = name + (f"   ({info['type']})" if info.get("type") else "") + \
                (f"   + self-weight x{sw:g}" if sw else "")
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if name in checked else Qt.Unchecked)
            self.list.addItem(item)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(summary))
        layout.addWidget(QLabel("Load patterns to include (added together, factor 1):"))
        layout.addWidget(self.list)
        layout.addWidget(_buttons(self))
        self.resize(460, 380)

    def patterns(self):
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked]


class AddNodeDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add node")
        self.x, self.y, self.z = NumberEdit(0), NumberEdit(0), NumberEdit(0)
        form = QFormLayout(self)
        form.addRow("X", self.x)
        form.addRow("Y", self.y)
        form.addRow("Z", self.z)
        form.addRow(_buttons(self))

    def values(self):
        return self.x.value(), self.y.value(), self.z.value()
