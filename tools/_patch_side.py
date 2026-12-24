# -*- coding: utf-8 -*-
"""补齐侧平面孔/切除 + fillet 圆边支持 + pick 选点。CRLF 安全。"""
import sys
from pathlib import Path


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


def patch(rel, reps, optional=False):
    p = Path(rel)
    t = p.read_bytes().decode("utf-8")
    fails = []
    for i, (o, n) in enumerate(reps, 1):
        oc, nc = crlf(o), crlf(n)
        cnt = t.count(oc)
        if cnt != 1:
            fails.append((i, cnt))
            continue
        t = t.replace(oc, nc)
    if fails and not optional:
        print(f"[FAIL] {rel}: {fails}")
        return False
    if fails:
        print(f"[SKIP] {rel}: {fails}")
        return True
    p.write_bytes(t.encode("utf-8"))
    print(f"[OK] {rel}: {len(reps)} reps")
    return True


ok = True

# =========== api_functions.py ===========
API = []

# 1) select_face_by_ref 支持 info["pick"] 显式选点（优先）
API.append((
    '''def select_face_by_ref(model, info: dict) -> bool:
    """按面引用解析出的点选面；中心落在孔上时自动换点重试。"""
    for x, y, z in _face_pick_candidates(info):
        if select_face_by_point(model, mm_to_m(x), mm_to_m(y), mm_to_m(z)):
            return True
    return False''',
    '''def select_face_by_ref(model, info: dict) -> bool:
    """按面引用解析出的点选面；中心落在孔上时自动换点重试。

    info["pick"]（uv，可选）优先尝试 —— 供同轴逐段切除等"中心点已是空腔"的
    场景显式指定选点（如阀体2 阶梯内腔的 [0,11]）。
    """
    cands = []
    if info.get("pick") is not None:
        cands.append(refmod.local_uv_to_model(info, *info["pick"]))
    cands += _face_pick_candidates(info)
    for x, y, z in cands:
        if select_face_by_point(model, mm_to_m(x), mm_to_m(y), mm_to_m(z)):
            return True
    return False'''))

# 2) simple_hole2（native 版收编） + fillet_edges
API.append((
    '''def volume_m3(model):
    """读取实体体积（m³）；拿不到返回 None。用于 v2 多级特征的自检。"""''',
    '''def simple_hole2(model, point_mm, diameter_mm: float, depth_mm: float):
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


def fillet_edges(model, edges, radius_mm: float):
    """对已筛选的边集合做等半径圆角（选中边 + FeatureFillet）。返回 (feat, via)。"""
    if not edges:
        raise RuntimeError("圆角边集合为空")
    clear_selection(model)
    for i, edge in enumerate(edges):
        if not cast(edge, "IEntity").Select4(i > 0, None):
            raise RuntimeError(f"Select4 选中第 {i + 1} 条圆角边失败")
    fm = cast(model.FeatureManager, "IFeatureManager")
    feat, via = feature_fillet(fm, mm_to_m(float(radius_mm)), len(edges))
    rebuild(model)
    return feat, via


def volume_m3(model):
    """读取实体体积（m³）；拿不到返回 None。用于 v2 多级特征的自检。"""'''))

ok &= patch("src/core/api_functions.py", API)

# =========== builder.py ===========
BLD = []

# 3) fillet 分支支持 top_edges/bottom_edges（圆轮廓可用，与 chamfer 同一套选边）
BLD.append((
    '''        elif op == "fillet":
            target = str(f.get("target", "base.vertical_corners"))
            tid = target.split(".", 1)[0]
            src = states.get(tid) or next(iter(states.values()), None)
            if src is None or src["profile"].get("type") == "circle":
                warnings.append(f"{path}: 目标 {target} 不支持竖直棱圆角，跳过")
                continue
            corners = _corner_points_mm(src["profile"])
            depth = float(src["z1"] - src["z0"])
            try:
                feat, _via = _step(model, f"{path} 圆角 R{f['radius']:g}",
                                   lambda: api.fillet_vertical_edges(
                                       model, corners, depth, f["radius"]))
                api.set_feature_name(feat)
            except Exception as exc:
                warnings.append(f"{path}: {exc}")''',
    '''        elif op == "fillet":
            target = str(f.get("target", "base.vertical_corners"))
            tid, _, face = target.partition(".")
            face = face or "vertical_corners"
            src = states.get(tid) or next(iter(states.values()), None)
            if src is None:
                warnings.append(f"{path}: 圆角目标 {tid} 没有几何状态，跳过")
                continue
            try:
                if face in ("top_edges", "top", "bottom_edges", "bottom"):
                    # 圆轮廓/带拔模特征交接圆边（未注圆角 R2~R3 的主要场景）
                    z_edge = float(src["z1"] if face.startswith("top") else src["z0"])
                    edges = _edges_on_profile_at_z(
                        api.find_edges_at_z(model, z_edge), src["profile"])
                    if not edges:
                        warnings.append(f"{path}: 圆角目标 {target} 没有找到边")
                        continue
                    feat, _via = _step(model, f"{path} 圆角 R{f['radius']:g}",
                                       lambda: api.fillet_edges(
                                           model, edges, f["radius"]))
                    api.set_feature_name(feat, fid)
                    print(f"[build-v2] {fid} 圆角 R{f['radius']:g} ({len(edges)} 条边)")
                    continue
                if src["profile"].get("type") == "circle":
                    warnings.append(f"{path}: 圆轮廓不支持竖直棱圆角，跳过")
                    continue
                corners = _corner_points_mm(src["profile"])
                depth = float(src["z1"] - src["z0"])
                feat, _via = _step(model, f"{path} 圆角 R{f['radius']:g}",
                                   lambda: api.fillet_vertical_edges(
                                       model, corners, depth, f["radius"]))
                api.set_feature_name(feat, fid)
                print(f"[build-v2] {fid} 圆角 R{f['radius']:g} 竖直棱")
            except Exception as exc:
                warnings.append(f"{path}: {exc}")'''))

