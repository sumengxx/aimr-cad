# -*- coding: utf-8 -*-
"""SolidWorks API 原子函数库。

约定：
- 所有尺寸入参一律毫米(mm)，函数内部经 core.units 换算为米(m)；
- 所有 SW 对象经 bridge.sw_session.cast 强类型化；
- 每个函数只做一件事，可被 builder 按 JSON 指令顺序调用。
"""

from bridge.sw_session import cast
from bridge import sw_compat
from contextlib import contextmanager
import math
from core import references as refmod
from core import profile_geometry as paths
from core.units import mm_to_m, dims_m_from_box

PLANE_PREFERENCE = {k: list(v) for k, v in sw_compat.PLANE_ALIASES.items()}


def _planes(model):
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


def select_plane(model, which: str = "front") -> str:
    """选择基准面（中英文及多语言自适应；SW 2020–2025 新建时 Front/Top/Right 顺序固定）。"""
    planes = _planes(model)
    if not planes:
        raise RuntimeError("模型中没有任何基准面（RefPlane）")
    target = sw_compat.resolve_plane_name(planes, which)
    ext = cast(model.Extension, "IModelDocExtension")
    if not ext.SelectByID2(target, "PLANE", 0, 0, 0, False, 0, None, 0):
        raise RuntimeError(f"选择基准面失败: {target}")
    return target


def _flatten(x):
    if isinstance(x, (tuple, list)):
        for y in x:
            yield from _flatten(y)
    elif x is not None:
        yield x


def _add_sketch_dimensions(model, profile: dict, holes: list) -> dict:
    """给刚画好的草图补驱动尺寸（矩形宽高 + 每种孔径一个直径）。

    阶段 5 需要这些尺寸，图纸里 `InsertModelAnnotations3` 才有东西可导入。
    失败只记 warning，不阻断建模。
    """
    out = {"dims_added": 0, "warnings": []}
    try:
        sketch = cast(model.GetActiveSketch2(), "ISketch")
        if sketch is None:
            out["warnings"].append("补草图尺寸失败：没有活动草图")
            return out
        segs = list(_flatten(sketch.GetSketchSegments() or []))
        lines, arcs = [], []
        for s in segs:
            try:
                seg = cast(s, "ISketchSegment")
                typ = seg.GetType()
                if typ == 0:                         # swSketchLINE
                    ln = cast(seg, "ISketchLine")
                    p1 = ln.GetStartPoint()
                    p2 = ln.GetEndPoint()
                    lines.append((seg, ln, p1, p2))
                elif typ == 1:                       # swSketchARC
                    arcs.append((seg, cast(seg, "ISketchArc")))
            except Exception as exc:
                if len(out["warnings"]) < 3:
                    out["warnings"].append(
                        f"草图段类型/几何读取失败: {type(exc).__name__}: {exc}")
                continue
        if not lines and not arcs:
            out["warnings"].append(
                f"草图段读取为空（segments={len(segs)}，lines={len(lines)}，arcs={len(arcs)}）")

        def add(sel, x, y):
            model.ClearSelection2(True)
            for i, seg in enumerate(sel):
                if not seg.Select4(bool(i), None):
                    return False
            dd = model.AddDimension2(float(x), float(y), 0.0)
            model.ClearSelection2(True)
            return dd is not None

        if profile["type"] == "rect" and len(lines) >= 4:
            x0, y0 = mm_to_m(profile["x"]), mm_to_m(profile["y"])
            x1, y1 = mm_to_m(profile["x"] + profile["w"]), mm_to_m(profile["y"] + profile["h"])
            left = [s for s, ln, p1, p2 in lines
                    if abs(p1[0] - x0) < 1e-6 and abs(p2[0] - x0) < 1e-6]
            right = [s for s, ln, p1, p2 in lines
                     if abs(p1[0] - x1) < 1e-6 and abs(p2[0] - x1) < 1e-6]
            bottom = [s for s, ln, p1, p2 in lines
                      if abs(p1[1] - y0) < 1e-6 and abs(p2[1] - y0) < 1e-6]
            top = [s for s, ln, p1, p2 in lines
                   if abs(p1[1] - y1) < 1e-6 and abs(p2[1] - y1) < 1e-6]
            if left and right and add([left[0], right[0]], (x0 + x1) / 2, y0 - 0.01):
                out["dims_added"] += 1
            else:
                out["warnings"].append("矩形宽度尺寸未加上")
            if bottom and top and add([bottom[0], top[0]], x0 - 0.01, (y0 + y1) / 2):
                out["dims_added"] += 1
            else:
                out["warnings"].append("矩形高度尺寸未加上")

        # 每种唯一孔径加一个直径尺寸
        seen_radius = set()
        for seg, arc in arcs:
            try:
                if not arc.IsCircle():
                    continue
                r = float(arc.GetRadius())
                key = round(r, 6)
                if key in seen_radius:
                    continue
                seen_radius.add(key)
                c = arc.GetCenterPoint()
                if add([seg], c[0] + r + 0.01, c[1]):
                    out["dims_added"] += 1
                else:
                    out["warnings"].append(f"Ø{2 * r * 1000:g} 直径尺寸未加上")
            except Exception as exc:
                out["warnings"].append(f"孔径尺寸失败: {exc}")
    except Exception as exc:
        out["warnings"].append(f"补草图尺寸失败: {type(exc).__name__}: {exc}")
    return out


def sketch_profile_with_holes(model, profile: dict, holes: list, add_dimensions: bool = False):
    """在当前选中面上画轮廓草图（矩形/多边形）+ 通孔圆（同一草图，多环自动成孔）。

    画完先补驱动尺寸（关闭草图前），返回 {"dims_added", "warnings", "sketch_manager"}。
    """
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    _draw_profile(sk, profile)
    for h in holes:
        cx, cy = h["pos"]
        sk.CreateCircleByRadius(mm_to_m(cx), mm_to_m(cy), 0.0, mm_to_m(h["diameter_mm"] / 2.0))
    result = {"dims_added": 0, "warnings": [], "sketch_manager": sk}
    if add_dimensions:
        dim = _add_sketch_dimensions(model, profile, holes)
        result["dims_added"] = dim["dims_added"]
        result["warnings"].extend(dim["warnings"])
    sk.InsertSketch(True)
    return result


def boss_extrude(model, depth_mm: float):
    """拉伸凸台（单向，深度 mm）。"""
    fm = cast(model.FeatureManager, "IFeatureManager")
    feat = fm.FeatureExtrusion2(
        True, False, False, 0, 0,
        mm_to_m(depth_mm), 0.002,
        False, False, False, False, 0, 0,
        False, False, False, False,
        True, True, True, 0, 0, False,
    )
    if feat is None:
        raise RuntimeError("FeatureExtrusion2 返回空，拉伸凸台失败")
    return feat


@contextmanager
def _exact_sketch(sk):
    """Prevent UI inference from moving explicitly dimensioned geometry."""
    try:
        previous = sk.AddToDB
        sk.AddToDB = True
    except Exception as exc:
        raise RuntimeError("无法关闭草图自动推理，不能保证几何坐标") from exc
    try:
        yield
    finally:
        sk.AddToDB = previous


def _draw_path(sk, profile, mapper=None):
    """Emit actual line/arc segments. Mirror transforms reverse arc direction."""
    profile = paths.normalize_path(profile)
    mapper = mapper or (lambda u, v: (mm_to_m(u), mm_to_m(v), 0.0))
    origin, u, v = mapper(0, 0), mapper(1, 0), mapper(0, 1)
    determinant = ((u[0] - origin[0]) * (v[1] - origin[1]) -
                   (u[1] - origin[1]) * (v[0] - origin[0]))
    if abs(determinant) < 1e-15:
        raise RuntimeError("缺少有效的草圖平面變換，不能安全建立圓弧")
    with _exact_sketch(sk):
        for seg in paths.segments(profile):
            a, b = mapper(*seg["start"]), mapper(*seg["end"])
            if seg["type"] == "line":
                entity = sk.CreateLine(a[0], a[1], 0.0, b[0], b[1], 0.0)
                expected_type = 0
            else:
                center = mapper(*seg["center"])
                direction = (-1 if seg["clockwise"] else 1) * (1 if determinant > 0 else -1)
                entity = sk.CreateArc(center[0], center[1], 0.0, a[0], a[1], 0.0,
                                      b[0], b[1], 0.0, direction)
                expected_type = 1
            if entity is None or int(cast(entity, "ISketchSegment").GetType()) != expected_type:
                raise RuntimeError(f"原生 {seg['type']} 草圖段未生成或類型不符")



def _draw_profile(sk, profile: dict):
    """在当前草图里画 rect / circle / polygon / path（不关草图）。"""
    with _exact_sketch(sk):
        if profile["type"] == "path":
            _draw_path(sk, profile)
        elif profile["type"] == "circle":
            sk.CreateCircleByRadius(mm_to_m(profile["cx"]), mm_to_m(profile["cy"]),
                                    0.0, mm_to_m(profile["r"]))
        elif profile["type"] == "rect":
            sk.CreateCornerRectangle(
                mm_to_m(profile["x"]), mm_to_m(profile["y"]), 0.0,
                mm_to_m(profile["x"] + profile["w"]),
                mm_to_m(profile["y"] + profile["h"]), 0.0)
        else:
            pts = profile["points"]
            n = len(pts)
            for i in range(n):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % n]
                sk.CreateLine(mm_to_m(x1), mm_to_m(y1), 0.0,
                              mm_to_m(x2), mm_to_m(y2), 0.0)



def sketch_profile_only(model, plane: str, profile: dict):
    """在指定基准面上画一个闭合轮廓并关闭草图（v2 用）。"""
    select_plane(model, plane)
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    _draw_profile(sk, profile)
    sk.InsertSketch(True)
    return sk


def sketch_circles(model, plane: str, positions, diameter_mm: float):
    """在指定基准面上按 positions 画一组同径圆（v2 孔用）。"""
    select_plane(model, plane)
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    r = mm_to_m(float(diameter_mm) / 2.0)
    for x, y in positions:
        sk.CreateCircleByRadius(mm_to_m(x), mm_to_m(y), 0.0, r)
    sk.InsertSketch(True)
    return sk


def _closed_sketch_feature(model, is_3d, segment_count):
    feature=cast(model.FeatureByPositionReverse(0),'IFeature')
    expected='3DProfileFeature' if is_3d else 'ProfileFeature'
    if feature is None or feature.GetTypeName2()!=expected:raise RuntimeError('The new sweep sketch feature is not last in the tree')
    sketch=cast(feature.GetSpecificFeature2(),'ISketch')
    if sketch is None or bool(sketch.Is3D())!=is_3d or len(list(_flatten(sketch.GetSketchSegments() or ())))!=segment_count:
        raise RuntimeError('The new sweep sketch type/primitive count is inconsistent')
    return feature


def sweep_cut(model, plane, profile, path, name, start_offset_mm: float = 0.0):
    """Native closed datum/offset-plane profile + tangent 3D sketch path, in mm."""
    from . import sweep_geometry as sweeps
    off = float(start_offset_mm or 0.0)
    path=sweeps.normalize_path(path);sweeps.validate_start(plane,path,start_offset=off)
    clear_selection(model);sk=cast(model.SketchManager,'ISketchManager')
    sk.Insert3DSketch(True)
    active=cast(model.GetActiveSketch2(),'ISketch')
    if active is None or not active.Is3D():raise RuntimeError('3D sweep path sketch not active')
    try:
        with _exact_sketch(sk):
            for segment in sweeps.segments(path):
                coords=[mm_to_m(v) for p in (segment['start'],segment['end']) for v in p]
                if segment['type']=='line':entity=sk.CreateLine(*coords)
                else:entity=sk.Create3PointArc(*coords,*[mm_to_m(v) for v in segment['mid']])
                if entity is None or int(cast(entity,'ISketchSegment').GetType())!=(0 if segment['type']=='line' else 1):raise RuntimeError('Sweep path primitive was not created exactly')
    finally:sk.Insert3DSketch(True)
    path_feature=_closed_sketch_feature(model,True,len(path['segments']))
    set_feature_name(path_feature,name+'_path')
    if abs(off) > 1e-6:
        ref_plane = create_offset_plane(model, plane, off)
        if not cast(model.Extension, 'IModelDocExtension').SelectByID2(ref_plane, 'PLANE', 0, 0, 0, False, 0, None, 0):
            raise RuntimeError(f'Sweep cut offset plane select failed: {ref_plane}')
    else:
        select_plane(model,plane)
    sk.InsertSketch(True)
    active=cast(model.GetActiveSketch2(),'ISketch')
    if active is None or active.Is3D():raise RuntimeError('2D sweep profile sketch not active')
    try:
        _draw_profile(sk,profile)
    finally:sk.InsertSketch(True)
    count=1 if profile['type']=='circle' else 4 if profile['type']=='rect' else len(profile['segments'] if profile['type']=='path' else profile['points'])
    profile_feature=_closed_sketch_feature(model,False,count)
    set_feature_name(profile_feature,name+'_profile')
    clear_selection(model)
    if not profile_feature.Select2(False,1) or not path_feature.Select2(True,4):raise RuntimeError('Sweep profile/path selection failed')
    fm=cast(model.FeatureManager,'IFeatureManager')
    feature=fm.InsertCutSwept4(False,False,0,False,False,0,0,False,0.0,0.0,0,0,False,True,0.0,False,False,False,False)
    clear_selection(model)
    if feature is None:raise RuntimeError('Native sweep cut returned no feature')
    return feature


