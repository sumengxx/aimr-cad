# -*- coding: utf-8 -*-
"""图纸幅面、模板路径与比例计算（纯数据，不依赖 COM）。"""

from __future__ import annotations

import os
from pathlib import Path

try:
    from bridge import sw_compat
except ImportError:
    from src.bridge import sw_compat

# 默认 GB 模板目录；换 SolidWorks 版本/安装位置时用 AIMR_SW_TEMPLATE_DIR 覆盖
_DISCOVERED_DIRS = sw_compat.discover_template_dirs()
TEMPLATE_DIR = Path(os.environ.get(
    "AIMR_SW_TEMPLATE_DIR",
    str(_DISCOVERED_DIRS[0]) if _DISCOVERED_DIRS else r"C:\ProgramData\SolidWorks\SOLIDWORKS 2024\templates"))

# paper -> (drwdot, 纸幅常量, 宽 m, 高 m, 标题栏占位高度 m)
PAPERS = {
    "A4": (TEMPLATE_DIR / "gb_a4.drwdot", 6, 0.297, 0.210),
    "A3": (TEMPLATE_DIR / "gb_a3.drwdot", 8, 0.420, 0.297),
}

# 优先使用的标准比例（缩小）
STANDARD_SCALES = [(1, 1), (1, 2), (1, 5), (1, 10), (1, 20), (1, 50), (1, 100),
                   (2, 1), (5, 1)]


def template_for(paper: str = "A4"):
    p = str(paper or "A4").upper()
    if p not in PAPERS:
        raise ValueError(f"不支持的图幅 {paper!r}，只支持 A4/A3")
    path, const, w, h = PAPERS[p]
    if not path.is_file():
        fallback = sw_compat.discover_drawing_template(p)
        if fallback is not None and fallback.is_file():
            path = fallback
        else:
            raise FileNotFoundError(f"GB/ISO 图纸模板不存在: {path}")
    return path, const, w, h


def scale_text(num: float, den: float) -> str:
    def fmt(v):
        return f"{v:g}"
    return f"{fmt(num)}:{fmt(den)}"


def choose_scale(part_dims_mm, paper: str = "A4"):
    """按零件包围盒选一个标准缩小比例。

    三视图大致占 (长+高) × (宽+高)；A4 可画区域约 270×140 mm，
    再给标题栏和间距留余量。返回 (num, den)。
    """
    L, W, H = [float(x) for x in (part_dims_mm or (100, 60, 10))[:3]]
    _, _, pw, ph = template_for(paper)
    avail_w = (pw - 0.045) * 1000.0          # 左右留边
    avail_h = (ph - 0.075) * 1000.0          # 上边 + 标题栏
    need_w = L + H + 20.0
    need_h = W + H + 20.0
    for num, den in STANDARD_SCALES:
        if need_w * num / den <= avail_w and need_h * num / den <= avail_h:
            return num, den
    return 1, 100
