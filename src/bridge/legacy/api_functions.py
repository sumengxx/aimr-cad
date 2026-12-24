# -*- coding: utf-8 -*-
"""SolidWorks API 原子函数库 —— 每个函数只做一件事，尺寸入参一律毫米(mm)。

签名依据：gen_py/83A33D31-...x0x32x0.py（本机 sldworks.tlb 生成，2026-10-19）：
- IFeatureManager.FeatureExtrusion2：23 参，返回 IFeature
- IFeatureManager.FeatureCut4：27 参，返回 IFeature
- IFeatureManager.FeatureFillet：7 参 (Options,R1,Ftyp,OverflowType,Radii,SetBackDistances,PointRadiusArray)
- IModelDocExtension.SelectByID2：9 参
- IPartDoc.GetPartBox(NoConversion)：True=米，False=文档单位(本机 GB 模板为 mm)
- ISketchManager.CreateCornerRectangle / CreateCircleByRadius / InsertSketch
"""

from core.units import (mm_to_m as mm2m, m_to_mm as m2mm,
                        dims_m_from_box as box_dims_mm)
from bridge.sw_session import cast


class SWAPIError(Exception):
    """API 原子操作失败。"""


# ---------------------------------------------------------------- 基础句柄

def feature_manager(model):
    return cast(model.FeatureManager, "IFeatureManager")


def extension(model):
    return cast(model.Extension, "IModelDocExtension")


def sketch_manager(model):
    return cast(model.SketchManager, "ISketchManager")


def part_doc(model):
    return cast(model, "IPartDoc")


def rebuild(model):
    try:
        model.EditRebuild3()
    except Exception:
        pass


def clear_selection(model):
    try:
        model.ClearSelection2(True)
    except Exception:
        pass


# ---------------------------------------------------------------- 基准面

PLANE_ORDER = {"front": 0, "top": 1, "right": 2}
PLANE_CN = {"front": "前视基准面", "top": "上视基准面", "right": "右视基准面"}


def list_plane_names(model):
    """按创建顺序返回基准面名（顺序固定 front/top/right，与语言无关）。"""
    names = []
    feat = cast(model.FirstFeature(), "IFeature")
    while feat is not None:
        try:
            if feat.GetTypeName2() == "RefPlane":
                names.append(feat.Name)
        except Exception:
            pass
        feat = cast(feat.GetNextFeature(), "IFeature")
    return names


def select_plane(model, which: str) -> str:
    """按语义 ID 选择基准面（中英文系统自适应），返回实际名称。"""
    names = list_plane_names(model)
    idx = PLANE_ORDER.get(which)
    if idx is None:
        raise SWAPIError(f"未知基准面标识: {which}（应为 front/top/right）")
    if idx >= len(names):
        raise SWAPIError(f"模型基准面数量不足，无法选择 {which}")
    clear_selection(model)
    ext = extension(model)
    ok = ext.SelectByID2(names[idx], "PLANE", 0, 0, 0, False, 0, None, 0)
    if not ok:
        raise SWAPIError(f"选择基准面失败: {names[idx]}")
    return names[idx]


# ---------------------------------------------------------------- 草图

def begin_sketch(model):
    """在已选中的基准面上进入草图。"""
    sk = sketch_manager(model)
    sk.InsertSketch(True)
    return sk


def end_sketch(model):
    """退出草图（退出后草图为当前选中项，可直接用于特征）。"""
    sk = sketch_manager(model)
    sk.InsertSketch(True)


def sketch_rectangle(model, x1, y1, x2, y2):
    """画矩形（角点，mm，草图平面内 z 忽略）。"""
    sk = sketch_manager(model)
    sk.CreateCornerRectangle(mm2m(x1), mm2m(y1), 0.0, mm2m(x2), mm2m(y2), 0.0)


def sketch_circles(model, circles):
    """画一组圆。circles = [(cx, cy, r_mm), ...]（mm）。"""
    sk = sketch_manager(model)
    for cx, cy, r in circles:
        sk.CreateCircleByRadius(mm2m(cx), mm2m(cy), 0.0, mm2m(r))