def extrude_profile_at(model, plane: str, profile: dict, depth_mm: float,
                       start_mm: float = 0.0, merge: bool = True,
                       draft_angle: float = 0.0):
    """在 plane 上画轮廓，用 StartOffset 起始条件拉伸（多级凸台，v2 核心）。

    StartOffset 是实测可用的多级建模方式（比 CreatePlaneAtOffset2 稳定；
    后者在本机返回 None）。depth 从 start 位置向上量。
    当 start_mm == 0 时使用 swStartSketchPlane(0)，避免 swStartOffset(0.0) 的边界退化。
    """
    import math
    sketch_profile_only(model, plane, profile)
    fm = cast(model.FeatureManager, "IFeatureManager")
    draft_rad = math.radians(float(draft_angle or 0.0))
    start_val = float(start_mm or 0.0)
    use_offset = abs(start_val) > 1e-9
    feat = fm.FeatureExtrusion3(
        True, False, False,
        0, 0,
        mm_to_m(depth_mm), 0.0,
        abs(draft_rad) > 1e-9, False,     # Dchk1: 启用拔模
        False, False,                     # Ddir1/2: 向内
        draft_rad, 0.0,                   # Dang1/2
        False, False, False, False,
        bool(merge), True, True,
        3 if use_offset else 0,           # 3=swStartOffset, 0=swStartSketchPlane
        mm_to_m(abs(start_val)) if use_offset else 0.0,
        bool(start_val < 0) if use_offset else False,
    )
    if feat is None:
        raise RuntimeError(
            f"StartOffset 拉伸失败（plane={plane}, start={start_val:g}, depth={depth_mm:g}, merge={bool(merge)}）："
            "常见原因为合并拉伸与先前切除槽壁形成零厚度相切接触、或 start_offset 处悬空未与已有实体接触。"
            "请先把所有增材拉伸建完后再做切除，并核查起步截面是否与下层实体有有效接触面积。"
        )
    return feat


def _profile_center(profile: dict):
    if profile["type"] == "path":
        x0, y0, x1, y1 = paths.path_bounds(profile)
        return (x0 + x1) / 2, (y0 + y1) / 2
    if profile["type"] == "circle":
        return float(profile["cx"]), float(profile["cy"])
    if profile["type"] == "rect":
        return profile["x"] + profile["w"] / 2.0, profile["y"] + profile["h"] / 2.0
    xs = [float(p[0]) for p in profile["points"]]
    ys = [float(p[1]) for p in profile["points"]]
    return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0


def select_face_at_z(model, x_mm: float, y_mm: float, z_mm: float) -> bool:
    """选中 z 高度上的面；失败则回退到实体顶面。"""
    if select_face_by_point(model, mm_to_m(x_mm), mm_to_m(y_mm), mm_to_m(z_mm)):
        return True
    _, box = read_part_box_m(model)
    z_top = max(float(box[2]), float(box[5]))
    return select_face_by_point(model, mm_to_m(x_mm), mm_to_m(y_mm), z_top)


def cut_profile_at(model, plane: str, profile: dict, depth_mm: float = None,
                   start_mm: float = 0.0, draft_angle: float = 0.0,
                   reverse: bool = False):
    """在 z=start_mm 的实体面上画轮廓并切除；depth=None 为贯穿。

    注意：草图必须建在**实体面**上（建在基准面上做贯穿切，本机会返回 None）。
    找不到该高度的面时回退到顶面。
    """
    import math
    cx, cy = _profile_center(profile)
    _, box = read_part_box_m(model)
    z_top_mm = max(float(box[2]), float(box[5])) * 1000.0
    z_sel = float(start_mm) if float(start_mm or 0.0) > 0 else z_top_mm
    if not select_face_at_z(model, cx, cy, z_sel):
        raise RuntimeError(f"切除起始面选择失败（z={z_sel}）")
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    _draw_profile(sk, profile)
    sk.InsertSketch(True)
    fm = cast(model.FeatureManager, "IFeatureManager")
    through = depth_mm is None
    draft_rad = math.radians(float(draft_angle or 0.0))
    feat = fm.FeatureCut3(
        True, False, bool(reverse),
        1 if through else 0, 0,
        mm_to_m(depth_mm) if not through else 0.0, 0.002,
        abs(draft_rad) > 1e-9, False,     # Dchk1: 启用拔模
        False, False,                     # Ddir1/2
        draft_rad, 0.0,
        False, False, False, False,
        False, False, False,
        False, True, False,
        0, 0.0, False,           # 草绘面起始
    )
    if feat is None:
        raise RuntimeError(f"StartOffset 切除失败（start={start_mm}）")
    return feat


def cut_profile_from_plane(model, plane: str, profile: dict, depth_mm=None,
                           start_mm=0.0, reverse=False, draft_angle=0.0, *, inner_profiles=()):
    """Cut from an offset datum, independent of planar or curved body faces.

    front uses world (X,Y), right (Y,Z), top (X,Z). The start is a signed
    world Z/X/Y coordinate; the default cut direction is negative Z/X/Y.
    Inner closed profiles leave their material intact inside the outer profile.
    """
    if plane not in ("front", "right", "top"):
        raise ValueError("Datum cut supports front/right/top only")
    select_plane(model, plane)
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    sketch = cast(model.GetActiveSketch2(), "ISketch")
    xform = _sketch_xform(sketch)
    if xform is None:
        raise RuntimeError("Datum cut requires an exact sketch transform")
    axis = {"front": 2, "right": 0, "top": 1}[plane]
    normal = refmod.sketch_normal(xform)[axis]
    if abs(abs(normal) - 1.0) > 1e-8:
        raise RuntimeError("Unexpected datum plane normal")
    info = {"kind": {"front": "top", "right": "right", "top": "back"}[plane],
            "point": (0, 0, 0)}
    with _exact_sketch(sk):
        _draw_profile_mapped(sk, profile, xform, info)
        for inner in inner_profiles:
            _draw_profile_mapped(sk, inner, xform, info)
    sk.InsertSketch(True)
    fm = cast(model.FeatureManager, "IFeatureManager")
    draft = math.radians(float(draft_angle))
    start_val = float(start_mm or 0.0)
    use_offset = abs(start_val) > 1e-9
    feat = fm.FeatureCut3(
        True, False, bool(reverse) != (normal < 0),
        1 if depth_mm is None else 0, 0,
        0.0 if depth_mm is None else mm_to_m(depth_mm), 0.0,
        abs(draft) > 1e-9, False, False, False, draft, 0.0,
        False, False, False, False, False, False, True,
        False, True, False,
        3 if use_offset else 0,
        mm_to_m(abs(start_val)) if use_offset else 0.0,
        (start_val * normal < 0) if use_offset else False,
    )
    if feat is None:
        raise RuntimeError(
            f"Datum cut failed: {plane}, start={start_val:g}, depth={depth_mm}, reverse={bool(reverse)} "
            "（常见原因为 reverse 方向朝向实体外部未切到实体，请尝试切换 reverse 布尔值或核对 start_offset）。"
        )
    return feat


def cut_circles_at(model, plane: str, positions, diameter_mm: float,
                   depth_mm: float = None, start_mm: float = 0.0,
                   reverse: bool = False):
    """一组同径圆孔：在 z=start_mm 的实体面上画圆并切除。"""
    x0, y0 = positions[0]
    _, box = read_part_box_m(model)
    z_top_mm = max(float(box[2]), float(box[5])) * 1000.0
    z_sel = float(start_mm) if float(start_mm or 0.0) > 0 else z_top_mm
    if not select_face_at_z(model, float(x0), float(y0), z_sel):
        raise RuntimeError(f"孔起始面选择失败（z={z_sel:.1f}mm）")
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    r = mm_to_m(float(diameter_mm) / 2.0)
    for x, y in positions:
        sk.CreateCircleByRadius(mm_to_m(x), mm_to_m(y), 0.0, r)
    sk.InsertSketch(True)
    fm = cast(model.FeatureManager, "IFeatureManager")
    through = depth_mm is None
    feat = fm.FeatureCut3(
        True, False, bool(reverse),
        1 if through else 0, 0,
        mm_to_m(depth_mm) if not through else 0.0, 0.002,
        False, False, False, False, 0.0, 0.0,
        False, False, False, False,
        False, False, False,
        False, True, False,
        0, 0.0, False,
    )
    if feat is None:
        raise RuntimeError(f"孔切除失败（Ø{diameter_mm}, start={start_mm}）")
    return feat


def simple_hole2(model, point_mm, diameter_mm: float, depth_mm: float):
    """在面点上直接钻孔（FeatureManager.SimpleHole2）。

    孔圆可以跨面/实体边界 —— 侧平面孔（如阀体2 3×Φ9 法兰孔，孔圆跨 R19
    凸台边界）的草图切除会失败，SimpleHole2 点钻是 native 实测解法。
    钻孔方向自动沿选中面法向打入实体。返回特征。
    """
    if not select_face_by_point(model, mm_to_m(float(point_mm[0])),
                                mm_to_m(float(point_mm[1])),
                                mm_to_m(float(point_mm[2]))):
        raise RuntimeError(f"SimpleHole2 选面失败: {point_mm}")
    fm = cast(model.FeatureManager, "IFeatureManager")
    feat = fm.SimpleHole2(
        mm_to_m(float(diameter_mm)), True, False, False,
        0, 0,                                  # T1/T2：盲孔
        mm_to_m(float(depth_mm)), 0.0,
        False, False, False, False, 0.0, 0.0,
        False, False, False, False,
        True, True, False, False, False,
    )
    if feat is None:
        raise RuntimeError(f"SimpleHole2 返回空: {point_mm}")
    rebuild(model)
    return feat


def cut_right_hole_at(model, point_mm, diameter_mm: float, depth_mm: float = None):
    """Exact YZ sketch coordinates instead of SimpleHole2's screen pick point."""
    x, y, z = map(float, point_mm)
    _, box = read_part_box_m(model)
    bounds = [float(v)*1000 for v in box]
    info = {"target":"side_hole", "kind":"left", "point":(x,y,z),
            "normal":(-1,0,0), "bounds":(bounds[0],bounds[1],bounds[3],bounds[4]),
            "z0":bounds[2], "z1":bounds[5], "is_z_normal":False}
    return cut_circles_on_ref(model, info, [[y,z]], diameter_mm, depth_mm)


def fillet_edges(model, edges, radius_mm: float):
    """对已筛选的边集合做等半径圆角（选中边 + FeatureFillet）。返回 (feat, via)。

    首次失败后 rebuild + 重选 + 重试一次：建模中段的失败尝试可能留下
    悬挂的选择/求解状态，重建后同一条边往往就能倒上（实机验证）。
    """
    if not edges:
        raise RuntimeError("圆角边集合为空")

    def _select():
        clear_selection(model)
        for i, edge in enumerate(edges):
            if not cast(edge, "IEntity").Select4(i > 0, None):
                raise RuntimeError(f"Select4 选中第 {i + 1} 条圆角边失败")

    last = None
    for attempt in range(2):
        _select()
        fm = cast(model.FeatureManager, "IFeatureManager")
        feat = None
        try:
            feat, via = feature_fillet(fm, mm_to_m(float(radius_mm)), len(edges))
            rebuild(model)
        except Exception as exc:
            if feat is not None:
                exc.fillet_created = True
                raise
            last = exc
            rebuild(model)               # 清理失败尝试的悬挂状态
            continue
        # A non-null feature can still contain radius zero and leave geometry unchanged.
        # Once a feature exists, do not retry over its potentially changed topology.
        try:
            verify_fillet_radius(feat, radius_mm)
        except Exception as exc:
            exc.fillet_created = True
            raise
        return feat, via
    raise RuntimeError(
        f"圆角失败（含重建+重选重试, {len(edges)} 条边）: {last}")


def verify_fillet_radius(feature, radius_mm):
    """Fixed-radius operations require a finite definition readback, not just a feature."""
    data = cast(cast(feature, 'IFeature').GetDefinition(), 'ISimpleFilletFeatureData2')
    if data is None:
        raise RuntimeError('圆角定义无法读取，不能确认指定半径')
    observed = float(data.DefaultRadius)*1000
    if not math.isfinite(observed) or abs(observed-float(radius_mm)) > 1e-6:
        raise RuntimeError(f'圆角半径回读不符：要求R{radius_mm:g}，实际R{observed:g}')
    return observed


def volume_m3(model, *, accuracy=None):
    """Read m³; explicit maximum accuracy never falls back to legacy integration."""
    if accuracy is not None and (type(accuracy) is not int or accuracy != 2):
        raise ValueError('Only documented maximum mass accuracy 2 is supported')
    try:
        ext = cast(model.Extension, "IModelDocExtension")
        if accuracy == 2:
            raw = ext.GetMassProperties2(2, 0, False)
            if (not isinstance(raw, (tuple, list)) or len(raw) != 2
                    or not isinstance(raw[0], (tuple, list)) or raw[1] != 0):
                return None
            value = float(raw[0][3])
            return value if math.isfinite(value) and value > 0 else None
        mp = cast(ext.CreateMassProperty(), "IMassProperty")
        try:
            mp.UseSystemUnits = True
        except Exception:
            pass
        return float(mp.Volume)
    except Exception:
        return None


def read_part_box_m(model):
    """返回 (dims_m, raw_box)。优先用 IBody2.GetExtremePoint 取精确紧致 B-rep 包围盒，回退 GetPartBox(True)。"""
    part = cast(model, "IPartDoc")
    try:
        bodies = list(part.GetBodies2(0, True) or ())
        if bodies:
            xs, ys, zs = [], [], []
            ok_all = True
            for body in bodies:
                b = cast(body, "IBody2")
                for dx, dy, dz in ((1.0, 0.0, 0.0), (-1.0, 0.0, 0.0),
                                   (0.0, 1.0, 0.0), (0.0, -1.0, 0.0),
                                   (0.0, 0.0, 1.0), (0.0, 0.0, -1.0)):
                    res = b.GetExtremePoint(dx, dy, dz)
                    if not (isinstance(res, tuple) and len(res) == 4 and res[0]):
                        ok_all = False
                        break
                    xs.append(float(res[1]))
                    ys.append(float(res[2]))
                    zs.append(float(res[3]))
                if not ok_all:
                    break
            if ok_all and xs:
                box = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
                return dims_m_from_box(box), box
    except Exception:
        pass
    box = part.GetPartBox(True)
    return dims_m_from_box(box), box


def body_count(model):
    """实体个数；>1 通常意味着有特征没合并（悬浮/多实体）。"""
    try:
        part = cast(model, "IPartDoc")
        return len(part.GetBodies2(0, False) or ())
    except Exception:
        return None


