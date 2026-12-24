# -*- coding: utf-8 -*-
"""builder fillet/cut 补丁（修正锚点版）。CRLF 安全。"""
import sys
from pathlib import Path


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")
if "side_circle" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)

reps = []

reps.append((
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
                api.set_feature_name(feat, fid)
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
                    # 圆轮廓/带拔模特征的交接圆边（未注圆角 R2~R3 的主要场景）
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

reps.append((
    '''        elif op == "cut":
            depth = None if f.get("through") else f.get("depth")
            if info is not None:''',
    '''        elif op == "cut":
            depth = None if f.get("through") else f.get("depth")
            side_circle = None
            if info is None and f.get("plane") == "right" and not f.get("reverse"):
                # 侧平面（右视）切除：合成面引用。选面点默认轮廓中心，
                # 同轴逐段切除时中心可能已是空腔 —— 用 pick 显式指定（如 [0,11]）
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

fails = []
for i, (o, n) in enumerate(reps, 1):
    oc, nc = crlf(o), crlf(n)
    cnt = t.count(oc)
    if cnt != 1:
        fails.append((i, cnt))
        continue
    t = t.replace(oc, nc)
if fails:
    print("FAIL", fails)
    sys.exit(1)
p.write_bytes(t.encode("utf-8"))
print("OK", len(reps))
