"""Live mode shape viewer: its own window with an animated 3D view of the mode shapes,
with an optional soothing tone (each mode its own note) while it plays.

The modal analysis runs in a background thread on a copy of the model. With "Live"
on, every change to the model (after a short pause) starts a new run, and the
animation switches to the new modes when it finishes, so the effect of an edit
(a stiffer column, a heavier floor) is seen straight away.
"""

import tempfile
from pathlib import Path

import numpy as np
import pyvista as pv
from pyvistaqt import QtInteractor
from PySide6.QtCore import QThread, QTimer, Qt, QUrl, Signal
from PySide6.QtMultimedia import QMediaDevices, QSoundEffect
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QSlider, QSpinBox, QSplitter, QVBoxLayout,
                               QWidget)

from ..codegen import generate_script
from ..core.model import Model
from ..runner import run_script
from .sound import mode_note, swing_rate, write_tone

MODE_COLOR = "#e4572e"
FRAME_COLOR = "#9aa5b1"


def run_modal(snapshot: dict, n_modes: int):
    """Modal analysis of a model snapshot (Model.to_dict()). Returns (modal, error)."""
    m = Model.from_dict(snapshot)
    m.analysis.kind, m.analysis.n_modes = "Modal", n_modes
    problems = m.validate()
    if problems:
        return None, problems[0]
    with tempfile.TemporaryDirectory(prefix="opensees_gui_modes_") as tmp:
        script = Path(tmp) / "modes.py"
        script.write_text(generate_script(m), encoding="utf-8")
        result = run_script(script, timeout=300)
    modal = (result.results or {}).get("modal")
    if not result.ok or not modal or not modal.get("modes"):
        return None, "The modal analysis did not finish."
    return modal, None


class ModalWorker(QThread):
    """Runs one modal analysis off the GUI thread."""
    done = Signal(int, object, object)        # request id, modal, error

    def __init__(self, request: int, snapshot: dict, n_modes: int, parent=None):
        super().__init__(parent)
        self.request, self.snapshot, self.n_modes = request, snapshot, n_modes

    def run(self):
        try:
            modal, error = run_modal(self.snapshot, self.n_modes)
        except Exception as exc:              # a crash here must not reach Qt
            modal, error = None, str(exc)
        self.done.emit(self.request, modal, error)


