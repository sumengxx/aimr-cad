# -*- coding: utf-8 -*-
"""No-console Windows GUI launcher for AI Modeling Robot Desktop Shell (v4.0-M3)."""

from __future__ import annotations

import ctypes
from pathlib import Path
import sys
import traceback

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import desktop_shell  # noqa: E402


if __name__ == "__main__":
    desktop_shell.ensure_stdio_for_gui()
    try:
        raise SystemExit(desktop_shell.main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        detail = f"机设 AI 桌面工作台启动失败：\n{exc}\n\n{traceback.format_exc(limit=4)}"
        try:
            ctypes.windll.user32.MessageBoxW(None, detail, desktop_shell.WINDOW_TITLE, 0x10)
        except Exception:
            print(detail, file=sys.stderr)
        raise SystemExit(1)
