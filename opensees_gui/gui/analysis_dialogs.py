"""Analysis settings and the pushover curve window."""

import csv

from PySide6.QtCharts import (QBarCategoryAxis, QBarSet, QChart, QChartView,
                              QHorizontalBarSeries, QLineSeries, QScatterSeries, QValueAxis)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QPushButton, QSpinBox,
                               QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ..core.ground_motion import SAMPLE_RECORD, read_record
from ..core.model import ANALYSIS_TYPES, COMBINATIONS, AnalysisSettings, Model
from ..core.spectrum import read_spectrum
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
        self.pages.addWidget(self._modal_page(model))
        self.pages.addWidget(self._spectrum_page(model))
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

    def _modal_page(self, model):
        a = model.analysis
        page = QWidget()
        f = QFormLayout(page)
        self.n_modes = QSpinBox()
        self.n_modes.setRange(1, 1000)
        self.n_modes.setValue(a.n_modes)
        f.addRow("Number of modes", self.n_modes)
        self.modal_masses = QCheckBox("Add mass |Fz| / g at each loaded node")
        self.modal_masses.setChecked(a.masses_from_loads)
        f.addRow("Masses", self.modal_masses)
        note = QLabel("Periods, mode shapes and how much of the mass each mode moves in "
                      "X, Y, Z and in rotation about Z (effective modal mass). Nodes can "
                      "also have their own mass (Properties).")
        note.setWordWrap(True)
        f.addRow(note)
        return page

    def _spectrum_page(self, model):
        a = model.analysis
        page = QWidget()
        f = QFormLayout(page)
        self.spec_file = QLineEdit(a.spectrum_file)
        self.spec_file.setPlaceholderText("Design spectrum (SDS, SD1, TL below)")
        self.spec_file.textChanged.connect(self._describe_spectrum)
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse_spectrum)
        design = QPushButton("Design")
        design.setToolTip("Use the design spectrum defined by SDS, SD1 and TL")
        design.clicked.connect(lambda: self.spec_file.setText(""))
        row = QHBoxLayout()
        row.addWidget(self.spec_file, 1)
        row.addWidget(browse)
        row.addWidget(design)
        f.addRow("Spectrum", row)
        self.sds, self.sd1, self.tl = NumberEdit(a.sds), NumberEdit(a.sd1), NumberEdit(a.tl)
        params = QHBoxLayout()
        for label, edit in (("SDS (g)", self.sds), ("SD1 (g)", self.sd1), ("TL (s)", self.tl)):
            params.addWidget(QLabel(label))
            params.addWidget(edit)
            edit.textEdited.connect(self._describe_spectrum)
        f.addRow("Design spectrum", params)
        self.spec_info = QLabel()
        self.spec_info.setWordWrap(True)
        f.addRow("", self.spec_info)
        self.spec_scale = NumberEdit(a.spectrum_scale)
        self.spec_scale.setToolTip("Multiplies the spectrum: 9.81 turns g into m/s2. "
                                   "Divide by a behaviour / response modification factor here.")
        f.addRow("Scale factor", self.spec_scale)
        self.rs_direction = QComboBox()
        self.rs_direction.addItems(["X", "Y"])
        self.rs_direction.setCurrentText(a.direction)
        f.addRow("Direction", self.rs_direction)
        self.combination = QComboBox()
        self.combination.addItems(COMBINATIONS)
        self.combination.setCurrentText(a.combination)
        f.addRow("Combine modes by", self.combination)
        self.rs_damping = NumberEdit(a.damping * 100)
        f.addRow("Damping for CQC (%)", self.rs_damping)
        self.rs_modes = QSpinBox()
        self.rs_modes.setRange(1, 1000)
        self.rs_modes.setValue(a.n_modes)
        f.addRow("Number of modes", self.rs_modes)
        self.rs_node = QComboBox()
        for i in range(self.node.count()):
            self.rs_node.addItem(self.node.itemText(i), self.node.itemData(i))
        self.rs_node.setCurrentIndex(max(self.rs_node.findData(a.control_node), 0))
        f.addRow("Report displacement of", self.rs_node)
        self.rs_masses = QCheckBox("Add mass |Fz| / g at each loaded node")
        self.rs_masses.setChecked(a.masses_from_loads)
        f.addRow("Masses", self.rs_masses)
        note = QLabel("Each mode's response is its participation x shape x Sa(T) / w^2; the "
                      "modes are then combined (CQC or SRSS). Combined values have no sign.")
        note.setWordWrap(True)
        f.addRow(note)
        self._describe_spectrum()
        return page

    def _browse_spectrum(self):
        path, _ = QFileDialog.getOpenFileName(self, "Response spectrum", "",
                                              "Spectra (*.txt *.csv *.dat);;All files (*)")
        if path:
            self.spec_file.setText(path)

    def _describe_spectrum(self):
        path = self.spec_file.text().strip()
        if path:
            try:
                table = read_spectrum(path)
            except Exception as exc:
                self.spec_info.setText(f"<span style='color:#b91c1c'>{exc}</span>")
                return
            peak = max(s for _, s in table)
            self.spec_info.setText(f"{len(table)} points, T = {table[0][0]:g} to "
                                   f"{table[-1][0]:g} s, peak Sa {peak:.4g}")
            return
        try:
            sds, sd1, tl = self.sds.value(), self.sd1.value(), self.tl.value()
            ts = sd1 / sds
            self.spec_info.setText(f"Plateau {sds:g} g from T0 = {0.2 * ts:.3g} s to Ts = "
                                   f"{ts:.3g} s, then SD1 / T, and SD1 TL / T^2 after {tl:g} s.")
        except (ZeroDivisionError, ValueError):
            self.spec_info.setText("Enter SDS, SD1 and TL above zero.")

    def settings(self) -> AnalysisSettings:
        kind = self.kind.currentText()
        history = kind == "Time history"
        spectrum = kind == "Response spectrum"
        node = self.th_node if history else self.rs_node if spectrum else self.node
        direction = (self.th_direction if history else self.rs_direction if spectrum
                     else self.direction)
        masses = {"Modal": self.modal_masses, "Response spectrum": self.rs_masses}.get(
            kind, self.masses)
        return AnalysisSettings(
            kind=kind, load_steps=self.load_steps.value(),
            control_node=node.currentData(),
            direction=direction.currentText(),
            target_displacement=self.target.value(), pushover_steps=self.steps.value(),
            record_file=self.record.text().strip(), record_dt=self.record_dt.value(),
            record_scale=self.record_scale.value(),
            damping=(self.rs_damping if spectrum else self.damping).value() / 100,
            time_step=self.time_step.value(), duration=self.duration.value(),
            masses_from_loads=masses.isChecked(),
            gravity=self.gravity.value(),
            n_modes=(self.rs_modes if spectrum else self.n_modes).value(),
            spectrum_file=self.spec_file.text().strip(), sds=self.sds.value(),
            sd1=self.sd1.value(), tl=self.tl.value(),
            spectrum_scale=self.spec_scale.value(),
            combination=self.combination.currentText())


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


