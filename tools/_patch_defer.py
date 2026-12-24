# -*- coding: utf-8 -*-
"""圆边圆角延后到主体完成后执行（建模中段创建不生效，完成态实测可靠）。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")
if "延后到主体完成后" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


# 1) 循环前初始化
r1_old = '''    junctions_done = []  # 两段式埋入交接记录
    prev_vol = None      # 逐特征体积（体积单调性检查）'''
r1_new = '''    junctions_done = []  # 两段式埋入交接记录
    deferred_fillets = []  # 延后圆角（top/bottom 圆边）：主体完成后在最终几何上重找边再倒
    prev_vol = None      # 逐特征体积（体积单调性检查）'''
c1 = t.count(crlf(r1_old)) == 1
if c1:
    t = t.replace(crlf(r1_old), crlf(r1_new))

# 2) fillet 分支：圆边目标改为延后登记
r2_old = '''            try:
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
                    continue'''
r2_new = '''            try:
                if face in ("top_edges", "top", "bottom_edges", "bottom"):
                    # 圆边圆角延后到主体完成后执行：建模中段在该交接边上创建
                    # 圆角特征偶发不生效（ΔV=0），完成态重找边实测可靠
                    deferred_fillets.append((path, fid, f, src, face))
                    print(f"[build-v2] {fid} 圆角 R{f['radius']:g} 延后到主体完成后")
                    continue'''
c2 = t.count(crlf(r2_old)) == 1
if c2:
    t = t.replace(crlf(r2_old), crlf(r2_new))

# 3) 循环结束后、最终 rebuild 前应用延后圆角
r3_old = '''        else:
            warnings.append(f"{path}: 未知 op {op!r}，跳过")

    api.rebuild(model)'''
r3_new = '''        else:
            warnings.append(f"{path}: 未知 op {op!r}，跳过")

    # 延后圆角：在完成态几何上重找边再倒（细节最后）
    for (_dp, _dfid, _df, _dsrc, _dface) in deferred_fillets:
        try:
            z_edge = float(_dsrc["z1"] if _dface.startswith("top") else _dsrc["z0"])
            edges = _edges_on_profile_at_z(
                api.find_edges_at_z(model, z_edge), _dsrc["profile"])
            if not edges:
                warnings.append(f"{_dp}: 延后圆角没有找到边")
                continue
            feat, _via = _step(model, f"{_dp} 圆角 R{_df['radius']:g}",
                               lambda e=edges, r=_df["radius"]: api.fillet_edges(
                                   model, e, r))
            api.set_feature_name(feat, _dfid)
            print(f"[build-v2] {_dfid} 延后圆角 R{_df['radius']:g} ({len(edges)} 条边)")
        except Exception as exc:
            warnings.append(f"{_dp}: {exc}")

    api.rebuild(model)'''
c3 = t.count(crlf(r3_old)) == 1
if c3:
    t = t.replace(crlf(r3_old), crlf(r3_new))

if not (c1 and c2 and c3):
    print("FAIL", c1, c2, c3)
    sys.exit(1)
p.write_bytes(t.encode("utf-8"))
print("OK 3")
