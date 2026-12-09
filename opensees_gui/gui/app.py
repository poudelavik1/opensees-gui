import os
import sys

# Under pythonw (no console) sys.stdout and sys.stderr are None, and libraries that
# write to them (VTK, Qt messages) make the app quit as it starts.
for _name in ("stdout", "stderr"):
    if getattr(sys, _name) is None:
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from ..core.subproc import hide_own_console  # noqa: E402
from .main_window import MainWindow  # noqa: E402


def main(argv=None):
    argv = sys.argv if argv is None else argv
    hide_own_console()        # no black console window next to the app
    app = QApplication(argv)
    app.setApplicationName("OpenSees GUI")
    window = MainWindow()
    if len(argv) > 1:
        window.open_project(argv[1])
    window.show()
    return app.exec()
