# -*- coding: utf-8 -*-
"""加载 SolidWorks 常量类型库（与 bridge.sw_session 的 makepy 方式一致）。"""

import importlib.util
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GEN_PY_DIR = PROJECT_ROOT / "gen_py"
CONST_MARKER = "4687F359-55D0-4CD3-B6CF-2EB42C11F989x0x32x0.py"

_CONST = None


def constants():
    """返回 constants 实例（swDocDRAWING、纸幅、视图类型等）。"""
    global _CONST
    if _CONST is not None:
        return _CONST
    import win32com
    win32com.__gen_path__ = str(GEN_PY_DIR)
    name = "sw_typelib_constants_drawing"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, GEN_PY_DIR / CONST_MARKER)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    _CONST = sys.modules[name].constants()
    return _CONST
