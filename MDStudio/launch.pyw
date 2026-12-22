"""GUI launcher: diagnostics survive even when no console is attached."""
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
if sys.platform == "win32":
    import ctypes
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MDStudio.Desktop")
original_stdout, original_stderr = sys.stdout, sys.stderr
with (ROOT / "MDStudio-launch.log").open("a", encoding="utf-8", buffering=1) as log:
    sys.stdout = sys.stderr = log
    try:
        from app import main
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            application = QApplication.instance() or QApplication(sys.argv)
            QMessageBox.critical(None, "MDStudio", "Launching failed. See MDStudio-launch.log in the program folder.")
        except Exception:
            traceback.print_exc()
        sys.exit(1)
    finally:
        sys.stdout, sys.stderr = original_stdout, original_stderr
