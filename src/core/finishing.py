# -*- coding: utf-8 -*-
"""建模收尾圆角（native 脚本共用）。

为什么单独抽出来
----------------
2026-10-22 泵体脚本又出现了"圆角是折线/没有圆角"的老问题：新脚本为了
控制齿腔/端口，直接写了 COM 序列，圆角部分自己用**采样多边形**近似，
没有调用 `CreateArc` / `FeatureFillet`。同一个项目里换一个零件就退化成
折线，说明圆角逻辑不能靠每个脚本各写一遍。

本模块把两类**几何式选边**收尾封装起来，任何 native 建模脚本在建完主体后
直接调用即可：

- `fillet_horizontal_lines(model, z, r)`：倒某一高度上的直线边
  （凸台/筋/法兰的顶面、底面轮廓）；
- `fillet_all_vertical(model, depth, r)`：倒指定长度（板厚/凸台高）的
  所有竖直直线边（法兰与耳凸台的交线、方形凸台四角等）。

它们只选**直线边**，不会把圆孔口沿、齿腔圆弧误选进来；选边全部走
`find_edges_at_z` / `find_vertical_edges` 的几何筛选，不用 SelectByID2。
"""
from __future__ import annotations

import math

try:                                    # sys.path 指向 src/
    from core import api_functions as api
except ImportError:                     # 从项目根 import src...
    from src.core import api_functions as api


def fillet_horizontal_lines(model, z_mm: float, radius_mm: float,
                            min_length_mm: float = 5.0, *, required=False) -> int:
    """把 z 高度上的直线边倒 R；必做特征匹配为空时抛错。

    find_edges_at_z 返回 (edge, kind, params_mm)，显式解包，不依赖
    COM cast 对元组的兼容处理；读取/接口错误不得被当作“没有边”。
    """
    edges = []
    for edge, kind, params_mm in api.find_edges_at_z(model, float(z_mm)):
        if kind != "line":
            continue
        p1, p2 = params_mm
        length = math.dist(p1, p2)
        if not math.isfinite(length):
            raise RuntimeError("圆角候选边长度读取无效")
        if length >= float(min_length_mm):
            edges.append(edge)
    if not edges:
        if required:
            raise RuntimeError(f"必做圆角 R{radius_mm:g} 在 z={z_mm:g} 没有匹配的直线边")
        return 0
    api.fillet_edges(model, edges, float(radius_mm))
    return len(edges)


def _fillet_edges(model, edges, radius_mm: float) -> int:
    if not edges:
        return 0
    api.fillet_edges(model, edges, float(radius_mm))
    return len(edges)


def fillet_all_vertical(model, depth_mm: float, radius_mm: float, *, required=False) -> int:
    """把长度为 depth 的所有竖直直线边倒 R；返回边数。

    长度筛选很关键：它只命中板厚/凸台高对应的竖直棱，不会把孔口或
    短筋的边带进来。半径超过局部几何时 FeatureFillet 会失败，调用方
    自行 try/except 或降级。
    """
    api.clear_selection(model)
    edges = api.find_vertical_edges(model, float(depth_mm), None)
    if required and not edges:
        raise RuntimeError(f"必做竖直边圆角 R{radius_mm:g} 没有匹配的边")
    return _fillet_edges(model, edges, radius_mm)


def fillet_vertical_at_corners(model, corners_xy_mm, depth_mm: float,
                               radius_mm: float) -> int:
    """只倒给定角点处的竖直边（筋与耳凸台的相交竖棱等）。

    `corners_xy_mm` 允许只命中一部分：例如 6mm 筋与 Ø20 圆柱相交，
    真实交线在 (57, 50.46) 而不是筋的顶点 (57,51)。
    """
    api.clear_selection(model)
    edges = api.find_vertical_edges(
        model, float(depth_mm), [(float(x), float(y))
                                for x, y in corners_xy_mm])
    return _fillet_edges(model, edges, radius_mm)


def fillet_with_fallback(model, depth_mm: float, radii) -> tuple:
    """按半径从大到小尝试，返回 (成功半径, 边数)；全部失败抛最后一个异常。"""
    last = None
    for r in radii:
        try:
            n = fillet_all_vertical(model, depth_mm, r)
            if n:
                return (r, n)
        except Exception as exc:        # noqa: BLE001
            last = exc
    if last is not None:
        raise last
    return (None, 0)

