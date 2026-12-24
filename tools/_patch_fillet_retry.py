# -*- coding: utf-8 -*-
"""fillet_edges：失败后 rebuild+重选重试一次。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/api_functions.py")
t = p.read_bytes().decode("utf-8")
if "重建+重选重试" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


old = '''def fillet_edges(model, edges, radius_mm: float):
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
    return feat, via'''
new = '''def fillet_edges(model, edges, radius_mm: float):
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
        try:
            feat, via = feature_fillet(fm, mm_to_m(float(radius_mm)), len(edges))
            rebuild(model)
            return feat, via
        except Exception as exc:
            last = exc
            rebuild(model)               # 清理失败尝试的悬挂状态
    raise RuntimeError(
        f"圆角失败（含重建+重选重试, {len(edges)} 条边）: {last}")'''
oc, nc = crlf(old), crlf(new)
if t.count(oc) != 1:
    print("FAIL count", t.count(oc))
    sys.exit(1)
p.write_bytes(t.replace(oc, nc).encode("utf-8"))
print("OK")