# 4) cut 分支：侧平面（right）切除 —— 合成面引用（pick 选点），圆轮廓走 cut_circles_on_ref
BLD.append((
    '''        elif op == "cut":
            depth = None if f.get("through") else f.get("depth")
            if info is not None:''',
    '''        elif op == "cut":
            depth = None if f.get("through") else f.get("depth")
            side_circle = None
            if info is None and f.get("plane") == "right" and not f.get("reverse"):
                # 侧平面（右视）切除：合成面引用。选面点默认轮廓中心，
                # 同轴逐段切除时中心可能是空腔 —— 用 pick 显式指定（如 [0,11]）
                start = float(f.get("start_offset", 0.0))
                prof = f["profile"]
                if prof.get("type") == "circle":
                    cxx, cyy, rr = (float(prof["cx"]), float(prof["cy"]),
                                    float(prof["r"]))
                else:
                    _b = layering.profile_bounds(prof)
                    cxx, cyy = (_b[0] + _b[2]) / 2.0, (_b[1] + _b[3]) / 2.0
                    rr = max(_b[2] - _b[0], _b[3] - _b[1]) / 2.0
                u_pick, v_pick = (f.get("pick") or [cxx, cyy])
                kind = "left" if start <= 1e-9 else "right"
                info = {"target": fid, "kind": kind,
                        "point": (start, u_pick, v_pick),
                        "pick": (u_pick, v_pick),
                        "normal": (-1.0, 0.0, 0.0) if kind == "left" else (1.0, 0.0, 0.0),
                        "bounds": (0.0, cyy - rr - 5.0, 0.0, cyy + rr + 5.0),
                        "z0": cxx - rr - 5.0, "z1": cxx + rr + 5.0,
                        "is_z_normal": False}
                if prof.get("type") == "circle":
                    side_circle = (cxx, cyy, rr)
                print(f"[build-v2] {fid} 侧平面切除 @{kind}面 x={start:g} "
                      f"pick=({u_pick:g},{v_pick:g})")
            if info is not None:
                if side_circle is not None:
                    _scx, _scy, _srr = side_circle
                    feat = _step(model, f"{path} 切除",
                                 lambda: api.cut_circles_on_ref(
                                     model, info, [[_scx, _scy]], _srr * 2.0, depth,
                                     reverse=f.get("reverse", False)))
                else:'''))

ok &= patch("src/core/builder.py", BLD)

# =========== schema.py：cut/hole 可选 pick 字段 ===========
SCH = []
SCH.append((
    '''        draft = _num(errors, f.get("draft_angle", 0), f"features[{i}].draft_angle")
        if draft is None:
            return None''',
    '''        pick = f.get("pick")
        if pick is not None:
            if (not isinstance(pick, (list, tuple)) or len(pick) != 2):
                _err(errors, f"features[{i}].pick 必须是 [u,v]")
                return None
            pu = _num(errors, pick[0], f"features[{i}].pick[0]")
            pv = _num(errors, pick[1], f"features[{i}].pick[1]")
            if pu is None or pv is None:
                return None
            out["pick"] = [pu, pv]
        draft = _num(errors, f.get("draft_angle", 0), f"features[{i}].draft_angle")
        if draft is None:
            return None'''))
ok &= patch("src/core/schema.py", SCH)

sys.exit(0 if ok else 1)
