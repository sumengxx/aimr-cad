# -*- coding: utf-8 -*-
"""Late-binding bridge to the active `run_web` facade module.

Allows modular FastAPI routers under `src/api/` to read live runtime state and shared
helpers (`PROJECT_ROOT`, `_TASKS`, `_AI_SETTINGS`, `_require_local_origin`,
`_resolve_ai_config`, `_resolve_safe_output_step`, etc.) while keeping 100%
compatibility with `unittest.mock.patch.object(run_web, ...)` and zero circular imports.
"""

from __future__ import annotations

import importlib
import sys
from types import ModuleType


def rw() -> ModuleType:
    """Return the active `run_web` module (supporting both `run_web` and `__main__` boot)."""
    mod = sys.modules.get("run_web")
    if mod is not None:
        return mod
    main_mod = sys.modules.get("__main__")
    if main_mod is not None and hasattr(main_mod, "PROJECT_ROOT") and hasattr(main_mod, "app"):
        return main_mod
    return importlib.import_module("run_web")