def collect_sw_errors(model) -> dict:
    """**尽力**收集 SolidWorks 自己的报错信息；拿不到就返回空 dict，绝不抛。

    说明（实测）：`IFeatureManager.GetCreateFeatureErrors` 的返回值是错误码整数，
    它的两个 out 参数（Msgs / FeatureTypeName）在 pywin32 的生成包装里拿不到；
    `ISldWorks.GetErrorMessages` 同理。所以这里只收**拿得到的**：
    错误码、当前特征数、文档标题。真正的行动信息还是我们自己抛的 step + 消息。
    """
    info: dict = {}
    try:
        fm = cast(model.FeatureManager, "IFeatureManager")
        code = fm.GetCreateFeatureErrors()
        if code:
            info["create_feature_error_code"] = int(code)
    except Exception:                              # noqa: BLE001
        pass
    try:
        info["feature_count"] = len(feature_tree(model))
    except Exception:                              # noqa: BLE001
        pass
    try:
        info["title"] = str(model.GetTitle() or "")
    except Exception:                              # noqa: BLE001
        pass
    return info


def feature_tree(model) -> list:
    tree = []
    feat = cast(model.FirstFeature(), "IFeature")
    while feat is not None:
        try:
            tree.append(f"{feat.Name}[{feat.GetTypeName2()}]")
        except Exception:
            pass
        feat = cast(feat.GetNextFeature(), "IFeature")
    return tree


class NativeRebuildRejected(RuntimeError):
    """EditRebuild3 completed and explicitly returned false; not a COM timeout."""


def rebuild(model):
    """重建活动零件；失败必须向上层传播，不能冒充成功。"""
    try:
        result = model.EditRebuild3()
    except Exception as exc:
        raise RuntimeError(f"重建失败: {type(exc).__name__}: {exc}") from exc
    if not result:
        raise NativeRebuildRejected(f"重建失败: EditRebuild3 返回 {result!r}")
    return True


def _select_planar_face_geometrically(model, points_mm, normal=None, tol_mm=0.01,
                                      *, append: bool = False, mark: int = 0):
    """Select a real planar face whose trimmed domain contains a target point."""
    try:
        part=cast(model,"IPartDoc")
        faces=[cast(face,"IFace2") for body in (part.GetBodies2(0,False) or ())
               for face in (cast(body,"IBody2").GetFaces() or ())]
    except Exception:
        return False
    sel_data = None
    if mark:
        try:
            sm = cast(model.SelectionManager, "ISelectionMgr")
            sel_data = sm.CreateSelectData()
            sel_data.Mark = int(mark)
        except Exception:
            sel_data = None
    for point in points_mm:
        point_m=tuple(mm_to_m(float(v)) for v in point)
        for face in faces:
            try:
                n=tuple(float(v) for v in face.Normal)
                if len(n)!=3 or not all(math.isfinite(v) for v in n) or math.hypot(*n)<0.9:
                    continue
                if normal and abs(sum(a*b for a,b in zip(n,normal)))<.999:
                    continue
                closest=tuple(float(v) for v in face.GetClosestPointOn(*point_m)[:3])
                if len(closest)!=3 or not all(math.isfinite(v) for v in closest):
                    continue
                if math.dist(point_m,closest)*1000>tol_mm:
                    continue
                if not append:
                    clear_selection(model)
                ent = cast(face, "IEntity")
                if ent.Select4(bool(append), sel_data):
                    return True
            except Exception:
                continue
    return False


def select_face_by_point(model, x_m: float, y_m: float, z_m: float,
                         *, append: bool = False, mark: int = 0) -> bool:
    """按坐标选取表面（用于在实体面上建切除草图或抽壳/镜像选面）。"""
    if _select_planar_face_geometrically(model, [(x_m*1000, y_m*1000, z_m*1000)],
                                         append=append, mark=mark):
        return True
    ext = cast(model.Extension, "IModelDocExtension")
    return bool(ext.SelectByID2("", "FACE", x_m, y_m, z_m, bool(append), int(mark), None, 0))


def cut_profile_through_all(model, profile: dict, depth_mm: float | None = None):
    """在当前选中面上画轮廓并切除：depth_mm=None 完全贯穿（T1=1），否则盲切（T1=0）。"""
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    _draw_profile(sk, profile)
    sk.InsertSketch(True)
    fm = cast(model.FeatureManager, "IFeatureManager")
    feat = fm.FeatureCut3(
        True, False, False, 1 if depth_mm is None else 0, 0,   # T1: ThroughAll / Blind
        mm_to_m(depth_mm) if depth_mm else 0.0, 0.002,          # D1（盲切深度）/ D2
        False, False, False, False, 0, 0,
        False, False, False, False,
        False,                           # NormalCut
        True, True,                      # UseFeatScope, UseAutoSelect
        False, True, False,              # AssemblyFeatureScope, AutoSelectComponents, PropagateFeatureToParts
        0, 0, False,                     # T0, StartOffset, FlipStartOffset
    )
    if feat is None:
        raise RuntimeError("FeatureCut3 返回空，贯穿切除失败")
    return feat


def feature_fillet(fm, radius_m: float, n_edges: int = 1):
    """等半径圆角。**先试 `FeatureFillet`（7 参）** —— 这是本机实测能用的形式。

    签名来自 gen_py（sldworks.tlb）：
      FeatureFillet (Options,R1,Ftyp,OverflowType,Radii,SetBackDistances,PointRadiusArray)  7 参
      FeatureFillet2(Options,R1,Rho,Ftyp,OverflowType,ConicRhoType,Radii,RhoArr,
                     SetBackDistances,PointRadiusArray,PointRhoArray)                     11 参
      FeatureFillet3(... 14 参)
    ⚠ 旧版把 F3 放第一位、且 F2 传了 12 个参数（应为 11）→ 必失败。实测可用的是 F-7。
    """
    # VARIANT 数组形式（实测圆边交接可用；普通元组在此会报"内存已锁定"/返回空）
    def _vars(n):
        from win32com.client import VARIANT
        import pythoncom
        radii = [radius_m] * max(1, n)
        return [VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, radii)] + \
            [VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, []) for _ in range(6)]

    attempts = (
        # 注释和 2026-10-19 回归都要求 F-7 优先；F3 只作为回退（圆边/特殊拓扑）
        # swFeatureFilletUniformRadius=2: without this bit R1 may be ignored.
        ("F-7", lambda: fm.FeatureFillet(2, radius_m, 0, 0,
                                         (radius_m,) * max(1, n_edges), (), ())),
        ("F3-14 VARIANT", lambda: fm.FeatureFillet3(
            2, radius_m, radius_m, 0, 0, 0, 0, *_vars(n_edges))),
        ("F3-14", lambda: fm.FeatureFillet3(2, radius_m, radius_m, 0, 0, 0, 0,
                                            (), (), (), (), (), (), ())),
        ("F2-11", lambda: fm.FeatureFillet2(2, radius_m, 0, 0, 0, 0,
                                            (), (), (), (), ())),
    )
    results = []
    for label, fn in attempts:
        try:
            feat = fn()
            if feat is not None:
                return feat, label
            results.append(f"{label}:返回空")
        except Exception as exc:
            results.append(f"{label}:{type(exc).__name__}:{str(exc)[:90]}")
    # 每种尝试的具体结果都报出来，便于定位生产环境与诊断脚本的差异
    raise RuntimeError(f"FeatureFillet 各形式均失败: {'; '.join(results)}")


def clear_selection(model) -> None:
    """清空当前选择集（选边/选面前必须做，否则上一次的选择会带进来）。"""
    cast(model, "IModelDoc2").ClearSelection2(True)


def find_vertical_edges(model, depth_mm: float, corners_xy_mm=None,
                        tol_mm: float = 0.01) -> list:
    """几何式筛选竖直直线边（**不依赖坐标拾取**）。

    ⚠ 这不是可选的写法，是实测定案（见 `diag_fillet_v3`）：
    `SelectByID2("", "EDGE", x, y, z)` 在**原点角 (0,0)** 任何高度都选不中，
    换几何筛选才稳。core 版曾退回坐标拾取，导致底板 R5 圆角必失败（2026-10-19 复现）。

    - depth_mm：竖直边长度（板厚），用于排除其它直线边；
    - corners_xy_mm：可选，只返回端点匹配这些角点的边。
    """
    part = cast(model, "IPartDoc")
    bodies = part.GetBodies2(0, False)
    if not bodies:
        raise RuntimeError("未找到实体")
    body = cast(bodies[0], "IBody2")
    edges = body.GetEdges() or ()
    depth_m = mm_to_m(depth_mm)
    tol = mm_to_m(tol_mm)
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
                continue                      # 非竖直，或长度不是板厚（孔的口沿等）
            if targets is not None:
                hit = None
                for (cx, cy) in targets:
                    if (abs(p1[0] - mm_to_m(cx)) <= tol and abs(p1[1] - mm_to_m(cy)) <= tol
                            and abs(p2[0] - mm_to_m(cx)) <= tol
                            and abs(p2[1] - mm_to_m(cy)) <= tol):
                        hit = (cx, cy)
                        break
                if hit is None:
                    continue
                targets.remove(hit)
            found.append(edge)
        except Exception:
            continue
    return found


def fillet_vertical_edges(model, corner_points_mm, depth_mm: float, radius_mm: float):
    """对轮廓的竖直棱倒等半径圆角（几何式选边，见 find_vertical_edges）。

    corner_points_mm：[(x,y), ...] 轮廓顶点；depth_mm：板厚（= 竖直棱长度）。
    """
    if not corner_points_mm:
        raise RuntimeError("圆角角点列表为空")
    clear_selection(model)
    edges = find_vertical_edges(model, depth_mm, corner_points_mm)
    if len(edges) != len(corner_points_mm):
        raise RuntimeError(
            f"竖直棱匹配不完整：期望 {len(corner_points_mm)} 条，实际 {len(edges)} 条")
    for i, edge in enumerate(edges):
        if not cast(edge, "IEntity").Select4(i > 0, None):
            raise RuntimeError(f"Select4 选中第 {i + 1} 条棱失败")
    fm = cast(model.FeatureManager, "IFeatureManager")
    feat, via = feature_fillet(fm, mm_to_m(radius_mm), len(edges))
    if feat is None:
        raise RuntimeError(f"倒圆角失败 R{radius_mm}mm")
    rebuild(model)
    verify_fillet_radius(feat, radius_mm)
    return feat, via


def export_stl(model, path) -> bool:
    """导出二进制 STL（--preview 的 3D 预览链路输入，Wave 2 / B1）。成功以文件落盘为准。"""
    from pathlib import Path
    try:
        if Path(path).exists():
            return False
        clear_selection(model)
        res = model.SaveAs4(str(path), 0, 1, 0, 0)
        ok = bool(res[0]) if isinstance(res, (tuple, list)) else bool(res)
    except Exception:
        return False
    p = Path(path)
    return bool(ok and p.exists() and p.stat().st_size > 84)   # 84 = STL 文件头+数量


def export_step(model, path) -> bool:
    """导出 STEP（drawing.mode=step 的 CAD 备选链路交换格式，Wave 1 / A4）。"""
    from pathlib import Path
    try:
        if Path(path).exists():
            return False
        clear_selection(model)
        res = model.SaveAs4(str(path), 0, 1, 0, 0)
        ok = bool(res[0]) if isinstance(res, (tuple, list)) else bool(res)
    except Exception:
        return False
    p = Path(path)
    return bool(ok and p.exists() and p.stat().st_size > 0)


def boss_extrude_on_face(model, profile: dict, depth_mm: float):
    """在当前实体顶面画轮廓并拉伸凸台（多级特征，v1.1）。"""
    _, box = read_part_box_m(model)
    z_top = max(float(box[2]), float(box[5]))
    cx, cy = _profile_center(profile)
    if not select_face_by_point(model, mm_to_m(cx), mm_to_m(cy), z_top):
        raise RuntimeError("boss_extrude_on_face: 未能选中顶面")
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    _draw_profile(sk, profile)
    sk.InsertSketch(True)
    return boss_extrude(model, depth_mm)


# ====================================================================
# Schema v2 Phase B：面引用、沉孔/螺纹孔、倒角、阵列
# ====================================================================

def set_feature_name(feat, name: str) -> bool:
    """把特征树里的名字改成我们的 id（F1/H1/...），供 pattern 稳定引用。"""
    try:
        feat.Name = str(name)
        return True
    except Exception:
        return False


def _face_pick_candidates(info: dict) -> list:
    """面的候选拾取点：中心 + 若干内缩点（中心可能正好落在孔上）。"""
    u0, v0, u1, v1 = refmod.face_local_bounds(info)
    du, dv = (u1 - u0), (v1 - v0)
    uv = [
        ((u0 + u1) / 2.0, (v0 + v1) / 2.0),
        (u0 + 0.25 * du, v0 + 0.25 * dv),
        (u1 - 0.25 * du, v1 - 0.25 * dv),
        (u0 + 0.25 * du, v1 - 0.25 * dv),
        (u1 - 0.25 * du, v0 + 0.25 * dv),
    ]
    return [refmod.local_uv_to_model(info, u, v) for u, v in uv]


def select_face_by_ref(model, info: dict, *, append: bool = False, mark: int = 0) -> bool:
    """按面引用解析出的点选面；中心落在孔上时自动换点重试。

    info["pick"]（uv，可选）优先尝试 —— 供同轴逐段切除等"中心点已是空腔"的
    场景显式指定选点（如阀体2 阶梯内腔的 [0,11]）。
    """
    cands = []
    if info.get("pick") is not None:
        cands.append(refmod.local_uv_to_model(info, *info["pick"]))
    cands += _face_pick_candidates(info)
    if _select_planar_face_geometrically(model, cands, info.get("normal"),
                                         append=append, mark=mark):
        return True
    for x, y, z in cands:
        if select_face_by_point(model, mm_to_m(x), mm_to_m(y), mm_to_m(z),
                                append=append, mark=mark):
            return True
    return False


def _sketch_xform(sketch) -> tuple | None:
    """读取 ISketch.ModelToSketchXform（16 个 double）；拿不到返回 None。"""
    try:
        arr = sketch.ModelToSketchXform
        if arr is not None and len(arr) >= 12:
            return tuple(float(v) for v in arr)
    except Exception:
        pass
    return None


def _sketch_pt(xform, p_mm):
    if xform is None:
        return (mm_to_m(p_mm[0]), mm_to_m(p_mm[1]), mm_to_m(p_mm[2]))
    return refmod.apply_math_transform(xform, (mm_to_m(p_mm[0]), mm_to_m(p_mm[1]),
                                              mm_to_m(p_mm[2])))


