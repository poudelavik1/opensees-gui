"""Run a generated script with OpenSeesPy in a separate Python process."""

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .core.subproc import no_window, python_executable


@dataclass
class RunResult:
    ok: bool
    stdout: str
    stderr: str
    results: Optional[dict]


def run_script(script_path, timeout: float = 600) -> RunResult:
    # Absolute, because Python runs inside the script's folder (a relative path
    # like examples/model.py would then point to examples/examples/model.py).
    script_path = Path(script_path).resolve()
    results_path = script_path.with_name(script_path.stem + "_results.json")
    if results_path.exists():
        results_path.unlink()
    proc = subprocess.run(
        [python_executable(), str(script_path)],
        cwd=script_path.parent, capture_output=True, text=True, timeout=timeout,
        **no_window(),
    )
    results = None
    if results_path.exists():
        results = json.loads(results_path.read_text())
    ok = proc.returncode == 0 and bool(results and results.get("ok"))
    return RunResult(ok, proc.stdout, proc.stderr, results)