class ModalDialog(QDialog):
    """Table of modes; picking a row shows that mode shape in the 3D view."""

    mode_selected = Signal(int)      # index into modal["modes"]
    animate = Signal(bool)

    HEADERS = ["Mode", "Period (s)", "Frequency (Hz)", "Mass X %", "Mass Y %", "Mass Z %",
               "Rot Z %", "Sum X %", "Sum Y %", "Sum Z %", "Sum Rot Z %"]

    def __init__(self, modal: dict, parent=None):
        super().__init__(parent)
        self.data = modal
        self.setWindowTitle("Modal analysis")
        modes = modal["modes"]
        self.table = QTableWidget(len(modes), len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        for r, m in enumerate(modes):
            values = ([m["mode"], f"{m['period']:.4f}", f"{m['frequency']:.3f}"]
                      + [f"{100 * v:.1f}" for v in m["mass_ratio"]]
                      + [f"{100 * v:.1f}" for v in m["cumulative_mass_ratio"]])
            for c, v in enumerate(values):
                item = QTableWidgetItem(str(v))
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                big = 3 <= c <= 6 and float(v) >= 10.0          # main direction of the mode
                if big:
                    item.setBackground(QColor("#dcebf8"))
                self.table.setItem(r, c, item)
        self.table.itemSelectionChanged.connect(self._picked)

        cum = modes[-1]["cumulative_mass_ratio"] if modes else [0, 0, 0, 0]
        note = QLabel(
            f"Total mass {modal['total_mass']:.4g}. With {len(modes)} modes, the modes move "
            f"{100 * cum[0]:.0f}% of the mass in X, {100 * cum[1]:.0f}% in Y and "
            f"{100 * cum[2]:.0f}% in Z (codes often ask for 90%). Click a mode to see its "
            "shape in the 3D view.")
        note.setWordWrap(True)
        self.animate_box = QCheckBox("Animate")
        self.animate_box.toggled.connect(self.animate)
        save = QPushButton("Save as CSV...")
        save.clicked.connect(self.save_csv)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addWidget(self.animate_box)
        row.addStretch(1)
        row.addWidget(save)
        row.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.table, 1)
        layout.addWidget(note)
        layout.addLayout(row)
        self.resize(900, 360)

    def _picked(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        if rows:
            self.mode_selected.emit(min(rows))

    def done(self, result):
        self.animate.emit(False)
        super().done(result)

    def save_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save modal results", "modes.csv",
                                              "CSV (*.csv)")
        if path:
            with open(path, "w", newline="", encoding="utf-8") as f:
                out = csv.writer(f)
                out.writerow(["mode", "period", "frequency", "mass_x", "mass_y", "mass_z",
                              "rot_z", "sum_x", "sum_y", "sum_z", "sum_rot_z"])
                for m in self.data["modes"]:
                    out.writerow([m["mode"], m["period"], m["frequency"], *m["mass_ratio"],
                                  *m["cumulative_mass_ratio"]])


