# -*- coding: utf-8 -*-
"""Windows 控制台编码兜底。

项目日志里有 `Ø`、`×`、中文步骤名；Windows 默认控制台代码页是 GBK，
直接 `print` 会抛 `UnicodeEncodeError`（2026-10-21 在 test_build_v2_smoke
上复现）。入口脚本启动时调用一次 `setup_console()`，把 stdout/stderr
切到 UTF-8 + replace，保证建模日志不会因为一个字符中断整次构建。
"""

import sys


def setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
