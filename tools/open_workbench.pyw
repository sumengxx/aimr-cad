"""Compatibility entry for existing Windows shortcuts. Share the desktop startup policy."""
import ctypes
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desktop_shell  # noqa: E402


if __name__ == "__main__":
    desktop_shell.ensure_stdio_for_gui()
    try:
        raise SystemExit(desktop_shell.main())
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, str(exc), desktop_shell.WINDOW_TITLE, 0x10)
        raise SystemExit(1)