def _ref_dbg(msg):
    import os
    if os.environ.get("AIMR_DEBUG_REFS"):
        print(f"[ref-dbg] {msg}", flush=True)


def _draw_profile_mapped(sk, profile: dict, xform, info: dict):
    """在（可能带旋转的）草图坐标系里画轮廓。

    轮廓坐标与孔位一样按**面局部 (u,v)** 解释：
    top/bottom → (x,y)；left/right → (y,z)；front/back → (x,z)。
    先转到模型坐标，再用 ModelToSketchXform 转到草图坐标。
    """
    if profile["type"] == "path":
        if xform is None:
            raise RuntimeError("無法讀取面草圖變換，不能安全建立原生圓弧輪廓")
        _draw_path(sk, profile, lambda u, v: _sketch_pt(xform, refmod.local_uv_to_model(info, u, v)))
        return
    if profile["type"] == "circle":
        model_pt = refmod.local_uv_to_model(info, profile["cx"], profile["cy"])
        cx, cy, _ = _sketch_pt(xform, model_pt)
        sk.CreateCircleByRadius(cx, cy, 0.0, mm_to_m(profile["r"]))
        return
    if profile["type"] == "rect":
        x, y, w, h = profile["x"], profile["y"], profile["w"], profile["h"]
        pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    else:
        pts = [(float(p[0]), float(p[1])) for p in profile["points"]]
    mapped = [_sketch_pt(xform, refmod.local_uv_to_model(info, u, v))
              for u, v in pts]
    n = len(mapped)
    for i in range(n):
        x1, y1, _ = mapped[i]
        x2, y2, _ = mapped[(i + 1) % n]
        sk.CreateLine(x1, y1, 0.0, x2, y2, 0.0)


def sketch_on_ref(model, info: dict, profile: dict = None, circles=()) -> tuple:
    """在面引用上建草图并画轮廓/圆，**保持草图打开**之前先读坐标变换。

    返回 (sketch_manager, xform_done_bool)。草图在返回前已关闭。
    """
    clear_selection(model)
    if not select_face_by_ref(model, info):
        raise RuntimeError(f"面引用选面失败: {info['target']}.{info['kind']} "
                           f"({info['point']})")
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    sketch = cast(model.GetActiveSketch2(), "ISketch")
    xform = _sketch_xform(sketch) if sketch is not None else None
    _ref_dbg(f"sketch_on_ref {info['kind']} sketch={sketch is not None} xform={xform}")
    if profile is not None:
        _draw_profile_mapped(sk, profile, xform, info)
    for (u, v), dia in circles:
        x, y, z = refmod.local_uv_to_model(info, u, v)
        sx, sy, _ = _sketch_pt(xform, (x, y, z))
        _ref_dbg(f"circle model=({x:.2f},{y:.2f},{z:.2f})mm "
                 f"sketch=({sx * 1000:.2f},{sy * 1000:.2f})mm")
        sk.CreateCircleByRadius(sx, sy, 0.0, mm_to_m(float(dia) / 2.0))
    sk.InsertSketch(True)
    return sk, xform is not None


def extrude_on_ref(model, info: dict, profile: dict, depth_mm: float,
                   merge: bool = True, draft_angle: float = 0.0,
                   reverse: bool = False):
    """在引用面上画轮廓并拉伸（从草图面起，不用 StartOffset）。"""
    import math
    sketch_on_ref(model, info, profile=profile)
    fm = cast(model.FeatureManager, "IFeatureManager")
    draft_rad = math.radians(float(draft_angle or 0.0))
    feat = fm.FeatureExtrusion3(
        True, False, bool(reverse),
        0, 0,
        mm_to_m(depth_mm), 0.0,
        abs(draft_rad) > 1e-9, False,
        False, False,
        draft_rad, 0.0,
        False, False, False, False,
        bool(merge), True, True,
        0, 0.0, False,
    )
    if feat is None:
        raise RuntimeError(f"面引用拉伸失败（{info['target']}.{info['kind']}）")
    return feat


def cut_on_ref(model, info: dict, profile: dict, depth_mm: float = None,
               draft_angle: float = 0.0, reverse: bool = False):
    """在引用面上画轮廓并切除（depth=None 贯穿）。"""
    import math
    sketch_on_ref(model, info, profile=profile)
    fm = cast(model.FeatureManager, "IFeatureManager")
    through = depth_mm is None
    feat = fm.FeatureCut3(
        True, False, bool(reverse),
        1 if through else 0, 0,
        mm_to_m(depth_mm) if not through else 0.0, 0.002,
        abs(math.radians(float(draft_angle or 0.0))) > 1e-9, False,
        False, False,
        math.radians(float(draft_angle or 0.0)), 0.0,
        False, False, False, False,
        False, False, False,
        False, True, False,
        0, 0.0, False,
    )
    if feat is None:
        raise RuntimeError(f"面引用切除失败（{info['target']}.{info['kind']}）")
    return feat


def cut_circles_on_ref(model, info: dict, positions_uv, diameter_mm: float,
                       depth_mm: float = None, reverse: bool = False,
                       draft_angle: float = 0.0):
    """在引用面上按 [u,v] 画一组同径圆并切除。"""
    import math
    positions = [refmod.local_uv_to_model(info, u, v) for u, v in positions_uv]
    u0, v0 = positions_uv[0]
    # 选面顺序：info["pick"]（同轴逐段切除时中心可能是空腔，需显式选点）
    # → 第一个孔位 → 面引用候选点
    picks = []
    if info.get("pick") is not None:
        picks.append(refmod.local_uv_to_model(info, *info["pick"]))
    picks.append(refmod.local_uv_to_model(info, u0, v0))
    clear_selection(model)
    sel_ok = _select_planar_face_geometrically(model,picks,info.get("normal"))
    if not sel_ok:
        for pick in picks:
            if select_face_by_point(model, mm_to_m(pick[0]), mm_to_m(pick[1]),
                                    mm_to_m(pick[2])):
                sel_ok = True
                break
    if not sel_ok:
        # 回退到面引用候选点
        if not select_face_by_ref(model, info):
            raise RuntimeError(f"面引用选面失败（孔位 {picks[-1]}）")
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    sketch = cast(model.GetActiveSketch2(), "ISketch")
    xform = _sketch_xform(sketch) if sketch is not None else None
    _ref_dbg(f"cut_circles_on_ref {info['kind']} sketch={sketch is not None} xform={xform}")
    if xform is None:
        raise RuntimeError("引用面孔缺少草图变换，无法保证精确孔位")
    with _exact_sketch(sk):
        for x, y, z in positions:
            sx, sy, _ = _sketch_pt(xform, (x, y, z))
            _ref_dbg(f"circle model=({x:.2f},{y:.2f},{z:.2f})mm "
                     f"sketch=({sx * 1000:.2f},{sy * 1000:.2f})mm")
            sk.CreateCircleByRadius(sx, sy, 0.0, mm_to_m(float(diameter_mm) / 2.0))
    segs = []
    try:
        segs = sketch.GetSketchSegments() if sketch is not None else []
    except Exception:
        pass
    _ref_dbg(f"sketch segments={len(list(segs or []))}")
    sk.InsertSketch(True)
    fm = cast(model.FeatureManager, "IFeatureManager")
    through = depth_mm is None
    # 切向自动翻转：面法向朝向因曲面生成方式而异（回转体端面可能与拉伸面
    # 相反），默认方向切空（返回 None）时翻转一次重试
    feat = None
    sketch_name = last_sketch_name(model)
    for flip in (bool(reverse), not bool(reverse)):
        if not sketch_name or not _select_sketch(model, sketch_name):
            raise RuntimeError("孔切除重试无法重新选中原草图")
        feat = fm.FeatureCut3(
            True, False, flip,
            1 if through else 0, 0,
            mm_to_m(depth_mm) if not through else 0.0, 0.002,
            abs(math.radians(float(draft_angle or 0.0))) > 1e-9, False,
            False, False,
            math.radians(float(draft_angle or 0.0)), 0.0,
            False, False, False, False,
            False, False, False,
            False, True, False,
            0, 0.0, False,
        )
        if feat is not None:
            break
    if feat is None:
        raise RuntimeError(f"面引用孔切除失败（Ø{diameter_mm}, {positions_uv}）")
    return feat


def hole_wizard_on_ref(model, info: dict, positions_uv, hole_type: int,
                       standard_index: int, fastener_type_index: int, size: str,
                       end_type: int, diameter_mm: float, depth_mm: float = None,
                       thread_class: str = "", reverse: bool = False):
    """HoleWizard5：沉孔/螺纹孔的标准孔（每个孔位一次调用）。

    ⚠ standard_index / fastener_type_index / hole_type 是随 SW 版本与语言变化的
    原始枚举值，必须由调用方显式给出（Schema 的 `hole_wizard` 对象）。失败返回 None。
    """
    fm = cast(model.FeatureManager, "IFeatureManager")
    feats = []
    for u, v in positions_uv:
        p = refmod.local_uv_to_model(info, u, v)
        clear_selection(model)
        if not select_face_by_point(model, mm_to_m(p[0]), mm_to_m(p[1]), mm_to_m(p[2])):
            return None
        feat = fm.HoleWizard5(
            int(hole_type), int(standard_index), int(fastener_type_index), str(size),
            int(end_type), mm_to_m(diameter_mm),
            mm_to_m(depth_mm) if depth_mm is not None else 0.0,
            0.0,
            0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
            0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
            str(thread_class), bool(reverse),
            True, True, False, False, False,
        )
        if feat is None:
            return None
        feats.append(feat)
    return feats


# ---------------------------------------------------------------- 装饰螺纹

def insert_cosmetic_thread(model, center_xy_mm, thread_diameter_mm: float,
                           spec: str = "M6", standard: int = 4,
                           standard_type: str = "Machined",
                           through: bool = True, depth_mm: float = None,
                           axis="z", edge_diameter_mm=None, callout=None):
    """在孔的圆边上生成装饰螺纹（InsertCosmeticThread3，SW 特征类型 CosmeticThread）。

    standard=4 对应 DIN（本机SW2024 swCosmeticStandardType_e）；standard_type="Machined"。
    thread_diameter 是螺纹**公称直径**（M6 → 6.0），不是底孔直径。
    """
    edge = find_circular_edge_at(model, center_xy_mm, axis=axis,
                                 radius_mm=edge_diameter_mm/2 if edge_diameter_mm else None)
    if edge is None:
        return None
    clear_selection(model)
    if not cast(edge, "IEntity").Select2(False, 0):
        return None
    fm = cast(model.FeatureManager, "IFeatureManager")
    feat = fm.InsertCosmeticThread3(
        int(standard), str(standard_type), str(spec),
        mm_to_m(float(thread_diameter_mm)),
        1 if through else 0,
        mm_to_m(float(depth_mm)) if depth_mm is not None else 0.0,
        str(spec if callout is None else callout),
    )
    return feat


def cut_tilted(model,base_plane,tilt_axis,tilt_angle,profile,depth_mm=None,reverse=False):
    """Circular cut on a native angled datum; same frame convention as extrude_tilted."""
    plane=create_angled_plane(model,base_plane,tilt_axis,tilt_angle)
    clear_selection(model)
    if not cast(model.Extension,'IModelDocExtension').SelectByID2(plane,'PLANE',0.,0.,0.,False,0,None,0):
        raise RuntimeError('斜孔角度基准面选择失败')
    sk=cast(model.SketchManager,'ISketchManager');sk.InsertSketch(True)
    _draw_profile(sk,profile);sk.InsertSketch(True)
    feat=cast(model.FeatureManager,'IFeatureManager').FeatureCut3(
        True,False,bool(reverse),1 if depth_mm is None else 0,0,
        0.0 if depth_mm is None else mm_to_m(depth_mm),0.,
        False,False,False,False,0.,0.,False,False,False,False,
        False,False,True,False,True,False,0,0.,False)
    if feat is None:raise RuntimeError('角度基准面斜孔切除失败')
    return feat


# ---------------------------------------------------------------- 回转 / 球

def last_sketch_name(model):
    """特征树里最后一个草图（ProfileFeature）的名字。"""
    last = None
    feat = cast(model.FirstFeature(), "IFeature")
    while feat is not None:
        try:
            if feat.GetTypeName2() == "ProfileFeature":
                last = feat.Name
        except Exception:
            pass
        feat = cast(feat.GetNextFeature(), "IFeature")
    return last


def _select_sketch(model, name: str) -> bool:
    clear_selection(model)
    ext = cast(model.Extension, "IModelDocExtension")
    return bool(ext.SelectByID2(str(name), "SKETCH", 0, 0, 0, False, 0, None, 0))


def _revolve_selected(model, angle_deg: float, merge: bool, is_cut: bool = False):
    import math
    fm = cast(model.FeatureManager, "IFeatureManager")
    feat = fm.FeatureRevolve2(
        True,                 # SingleDir
        True,                 # IsSolid
        False,                # IsThin
        bool(is_cut),         # IsCut
        False,                # ReverseDir
        False,                # BothDirectionUpToSameEntity
        0, 0,                 # Dir1Type/Dir2Type: blind
        math.radians(float(angle_deg)), 0.0,
        False, False, 0.0, 0.0,
        0, 0.0, 0.0,
        bool(merge), True, True,
    )
    if feat is None:
        raise RuntimeError(f"FeatureRevolve2 返回空（{angle_deg:g}°）")
    return feat


def revolve_profile_at(model, plane: str, profile: dict, axis_from, axis_to,
                       angle_deg: float = 360.0, merge: bool = True, *, is_cut: bool = False):
    """在基准面上画轮廓 + 中心线（回转轴），整周/部分回转成实体。

    实测：中心线只要与轮廓不重合就能被 SW 自动识别为回转轴；与轮廓边
    重合时（球的直径）必须改成“把直径线本身作为轴”——见 revolve_sphere_at。
    """
    select_plane(model, plane)
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    sk.CreateCenterLine(mm_to_m(axis_from[0]), mm_to_m(axis_from[1]), 0.0,
                        mm_to_m(axis_to[0]), mm_to_m(axis_to[1]), 0.0)
    _draw_profile(sk, profile)
    sk.InsertSketch(True)
    name = last_sketch_name(model)
    if not name or not _select_sketch(model, name):
        raise RuntimeError("回转：选择轮廓草图失败")
    feat = _revolve_selected(model, angle_deg, merge, is_cut=is_cut)
    rebuild(model)
    return feat


