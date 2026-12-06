"""Run Python in a child process without a console window popping up (Windows).

The app runs analyses and reads scripts in a separate Python process. On Windows
each such process would open its own black console window, and when the app itself
was started with python.exe (double-click, Start-Process) the app has one too.
"""

import os
import sys
from pathlib import Path


def python_executable() -> str:
    """The Python to run scripts with: python.exe, also when the app runs under
    pythonw.exe (pythonw has no standard output to read results from)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        console = exe.with_name("python.exe")
        if console.exists():
            return str(console)
    return str(exe)


def no_window() -> dict:
    """Keyword arguments for subprocess.run / Popen that keep a console window from
    opening on Windows (nothing elsewhere)."""
    if os.name == "nt":
        import subprocess
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def hide_own_console() -> None:
    """Hide the console window the app was started with, but only when the window
    belongs to the app alone (started by double-click or Start-Process), never a
    terminal the user typed the command into."""
    if os.name != "nt":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return
        processes = (ctypes.c_uint32 * 4)()
        if kernel32.GetConsoleProcessList(processes, 4) == 1:   # only this process
            ctypes.windll.user32.ShowWindow(hwnd, 0)              # SW_HIDE
    except Exception:
        pass