class SpectrumDialog(QDialog):
    """The spectrum with each mode marked on it, the modal table and the combined results."""

    HEADERS = ["Mode", "Period (s)", "Sa", "Mass %", "Base shear", "Displacement"]

    def __init__(self, spectrum: dict, modal: dict, units: str = "kN, m", parent=None):
        super().__init__(parent)
        self.spectrum, self.modal = spectrum, modal
        force, length = [u.strip() for u in (units.split(",") + ["", ""])[:2]]
        d, node = spectrum["direction"], spectrum["node"]
        index = 0 if d == "X" else 1
        self.setWindowTitle(f"Response spectrum in {d} ({spectrum['combination']})")

        curve = QLineSeries()
        curve.setPen(QPen(QColor("#1f6fb5"), 2.2))
        for T, sa in spectrum["curve"]:
            curve.append(T, sa)
        marks = QScatterSeries()
        marks.setColor(QColor("#e4572e"))
        marks.setMarkerSize(9)
        for md in modal["modes"]:
            if md["period"] <= 4.0:
                marks.append(md["period"], md["spectral_acceleration"])
        chart = QChart()
        chart.addSeries(curve)
        chart.addSeries(marks)
        chart.legend().hide()
        chart.setTitle("Spectral acceleration used (orange: the modes)")
        ax, ay = QValueAxis(), QValueAxis()
        ax.setTitleText("Period T (s)")
        ay.setTitleText("Sa (model units)")
        ax.setRange(0, 4.0)
        ay.setRange(0, 1.1 * max(sa for _, sa in spectrum["curve"]))
        for axis in (ax, ay):
            axis.setLabelFormat("%.3g")
        chart.addAxis(ax, Qt.AlignBottom)
        chart.addAxis(ay, Qt.AlignLeft)
        for series in (curve, marks):
            series.attachAxis(ax)
            series.attachAxis(ay)
        view = QChartView(chart)
        view.setRenderHint(QPainter.Antialiasing)

        modes = modal["modes"]
        table = QTableWidget(len(modes), len(self.HEADERS))
        table.setHorizontalHeaderLabels(self.HEADERS[:4] + [f"Base shear ({force})",
                                                            f"Node {node} ({length})"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        big_v = max((abs(md["base_shear"]) for md in modes), default=0.0) or 1.0
        big_u = max((abs(md["node_displacement"]) for md in modes), default=0.0) or 1.0

        def shown(value, scale):   # numerical noise (e.g. 1e-23) of modes not in this direction
            return "0" if abs(value) < 1e-9 * scale else f"{value:.4g}"

        for r, md in enumerate(modes):
            values = [md["mode"], f"{md['period']:.4f}", f"{md['spectral_acceleration']:.4g}",
                      f"{100 * md['mass_ratio'][index]:.1f}", shown(md['base_shear'], big_v),
                      shown(md['node_displacement'], big_u)]
            for c, v in enumerate(values):
                item = QTableWidgetItem(str(v))
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                table.setItem(r, c, item)
        self.table = table

        total = sum(md["mass_ratio"][index] for md in modes)
        summary = QLabel(
            f"<b>Combined ({spectrum['combination']}): base shear "
            f"{spectrum['base_shear']:.4g} {force}, node {node} displacement "
            f"{spectrum['node_displacement']:.4g} {length}.</b> The modes used move "
            f"{100 * total:.0f}% of the mass in {d}. Combined values have no sign; the 3D "
            "view shows the combined displacements.")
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
        layout.addWidget(view, 3)
        layout.addWidget(table, 2)
        layout.addLayout(row)
        self.resize(860, 720)

    def save_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save response spectrum results",
                                              "response_spectrum.csv", "CSV (*.csv)")
        if not path:
            return
        index = 0 if self.spectrum["direction"] == "X" else 1
        with open(path, "w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["mode", "period", "Sa", "mass_ratio", "base_shear", "node_displacement"])
            for md in self.modal["modes"]:
                out.writerow([md["mode"], md["period"], md["spectral_acceleration"],
                              md["mass_ratio"][index], md["base_shear"], md["node_displacement"]])
            out.writerow([])
            out.writerow(["combined (" + self.spectrum["combination"] + ")", "", "", "",
                          self.spectrum["base_shear"], self.spectrum["node_displacement"]])


class DriftDialog(QDialog):
    """Storey drifts: a table and a bar chart of the drift ratios in X and Y."""

    def __init__(self, drifts: list, note: str = "", units: str = "kN, m", parent=None):
        super().__init__(parent)
        self.drifts = drifts
        length = (units.split(",") + ["", ""])[1].strip()
        self.setWindowTitle("Storey drifts")
        rows = list(reversed(drifts))                 # top storey first
        table = QTableWidget(len(rows), 6)
        table.setHorizontalHeaderLabels(["Storey", f"Height ({length})", f"Drift X ({length})",
                                         "Ratio X", f"Drift Y ({length})", "Ratio Y"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        worst = max((max(d["ratio_x"], d["ratio_y"]) for d in drifts), default=0.0)
        noise = 1e-9 * worst                          # rounding noise shows as 0

        def ratio(v):
            return "0" if v <= noise else f"{v:.5f}  (1/{1 / v:.0f})"

        def drift(v, r):
            return "0" if r <= noise else f"{v:.4g}"
        for r, d in enumerate(rows):
            values = [d["story"], f"{d['height']:.4g}", drift(d["drift_x"], d["ratio_x"]),
                      ratio(d["ratio_x"]), drift(d["drift_y"], d["ratio_y"]), ratio(d["ratio_y"])]
            for c, v in enumerate(values):
                item = QTableWidgetItem(v)
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if c in (3, 5) and worst > 0 and d["ratio_x" if c == 3 else "ratio_y"] == worst:
                    item.setBackground(QColor("#fde2e1"))
                table.setItem(r, c, item)
        self.table = table

        bars = QHorizontalBarSeries()
        for key, label, color in (("ratio_x", "X", "#1f6fb5"), ("ratio_y", "Y", "#e4572e")):
            s = QBarSet(label)
            s.setColor(QColor(color))
            for d in drifts:
                s.append(d[key])
            bars.append(s)
        chart = QChart()
        chart.addSeries(bars)
        chart.setTitle("Storey drift ratio (drift / storey height)")
        names = QBarCategoryAxis()
        names.append([d["story"] for d in drifts])
        values = QValueAxis()
        values.setRange(0, (worst or 1e-3) * 1.15)
        values.setLabelFormat("%.4f")
        chart.addAxis(names, Qt.AlignLeft)
        chart.addAxis(values, Qt.AlignBottom)
        bars.attachAxis(names)
        bars.attachAxis(values)
        view = QChartView(chart)
        view.setRenderHint(QPainter.Antialiasing)

        from ..core.results import drift_summary
        summary = QLabel(f"<b>{drift_summary(drifts)}</b> " + (f"Values: {note}." if note else "")
                         + " Drift = the largest difference in movement between a node and "
                         "the node directly below it.")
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
        layout.addWidget(view, 3)
        layout.addWidget(table, 2)
        layout.addLayout(row)
        self.resize(760, 620)

    def save_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save storey drifts", "storey_drifts.csv",
                                              "CSV (*.csv)")
        if path:
            with open(path, "w", newline="", encoding="utf-8") as f:
                out = csv.writer(f)
                out.writerow(["storey", "height", "drift_x", "ratio_x", "drift_y", "ratio_y"])
                for d in self.drifts:
                    out.writerow([d["story"], d["height"], d["drift_x"], d["ratio_x"],
                                  d["drift_y"], d["ratio_y"]])