def cut_revolve_at(model, plane, profile, axis_from, axis_to):
    """Full cut revolve, selecting a coincident outline edge as its native axis."""
    dx, dy = axis_to[0]-axis_from[0], axis_to[1]-axis_from[1]
    length = math.hypot(dx, dy)
    if length < 1e-9:
        raise ValueError('Zero revolve axis')
    if profile['type'] == 'path':
        edges = [(s['start'],s['end']) for s in paths.segments(profile) if s['type']=='line']
    elif profile['type'] == 'circle':
        edges = []
    else:
        pts = refmod.profile_points_mm(profile)
        edges = list(zip(pts,pts[1:]+pts[:1]))
    for a,b in edges:
        distances = [abs(dx*(p[1]-axis_from[1])-dy*(p[0]-axis_from[0]))/length for p in (a,b)]
        if max(distances) < 1e-7 and math.dist(a,b) > 1e-7:
            midpoint = [(a[i]+b[i])/2 for i in range(2)]
            return revolve_cut_on_edge(model,plane,profile,midpoint,360)
    return revolve_profile_at(model,plane,profile,axis_from,axis_to,360,True,is_cut=True)


def revolve_profile_on_edge(model, plane: str, profile: dict, axis_point,
                            angle_deg: float = 360.0, merge: bool = True):
    """轮廓自身有一条边在回转轴上：不画中心线，直接选该边作轴。

    球用直径线、阀体主轴用轮廓底边都是这种情况；另画一条重合中心线会让
    FeatureRevolve2 返回空（2026-10-20 球体已实测）。
    """
    select_plane(model, plane)
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    _draw_profile(sk, profile)
    xform = _sketch_xform(cast(model.GetActiveSketch2(), "ISketch"))
    if xform is None:
        raise RuntimeError("回转轴定位缺少草图变换")
    axis_world = refmod.sketch_to_model(xform, (mm_to_m(axis_point[0]), mm_to_m(axis_point[1]), 0.0))
    sk.InsertSketch(True)
    name = last_sketch_name(model)
    if not name or not _select_sketch(model, name):
        raise RuntimeError("回转：选择轮廓草图失败")
    ext = cast(model.Extension, "IModelDocExtension")
    if not ext.SelectByID2("", "EXTSKETCHSEGMENT",
                           *axis_world,
                           True, 4, None, 0):
        raise RuntimeError("回转：选择轮廓轴线边失败")
    feat = _revolve_selected(model, angle_deg, merge)
    rebuild(model)
    return feat


def revolve_cut_on_edge(model, plane: str, profile: dict, axis_point,
                        angle_deg: float = 360.0):
    """把“轮廓自身带轴线”的回转作为**切除**（内腔阶梯孔常用）。"""
    select_plane(model, plane)
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    _draw_profile(sk, profile)
    xform = _sketch_xform(cast(model.GetActiveSketch2(), "ISketch"))
    if xform is None:
        raise RuntimeError("回转切除轴定位缺少草图变换")
    axis_world = refmod.sketch_to_model(xform, (mm_to_m(axis_point[0]), mm_to_m(axis_point[1]), 0.0))
    sk.InsertSketch(True)
    name = last_sketch_name(model)
    if not name or not _select_sketch(model, name):
        raise RuntimeError("回转切除：选择轮廓草图失败")
    ext = cast(model.Extension, "IModelDocExtension")
    if not ext.SelectByID2("", "EXTSKETCHSEGMENT",
                           *axis_world,
                           True, 4, None, 0):
        raise RuntimeError("回转切除：选择轮廓轴线边失败")
    # 实测：回转切除必须 IsSolid=True、IsCut=True、Merge=True；Merge=False 返回空
    feat = _revolve_selected(model, angle_deg, True, is_cut=True)
    rebuild(model)
    return feat


def revolve_sphere_at(model, plane: str, cx: float, cy: float, radius_mm: float,
                      merge: bool = True, start_offset_mm: float = 0.0):
    """球：半圆（圆弧 + 直径线）绕直径线回转 360°。

    直径线**就是**回转轴，不再画中心线——实测中心线与轮廓边重合时
    FeatureRevolve2 必失败（2026-10-20 定案）。
    """
    off = float(start_offset_mm or 0.0)
    ext = cast(model.Extension, "IModelDocExtension")
    if abs(off) > 1e-6:
        pname = create_offset_plane(model, plane, off)
        clear_selection(model)
        if not ext.SelectByID2(pname, "PLANE", 0, 0, 0, False, 0, None, 0):
            raise RuntimeError(f"球：选择偏置面 {pname} 失败")
    else:
        select_plane(model, plane)
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    r = float(radius_mm)
    # CreateArc 在本机是可用的 VB 形式：10 个标量（圆心、起点、终点、方向）
    sk.CreateArc(mm_to_m(cx), mm_to_m(cy), 0.0,
                 mm_to_m(cx + r), mm_to_m(cy), 0.0,
                 mm_to_m(cx - r), mm_to_m(cy), 0.0, 1)
    sk.CreateLine(mm_to_m(cx - r), mm_to_m(cy), 0.0,
                  mm_to_m(cx + r), mm_to_m(cy), 0.0)
    sk.InsertSketch(True)

    name = last_sketch_name(model)
    if not name or not _select_sketch(model, name):
        raise RuntimeError("球：选择轮廓草图失败")
    pl = str(plane or "front").lower()
    if pl == "right":
        sx, sy, sz = off, float(cy), -float(cx)
    elif pl == "top":
        sx, sy, sz = float(cx), off, -float(cy)
    else:
        sx, sy, sz = float(cx), float(cy), off
    if not ext.SelectByID2("", "EXTSKETCHSEGMENT",
                           mm_to_m(sx), mm_to_m(sy), mm_to_m(sz), True, 4, None, 0):
        raise RuntimeError("球：选择直径线作为回转轴失败")
    feat = _revolve_selected(model, 360.0, merge)
    rebuild(model)
    return feat


# ---------------------------------------------------------------- 斜向拉伸

def _plane_name(model, which: str) -> str:
    planes = _planes(model)
    prefer = PLANE_PREFERENCE.get(which, PLANE_PREFERENCE["front"])
    return next((n for n in planes if n in prefer), planes[0])


def last_plane_name(model) -> str:
    last = None
    feat = cast(model.FirstFeature(), "IFeature")
    while feat is not None:
        try:
            if feat.GetTypeName2() == "RefPlane":
                last = feat.Name
        except Exception:
            pass
        feat = cast(feat.GetNextFeature(), "IFeature")
    return last


def last_axis_name(model) -> str:
    last = None
    feat = cast(model.FirstFeature(), "IFeature")
    while feat is not None:
        try:
            if feat.GetTypeName2() == "RefAxis":
                last = feat.Name
        except Exception:
            pass
        feat = cast(feat.GetNextFeature(), "IFeature")
    return last


def create_angled_plane(model, base_plane: str, tilt_axis: str,
                        angle_deg: float) -> str:
    """以 base_plane 为基准、绕其 X/Y 轴旋转 angle_deg，创建角度基准面。

    实测（SW2024）：
      · 先用两个基准面 InsertAxis2 造参考轴（front+top → X 轴，front+right → Y 轴）；
      · 选中“基准面 + 轴”后 IModelDoc.CreatePlaneAtAngle2 才返回平面；
      · CreatePlaneAtOffset2 / 只选一个面的 CreatePlaneAtAngle2 都返回 False。
    """
    import math
    base = _plane_name(model, base_plane)
    partner = _plane_name(model, "top" if tilt_axis == "x" else "right")
    ext = cast(model.Extension, "IModelDocExtension")
    doc2 = cast(model, "IModelDoc2")
    clear_selection(model)
    if not ext.SelectByID2(base, "PLANE", 0, 0, 0, False, 0, None, 0):
        raise RuntimeError(f"角度基准面：选择 {base} 失败")
    if not ext.SelectByID2(partner, "PLANE", 0, 0, 0, True, 0, None, 0):
        raise RuntimeError(f"角度基准面：选择 {partner} 失败")
    if doc2.InsertAxis2(True) is None:
        raise RuntimeError("角度基准面：InsertAxis2 失败")
    axis = last_axis_name(model)
    clear_selection(model)
    if not ext.SelectByID2(base, "PLANE", 0, 0, 0, False, 0, None, 0):
        raise RuntimeError(f"角度基准面：再次选择 {base} 失败")
    if not ext.SelectByID2(axis, "AXIS", 0, 0, 0, True, 0, None, 0):
        raise RuntimeError(f"角度基准面：选择参考轴 {axis} 失败")
    plane = cast(model, "IModelDoc").CreatePlaneAtAngle2(
        math.radians(float(angle_deg)), False)
    if plane is None:
        raise RuntimeError("CreatePlaneAtAngle2 返回空（SW 未创建角度基准面）")
    return last_plane_name(model)


def extrude_tilted(model, base_plane: str, tilt_axis: str, tilt_angle: float,
                   profile: dict, depth_mm: float, merge: bool = True,
                   draft_angle: float = 0.0):
    """在角度基准面上画轮廓并沿其法向拉伸；返回 (feature, bounds_mm)。

    bounds_mm = (x0,y0,z0,x1,y1,z1)，由草图变换反算，供尺寸核验。
    """
    import math
    plane_name = create_angled_plane(model, base_plane, tilt_axis, tilt_angle)
    clear_selection(model)
    ext = cast(model.Extension, "IModelDocExtension")
    if not ext.SelectByID2(plane_name, "PLANE", 0, 0, 0, False, 0, None, 0):
        raise RuntimeError(f"斜向拉伸：选择角度基准面 {plane_name} 失败")
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    sketch = cast(model.GetActiveSketch2(), "ISketch")
    xform = _sketch_xform(sketch) if sketch is not None else None
    _draw_profile(sk, profile)
    sk.InsertSketch(True)

    fm = cast(model.FeatureManager, "IFeatureManager")
    draft_rad = math.radians(float(draft_angle or 0.0))
    feat = fm.FeatureExtrusion3(
        True, False, False,
        0, 0,
        mm_to_m(depth_mm), 0.0,
        abs(draft_rad) > 1e-9, False,
        False, False,
        draft_rad, 0.0,
        False, False, False, False,
        bool(merge), True, True,
        0, 0.0, False,
    )
    if feat is None:
        raise RuntimeError(f"斜向拉伸失败（{tilt_axis} {tilt_angle:g}°）")

    bounds = None
    if xform is not None:
        n = refmod.sketch_normal(xform)
        d = mm_to_m(depth_mm)
        xs, ys, zs = [], [], []
        for (u, v) in refmod.profile_points_mm(profile):
            pm = refmod.sketch_to_model(xform, (mm_to_m(u), mm_to_m(v), 0.0))
            for k in (0, 1):
                xs.append((pm[0] + n[0] * d * k) * 1000.0)
                ys.append((pm[1] + n[1] * d * k) * 1000.0)
                zs.append((pm[2] + n[2] * d * k) * 1000.0)
        bounds = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
    rebuild(model)
    return feat, bounds


# ---------------------------------------------------------------- 倒角

def find_edges_at_z(model, z_mm: float, tol_mm: float = 0.05) -> list:
    """返回位于 z 高度的边：[(edge, "line"|"circle", params_mm), ...]。

    - 直线边：params=(p1_mm, p2_mm)，两端点都在 z 上；
    - 圆边：params=(cx, cy, cz, r)（mm），**闭合圆边没有顶点**，只能看圆心，
      因此用 CircleParams 判断高度（实测 SW2024：圆边 GetStartVertex() 返回 None）。
    """
    part = cast(model, "IPartDoc")
    out = []
    z = mm_to_m(z_mm)
    tol = mm_to_m(tol_mm)
    for body in (part.GetBodies2(0, False) or ()):
        for e in (cast(body, "IBody2").GetEdges() or ()):
            try:
                edge = cast(e, "IEdge")
                curve = cast(edge.GetCurve(), "ICurve")
                if curve.IsCircle():
                    cp = [float(v) for v in curve.CircleParams]
                    if abs(cp[2] - z) > tol:
                        continue
                    if abs(abs(cp[5]) - 1.0) > 1e-6:      # 轴线须为 ±Z
                        continue
                    out.append((edge, "circle",
                                (cp[0] * 1000.0, cp[1] * 1000.0,
                                 cp[2] * 1000.0, cp[6] * 1000.0)))
                    continue
                if not curve.IsLine():
                    continue
                v1 = edge.GetStartVertex()
                v2 = edge.GetEndVertex()
                if v1 is None or v2 is None:
                    continue
                p1 = cast(v1, "IVertex").GetPoint()
                p2 = cast(v2, "IVertex").GetPoint()
                if abs(p1[2] - z) > tol or abs(p2[2] - z) > tol:
                    continue
                out.append((edge, "line",
                            (tuple(float(v) * 1000.0 for v in p1),
                             tuple(float(v) * 1000.0 for v in p2))))
            except Exception:
                continue
    return out


def find_linear_edges_at_z(model, z_mm: float, tol_mm: float = 0.05) -> list:
    """返回两端都在 z 高度上的直线边（顶面/底面轮廓边）。"""
    part = cast(model, "IPartDoc")
    bodies = part.GetBodies2(0, False) or ()
    out = []
    z = mm_to_m(z_mm)
    tol = mm_to_m(tol_mm)
    for body in bodies:
        for e in (cast(body, "IBody2").GetEdges() or ()):
            try:
                edge = cast(e, "IEdge")
                if not cast(edge.GetCurve(), "ICurve").IsLine():
                    continue
                p1 = cast(edge.GetStartVertex(), "IVertex").GetPoint()
                p2 = cast(edge.GetEndVertex(), "IVertex").GetPoint()
                if abs(p1[2] - z) <= tol and abs(p2[2] - z) <= tol:
                    out.append(edge)
            except Exception:
                continue
    return out


