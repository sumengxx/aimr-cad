# -*- coding: utf-8 -*-
"""国标速查表的兼容入口（阶段 4 起唯一真源是 src/validation/gb_data.py）。

保留旧函数名与“未知 fit 默认中等装配”的宽松语义，供既有测试/脚本使用。
"""

try:                                    # sys.path 指向 src/
    from validation.gb_data import (
        FIT_NAMES,
        FIT_INDEX,
        GB5277_CLEARANCE as GB_T_5277_CLEARANCE_HOLE,
        GB6403_4_RADII as GB_T_6403_4_RADII,
    )
except ImportError:                     # 从项目根 import src.core...
    from src.validation.gb_data import (
        FIT_NAMES,
        FIT_INDEX,
        GB5277_CLEARANCE as GB_T_5277_CLEARANCE_HOLE,
        GB6403_4_RADII as GB_T_6403_4_RADII,
    )


def clearance_diameter(spec: str, fit: str = "medium"):
    """按 GB/T 5277 查通孔直径。返回 (直径mm, 备注)；规格不存在返回 (None, None)。"""
    row = GB_T_5277_CLEARANCE_HOLE.get(str(spec).upper())
    if row is None:
        return None, None
    idx = FIT_INDEX.get(str(fit).lower(), 1)      # 旧行为：未知 fit 默认中等装配
    name = FIT_NAMES.get(str(fit).lower(), FIT_NAMES["medium"])
    note = f"GB/T 5277 {spec} 通孔（{name}）Ø{row[idx]:g}"
    return row[idx], note


def nearest_standard_radius(r_mm: float):
    """按 GB/T 6403.4 找最接近的推荐圆角值。返回 (推荐值mm, 是否精确匹配)。"""
    best = min(GB_T_6403_4_RADII, key=lambda x: abs(x - float(r_mm)))
    return best, abs(best - float(r_mm)) < 1e-9
