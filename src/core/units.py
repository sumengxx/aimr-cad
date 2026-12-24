# -*- coding: utf-8 -*-
"""单位换算 —— 全系统唯一换算点。

规范（来自《阶段0-环境连通结论.md》）：
- 用户态/JSON 指令一律毫米(mm)；
- SolidWorks API 草图与特征尺寸一律米(m)；
- 禁止在业务代码里散落 /1000，统一走本模块。
"""

MM_PER_M = 1000.0


def mm_to_m(v: float) -> float:
    """毫米 → 米（API 入参方向）"""
    return float(v) / MM_PER_M


def m_to_mm(v: float) -> float:
    """米 → 毫米（回读展示方向）"""
    return float(v) * MM_PER_M


def dims_m_from_box(box6) -> tuple:
    """由 GetPartBox 的 6 值 (xmin,ymin,zmin,xmax,ymax,zmax) 计算绝对尺寸(m)。"""
    if box6 is None or len(box6) != 6:
        raise ValueError(f"包围盒数据异常: {box6!r}")
    return (
        abs(float(box6[3]) - float(box6[0])),
        abs(float(box6[4]) - float(box6[1])),
        abs(float(box6[5]) - float(box6[2])),
    )
