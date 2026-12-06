"""Analysis settings and the pushover curve window."""

import csv

from PySide6.QtCharts import QChart, QChartView, QLineSeries, QValueAxis
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from ..core.ground_motion import SAMPLE_RECORD, read_record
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
        self.pages.addWidget(self._history_page(model))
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
        self.resize(640, 560)

    def _history_page(self, model):
        a = model.analysis
        page = QWidget()
        f = QFormLayout(page)
        self.record = QLineEdit(a.record_file)
        self.record.setPlaceholderText("Sample record (synthetic, not a real earthquake)")
        self.record.textChanged.connect(self._describe_record)
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        sample = QPushButton("Sample")
        sample.setToolTip("Use the synthetic sample record that comes with the app")
        sample.clicked.connect(lambda: self.record.setText(""))
        row = QHBoxLayout()
        row.addWidget(self.record, 1)
        row.addWidget(browse)
        row.addWidget(sample)
        f.addRow("Ground motion", row)
        self.record_info = QLabel()
        self.record_info.setWordWrap(True)
        f.addRow("", self.record_info)
        self.record_dt = NumberEdit(a.record_dt)
        f.addRow("Record dt (s), 0 = from file", self.record_dt)
        self.record_scale = NumberEdit(a.record_scale)
        self.record_scale.setToolTip("Multiplies the record: 9.81 turns g into m/s2")
        f.addRow("Scale factor", self.record_scale)
        self.th_direction = QComboBox()
        self.th_direction.addItems(["X", "Y"])
        self.th_direction.setCurrentText(a.direction)
        f.addRow("Direction", self.th_direction)
        self.damping = NumberEdit(a.damping * 100)
        f.addRow("Damping (% of critical)", self.damping)
        self.time_step = NumberEdit(a.time_step)
        f.addRow("Analysis dt (s), 0 = record dt", self.time_step)
        self.duration = NumberEdit(a.duration)
        f.addRow("Duration (s), 0 = whole record", self.duration)
        self.th_node = QComboBox()
        for i in range(self.node.count()):
            self.th_node.addItem(self.node.itemText(i), self.node.itemData(i))
        self.th_node.setCurrentIndex(max(self.th_node.findData(a.control_node), 0))
        f.addRow("Response node", self.th_node)
        self.masses = QCheckBox("Add mass |Fz| / g at each loaded node")
        self.masses.setChecked(a.masses_from_loads)
        self.gravity = NumberEdit(a.gravity)
        row2 = QHBoxLayout()
        row2.addWidget(self.masses, 1)
        row2.addWidget(QLabel("g ="))
        row2.addWidget(self.gravity)
        f.addRow("Masses", row2)
        note = QLabel("The vertical loads act first; then the ground shakes in the chosen "
                      "direction (Newmark, Rayleigh damping on the first two modes). "
                      "Nodes can also have their own mass (Properties).")
        note.setWordWrap(True)
        f.addRow(note)
        self._describe_record()
        return page

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Ground motion record", "",
            "Records (*.txt *.dat *.AT2 *.acc *.csv);;All files (*)")
        if path:
            self.record.setText(path)

    def _describe_record(self):
        path = self.record.text().strip() or SAMPLE_RECORD
        try:
            gm = read_record(path)
        except Exception as exc:
            self.record_info.setText(f"<span style='color:#b91c1c'>{exc}</span>")
            return
        dt = f"dt = {gm.dt:g} s, {gm.duration:g} s long" if gm.dt else "no dt in the file: enter it below"
        self.record_info.setText(f"{len(gm.values)} points, {dt}, peak {gm.peak:.4g}")

    def settings(self) -> AnalysisSettings:
        kind = self.kind.currentText()
        history = kind == "Time history"
        return AnalysisSettings(
            kind=kind, load_steps=self.load_steps.value(),
            control_node=(self.th_node if history else self.node).currentData(),
            direction=(self.th_direction if history else self.direction).currentText(),
            target_displacement=self.target.value(), pushover_steps=self.steps.value(),
            record_file=self.record.text().strip(), record_dt=self.record_dt.value(),
            record_scale=self.record_scale.value(), damping=self.damping.value() / 100,
            time_step=self.time_step.value(), duration=self.duration.value(),
            masses_from_loads=self.masses.isChecked(), gravity=self.gravity.value())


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


def _chart(xs, ys, title, x_title, y_title, color):
    series = QLineSeries()
    series.setPen(QPen(QColor(color), 1.6))
    for x, y in zip(xs, ys):
        series.append(x, y)
    chart = QChart()
    chart.addSeries(series)
    chart.legend().hide()
    chart.setTitle(title)
    ax, ay = QValueAxis(), QValueAxis()
    ax.setTitleText(x_title)
    ay.setTitleText(y_title)
    ax.setRange(min(xs), max(xs) or 1.0)
    top = max((abs(v) for v in ys), default=0.0) or 1.0
    ay.setRange(-1.05 * top, 1.05 * top)
    for axis in (ax, ay):
        axis.setLabelFormat("%.4g")
    chart.addAxis(ax, Qt.AlignBottom)
    chart.addAxis(ay, Qt.AlignLeft)
    series.attachAxis(ax)
    series.attachAxis(ay)
    view = QChartView(chart)
    view.setRenderHint(QPainter.Antialiasing)
    return view


class TimeHistoryDialog(QDialog):
    """Displacement of the response node and base shear against time."""

    def __init__(self, history: dict, units: str = "kN, m", parent=None):
        super().__init__(parent)
        self.data = history
        force, length = [u.strip() for u in (units.split(",") + ["", ""])[:2]]
        node, d = history["node"], history["direction"]
        self.setWindowTitle(f"Time history - node {node}, {d}")
        t = history["time"]
        layout = QVBoxLayout(self)
        layout.addWidget(_chart(t, history["displacement"],
                                f"Displacement of node {node} in {d} (relative to the ground)",
                                "Time (s)", f"Displacement ({length})", "#1f6fb5"), 1)
        layout.addWidget(_chart(t, history["base_shear"], f"Base shear in {d}", "Time (s)",
                                f"Base shear ({force})", "#e4572e"), 1)
        periods = ", ".join(f"T{i + 1} = {p:.4g} s" for i, p in enumerate(history["periods"]))
        shear = max(history["base_shear"], key=abs)
        done, total = history["steps_done"], history["steps"]
        summary = QLabel(
            f"{periods}.  Peak displacement {history['peak_displacement']:.4g} {length} at "
            f"t = {history['peak_time']:.3g} s; peak base shear {shear:.4g} {force}. "
            + ("All steps done." if done == total else
               f"Stopped at step {done} of {total} (the solver did not converge).")
            + " The 3D view shows the deformed shape at the peak.")
        summary.setWordWrap(True)
        save = QPushButton("Save as CSV...")
        save.clicked.connect(self.save_csv)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addWidget(summary, 1)
        row.addWidget(save)
        row.addWidget(close)
        layout.addLayout(row)
        self.resize(820, 680)

    def save_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save time history", "time_history.csv",
                                              "CSV (*.csv)")
        if path:
            with open(path, "w", newline="", encoding="utf-8") as f:
                out = csv.writer(f)
                out.writerow(["time", "displacement", "base_shear"])
                out.writerows(zip(self.data["time"], self.data["displacement"],
                                  self.data["base_shear"]))
