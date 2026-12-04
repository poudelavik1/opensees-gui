"""Dev mode: run the app and restart it whenever a source file is saved.

    python -m opensees_gui.dev [project.osg.json]

- Save any .py file under opensees_gui/ and the app restarts with your change.
- If the app crashes, the error is printed and dev mode waits for your fix.
- Close the app window, or press Ctrl+C here, to stop.

Restarting discards unsaved changes in the open model, so pass a project
file to have it reopen automatically each time.
"""

import subprocess
import sys
import time
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
POLL_SECONDS = 0.5
SETTLE_SECONDS = 0.3  # let editors finish writing before restarting


def snapshot():
    """Modification times of every source file in the package."""
    times = {}
    for path in PACKAGE_DIR.rglob("*.py"):
        try:
            times[path] = path.stat().st_mtime
        except OSError:  # file deleted between listing and stat
            pass
    return times


def changed_files(before, after):
    return sorted({p for p in before.keys() | after.keys() if before.get(p) != after.get(p)})


def start_app(args):
    cmd = [sys.executable, "-m", "opensees_gui", *args]
    return subprocess.Popen(cmd, cwd=PACKAGE_DIR.parent)


def stop_app(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def log(msg):
    print(f"[dev {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main(args=None):
    args = sys.argv[1:] if args is None else args
    log(f"Watching {PACKAGE_DIR} - save a file to restart, Ctrl+C to stop.")
    files = snapshot()
    proc = start_app(args)
    waiting_for_fix = False
    try:
        while True:
            time.sleep(POLL_SECONDS)

            if proc is not None and proc.poll() is not None:
                if proc.returncode == 0:
                    log("App window closed - leaving dev mode.")
                    return 0
                log(f"App exited with code {proc.returncode}. Fix the error above and save.")
                proc = None
                waiting_for_fix = True

            current = snapshot()
            if current == files:
                continue
            time.sleep(SETTLE_SECONDS)
            current = snapshot()
            changed = changed_files(files, current)
            files = current
            names = ", ".join(str(p.relative_to(PACKAGE_DIR.parent)) for p in changed)
            log(f"Changed: {names} - {'starting' if waiting_for_fix else 'restarting'} app")
            stop_app(proc)
            proc = start_app(args)
            waiting_for_fix = False
    except KeyboardInterrupt:
        log("Stopping.")
        return 0
    finally:
        stop_app(proc)


if __name__ == "__main__":
    sys.exit(main())