def chamfer_edges(model, edges, distance_mm: float, angle_deg: float = 45.0):
    """对已筛选的边集合做等距/角度倒角（InsertFeatureChamfer）。"""
    if not edges:
        raise RuntimeError("倒角边集合为空")
    clear_selection(model)
    for i, edge in enumerate(edges):
        if not cast(edge, "IEntity").Select4(i > 0, None):
            raise RuntimeError(f"Select4 选中第 {i + 1} 条倒角边失败")
    fm = cast(model.FeatureManager, "IFeatureManager")
    import math
    feat = fm.InsertFeatureChamfer(
        1,                       # Options
        1,                       # ChamferType：角度-距离（实测可用，0 会生成空特征）
        mm_to_m(distance_mm), math.radians(float(angle_deg)),
        0.0, 0.0, 0.0, 0.0,
    )
    if feat is None:
        raise RuntimeError(f"倒角失败 C{distance_mm:g}")
    rebuild(model)
    return feat


# ---------------------------------------------------------------- 阵列

def _body_edges(model):
    part = cast(model, "IPartDoc")
    out = []
    for body in (part.GetBodies2(0, False) or ()):
        out.extend(cast(body, "IBody2").GetEdges() or ())
    return out


def find_edge_by_direction(model, direction, with_sign: bool = False):
    """找一条与给定方向平行的直线边（用它做线性阵列的方向实体）。

    边的方向由**顶点顺序**决定，可能与请求方向相反。阵列方向跟着边方向走，
    所以这里优先返回正方向的边；`with_sign=True` 时返回 `(edge, sign)`，
    sign<0 表示只能拿到反向边，调用方需要翻转 FlipDir1。
    """
    if isinstance(direction, str):
        axis = {"x": 0, "y": 1, "z": 2}[direction]
        want = [0.0, 0.0, 0.0]
        want[axis] = 1.0
    else:
        norm = sum(float(v) ** 2 for v in direction) ** 0.5
        want = [float(v) / norm for v in direction]
    pos, pos_len = None, 0.0
    neg, neg_len = None, 0.0
    for e in _body_edges(model):
        try:
            edge = cast(e, "IEdge")
            if not cast(edge.GetCurve(), "ICurve").IsLine():
                continue
            p1 = cast(edge.GetStartVertex(), "IVertex").GetPoint()
            p2 = cast(edge.GetEndVertex(), "IVertex").GetPoint()
            d = [p2[i] - p1[i] for i in range(3)]
            ln = sum(v * v for v in d) ** 0.5
            if ln < 1e-6:
                continue
            d = [v / ln for v in d]
            if not all(abs(abs(d[i]) - abs(want[i])) < 1e-3 for i in range(3)):
                continue
            dot = sum(d[i] * want[i] for i in range(3))
            if dot >= 0:
                if ln > pos_len:
                    pos, pos_len = edge, ln
            elif ln > neg_len:
                neg, neg_len = edge, ln
        except Exception:
            continue
    if pos is not None:
        return (pos, 1) if with_sign else pos
    if neg is not None:
        return (neg, -1) if with_sign else neg
    return (None, 0) if with_sign else None


def find_circular_edge_at(model, center_xy_mm, axis="z", tol_mm: float = 0.2, radius_mm=None):
    """找一条圆心在指定位置、轴线为 axis 的圆边（用作圆周阵列轴）。"""
    import math
    center = [mm_to_m(float(v)) for v in center_xy_mm]
    if len(center) not in (2,3):raise ValueError('Circular edge center needs 2 or 3 coordinates')
    direction = {'x':(1,0,0),'y':(0,1,0),'z':(0,0,1)}[axis] if isinstance(axis,str) else axis
    length = math.sqrt(sum(v*v for v in direction))
    if length<1e-12:raise ValueError('Invalid circular edge axis')
    direction = [v/length for v in direction]
    tol = mm_to_m(tol_mm)
    for e in _body_edges(model):
        try:
            edge = cast(e, "IEdge")
            curve = cast(edge.GetCurve(), "ICurve")
            if not curve.IsCircle():
                continue
            params = curve.CircleParams            # (cx, cy, cz, ax, ay, az, r)
            if (all(abs(float(params[i])-value)<=tol for i,value in enumerate(center))
                    and abs(sum(float(params[i+3])*direction[i] for i in range(3)))>1-1e-8
                    and (radius_mm is None or abs(float(params[6])-mm_to_m(radius_mm))<=tol)):
                return edge
        except Exception:
            continue
    return None


def select_feature_by_name(model, name: str, mark: int = 4) -> bool:
    ext = cast(model.Extension, "IModelDocExtension")
    return bool(ext.SelectByID2(str(name), "BODYFEATURE", 0, 0, 0, True, int(mark),
                                None, 0))


def _select_sources(model, sources, mark: int = 4) -> None:
    if isinstance(sources, str):
        sources = [sources]
    for sid in sources:
        if not select_feature_by_name(model, sid, mark=mark):
            raise RuntimeError(f"阵列种子特征 {sid!r} 选择失败")


def linear_pattern(model, source, direction, count: int, spacing_mm: float,
                   reverse: bool = False):
    """FeatureLinearPattern5：方向实体 mark=1，种子特征 mark=4。"""
    clear_selection(model)
    edge, sign = find_edge_by_direction(model, direction, with_sign=True)
    if edge is None:
        raise RuntimeError(f"线性阵列找不到 {direction!r} 方向的可选边")
    if not cast(edge, "IEntity").Select2(False, 1):     # 方向实体 mark=1
        raise RuntimeError("线性阵列方向边选择失败")
    _select_sources(model, source, mark=4)
    fm = cast(model.FeatureManager, "IFeatureManager")
    feat = fm.FeatureLinearPattern5(
        int(count), mm_to_m(spacing_mm),
        1, 0.0,
        bool(reverse) ^ (sign < 0), False,           # 边方向可能相反
        "", "",
        False, False,
        False, False,
        False, False,
        False, False,
        False, False,
        0.0, 0.0,
        False, False,
    )
    if feat is None:
        raise RuntimeError("FeatureLinearPattern5 返回空")
    return feat


def create_offset_plane(model, base_plane: str, offset_mm: float) -> str:
    """使用 IFeatureManager.InsertRefPlane 创建平行偏置基准面（mm）。

    swRefPlaneReferenceConstraint_Distance = 8, OptionFlip = 256。
    """
    off = float(offset_mm)
    base = _plane_name(model, base_plane)
    if abs(off) <= 1e-6:
        return base
    ext = cast(model.Extension, "IModelDocExtension")
    fm = cast(model.FeatureManager, "IFeatureManager")
    clear_selection(model)
    if not ext.SelectByID2(base, "PLANE", 0, 0, 0, False, 0, None, 0):
        raise RuntimeError(f"偏置基准面：选择 {base} 失败")
    constraint = 8 | (256 if off < 0 else 0)
    plane_feat = fm.InsertRefPlane(constraint, mm_to_m(abs(off)), 0, 0.0, 0, 0.0)
    clear_selection(model)
    if plane_feat is None:
        raise RuntimeError(f"InsertRefPlane 创建偏置面失败（base={base}, offset={off} mm）")
    try:
        return str(plane_feat.Name)
    except Exception:
        return last_plane_name(model)


def sweep_boss(model, plane: str, profile: dict, path: dict, name: str,
               merge: bool = True, wall_thickness_mm: float | None = None,
               start_offset_mm: float = 0.0):
    """Native boss sweep: closed datum/offset-plane profile + tangent 3D sketch path, optional thin wall (mm)."""
    from . import sweep_geometry as sweeps
    off = float(start_offset_mm or 0.0)
    path = sweeps.normalize_path(path)
    sweeps.validate_start(plane, path, start_offset=off)
    clear_selection(model)
    sk = cast(model.SketchManager, "ISketchManager")
    sk.Insert3DSketch(True)
    active = cast(model.GetActiveSketch2(), "ISketch")
    if active is None or not active.Is3D():
        raise RuntimeError("3D sweep path sketch not active")
    try:
        with _exact_sketch(sk):
            for segment in sweeps.segments(path):
                coords = [mm_to_m(v) for p in (segment["start"], segment["end"]) for v in p]
                if segment["type"] == "line":
                    entity = sk.CreateLine(*coords)
                else:
                    entity = sk.Create3PointArc(*coords, *[mm_to_m(v) for v in segment["mid"]])
                if entity is None or int(cast(entity, "ISketchSegment").GetType()) != (0 if segment["type"] == "line" else 1):
                    raise RuntimeError("Sweep path primitive was not created exactly")
    finally:
        sk.Insert3DSketch(True)
    path_feature = _closed_sketch_feature(model, True, len(path["segments"]))
    set_feature_name(path_feature, f"{name}_path")

    if abs(off) > 1e-6:
        ref_plane = create_offset_plane(model, plane, off)
        if not cast(model.Extension, "IModelDocExtension").SelectByID2(ref_plane, "PLANE", 0, 0, 0, False, 0, None, 0):
            raise RuntimeError(f"Sweep boss offset plane select failed: {ref_plane}")
    else:
        select_plane(model, plane)
    sk.InsertSketch(True)
    active = cast(model.GetActiveSketch2(), "ISketch")
    if active is None or active.Is3D():
        raise RuntimeError("2D sweep profile sketch not active")
    try:
        _draw_profile(sk, profile)
    finally:
        sk.InsertSketch(True)
    count = (1 if profile["type"] == "circle" else
             4 if profile["type"] == "rect" else
             len(profile["segments"] if profile["type"] == "path" else profile["points"]))
    profile_feature = _closed_sketch_feature(model, False, count)
    set_feature_name(profile_feature, f"{name}_profile")

    clear_selection(model)
    if not profile_feature.Select2(False, 1) or not path_feature.Select2(True, 4):
        raise RuntimeError("Sweep boss profile/path selection failed")
    fm = cast(model.FeatureManager, "IFeatureManager")
    is_thin = wall_thickness_mm is not None and float(wall_thickness_mm) > 0
    thick_m = mm_to_m(float(wall_thickness_mm)) if is_thin else 0.0
    # ThinType=1 (swThinWallOppDirection): thicken inward so outer contour keeps exact nominal OD
    feature = fm.InsertProtrusionSwept4(
        False, False, 0, False, False, 0, 0,
        is_thin, thick_m, 0.0, 1 if is_thin else 0, 0,
        bool(merge), False, True, 0.0, True,
        False, 0.0, 0,
    )
    clear_selection(model)
    if feature is None:
        raise RuntimeError("Native sweep boss (InsertProtrusionSwept4) returned no feature")
    return feature


def loft_boss(model, plane: str, sections: list, name: str,
              merge: bool = True, closed: bool = False,
              wall_thickness_mm: float | None = None):
    """Native multi-section loft (InsertProtrusionBlend2) across parallel datum/offset planes (mm)."""
    if len(sections) < 2:
        raise RuntimeError("Loft requires at least 2 sections")
    ext = cast(model.Extension, "IModelDocExtension")
    sk = cast(model.SketchManager, "ISketchManager")
    sk_features = []

    for idx, sec in enumerate(sections, 1):
        off = float(sec.get("offset") or 0.0)
        prof = sec["profile"]
        if abs(off) <= 1e-6:
            select_plane(model, plane)
        else:
            pname = create_offset_plane(model, plane, off)
            clear_selection(model)
            if not ext.SelectByID2(pname, "PLANE", 0, 0, 0, False, 0, None, 0):
                raise RuntimeError(f"放样截面 {idx}: 选择偏置面 {pname} 失败")
        sk.InsertSketch(True)
        active = cast(model.GetActiveSketch2(), "ISketch")
        if active is None or active.Is3D():
            raise RuntimeError(f"放样截面 {idx}: 2D 草图未激活")
        try:
            _draw_profile(sk, prof)
        finally:
            sk.InsertSketch(True)
        count = (1 if prof["type"] == "circle" else
                 4 if prof["type"] == "rect" else
                 len(prof["segments"] if prof["type"] == "path" else prof["points"]))
        sk_feat = _closed_sketch_feature(model, False, count)
        set_feature_name(sk_feat, f"{name}_sec{idx}")
        sk_features.append(sk_feat)

    clear_selection(model)
    for idx, sk_feat in enumerate(sk_features):
        if not sk_feat.Select2(idx > 0, 1):
            raise RuntimeError(f"放样特征选择截面草图 {sk_feat.Name} 失败")
    fm = cast(model.FeatureManager, "IFeatureManager")
    is_thin = wall_thickness_mm is not None and float(wall_thickness_mm) > 0
    thick_m = mm_to_m(float(wall_thickness_mm)) if is_thin else 0.0
    # ThinType=1 (swThinWallOppDirection): thicken inward so outer section contours keep nominal dims
    feature = fm.InsertProtrusionBlend2(
        bool(closed), True, False, 1.0,
        0, 0, 1.0, 1.0, True, True,
        is_thin, thick_m, 0.0, 1 if is_thin else 0,
        bool(merge), False, True, 0,
    )
    clear_selection(model)
    if feature is None:
        raise RuntimeError("Native loft boss (InsertProtrusionBlend2) returned no feature")
    return feature


def shell_solid(model, thickness_mm: float, open_face_infos: list, outward: bool = False):
    """Native shell feature (IModelDoc2.InsertFeatureShell) with mark=1 removed faces (mm)."""
    clear_selection(model)
    prev_feat = cast(model.FeatureByPositionReverse(0), "IFeature")
    prev_name = prev_feat.Name if prev_feat is not None else None

    for idx, info in enumerate(open_face_infos):
        if not select_face_by_ref(model, info, append=(idx > 0), mark=1):
            raise RuntimeError(f"抽壳开口面 {info.get('target')}.{info.get('kind')} 选择失败")

    cast(model, "IModelDoc2").InsertFeatureShell(mm_to_m(float(thickness_mm)), bool(outward))
    clear_selection(model)
    new_feat = cast(model.FeatureByPositionReverse(0), "IFeature")
    if new_feat is None or (prev_name is not None and new_feat.Name == prev_name):
        raise RuntimeError(f"抽壳失败（thickness={thickness_mm} mm, outward={outward}），请检查壁厚是否过厚或产生自交")
    return new_feat


