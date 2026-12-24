# -*- coding: utf-8 -*-
"""cut_circles_on_ref：pick 选点优先 + 切向自动翻转重试。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/api_functions.py")
t = p.read_bytes().decode("utf-8")
if "切向自动翻转" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


old = '''    positions = [refmod.local_uv_to_model(info, u, v) for u, v in positions_uv]
    u0, v0 = positions_uv[0]
    # 选面用第一个孔位（避免面中心恰好是已有孔）
    pick = refmod.local_uv_to_model(info, u0, v0)
    clear_selection(model)
    if not select_face_by_point(model, mm_to_m(pick[0]), mm_to_m(pick[1]),
                                mm_to_m(pick[2])):
        # 回退到面中心
        if not select_face_by_ref(model, info):
            raise RuntimeError(f"面引用选面失败（孔位 {pick}）")'''
new = '''    positions = [refmod.local_uv_to_model(info, u, v) for u, v in positions_uv]
    u0, v0 = positions_uv[0]
    # 选面顺序：info["pick"]（同轴逐段切除时中心可能是空腔，需显式选点）
    # → 第一个孔位 → 面引用候选点
    picks = []
    if info.get("pick") is not None:
        picks.append(refmod.local_uv_to_model(info, *info["pick"]))
    picks.append(refmod.local_uv_to_model(info, u0, v0))
    clear_selection(model)
    sel_ok = False
    for pick in picks:
        if select_face_by_point(model, mm_to_m(pick[0]), mm_to_m(pick[1]),
                                mm_to_m(pick[2])):
            sel_ok = True
            break
    if not sel_ok:
        # 回退到面引用候选点
        if not select_face_by_ref(model, info):
            raise RuntimeError(f"面引用选面失败（孔位 {picks[-1]}）")'''
r1_ok = t.count(crlf(old)) == 1
if r1_ok:
    t = t.replace(crlf(old), crlf(new))

old2 = '''    feat = fm.FeatureCut3(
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
        raise RuntimeError(f"面引用孔切除失败（Ø{diameter_mm}, {positions_uv}）")
    return feat'''
new2 = '''    # 切向自动翻转：面法向朝向因曲面生成方式而异（回转体端面可能与拉伸面
    # 相反），默认方向切空（返回 None）时翻转一次重试
    feat = None
    for flip in (bool(reverse), not bool(reverse)):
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
    return feat'''
r2_ok = t.count(crlf(old2)) == 1
if r2_ok:
    t = t.replace(crlf(old2), crlf(new2))

if not (r1_ok and r2_ok):
    print("FAIL", r1_ok, r2_ok)
    sys.exit(1)
p.write_bytes(t.encode("utf-8"))
print("OK 2")
