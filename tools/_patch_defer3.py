# -*- coding: utf-8 -*-
"""补齐 deferred_fillets 初始化 + fillet 分支延后登记。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")
if "deferred_fillets = []" in t:
    print("[SKIP] 初始化已存在")


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


ok = True

r1_old = '''    junctions_done = []  # 两段式埋入交接记录
    prev_vol = None      # 逐特征体积（体积单调性检查）'''
r1_new = '''    junctions_done = []  # 两段式埋入交接记录
    deferred_fillets = []  # 延后圆角（top/bottom 圆边）：主体完成后在最终几何上重找边再倒
    prev_vol = None      # 逐特征体积（体积单调性检查）'''
if t.count(crlf(r1_old)) == 1:
    t = t.replace(crlf(r1_old), crlf(r1_new))
    print("[OK] init")
else:
    print("[FAIL] init anchor")
    ok = False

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
if t.count(crlf(r2_old)) == 1:
    t = t.replace(crlf(r2_old), crlf(r2_new))
    print("[OK] fillet branch")
else:
    print("[FAIL] fillet branch anchor")
    ok = False

if ok:
    p.write_bytes(t.encode("utf-8"))

sys.exit(0 if ok else 1)
