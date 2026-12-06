"""Double-click to start OpenSees GUI without a console window (Windows: .pyw files
open with pythonw)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from opensees_gui.gui.app import main  # noqa: E402

sys.exit(main())