def mirror_feature(model, mirror_plane, plane_offset_mm: float, source_ids: list,
                   mirror_body: bool = False, merge: bool = True,
                   geometry_pattern: bool = False, face_info: dict | None = None):
    """Native mirror feature/body (InsertMirrorFeature2): plane mark=2, features mark=1, bodies mark=256."""
    ext = cast(model.Extension, "IModelDocExtension")
    fm = cast(model.FeatureManager, "IFeatureManager")
    clear_selection(model)

    if face_info is not None:
        if not select_face_by_ref(model, face_info, append=False, mark=2):
            raise RuntimeError(f"镜像基准面 {face_info.get('target')}.{face_info.get('kind')} 选择失败")
    else:
        off = float(plane_offset_mm or 0.0)
        if abs(off) > 1e-6:
            pname = create_offset_plane(model, str(mirror_plane), off)
        else:
            pname = _plane_name(model, str(mirror_plane))
        clear_selection(model)
        if not ext.SelectByID2(pname, "PLANE", 0, 0, 0, False, 2, None, 0):
            raise RuntimeError(f"镜像基准面 {pname} 选择失败")

    if mirror_body:
        part = cast(model, "IPartDoc")
        bodies = list(part.GetBodies2(0, True) or ())
        if not bodies:
            raise RuntimeError("整实体镜像失败：当前模型没有可见实体")
        sm = cast(model.SelectionManager, "ISelectionMgr")
        sd = sm.CreateSelectData()
        sd.Mark = 256
        selected = 0
        for body in bodies:
            if cast(body, "IBody2").Select2(True, sd):
                selected += 1
        if selected == 0:
            raise RuntimeError("整实体镜像：实体选择失败（mark=256）")
    else:
        for sid in source_ids:
            if not select_feature_by_name(model, sid, mark=1):
                raise RuntimeError(f"镜像源特征 {sid!r} 选择失败（mark=1）")

    feat = fm.InsertMirrorFeature2(bool(mirror_body), bool(geometry_pattern),
                                   bool(merge), False, 0)
    if feat is None:
        feat = fm.InsertMirrorFeature(bool(mirror_body), bool(geometry_pattern),
                                      bool(merge), False)
    clear_selection(model)
    if feat is None:
        raise RuntimeError("Native mirror (InsertMirrorFeature2) returned no feature")
    return feat


def rib_feature(model, plane: str, start_offset_mm: float, points: list,
                thickness_mm: float, name: str, *, side: str = "both",
                direction: str = "parallel", flip_material=None,
                draft_angle: float = 0.0, face_info: dict | None = None):
    """Native SolidWorks rib (IFeatureManager.InsertRib) with auto material-direction retry."""
    import math
    ext = cast(model.Extension, "IModelDocExtension")
    sk = cast(model.SketchManager, "ISketchManager")
    fm = cast(model.FeatureManager, "IFeatureManager")
    clear_selection(model)

    if face_info is not None:
        if not select_face_by_ref(model, face_info, append=False, mark=0):
            raise RuntimeError(f"加强筋基准面 {face_info.get('target')}.{face_info.get('kind')} 选择失败")
    else:
        off = float(start_offset_mm or 0.0)
        if abs(off) > 1e-6:
            pname = create_offset_plane(model, plane, off)
            clear_selection(model)
            if not ext.SelectByID2(pname, "PLANE", 0, 0, 0, False, 0, None, 0):
                raise RuntimeError(f"加强筋偏置基准面 {pname} 选择失败")
        else:
            select_plane(model, plane)

    sk.InsertSketch(True)
    active = cast(model.GetActiveSketch2(), "ISketch")
    if active is None or active.Is3D():
        raise RuntimeError("加强筋 2D 草图未激活")
    xform = _sketch_xform(active) if face_info is not None else None
    try:
        with _exact_sketch(sk):
            for k in range(len(points) - 1):
                u1, v1 = float(points[k][0]), float(points[k][1])
                u2, v2 = float(points[k + 1][0]), float(points[k + 1][1])
                if face_info is not None and xform is not None:
                    p1_m = tuple(mm_to_m(v) for v in refmod.local_uv_to_model(face_info, u1, v1))
                    p2_m = tuple(mm_to_m(v) for v in refmod.local_uv_to_model(face_info, u2, v2))
                    s1 = refmod.apply_math_transform(xform, p1_m)
                    s2 = refmod.apply_math_transform(xform, p2_m)
                    ent = sk.CreateLine(s1[0], s1[1], 0.0, s2[0], s2[1], 0.0)
                else:
                    ent = sk.CreateLine(mm_to_m(u1), mm_to_m(v1), 0.0,
                                        mm_to_m(u2), mm_to_m(v2), 0.0)
                if ent is None:
                    raise RuntimeError(f"加强筋草图第 {k + 1} 段直线绘制失败")
    finally:
        sk.InsertSketch(True)

    sk_feat = _closed_sketch_feature(model, False, len(points) - 1)
    set_feature_name(sk_feat, f"{name}_sketch")

    is_2sided = (side == "both")
    rev_thick = (side == "right")
    is_norm = (direction == "normal")
    draft_rad = math.radians(float(draft_angle or 0.0))
    is_drafted = abs(draft_rad) > 1e-9
    draft_out = draft_rad > 0.0
    flip_candidates = [bool(flip_material)] if flip_material is not None else [False, True]

    new_feat = None
    for rev_mat in flip_candidates:
        clear_selection(model)
        if not sk_feat.Select2(False, 0):
            raise RuntimeError(f"加强筋草图 {sk_feat.Name} 选择失败")
        fm.InsertRib(
            is_2sided, rev_thick, mm_to_m(float(thickness_mm)), 0,
            rev_mat, is_drafted, draft_out, abs(draft_rad),
            is_norm, False,
        )
        clear_selection(model)
        cand = cast(model.FeatureByPositionReverse(0), "IFeature")
        if cand is not None and cand.Name != sk_feat.Name:
            new_feat = cand
            break
    if new_feat is None:
        raise RuntimeError(
            f"加强筋 InsertRib 未生成实体（thickness={thickness_mm} mm, direction={direction}）："
            "InsertRib 仅支持 2 点开放斜边折线，且在贴合圆柱管壁时极易失败；"
            f"若为三角形加强肋（尤其连接圆管与法兰），请直接把该 op:'rib' 改为闭合三角形 polygon 的 op:'extrude'"
            f"（start_offset={-thickness_mm / 2.0:g}, depth={thickness_mm:g}, merge=true，底边向管壁/板壁内延伸 2~3 mm 即可可靠合并）。"
        )
    return new_feat


def helix_sweep(model, plane: str, start_offset_mm: float, cx_mm: float, cy_mm: float,
                diameter_mm: float, pitch_mm: float, revolutions: float, section: dict,
                name: str, *, mode: str = "add", clockwise: bool = True,
                reverse: bool = False, start_angle_deg: float = 0.0,
                taper_angle_deg: float = 0.0, merge: bool = True):
    """Native SolidWorks Helix (InsertHelix) + Boss/Cut Sweep (CircularProfile or 2D section)."""
    import math
    ext = cast(model.Extension, "IModelDocExtension")
    sk = cast(model.SketchManager, "ISketchManager")
    fm = cast(model.FeatureManager, "IFeatureManager")
    doc2 = cast(model, "IModelDoc2")
    clear_selection(model)

    off = float(start_offset_mm or 0.0)
    if abs(off) > 1e-6:
        pname = create_offset_plane(model, plane, off)
        clear_selection(model)
        if not ext.SelectByID2(pname, "PLANE", 0, 0, 0, False, 0, None, 0):
            raise RuntimeError(f"螺旋基准面 {pname} 选择失败")
    else:
        select_plane(model, plane)

    sk.InsertSketch(True)
    active = cast(model.GetActiveSketch2(), "ISketch")
    if active is None or active.Is3D():
        raise RuntimeError("螺旋底圆草图未激活")
    try:
        with _exact_sketch(sk):
            ent = sk.CreateCircleByRadius(
                mm_to_m(float(cx_mm)), mm_to_m(float(cy_mm)), 0.0,
                mm_to_m(float(diameter_mm) / 2.0),
            )
            if ent is None:
                raise RuntimeError("螺旋底圆创建失败")
    finally:
        sk.InsertSketch(True)

    circle_feat = _closed_sketch_feature(model, False, 1)
    set_feature_name(circle_feat, f"{name}_circle")

    clear_selection(model)
    if not circle_feat.Select2(False, 0):
        raise RuntimeError(f"选择螺旋底圆草图 {circle_feat.Name} 失败")
    taper_rad = math.radians(float(taper_angle_deg or 0.0))
    start_rad = math.radians(float(start_angle_deg or 0.0))
    doc2.InsertHelix(
        bool(reverse),
        bool(clockwise),
        abs(taper_rad) > 1e-9,
        taper_rad > 0.0,
        0,                               # swHelixDefinedByPitchAndRevolution
        0.0,
        mm_to_m(float(pitch_mm)),
        float(revolutions),
        abs(taper_rad),
        start_rad,
    )
    clear_selection(model)
    helix_feat = cast(model.FeatureByPositionReverse(0), "IFeature")
    if helix_feat is None or helix_feat.Name == circle_feat.Name:
        raise RuntimeError(
            f"InsertHelix 螺旋线创建失败（D={diameter_mm}, P={pitch_mm}, rev={revolutions}）"
        )
    set_feature_name(helix_feat, f"{name}_helix")

    sec_type = str(section.get("type") or "").lower()
    if sec_type == "circle":
        sec_d = float(section["diameter"])
        clear_selection(model)
        ok_sel = (helix_feat.Select2(False, 4)
                  or ext.SelectByID2(helix_feat.Name, "REFERENCECURVES", 0, 0, 0, False, 4, None, 0))
        if not ok_sel:
            raise RuntimeError(f"选择螺旋路径 {helix_feat.Name} 失败")
        if mode == "cut":
            feat = fm.InsertCutSwept5(
                False, False, 0, False, False, 0, 0,
                False, 0.0, 0.0, 0, 0,
                False, True, 0.0, True,
                False, True, False,
                True, mm_to_m(sec_d), 0,
            )
        else:
            feat = fm.InsertProtrusionSwept4(
                False, False, 0, False, False, 0, 0,
                False, 0.0, 0.0, 0, 0,
                bool(merge), False, True, 0.0, True,
                True, mm_to_m(sec_d), 0,
            )
    else:
        if sec_type == "rect":
            scx = float(section.get("cx") or 0.0)
            scy = float(section.get("cy") or 0.0)
            hw = float(section["w"]) / 2.0
            hh = float(section["h"]) / 2.0
            local_pts = [
                (scx - hw, scy - hh), (scx + hw, scy - hh),
                (scx + hw, scy + hh), (scx - hw, scy + hh),
            ]
        else:
            local_pts = [(float(p[0]), float(p[1])) for p in section["points"]]
        r_coil = float(diameter_mm) / 2.0
        sgn_ang = 1.0 if math.cos(start_rad) >= 0.0 else -1.0
        ax_sgn = -1.0 if reverse else 1.0
        if plane == "front":
            start_3d = (float(cx_mm) + sgn_ang * r_coil, float(cy_mm), off)
            r_vec = (sgn_ang, 0.0, 0.0)
            a_vec = (0.0, 0.0, ax_sgn)
            prof_plane, prof_off = "top", float(cy_mm)
        elif plane == "top":
            start_3d = (float(cx_mm) + sgn_ang * r_coil, off, -float(cy_mm))
            r_vec = (sgn_ang, 0.0, 0.0)
            a_vec = (0.0, ax_sgn, 0.0)
            prof_plane, prof_off = "front", -float(cy_mm)
        else:  # right
            start_3d = (off, float(cy_mm), -(float(cx_mm) + sgn_ang * r_coil))
            r_vec = (0.0, 0.0, -sgn_ang)
            a_vec = (ax_sgn, 0.0, 0.0)
            prof_plane, prof_off = "top", float(cy_mm)

        clear_selection(model)
        if abs(prof_off) > 1e-6:
            ppname = create_offset_plane(model, prof_plane, prof_off)
            clear_selection(model)
            if not ext.SelectByID2(ppname, "PLANE", 0, 0, 0, False, 0, None, 0):
                raise RuntimeError(f"螺旋截面偏置面 {ppname} 选择失败")
        else:
            select_plane(model, prof_plane)

        sk.InsertSketch(True)
        active = cast(model.GetActiveSketch2(), "ISketch")
        if active is None or active.Is3D():
            raise RuntimeError("螺旋 2D 截面草图未激活")
        xform = _sketch_xform(active)
        if xform is None:
            sk.InsertSketch(True)
            raise RuntimeError("无法读取螺旋截面草图坐标变换")
        try:
            mapped = []
            for dr, da in local_pts:
                pm_m = tuple(mm_to_m(start_3d[k] + dr * r_vec[k] + da * a_vec[k]) for k in range(3))
                s_pt = refmod.apply_math_transform(xform, pm_m)
                mapped.append((s_pt[0], s_pt[1]))
            with _exact_sketch(sk):
                n_pts = len(mapped)
                for k in range(n_pts):
                    a = mapped[k]
                    b = mapped[(k + 1) % n_pts]
                    ent = sk.CreateLine(a[0], a[1], 0.0, b[0], b[1], 0.0)
                    if ent is None:
                        raise RuntimeError(f"螺旋截面第 {k + 1} 边创建失败")
        finally:
            sk.InsertSketch(True)

        prof_feat = _closed_sketch_feature(model, False, len(local_pts))
        set_feature_name(prof_feat, f"{name}_profile")

        clear_selection(model)
        ok_p = prof_feat.Select2(False, 1)
        ok_h = (helix_feat.Select2(True, 4)
                or ext.SelectByID2(helix_feat.Name, "REFERENCECURVES", 0, 0, 0, True, 4, None, 0))
        if not ok_p or not ok_h:
            raise RuntimeError("螺旋扫描截面或螺旋线选择失败")
        if mode == "cut":
            feat = fm.InsertCutSwept5(
                False, False, 0, False, False, 0, 0,
                False, 0.0, 0.0, 0, 0,
                False, True, 0.0, True,
                False, True, False,
                False, 0.0, 0,
            )
        else:
            feat = fm.InsertProtrusionSwept4(
                False, False, 0, False, False, 0, 0,
                False, 0.0, 0.0, 0, 0,
                bool(merge), False, True, 0.0, True,
                False, 0.0, 0,
            )

    clear_selection(model)
    if feat is None:
        raise RuntimeError(f"螺旋扫描特征失败（mode={mode}, D={diameter_mm}, P={pitch_mm}, rev={revolutions}）")
    return feat