class ModeShapeViewer(QWidget):
    """Window: list of modes, animated 3D mode shape, and the controls."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Mode shape viewer (live)")
        self.snapshot = None          # model the modes belong to (Model.to_dict())
        self.pending = None           # newest model waiting to be analysed
        self.modal = None
        self.mode = 0
        self.phase = 0.0
        self._request = 0
        self._workers = []
        self._mesh = self._base = self._shape = None

        self.modes = QListWidget()
        self.modes.currentRowChanged.connect(self.show_mode)
        self.plotter = QtInteractor(self)
        self.plotter.set_background("white")
        self.plotter.add_axes()
        self.status = QLabel()
        self.status.setWordWrap(True)

        self.play = QPushButton("⏸ Pause")
        self.play.setCheckable(True)
        self.play.toggled.connect(lambda paused: self.play.setText("▶ Play" if paused
                                                                   else "⏸ Pause"))
        self.play.toggled.connect(lambda _p: self._update_sound())
        prev_btn, next_btn = QPushButton("◀ Mode"), QPushButton("Mode ▶")
        prev_btn.clicked.connect(lambda: self.step_mode(-1))
        next_btn.clicked.connect(lambda: self.step_mode(1))
        self.amplitude = QSlider(Qt.Horizontal)
        self.amplitude.setRange(1, 40)          # % of the model size
        self.amplitude.setValue(12)
        self.amplitude.valueChanged.connect(lambda _v: self.show_mode(self.mode))
        self.speed = QSlider(Qt.Horizontal)
        self.speed.setRange(1, 20)
        self.speed.setValue(6)
        self.speed.valueChanged.connect(lambda _v: self._update_sound())
        # soothing sound: off until asked for
        self.sound_box = QCheckBox("Soothing sound")
        self.sound_box.setToolTip("A soft tone while the mode plays: each mode its own note, "
                                  "swelling with the swing")
        self.sound_box.toggled.connect(lambda _v: self._update_sound())
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(40)
        self.volume.setMaximumWidth(110)
        self.volume.valueChanged.connect(lambda v: self._effect.setVolume(v / 100))
        self._effect = QSoundEffect(self)
        self._effect.setLoopCount(QSoundEffect.Loop.Infinite.value)   # loop until stopped
        self._effect.setVolume(0.4)
        self._sound_dir = tempfile.TemporaryDirectory(prefix="opensees_gui_sound_")
        self._sound_key = None
        self.undeformed = QCheckBox("Undeformed shape")
        self.undeformed.setChecked(True)
        self.undeformed.toggled.connect(lambda _v: self.show_mode(self.mode))
        self.live = QCheckBox("Live: re-run when the model changes")
        self.live.setChecked(True)
        self.live.toggled.connect(self._live_toggled)
        self.n_modes = QSpinBox()
        self.n_modes.setRange(1, 200)
        self.n_modes.setValue(12)
        self.n_modes.setPrefix("Modes: ")
        self.n_modes.valueChanged.connect(lambda _v: self.update_model(self.pending or
                                                                       self.snapshot, True))

        controls = QHBoxLayout()
        for w in (self.play, prev_btn, next_btn, QLabel("Amplitude"), self.amplitude,
                  QLabel("Speed"), self.speed, self.undeformed):
            controls.addWidget(w)
        controls2 = QHBoxLayout()
        controls2.addWidget(self.sound_box)
        controls2.addWidget(QLabel("Volume"))
        controls2.addWidget(self.volume)
        controls2.addWidget(self.live)
        controls2.addWidget(self.n_modes)
        controls2.addWidget(self.status, 1)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(self.plotter.interactor, 1)
        rv.addLayout(controls)
        rv.addLayout(controls2)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.modes)
        split.addWidget(right)
        split.setSizes([260, 800])
        layout = QVBoxLayout(self)
        layout.addWidget(split)
        self.resize(1100, 680)

        self.timer = QTimer(self)                 # animation, 25 frames a second
        self.timer.setInterval(40)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self.debounce = QTimer(self)              # wait for the user to stop editing
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(600)
        self.debounce.timeout.connect(self._start_run)

    # ------------------------------------------------------------ running
    def update_model(self, snapshot, force=False):
        """The model changed. With Live on, analyse it again after a short pause."""
        if snapshot is None:
            return
        if not force and (snapshot == self.snapshot or snapshot == self.pending):
            return
        self.pending = snapshot
        if self.live.isChecked() or force or self.snapshot is None:
            self.status.setText("Model changed - updating the modes...")
            self.debounce.start()
        else:
            self.status.setText("Model changed. Tick Live (or change the number of modes) "
                                "to update.")

    def _live_toggled(self, on):
        if on and self.pending is not None and self.pending != self.snapshot:
            self.update_model(self.pending, force=True)

    def _start_run(self):
        if self.pending is None:
            return
        self._request += 1
        worker = ModalWorker(self._request, self.pending, self.n_modes.value(), self)
        worker.done.connect(self._finished)
        worker.finished.connect(lambda w=worker: self._workers.remove(w)
                                if w in self._workers else None)
        self._workers.append(worker)
        self.status.setText("Running the modal analysis...")
        worker.start()

    def _finished(self, request, modal, error):
        if request != self._request:            # a newer run has started: ignore
            return
        snapshot, self.pending = self.pending, None
        if error:
            self.status.setText(f"<span style='color:#b91c1c'>{error}</span>")
            return
        self.snapshot, self.modal = snapshot, modal
        modes = modal["modes"]
        self.modes.blockSignals(True)
        self.modes.clear()
        for md in modes:
            main = max(range(4), key=lambda d: md["mass_ratio"][d])
            what = ("X", "Y", "Z", "twist")[main]
            QListWidgetItem(f"{md['mode']:>2}   T = {md['period']:.4f} s   "
                            f"{100 * md['mass_ratio'][main]:.0f}% {what}", self.modes)
        self.modes.blockSignals(False)
        cum = modes[-1]["cumulative_mass_ratio"]
        self.status.setText(f"Up to date: {len(modes)} modes, T1 = {modes[0]['period']:.4f} s; "
                            f"mass moved: X {100 * cum[0]:.0f}%, Y {100 * cum[1]:.0f}%.")
        self.mode = min(self.mode, len(modes) - 1)
        self.modes.setCurrentRow(self.mode)
        self.show_mode(self.mode, reset_camera=self._mesh is None)

    # ------------------------------------------------------------ drawing
    def step_mode(self, step):
        if self.modal:
            self.modes.setCurrentRow((self.mode + step) % len(self.modal["modes"]))

    def show_mode(self, index, reset_camera=False):
        if not self.modal or not 0 <= index < len(self.modal["modes"]):
            return
        self.mode = index
        model = Model.from_dict(self.snapshot)
        tags = sorted(model.nodes)
        at = {t: i for i, t in enumerate(tags)}
        points = np.array([model.nodes[t].coords for t in tags], dtype=float)
        elems = [e for e in model.elements.values() if e.node_i in at and e.node_j in at]
        if not elems:
            return
        lines = np.hstack([[2, at[e.node_i], at[e.node_j]] for e in elems])
        shape = self.modal["modes"][index]["shape"]
        u = np.array([shape.get(str(t), [0.0, 0.0, 0.0])[:3] for t in tags], dtype=float)
        size = max(float(np.linalg.norm(points.max(0) - points.min(0))), 1.0)
        self._base, self._shape = points, u * size * self.amplitude.value() / 100

        p = self.plotter
        camera = None if reset_camera else p.camera_position
        p.clear_actors()
        if self.undeformed.isChecked():
            p.add_mesh(pv.PolyData(points, lines=lines), color=FRAME_COLOR, line_width=1.5)
        self._mesh = pv.PolyData(points + self._shape, lines=lines)
        p.add_mesh(self._mesh, color=MODE_COLOR, line_width=4, render_lines_as_tubes=True)
        supports = [model.nodes[t].coords for t in tags if model.nodes[t].is_supported]
        if supports:
            p.add_mesh(pv.PolyData(np.array(supports, float)), color="#2a9d8f", point_size=12,
                       render_points_as_spheres=True)
        md = self.modal["modes"][index]
        main = max(range(4), key=lambda d: md["mass_ratio"][d])
        p.add_text(f"Mode {md['mode']}:  T = {md['period']:.4f} s,  f = {md['frequency']:.3f} Hz,  "
                   f"{100 * md['mass_ratio'][main]:.0f}% of the mass in "
                   f"{('X', 'Y', 'Z', 'rotation about Z')[main]}",
                   position="upper_left", font_size=10, color="#333333")
        if camera is None:
            p.view_isometric()
        else:
            p.camera_position = camera          # keep the user's viewing direction
        # fit the whole swing (both directions), not just the shape at this moment
        swing = np.vstack([points, points + self._shape, points - self._shape])
        lo, hi = swing.min(axis=0), swing.max(axis=0)
        pad = 0.15 * max(float(np.max(hi - lo)), 1e-9)   # room for the title and margins
        lo, hi = lo - pad, hi + pad
        p.reset_camera(bounds=[lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]])
        p.render()
        self._update_sound()

    # -------------------------------------------------------------- sound
    def sound_wanted(self):
        return (self.sound_box.isChecked() and self.modal is not None and self.isVisible()
                and not self.play.isChecked())

    def _update_sound(self):
        """Play this mode's note while the animation plays; stop otherwise."""
        if not self.sound_wanted():
            self._effect.stop()
            return
        if not QMediaDevices.audioOutputs():
            self.status.setText("No sound output found on this computer.")
            return
        number = self.modal["modes"][self.mode]["mode"]
        key = (number, self.speed.value())
        if key != self._sound_key:
            path = Path(self._sound_dir.name) / f"mode{number}_speed{key[1]}.wav"
            if not path.exists():
                write_tone(path, mode_note(number), swing_rate(key[1]))
            self._effect.stop()
            self._effect.setSource(QUrl.fromLocalFile(str(path)))
            self._sound_key = key
        if not self._effect.isPlaying():
            self._effect.play()

    def hideEvent(self, event):
        self._effect.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.timer.isActive():   # closing stops the animation; reopening restarts it
            self.timer.start()
        self._update_sound()

    def _tick(self):
        if self._mesh is None or self.play.isChecked() or not self.isVisible():
            return
        self.phase += 0.025 * self.speed.value()
        self._mesh.points = self._base + np.sin(self.phase) * self._shape
        self.plotter.render()

    def closeEvent(self, event):
        self.timer.stop()
        self._effect.stop()
        super().closeEvent(event)