# ---------------------------------------------------------------- 特征

def boss_extrude(model, depth_mm):
    """拉伸凸台（当前选中草图 → 单向盲拉伸 depth 毫米）。返回 IFeature。"""
    fm = feature_manager(model)
    feat = fm.FeatureExtrusion2(
        True, False, False, 0, 0,          # Sd 单向 / Flip / Dir
        mm2m(depth_mm), 0.0,               # D1 深度(m) / D2（拔模未启用）
        False, False, False, False,        # Dchk1/Dchk2 拔模开关 / Ddir1/Ddir2
        0.0, 0.0,                          # Dang1/Dang2 拔模角
        False, False, False, False,        # OffsetReverse1/2, TranslateSurface1/2
        True, True, True,                  # Merge / UseFeatScope / UseAutoSelect
        0, 0.0, False,                     # T0 起始条件=草图基准面 / StartOffset / FlipStartOffset
    )
    if feat is None:
        # 方向兜底：反向再试一次
        feat = fm.FeatureExtrusion2(
            True, False, True, 0, 0,
            mm2m(depth_mm), 0.0,
            False, False, False, False, 0.0, 0.0,
            False, False, False, False,
            True, True, True, 0, 0.0, False)
    if feat is None:
        raise SWAPIError("拉伸凸台失败（FeatureExtrusion2 返回空）")
    rebuild(model)
    return feat


_CUT_ATTEMPTS = (
    # (Sd, T1, T2, Flip)：优先双向完全贯穿，消除拉伸方向歧义
    dict(Sd=False, T1=1, T2=1, Flip=False),   # 双向完全贯穿
    dict(Sd=True, T1=1, T2=0, Flip=False),    # 单向完全贯穿（默认方向）
    dict(Sd=True, T1=1, T2=0, Flip=True),     # 单向完全贯穿（反向）
)


def cut_active_sketch(model, through=True, depth_mm=None):
    """切除当前选中草图。through=True 完全贯穿（自动尝试双向/正/反向）。"""
    fm = feature_manager(model)
    if through:
        attempts = _CUT_ATTEMPTS
    else:
        attempts = (dict(Sd=False, T1=0, T2=0, Flip=False, depth=depth_mm),)
    last = None
    for kw in attempts:
        sd, t1, t2 = kw["Sd"], kw["T1"], kw["T2"]
        depth = mm2m(kw.get("depth") or 0.0)
        try:
            feat = fm.FeatureCut4(
                sd, kw["Flip"], False,      # Sd / Flip / Dir
                t1, t2, depth, 0.0,         # T1/T2 端条件 / D1/D2 深度
                False, False, False, False, 0.0, 0.0,   # Dchk1/2, Ddir1/2, Dang1/2
                False, False, False, False,             # OffsetReverse1/2, TranslateSurface1/2
                False,                                  # NormalCut
                True, True, False, False, False,        # UseFeatScope/UseAutoSelect/Assembly*2/Propagate
                0, 0.0, False, False,                   # T0, StartOffset, FlipStartOffset, OptimizeGeometry
            )
        except Exception as exc:  # 参数组合可能被拒绝
            last = exc
            feat = None
        if feat is not None:
            rebuild(model)
            return feat
    raise SWAPIError(f"切除失败（已尝试 {len(attempts)} 种方向组合）: {last}")