def _angled_target_frame(base_plane: str, plane_offset_mm: float,
                         tilt_axis: str, tilt_angle_deg: float,
                         origin=None):
    """Exact Rodrigues frame matching `occ_builder._build_angled_solids` (mm)."""
    bp = str(base_plane).lower()
    if bp == "front":
        u0, v0, n0 = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    elif bp == "right":
        u0, v0, n0 = (0.0, 0.0, -1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)
    elif bp == "top":
        u0, v0, n0 = (1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)
    else:
        raise ValueError(f"Unsupported base_plane: {base_plane!r}")

    ax_map = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
    ax = ax_map.get(str(tilt_axis).lower())
    if ax is None:
        raise ValueError(f"Unsupported tilt_axis: {tilt_axis!r}")

    def _rot(vec, ang_rad):
        c, s = math.cos(ang_rad), math.sin(ang_rad)
        dot = vec[0] * ax[0] + vec[1] * ax[1] + vec[2] * ax[2]
        cx = ax[1] * vec[2] - ax[2] * vec[1]
        cy = ax[2] * vec[0] - ax[0] * vec[2]
        cz = ax[0] * vec[1] - ax[1] * vec[0]
        return (
            vec[0] * c + cx * s + ax[0] * dot * (1.0 - c),
            vec[1] * c + cy * s + ax[1] * dot * (1.0 - c),
            vec[2] * c + cz * s + ax[2] * dot * (1.0 - c),
        )

    th = math.radians(float(tilt_angle_deg))
    u_rot = _rot(u0, th)
    v_rot = _rot(v0, th)
    n_rot = _rot(n0, th)
    n_neg = _rot(n0, -th)

    poff = float(plane_offset_mm or 0.0)
    if isinstance(origin, (list, tuple)) and len(origin) == 3:
        ox, oy, oz = float(origin[0]), float(origin[1]), float(origin[2])
        target_origin = (ox + n_rot[0] * poff, oy + n_rot[1] * poff, oz + n_rot[2] * poff)
    else:
        target_origin = (n0[0] * poff, n0[1] * poff, n0[2] * poff)

    cos_tilt = n0[0] * n_rot[0] + n0[1] * n_rot[1] + n0[2] * n_rot[2]
    if abs(cos_tilt) < 1e-6:
        raise RuntimeError(f"斜基准面倾角过大（cos={cos_tilt:g}）")
    d_plane = (target_origin[0] * n_rot[0]
               + target_origin[1] * n_rot[1]
               + target_origin[2] * n_rot[2])
    base_offset_mm = d_plane / cos_tilt
    return target_origin, u_rot, v_rot, n_rot, n_neg, base_offset_mm


def _draw_profile_with_mapper(sk, profile: dict, mapper):
    """Draw any closed 2D profile using an exact (u_mm, v_mm) -> (sx_m, sy_m, sz_m) mapper."""
    if profile["type"] == "path":
        _draw_path(sk, profile, mapper)
        return
    with _exact_sketch(sk):
        if profile["type"] == "circle":
            cx, cy, _ = mapper(float(profile["cx"]), float(profile["cy"]))
            sk.CreateCircleByRadius(cx, cy, 0.0, mm_to_m(float(profile["r"])))
            return
        if profile["type"] == "rect":
            x, y, w, h = profile["x"], profile["y"], profile["w"], profile["h"]
            pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        else:
            pts = [(float(p[0]), float(p[1])) for p in profile["points"]]
        mapped = [mapper(u, v) for u, v in pts]
        n = len(mapped)
        for i in range(n):
            x1, y1, _ = mapped[i]
            x2, y2, _ = mapped[(i + 1) % n]
            sk.CreateLine(x1, y1, 0.0, x2, y2, 0.0)


def _create_and_open_angled_sketch(model, base_plane: str, plane_offset_mm: float,
                                   tilt_axis: str, angle_deg: float, origin=None):
    """Create a normal-verified angled datum plane and open an active sketch on it.

    Verifies SolidWorks' CreatePlaneAtAngle2 rotation side against the exact Rodrigues
    normal `n_rot` (matching `occ_builder._build_angled_solids`) and returns the live
    sketch transform so callers project exact world coordinates regardless of SW's
    arbitrary sketch origin/UV flip.
    """
    partner_map = {
        ("front", "x"): "top", ("front", "y"): "right",
        ("top", "x"): "front", ("top", "z"): "right",
        ("right", "y"): "front", ("right", "z"): "top",
    }
    key = (str(base_plane).lower(), str(tilt_axis).lower())
    if key not in partner_map:
        raise RuntimeError(f"斜基准面不支持组合 base_plane={base_plane}, tilt_axis={tilt_axis}")

    target_origin, u_rot, v_rot, n_rot, n_neg, base_offset_mm = _angled_target_frame(
        key[0], plane_offset_mm, key[1], angle_deg, origin=origin,
    )
    if abs(base_offset_mm) > 1e-6:
        base = create_offset_plane(model, key[0], base_offset_mm)
    else:
        base = _plane_name(model, key[0])
    partner = _plane_name(model, partner_map[key])
    ext = cast(model.Extension, "IModelDocExtension")
    doc2 = cast(model, "IModelDoc2")
    sk = cast(model.SketchManager, "ISketchManager")

    clear_selection(model)
    if not ext.SelectByID2(base, "PLANE", 0, 0, 0, False, 0, None, 0):
        raise RuntimeError(f"斜基准面：选择 {base} 失败")
    if not ext.SelectByID2(partner, "PLANE", 0, 0, 0, True, 0, None, 0):
        raise RuntimeError(f"斜基准面：选择 {partner} 失败")
    if doc2.InsertAxis2(True) is None:
        raise RuntimeError("斜基准面：InsertAxis2 创建交线轴失败")
    axis = last_axis_name(model)

    abs_rad = abs(math.radians(float(angle_deg)))
    signed_rad = math.radians(float(angle_deg))
    candidates = [(abs_rad, False), (abs_rad, True)]
    if signed_rad < 0.0:
        candidates.append((signed_rad, False))

    observed_normals = []
    for ang_rad, flip_dir in candidates:
        clear_selection(model)
        if not ext.SelectByID2(base, "PLANE", 0, 0, 0, False, 0, None, 0):
            raise RuntimeError(f"斜基准面：再次选择 {base} 失败")
        if not ext.SelectByID2(axis, "AXIS", 0, 0, 0, True, 0, None, 0):
            raise RuntimeError(f"斜基准面：选择参考轴 {axis} 失败")
        prev_plane = last_plane_name(model)
        plane = cast(model, "IModelDoc").CreatePlaneAtAngle2(ang_rad, bool(flip_dir))
        if plane is None:
            continue
        plane_name = last_plane_name(model)
        if not plane_name or plane_name == prev_plane:
            continue

        clear_selection(model)
        if not ext.SelectByID2(plane_name, "PLANE", 0, 0, 0, False, 0, None, 0):
            continue
        sk.InsertSketch(True)
        sketch = cast(model.GetActiveSketch2(), "ISketch")
        xform = _sketch_xform(sketch) if sketch is not None else None
        if xform is None:
            sk.InsertSketch(True)
            raise RuntimeError(f"斜基准面 {plane_name} 缺少草图变换，无法保证坐标对齐")

        sw_n = refmod.sketch_normal(xform)
        align_ok = abs(sw_n[0] * n_rot[0] + sw_n[1] * n_rot[1] + sw_n[2] * n_rot[2])
        align_wrong = abs(sw_n[0] * n_neg[0] + sw_n[1] * n_neg[1] + sw_n[2] * n_neg[2])
        origin_in_sk = _sketch_pt(xform, target_origin)
        plane_err_mm = abs(origin_in_sk[2]) * 1000.0
        observed_normals.append((flip_dir, sw_n, round(align_ok, 6), round(plane_err_mm, 4)))

        if (1.0 - align_ok) < 1e-4 and align_ok >= align_wrong - 1e-9 and plane_err_mm < 0.05:
            return plane_name, sketch, xform, sw_n, target_origin, u_rot, v_rot, n_rot

        # Wrong tilt side: close & remove the empty probe sketch + candidate plane before retrying.
        sk.InsertSketch(True)
        bad_sk = last_sketch_name(model)
        try:
            clear_selection(model)
            if bad_sk:
                ext.SelectByID2(bad_sk, "SKETCH", 0, 0, 0, False, 0, None, 0)
            ext.SelectByID2(plane_name, "PLANE", 0, 0, 0, bool(bad_sk), 0, None, 0)
            ext.DeleteSelection2(0)
        except Exception:
            pass

    raise RuntimeError(
        f"CreatePlaneAtAngle2 法向校验失败（{key[0]}+{float(plane_offset_mm or 0.0):g}mm, "
        f"{key[1]}={angle_deg:g}°, target_n={tuple(round(v, 5) for v in n_rot)}, "
        f"observed={observed_normals}）"
    )


def create_angled_plane_at(model, base_plane: str, plane_offset_mm: float,
                           tilt_axis: str, angle_deg: float, origin=None) -> str:
    """Create a normal-verified datum plane rotated by angle_deg around tilt_axis."""
    plane_name, _, _, _, _, _, _, _ = _create_and_open_angled_sketch(
        model, base_plane, plane_offset_mm, tilt_axis, angle_deg, origin=origin,
    )
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    probe_sk = last_sketch_name(model)
    if probe_sk:
        try:
            clear_selection(model)
            ext = cast(model.Extension, "IModelDocExtension")
            if ext.SelectByID2(probe_sk, "SKETCH", 0, 0, 0, False, 0, None, 0):
                ext.DeleteSelection2(0)
        except Exception:
            pass
    return plane_name


def angled_feature(model, base_plane: str, plane_offset_mm: float, tilt_axis: str,
                   tilt_angle: float, profile: dict, depth_mm: float | None, *,
                   mode: str = "extrude", reverse: bool = False,
                   merge: bool = True, draft_angle: float = 0.0, origin=None):
    """Extrude or cut any closed profile on an offset + angled datum plane (exact OCC parity)."""
    sk = cast(model.SketchManager, "ISketchManager")
    _, _, xform, sw_n, target_origin, u_rot, v_rot, n_rot = _create_and_open_angled_sketch(
        model, base_plane, plane_offset_mm, tilt_axis, tilt_angle, origin=origin,
    )

    def _map_uv(u: float, v: float):
        wx = target_origin[0] + u * u_rot[0] + v * v_rot[0]
        wy = target_origin[1] + u * u_rot[1] + v * v_rot[1]
        wz = target_origin[2] + u * u_rot[2] + v * v_rot[2]
        return _sketch_pt(xform, (wx, wy, wz))

    try:
        _draw_profile_with_mapper(sk, profile, _map_uv)
    finally:
        sk.InsertSketch(True)

    fm = cast(model.FeatureManager, "IFeatureManager")
    draft_rad = math.radians(float(draft_angle or 0.0))
    n_dot = sw_n[0] * n_rot[0] + sw_n[1] * n_rot[1] + sw_n[2] * n_rot[2]

    if mode == "cut":
        # OCC cuts along (+1 if reverse else -1) * n_rot; SW FeatureCut3(Dir=False) cuts along -sw_n.
        want_sgn = 1.0 if reverse else -1.0
        cut_dir = (want_sgn * n_dot) > 0.0
        feat = fm.FeatureCut3(
            True, False, bool(cut_dir),
            1 if depth_mm is None else 0, 0,
            0.0 if depth_mm is None else mm_to_m(float(depth_mm)), 0.0,
            abs(draft_rad) > 1e-9, False, False, False,
            abs(draft_rad), 0.0,
            False, False, False, False,
            False, False, True, False, True, False,
            0, 0.0, False,
        )
        if feat is None:
            raise RuntimeError(f"斜基准面切除失败（{base_plane} {tilt_axis}={tilt_angle:g}°）")
        rebuild(model)
        return feat, None

    # OCC extrudes along (-1 if reverse else +1) * n_rot; SW FeatureExtrusion3(Dir=False) extrudes along +sw_n.
    want_sgn = -1.0 if reverse else 1.0
    ext_dir = (want_sgn * n_dot) < 0.0
    feat = fm.FeatureExtrusion3(
        True, False, bool(ext_dir),
        0, 0,
        mm_to_m(float(depth_mm)), 0.0,
        abs(draft_rad) > 1e-9, False,
        False, False,
        abs(draft_rad), 0.0,
        False, False, False, False,
        bool(merge), True, True,
        0, 0.0, False,
    )
    if feat is None:
        raise RuntimeError(f"斜基准面拉伸失败（{base_plane} {tilt_axis}={tilt_angle:g}°）")
    d = want_sgn * float(depth_mm)
    xs, ys, zs = [], [], []
    for (u, v) in refmod.profile_points_mm(profile):
        wx = target_origin[0] + u * u_rot[0] + v * v_rot[0]
        wy = target_origin[1] + u * u_rot[1] + v * v_rot[1]
        wz = target_origin[2] + u * u_rot[2] + v * v_rot[2]
        for k in (0, 1):
            xs.append(wx + n_rot[0] * d * k)
            ys.append(wy + n_rot[1] * d * k)
            zs.append(wz + n_rot[2] * d * k)
    bounds = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)) if xs else None
    rebuild(model)
    return feat, bounds


def circular_pattern(model, source: str, center_xy_mm, count: int,
                     angle_deg: float = 360.0, reverse: bool = False):
    """FeatureCircularPattern5：圆周边 mark=1，种子特征 mark=4。"""
    import math
    clear_selection(model)
    edge = find_circular_edge_at(model, center_xy_mm)
    if edge is None:
        raise RuntimeError(f"圆周阵列找不到圆心 {center_xy_mm} 的圆边作轴")
    if not cast(edge, "IEntity").Select2(False, 1):     # 轴 mark=1
        raise RuntimeError("圆周阵列轴边选择失败")
    _select_sources(model, source, mark=4)
    fm = cast(model.FeatureManager, "IFeatureManager")
    feat = fm.FeatureCircularPattern5(
        int(count), math.radians(float(angle_deg)), bool(reverse), "",
        True, True, False, False,
        False, False,
        int(count), math.radians(float(angle_deg)), "", True,
    )
    if feat is None:
        raise RuntimeError("FeatureCircularPattern5 返回空")
    return feat


