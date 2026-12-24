# -*- coding: utf-8 -*-
"""国标数据表的兼容入口（阶段 4 起唯一真源是 src/validation/gb_data.py）。

保留这个模块是为了不破坏 RAG ingest 与已有测试的导入路径：
    from core.gb_data import CLEARANCE_HOLE, FIT_CN, RECOMMENDED_RADII
真正的数值与查表逻辑全部在 validation.gb_data，这里只做视图与旧接口适配。
"""

try:                                    # 运行方式：sys.path 指向 src/
    from validation.gb_data import (
        FIT_INDEX,
        GB5277_CLEARANCE as CLEARANCE_HOLE,
        GB6403_4_RADII as RECOMMENDED_RADII,
        clearance_hole_diameter as _clearance,
        is_valid_fillet_radius,
    )
except ImportError:                     # 运行方式：从项目根 import src.core...
    from src.validation.gb_data import (
        FIT_INDEX,
        GB5277_CLEARANCE as CLEARANCE_HOLE,
        GB6403_4_RADII as RECOMMENDED_RADII,
        clearance_hole_diameter as _clearance,
        is_valid_fillet_radius,
    )

FIT_CN = {"fine": "精装配", "medium": "中等装配", "coarse": "粗装配"}


def clearance_diameter(spec: str, fit: str = "medium") -> float:
    """按 GB/T 5277 查询通孔直径。未知规格/装配抛 KeyError（旧接口语义）。"""
    d = _clearance(spec, fit)
    if d is None:
        if str(spec).upper().strip() not in CLEARANCE_HOLE:
            raise KeyError(f"{spec} 不在 GB/T 5277 通孔对照表中")
        raise KeyError(f"装配形式 {fit} 应为 fine/medium/coarse")
    return d


def is_recommended_radius(r: float, tol: float = 1e-6) -> bool:
    """半径是否属于 GB/T 6403.4 表 1 系列（不推荐不禁止，仅告警）。"""
    return is_valid_fillet_radius(r)