def find_vertical_edges(model, depth_mm, corners_xy_mm=None, tol_mm=0.01):
    """几何式筛选竖直直线边（不依赖坐标拾取，免疫原点遮挡）。

    - depth_mm：竖直边长度（板厚），用于筛除其它直线边；
    - corners_xy_mm：可选 [(x,y),...]，若提供则只返回端点匹配这些角点的边。
    返回 IEdge 列表。
    """
    part = part_doc(model)
    bodies = part.GetBodies2(0, False)
    if not bodies:
        raise SWAPIError("未找到实体")
    body = cast(bodies[0], "IBody2")
    edges = body.GetEdges() or ()
    depth_m = mm2m(depth_mm)
    tol = mm2m(tol_mm)
    targets = [(float(x), float(y)) for x, y in corners_xy_mm] if corners_xy_mm else None

    found = []
    for e in edges:
        try:
            edge = cast(e, "IEdge")
            curve = cast(edge.GetCurve(), "ICurve")
            if not curve.IsLine():
                continue
            p1 = cast(edge.GetStartVertex(), "IVertex").GetPoint()
            p2 = cast(edge.GetEndVertex(), "IVertex").GetPoint()
            dx, dy = abs(p1[0] - p2[0]), abs(p1[1] - p2[1])
            dz = abs(p1[2] - p2[2])
            if dx > tol or dy > tol or abs(dz - depth_m) > tol:
                continue  # 非竖直或长度不符（孔圆角边等）
            if targets is not None:
                hit = None
                for (cx, cy) in targets:
                    if (abs(p1[0] - mm2m(cx)) <= tol and abs(p1[1] - mm2m(cy)) <= tol
                            and abs(p2[0] - mm2m(cx)) <= tol and abs(p2[1] - mm2m(cy)) <= tol):
                        hit = (cx, cy)
                        break
                if hit is None:
                    continue
                targets.remove(hit)
            found.append(edge)
        except Exception:
            continue
    return found


def fillet_vertical_edges(model, corners_xy_mm, depth_mm, radius_mm):
    """对底板四条竖直棱边倒圆角（几何式选择，实测稳定）。

    实测定案（diag_fillet_v3）:
    - 坐标拾取 SelectByID2 在原点角 (0,0) 失效（任何 z 高度都选不中）；
    - 改用 IBody2.GetEdges → ICurve.IsLine → IVertex.GetPoint 筛选，
      再 cast IEntity.Select4 选中；
    - IFeatureManager.FeatureFillet 的 Radii 数组长度必须等于选中实体数。
    """
    if not corners_xy_mm:
        raise SWAPIError("圆角角点列表为空")
    clear_selection(model)
    edges = find_vertical_edges(model, depth_mm, corners_xy_mm)
    if len(edges) != len(corners_xy_mm):
        raise SWAPIError(
            f"竖直边匹配不完整: 期望 {len(corners_xy_mm)} 条，实际匹配 {len(edges)} 条")
    for i, edge in enumerate(edges):
        ok = cast(edge, "IEntity").Select4(i > 0, None)
        if not ok:
            raise SWAPIError(f"Select4 选中第 {i + 1} 条边失败")
    fm = feature_manager(model)
    rm = mm2m(radius_mm)
    feat = fm.FeatureFillet(0, rm, 0, 0, (rm,) * len(edges), (), ())
    if not feat:
        raise SWAPIError(f"倒圆角失败 R{radius_mm}mm")
    rebuild(model)
    return feat


# ---------------------------------------------------------------- 查询

def feature_tree(model):
    """返回 [(名称, 类型)]（按特征树顺序）。"""
    tree = []
    feat = cast(model.FirstFeature(), "IFeature")
    while feat is not None:
        try:
            tree.append((feat.Name, feat.GetTypeName2()))
        except Exception:
            pass
        feat = cast(feat.GetNextFeature(), "IFeature")
    return tree


def bbox_mm(model):
    """包围盒 (长, 宽, 高)，毫米。GetPartBox(True)=NoConversion → 米。"""
    part = part_doc(model)
    box = part.GetPartBox(True)
    return box_dims_mm(box)


def save(model, path):
    """另存 sldprt（Errors/Warnings 由生成代码按 long* 封送，直接传 int）。"""
    from pathlib import Path as _P
    _P(path).parent.mkdir(parents=True, exist_ok=True)
    res = model.SaveAs4(str(path), 0, 1, 0, 0)
    if isinstance(res, tuple):
        return bool(res[0]) if res[0] is not None else True
    if res is None:
        return True
    return bool(res)
