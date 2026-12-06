import sys

from PySide6.QtWidgets import QApplication

from ..core.subproc import hide_own_console
from .main_window import MainWindow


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
