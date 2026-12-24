# -*- coding: utf-8 -*-
"""builder.py 三处修正：mode 语义调用点 + 侧平面 state。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


reps = [
    # 1) extrude 两个分支的 additive=True → 按 merge 区分 add/new
    ('''                feat = _step(model, f"{path} 拉伸",
                             lambda f=f, info=eff_info, d=eff_depth: api.extrude_on_ref(
                                 model, info, f["profile"], d,
                                 f.get("merge", True), f.get("draft_angle", 0.0),
                                 f.get("reverse", False)))
                states[fid] = refmod.extrude_state_from_face(
                    eff_info, f["profile"], eff_depth)
                states[fid].update(op="extrude",
                                   circle=layering.profile_circle(f["profile"]))''',
     '''                feat = _step(model, f"{path} 拉伸",
                             lambda f=f, info=eff_info, d=eff_depth: api.extrude_on_ref(
                                 model, info, f["profile"], d,
                                 f.get("merge", True), f.get("draft_angle", 0.0),
                                 f.get("reverse", False)))
                states[fid] = refmod.extrude_state_from_face(
                    eff_info, f["profile"], eff_depth)
                states[fid].update(op="extrude",
                                   circle=layering.profile_circle(f["profile"]))
                _mode = "add" if f.get("merge", True) else "new"'''),
    ('''            prev_vol, _iss = _post_body_check(model, fid, prev_vol, additive=True)
            warnings.extend(_iss)
            if os.environ.get("AIMR_DEBUG_REFS"):''',
     '''            prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                              mode="add" if f.get("merge", True) else "new")
            warnings.extend(_iss)
            if os.environ.get("AIMR_DEBUG_REFS"):'''),
    # 2) 斜向拉伸
    ('''                prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                                  additive=bool(f.get("merge", True)))
                warnings.extend(_iss)''',
     '''                prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                                  mode="add" if f.get("merge", True) else "new")
                warnings.extend(_iss)'''),
    # 3) 回转
    ('''            prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                              additive=bool(f.get("merge", True)))
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 回转''',
     '''            prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                              mode="add" if f.get("merge", True) else "new")
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 回转'''),
    # 4) 球
    ('''            prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                              additive=bool(f.get("merge", True)))
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 球''',
     '''            prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                              mode="add" if f.get("merge", True) else "new")
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 球'''),
    # 5) 切除
    ('''            prev_vol, _iss = _post_body_check(model, fid, prev_vol, additive=False)''',
     '''            prev_vol, _iss = _post_body_check(model, fid, prev_vol, mode="cut")'''),
    # 6) plane-based extrude：侧平面 state 正确建模（right 精确，top 未实测维持原样）
    ('''                states[fid] = refmod.feature_state(
                    f["profile"], f.get("start_offset", 0.0), f["depth"])
                states[fid].update(op="extrude",
                                   circle=layering.profile_circle(f["profile"]))''',
     '''                if f.get("plane", "front") == "right":
                    # 右视基准面（实测映射 u=−Z, v=Y，拉伸沿 +X）：
                    # state 按模型坐标正确记录，供 dims 期望/实体检查使用；
                    # side_plane 标记让水平截面包含性判定对其跳过（截面在 YZ 平面）
                    _u0, _v0, _u1, _v1 = layering.profile_bounds(f["profile"])
                    _s0 = float(f.get("start_offset", 0.0))
                    _d0 = float(f["depth"])
                    states[fid] = {"op": "extrude", "side_plane": "right",
                                   "bounds": (_s0, _v0, _s0 + _d0, _v1),
                                   "z0": -_u1, "z1": -_u0, "circle": None}
                else:
                    states[fid] = refmod.feature_state(
                        f["profile"], f.get("start_offset", 0.0), f["depth"])
                    states[fid].update(op="extrude",
                                       circle=layering.profile_circle(f["profile"]))'''),
]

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
print("OK", len(reps), "replacements")
