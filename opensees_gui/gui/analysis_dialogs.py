"""Analysis settings and the pushover curve window."""

import csv

from PySide6.QtCharts import QChart, QChartView, QLineSeries, QValueAxis
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox,
                               QStackedWidget, QVBoxLayout, QWidget)

from ..core.model import ANALYSIS_TYPES, AnalysisSettings, Model
from .widgets import NumberEdit


class AnalysisSettingsDialog(QDialog):
    """Static (all loads, Newton, in steps) or Pushover (gravity, then push)."""

    def __init__(self, model: Model, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Analysis settings")
        a = model.analysis
        self.kind = QComboBox()
        self.kind.addItems(ANALYSIS_TYPES)
        self.kind.setCurrentText(a.kind)

        # Static
        static = QWidget()
        sf = QFormLayout(static)
        self.load_steps = QSpinBox()
        self.load_steps.setRange(1, 100000)
        self.load_steps.setValue(a.load_steps)
        sf.addRow("Load steps", self.load_steps)
        sf.addRow(QLabel("All loads are applied in this many steps (Newton). Use more "
                         "steps for nonlinear (fiber) members or large loads."))

        # Pushover
        push = QWidget()
        pf = QFormLayout(push)
        self.node = QComboBox()
        self.node.addItem("Highest node (automatic)", 0)
        for tag, n in sorted(model.nodes.items()):
            where = model.grid.name_of(*n.coords)
            self.node.addItem(f"Node {tag}  ({n.x:g}, {n.y:g}, {n.z:g})  {where}".rstrip(), tag)
        self.node.setCurrentIndex(max(self.node.findData(a.control_node), 0))
        self.direction = QComboBox()
        self.direction.addItems(["X", "Y"])
        self.direction.setCurrentText(a.direction)
        self.target = NumberEdit(a.target_displacement)
        self.steps = QSpinBox()
        self.steps.setRange(1, 100000)
        self.steps.setValue(a.pushover_steps)
        pf.addRow("Control node", self.node)
        pf.addRow("Direction", self.direction)
        pf.addRow(f"Target displacement ({model.units.split(',')[-1].strip()})", self.target)
        pf.addRow("Steps", self.steps)
        note = QLabel("1. The vertical loads are applied and held.\n"
                      "2. The control node is pushed to the target displacement, with "
                      "forces in proportion to the horizontal loads in that direction "
                      "(or at the control node alone if there are none).\n"
                      "Members need fiber sections for the structure to yield.")
        note.setWordWrap(True)
        pf.addRow(note)

        self.pages = QStackedWidget()
        self.pages.addWidget(static)
        self.pages.addWidget(push)
        self.kind.currentIndexChanged.connect(self.pages.setCurrentIndex)
        self.pages.setCurrentIndex(self.kind.currentIndex())

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        top = QFormLayout()
        top.addRow("Analysis", self.kind)
        layout.addLayout(top)
        layout.addWidget(self.pages)
        layout.addWidget(buttons)
        self.resize(520, 320)

    def settings(self) -> AnalysisSettings:
        return AnalysisSettings(kind=self.kind.currentText(), load_steps=self.load_steps.value(),
                                control_node=self.node.currentData(),
                                direction=self.direction.currentText(),
                                target_displacement=self.target.value(),
                                pushover_steps=self.steps.value())


class PushoverDialog(QDialog):
    """Base shear against control-node displacement."""

    def __init__(self, pushover: dict, units: str = "kN, m", parent=None):
        super().__init__(parent)
        self.data = pushover
        force, length = [u.strip() for u in (units.split(",") + ["", ""])[:2]]
        d = pushover["direction"]
        self.setWindowTitle(f"Pushover curve - node {pushover['node']}, {d}")

        series = QLineSeries()
        series.setName("Base shear")
        series.setPen(QPen(QColor("#1f6fb5"), 2.5))
        for x, y in zip(pushover["displacement"], pushover["base_shear"]):
            series.append(x, y)
        chart = QChart()
        chart.addSeries(series)
        chart.legend().hide()
        chart.setTitle(f"Pushover: node {pushover['node']} pushed in {d}")
        xs, ys = pushover["displacement"], pushover["base_shear"]
        ax = QValueAxis()
        ax.setTitleText(f"Displacement of node {pushover['node']} in {d} ({length})")
        ax.setRange(min(0.0, min(xs)), max(0.0, max(xs)) or 1.0)
        ay = QValueAxis()
        ay.setTitleText(f"Base shear ({force})")
        top = max(abs(v) for v in ys) or 1.0
        ay.setRange(min(0.0, min(ys)) * 1.05, max(0.0, max(ys)) * 1.05 or top)
        for axis in (ax, ay):
            axis.setLabelFormat("%.4g")
        chart.addAxis(ax, Qt.AlignBottom)
        chart.addAxis(ay, Qt.AlignLeft)
        series.attachAxis(ax)
        series.attachAxis(ay)
        view = QChartView(chart)
        view.setRenderHint(QPainter.Antialiasing)

        done, total = pushover["steps_done"], pushover["steps"]
        peak = max(ys, key=abs)
        summary = QLabel(f"Largest base shear {peak:.4g} {force}. "
                         + (f"Completed all {total} steps." if done == total else
                            f"Stopped at step {done} of {total}: the structure could not be "
                            "pushed further (a mechanism, or the solver did not converge)."))
        summary.setWordWrap(True)
        save = QPushButton("Save as CSV...")
        save.clicked.connect(self.save_csv)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addWidget(summary, 1)
        row.addWidget(save)
        row.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(view, 1)
        layout.addLayout(row)
        self.resize(760, 520)

    def save_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save pushover curve", "pushover.csv",
                                              "CSV (*.csv)")
        if path:
            with open(path, "w", newline="", encoding="utf-8") as f:
                out = csv.writer(f)
                out.writerow(["displacement", "base_shear"])
                out.writerows(zip(self.data["displacement"], self.data["base_shear"]))
