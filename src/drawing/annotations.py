# -*- coding: utf-8 -*-
"""从 Schema v2 特征树生成图纸标注文字（沉孔/锥沉孔/螺纹/阵列/倒角/回转/球）。

只做**文字回调**（不冒充关联尺寸）：关联尺寸仍由 dimensions.py 按几何点选
生成；这里补齐那些 API 不擅长、但图纸必须写出来的信息。

输出是 [{"kind": "...", "text": "..."}]，由 pipeline 交给
`dimensions.add_callout_notes()` 统一排版。
"""

from __future__ import annotations

try:
    from core.references import profile_points_mm
except ImportError:                       # 从项目根 import src.drawing...
    from src.core.references import profile_points_mm


def _hole_signature(f: dict) -> tuple:
    return (
        str(f.get("type", "simple")),
        round(float(f.get("diameter") or 0), 4),
        str(f.get("spec") or ""),
        round(float(f.get("cb_diameter") or 0), 4),
        round(float(f.get("cb_depth") or 0), 4),
        round(float(f.get("cs_diameter") or 0), 4),
        round(float(f.get("cs_angle") or 0), 4),
    )


def count_holes(feats: list) -> dict:
    """按孔签名统计总孔数（把阵列展开成实际个数）。"""
    by_id = {f.get("id"): f for f in feats if isinstance(f, dict) and f.get("id")}
    counts: dict[tuple, int] = {}

    def add(sig, n):
        counts[sig] = counts.get(sig, 0) + int(n)

    for f in feats:
        if isinstance(f, dict) and f.get("op") == "hole":
            add(_hole_signature(f), len(f.get("positions") or []))

    for f in feats:
        if not isinstance(f, dict) or f.get("op") != "pattern":
            continue
        extra = int(f.get("count", 1)) - 1
        if extra <= 0:
            continue
        sources = f.get("source")
        if not isinstance(sources, list):
            sources = [sources]
        for sid in sources:
            src = by_id.get(sid)
            if src and src.get("op") == "hole":
                add(_hole_signature(src), extra * len(src.get("positions") or []))
    return counts


def hole_text(sig: tuple, n: int) -> str:
    htype, dia, spec, cb_d, cb_depth, cs_d, cs_ang = sig
    prefix = f"{n}×" if n > 1 else ""
    if htype == "counterbore" and cb_d > 0:
        return f"{prefix}Ø{dia:g} 沉孔Ø{cb_d:g}×{cb_depth:g}"
    if htype == "countersink" and cs_d > 0:
        return f"{prefix}Ø{dia:g} 锥沉孔Ø{cs_d:g}×{cs_ang:g}°"
    if htype == "threaded":
        return f"{prefix}{spec or f'M{dia:g}'}"
    return f"{prefix}Ø{dia:g}"


def revolve_text(f: dict) -> str:
    """回转体：外径×长度（整周）；拿不准就写“回转体”。"""
    prof = f.get("profile") or {}
    try:
        pts = profile_points_mm(prof)
    except Exception:
        return "回转体"
    if not pts:
        return "回转体"
    axis = f.get("axis", "x")
    if isinstance(axis, str):
        kind = axis.lower()
    elif isinstance(axis, dict):
        kind = axis.get("kind")
    else:
        kind = None
    if kind == "x":
        r = max(abs(py) for _px, py in pts)
        length = max(px for px, _py in pts) - min(px for px, _py in pts)
    elif kind == "y":
        r = max(abs(px) for px, _py in pts)
        length = max(py for _px, py in pts) - min(py for _px, py in pts)
    else:
        return "回转体"
    return f"Ø{2 * r:g}×{length:g}"


def build_callouts(instr: dict) -> list[dict]:
    """返回 v2 指令对应的图纸文字标注列表（去重、保持稳定顺序）。"""
    if str(instr.get("version")) != "2.0":
        return []
    feats = [f for f in (instr.get("features") or []) if isinstance(f, dict)]
    out: list[dict] = []
    seen: set[tuple] = set()

    def add(kind: str, text: str, key: tuple = None):
        key = key or (kind, text)
        if key in seen:
            return
        seen.add(key)
        out.append({"kind": kind, "text": text})

    for sig, n in count_holes(feats).items():
        # 单个光孔的 Ø 已由关联尺寸/文字尺寸覆盖，这里只补“多孔计数”和特殊孔
        if sig[0] == "simple" and n <= 1:
            continue
        add("hole", hole_text(sig, n), key=("hole", sig))

    for f in feats:
        if f.get("op") == "sphere":
            add("sphere", f"SØ{float(f['diameter']):g}")
        elif f.get("op") == "revolve":
            add("revolve", revolve_text(f), key=("revolve", f.get("id")))

    for f in feats:
        if f.get("op") == "chamfer":
            d = float(f.get("distance", 0))
            a = float(f.get("angle", 45))
            text = f"C{d:g}" if abs(a - 45.0) < 1e-9 else f"C{d:g}×{a:g}°"
            add("chamfer", text, key=("chamfer", round(d, 4), round(a, 4)))

    for f in feats:
        if f.get("op") == "extrude" and f.get("tilt_angle"):
            add("tilt", f"斜面 {abs(float(f['tilt_angle'])):g}°",
                key=("tilt", round(abs(float(f["tilt_angle"])), 4)))
        draft = f.get("draft_angle")
        if f.get("op") in ("extrude", "cut") and draft:
            add("draft", f"拔模 {abs(float(draft)):g}°",
                key=("draft", round(abs(float(draft)), 4)))

    return out
