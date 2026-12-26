# -*- coding: utf-8 -*-
"""Natural-Language & Structured Blueprint Geometric Requirements Extractor.

Extracted from `occ_acceptance.py` (P2 modular architecture):
  - Parses Chinese/English mechanical part requirements (envelope bounds, axes,
    stepped shafts, holes, linear/rect/PCD arrays, counterbores, pockets,
    machining entry faces, fillets/chamfers, and wall/floor limits).
  - Merges explicit structured blueprint requirements and builds Constraint IR
    provenance via `nl_constraint_parser`.

Zero Gmsh/OpenCASCADE or SolidWorks COM calls.
"""

from __future__ import annotations

import math
import re
from typing import Any

try:
    from core import nl_constraint_parser
    from core.occ_step_measurement import _AXIS_NAMES, _PERP_AXES
except ImportError:
    from src.core import nl_constraint_parser
    from src.core.occ_step_measurement import _AXIS_NAMES, _PERP_AXES


_NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
_POS_NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
_CN_COUNT_MAP = {
    "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
    "七": 7, "八": 8, "九": 9, "十": 10, "十二": 12,
}


def _extract_entry_direction(clause: str, default_axis: str = "z") -> tuple[str | None, str | None]:
    """R10.3 Parse machining entry face & direction (`axis`, `'max'|'min'`) from CN/EN clause.

    Strips part-datum anchor phrases like '底面在 Z=0' / '底面在 XY 平面' first so they never
    false-trigger a bottom-entry machining direction!
    """
    if not clause:
        return None, None
    s = re.sub(r"底面在\s*(?:Z\s*=\s*" + _NUM + r"|XY\s*平面)", "", str(clause), flags=re.I)
    s = re.sub(r"(?:穿到|贯通到?|打穿|穿透)\s*(?:底面|顶面)", "", s)
    # Explicit side-face / axis-specific entry directions first (most specific!)
    if re.search(r"右侧面|右端面|右边面|从右侧|从右向左|右面(?:打|钻|切|开|沉|向)|(?<![A-Za-z0-9])\+\s*X\s*(?:面|端面?|侧面?)|from\s+right|right\s+face", s, re.I):
        return "x", "max"
    if re.search(r"左侧面|左端面|左边面|从左侧|从左向右|左面(?:打|钻|切|开|沉|向)|(?<![A-Za-z0-9])-\s*X\s*(?:面|端面?|侧面?)|from\s+left|left\s+face", s, re.I):
        return "x", "min"
    if re.search(r"后侧面|后端面|背面(?:打|钻|切|开|沉|向|进|盲|槽|腔)|从背面|从后向前|(?<![A-Za-z0-9])\+\s*Y\s*(?:面|端面?|侧面?)|from\s+back|back\s+face", s, re.I):
        return "y", "max"
    if re.search(r"前侧面|前端面|正面(?:打|钻|切|开|沉|向|进|盲|槽|腔)|从正面|从前向后|(?<![A-Za-z0-9])-\s*Y\s*(?:面|端面?|侧面?)|from\s+front|front\s+face", s, re.I):
        return "y", "min"
    # Z-axis top (+Z max) vs bottom (-Z min)
    if re.search(r"从底面|由底面|在底面|于底面|底面(?:打|钻|切|开|沉|向|进|盲|槽|腔|孔)|下表面|下端面|从下向上|由下向上|向上(?:切|钻|打|铣|开)|(?<![A-Za-z0-9])-\s*Z\s*(?:面|端面?|侧面?)|from\s+bottom|bottom\s+face", s, re.I):
        return "z", "min"
    if re.search(r"顶面|上表面|上端面|顶部(?:打|钻|切|开|沉|向|进|盲|槽|腔)|从顶面|由顶面|从上向下|由上向下|向下(?:切|钻|打|铣|开)|(?<![A-Za-z0-9])\+\s*Z\s*(?:面|端面?|侧面?)|from\s+top|top\s+face", s, re.I):
        return "z", "max"
    return None, None


_COUNTERBORE_EN_RE = re.compile(
    rf"\b(?:counterbore|CB)\s*(?:(?:dia(?:meter)?\.?|直径|孔径)\s*)?[ØΦφ]?\s*({_POS_NUM})\s*(?:mm|毫米)?"
    rf"\s*(?:[,，]\s*)?(?:(?:depth\b|深度?)\s*(?:of\b|is\b|为|是|=|:)?\s*|[×xX]\s*)({_POS_NUM})",
    re.I,
)


def _extract_counterbore_spec(clause: str) -> tuple[dict[str, float] | None, float | None]:
    """Parse counterbore outer (cb_diameter_mm, cb_depth_mm) and inner through/pilot diameter."""
    m_en = _COUNTERBORE_EN_RE.search(clause)
    if m_en:
        pilot_text = clause[:m_en.start()] + " " + clause[m_en.end():]
        pilot = r"(?:through(?:[\s-]+all)?[\s-]+(?:bore|holes?)|pilot(?:[\s-]+(?:bore|holes?))?|通孔|底孔|小孔|内孔)"
        dia = rf"(?:dia(?:meter)?\.?|直径|孔径|[ØΦφ])\s*({_POS_NUM})"
        m_pilot = re.search(rf"{pilot}\s*{dia}|{dia}\s*(?:mm|毫米)?\s*(?:的)?{pilot}", pilot_text, re.I)
        if m_pilot:
            in_d = float(m_pilot.group(1) or m_pilot.group(2))
            cb_d, cb_dep = map(float, m_en.groups())
            if cb_d > in_d + 0.2 and cb_dep > 0:
                return {"cb_diameter_mm": cb_d, "cb_depth_mm": cb_dep}, in_d
    if not re.search(r"沉头|沉孔|阶梯孔|平底沉", clause):
        return None, None
    # Pattern A: 沉头(直径|Ø)14 深 6 ... (通孔|底孔|配)(直径|Ø)8
    m_cb = re.search(
        rf"(?:沉头|沉孔|大孔|平底沉头?)\s*(?:直径|孔径|[ØΦφ])?\s*({_POS_NUM})\s*(?:mm|毫米)?"
        rf"[^。；;，,]*?(?:深|深度)\s*(?:为)?\s*({_POS_NUM})",
        clause,
    )
    m_in = re.search(
        rf"(?:通孔|底孔|小孔|配|内孔)\s*(?:直径|孔径|[ØΦφ])?\s*({_POS_NUM})",
        clause,
    )
    if m_cb and m_in:
        cb_d = float(m_cb.group(1))
        cb_dep = float(m_cb.group(2))
        in_d = float(m_in.group(1))
        if cb_d > in_d + 0.2 and cb_dep > 0:
            return {"cb_diameter_mm": cb_d, "cb_depth_mm": cb_dep}, in_d
    # Pattern B: Ø8 通孔配 Ø14 深 6 沉头/沉孔
    m_rev = re.search(
        rf"(?:直径|孔径|[ØΦφ])\s*({_POS_NUM})\s*(?:mm|毫米)?\s*(?:通孔|底孔|盲孔)?[^。；;]{{0,16}}"
        rf"(?:沉头|沉孔|平底沉)\s*(?:直径|孔径|[ØΦφ])?\s*({_POS_NUM})\s*(?:mm|毫米)?[^。；;，,]{{0,8}}(?:深|深度)\s*(?:为)?\s*({_POS_NUM})",
        clause,
    )
    if m_rev:
        in_d, cb_d, cb_dep = float(m_rev.group(1)), float(m_rev.group(2)), float(m_rev.group(3))
        if cb_d > in_d + 0.2 and cb_dep > 0:
            return {"cb_diameter_mm": cb_d, "cb_depth_mm": cb_dep}, in_d
    return None, None


def _extract_hole_count(clause_no_pcd: str) -> int | None:
    """Extract explicit hole count from phrases like '4个', '四个', '6×Ø8', '4-Ø10', '4处'."""
    for pat in (
        r"(?<![.\d])(\d+)\s*[×xX-]\s*(?:[ØΦφM]|直径|孔径)",
        r"(?<![.\d])([一两二三四五六七八九十\d]+)\s*(?:个|处|组)\s*(?:均布|对称|等径|普通|M\d+|沉头|通|盲|圆|安装|螺栓|定位)?",
        r"(?:共|共计|总计)\s*([一两二三四五六七八九十\d]+)\s*(?:个|处)?\s*孔",
    ):
        m = re.search(pat, clause_no_pcd)
        if m:
            cnt = _parse_cn_or_int(m.group(1))
            if cnt is not None and 1 <= cnt <= 64:
                return cnt
    if re.search(r"四角", clause_no_pcd):
        return 4
    return None


_PCD_DIAMETER = re.compile(
    rf"(?:分度圆|分布圆|PCD)\s*(?:直径)?\s*(?:为|是)?\s*[ØΦφ]?\s*({_POS_NUM})"
    rf"|(?:直径|[ØΦφ])\s*({_POS_NUM})\s*(?:mm|毫米)?\s*(?:的)?(?:分度圆|分布圆)",
    re.I,
)


def _without_pitch_and_outer_diameters(clause: str) -> str:
    return re.sub(rf"外径\s*(?:为|是)?\s*[ØΦφ]?\s*{_POS_NUM}", "", _PCD_DIAMETER.sub("", clause))


def _pitch_position_error(holes: list[dict], radius: float) -> float:
    """Minimax chord error in mm, with no prescribed starting angle."""
    angles = sorted(math.atan2(y, x) for x, y in (h["center_2d_mm"] for h in holes))
    pitch = math.tau / len(angles)
    # The best common phase lies midway between the extreme angular offsets.
    offsets = [angle - i * pitch for i, angle in enumerate(angles)]
    return 2 * radius * math.sin((max(offsets) - min(offsets)) / 4)


def _parse_cn_or_int(tok: str) -> int | None:
    s = str(tok or "").strip()
    if s.isdigit():
        return int(s)
    return _CN_COUNT_MAP.get(s)


def _find_coord_pairs(segment: str, *, axis: str = "z") -> list[list[float]]:
    """R12.2 Extract 2D hole center coordinates: supports `(25, 22)`, `(X=25, Y=22)`, `X=50、Z=38`,
    and multi-value lists along a fixed line like `along Y=60 at X=20, X=45, and X=95`."""
    ax = str(axis or "z").lower()
    u_i, v_i = _PERP_AXES.get(ax, (0, 1))
    u_ch, v_ch = _AXIS_NAMES[u_i].upper(), _AXIS_NAMES[v_i].upper()
    pairs: list[list[float]] = []

    def _add_unique(u_v: float, v_v: float) -> None:
        if not any(abs(p[0] - u_v) < 1e-4 and abs(p[1] - v_v) < 1e-4 for p in pairs):
            pairs.append([u_v, v_v])

    # 1. Named axis pairs in parens or inline: `(X=25, Y=22)` or `X=50、Z=38` or `Y=38, Z=10`
    for m in re.finditer(
        rf"(?<![A-Za-z])([XYZxyz])\s*=\s*({_NUM})\s*[、,，与和\s]+([XYZxyz])\s*=\s*({_NUM})(?!\s*(?:到|至|~|-|—|\.\.))",
        segment,
    ):
        a1, v1, a2, v2 = m.group(1).upper(), float(m.group(2)), m.group(3).upper(), float(m.group(4))
        if {a1, a2} == {u_ch, v_ch}:
            u_val = v1 if a1 == u_ch else v2
            v_val = v2 if a2 == v_ch else v1
            _add_unique(u_val, v_val)

    # 2. Multi-value list along one fixed line: e.g. `along Y=60 at unequal X positions X=20, X=45, and X=95`
    # or `在 Y=60 线上 X=20、45、95`
    for fixed_ch, vary_ch, fixed_is_u in ((v_ch, u_ch, False), (u_ch, v_ch, True)):
        m_fix = re.search(rf"(?:along|at|on|沿|在|位于)\s*{fixed_ch}\s*=\s*({_NUM})", segment, re.I)
        if m_fix:
            fix_v = float(m_fix.group(1))
            # Find 2+ explicit `vary_ch = num` or comma/顿号 list after `vary_ch=`
            vary_vals: list[float] = []
            for m_v in re.finditer(rf"(?<![A-Za-z]){vary_ch}\s*=\s*({_NUM})(?!\s*(?:到|至|~|-|—|\.\.))", segment, re.I):
                vary_vals.append(float(m_v.group(1)))
            if len(vary_vals) == 1:
                # Check comma-separated trailing numbers like `X=20、45、95`
                m_list = re.search(
                    rf"(?<![A-Za-z]){vary_ch}\s*=\s*({_NUM}(?:\s*[、,，]\s*{_NUM})+)",
                    segment,
                    re.I,
                )
                if m_list:
                    vary_vals = [float(x) for x in re.findall(_NUM, m_list.group(1))]
            if len(vary_vals) >= 2:
                for vv in vary_vals:
                    _add_unique(fix_v, vv) if fixed_is_u else _add_unique(vv, fix_v)

    # 3. Classic positional coordinate pairs `(25, 22)` (skip `(X=25, Y=22)` already handled above)
    for m in re.finditer(rf"[（(]\s*({_NUM})\s*[,，]\s*({_NUM})\s*[)）]", segment):
        _add_unique(float(m.group(1)), float(m.group(2)))
    return pairs


def _extract_clause_hole_axis(clause: str) -> str | None:
    """R12.2 Extract explicit per-clause hole drilling axis (`沿 Y 轴`, `along X axis`, `贯穿 Y=48..60`).

    Never mistakes array layout direction (`沿 X 方向...线性阵列` / `along X array`) for the drilling axis!
    """
    m_pierce = re.search(r"(?:贯穿|贯通|打穿|穿透|\bpierc(?:e[sd]?|ing)\b)\s*([XYZxyz])\s*(?:=|∈|in)\s*\[?\s*" + _NUM + r"\s*(?:\.\.|到|至|~|-|,|\bto\b)", clause, re.I)
    if m_pierce:
        return m_pierce.group(1).lower()
    # Strip array layout phrases before checking drilling axis
    cl_clean = re.sub(r"沿\s*[+-]?\s*[XYZxyz]\s*(?:轴|方向)[^，,；;。]{0,20}(?:阵列|线性|排|列|布置|分布)", "", clause, flags=re.I)
    m = re.search(r"(?:孔轴(?:沿|平行于)|沿|平行于|along)\s*(?:全局|世界)?\s*[+-]?\s*([XYZxyz])\s*(?:轴|axis)(?!\s*(?:阵列|排列|布置|分布))", cl_clean, re.I)
    if m:
        return m.group(1).lower()
    if re.search(r"竖直(?:通孔|盲孔|沉孔|孔)|垂直于底面|vertical\s+(?:through|blind)?\s*holes?", cl_clean, re.I):
        return "z"
    if re.search(r"[（(]\s*X\s*=\s*" + _NUM + r"\s*[,，]\s*Y\s*=\s*" + _NUM + r"\s*[)）]", cl_clean, re.I):
        return "z"
    if re.search(r"[（(]\s*X\s*=\s*" + _NUM + r"\s*[,，]\s*Z\s*=\s*" + _NUM + r"\s*[)）]", cl_clean, re.I):
        return "y"
    if re.search(r"[（(]\s*Y\s*=\s*" + _NUM + r"\s*[,，]\s*Z\s*=\s*" + _NUM + r"\s*[)）]", cl_clean, re.I):
        return "x"
    return None


def _extract_disjoint_through_spans(clause: str, axis: str) -> list[list[float]]:
    """Derive separate bores from explicit, non-overlapping piercing intervals."""
    pierce = r"(?:贯穿|贯通|打穿|穿透|\bpierc(?:e[sd]?|ing)\b)"
    coord_range = (
        rf"(?<![A-Za-z]){axis}\s*(?:=\s*|∈\s*|in\s+)\[?\s*({_NUM})"
        rf"\s*(?:\.\.|到|至|~|—|-|\bto\b|,)\s*(?:{axis}\s*=\s*)?({_NUM})\s*\]?"
    )
    spans = set()
    for first in re.finditer(rf"{pierce}\s*{coord_range}", clause, re.I):
        spans.add(tuple(sorted(map(float, first.groups()))))
        remaining = clause[first.end():]
        while following := re.match(rf"\s*(?:(?:[,，、]\s*)?(?:和|及|与|\band\b)|[,，、])\s*{coord_range}", remaining, re.I):
            spans.add(tuple(sorted(map(float, following.groups()))))
            remaining = remaining[following.end():]
    ordered = sorted(spans)
    if len(ordered) < 2 or any(lo >= hi for lo, hi in ordered):
        return []
    if any(left[1] >= right[0] for left, right in zip(ordered, ordered[1:])):
        return []
    return [list(span) for span in ordered]


def extract_geometric_requirements(
    prompt_text: str | None = None,
    explicit_req: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically extract verifiable geometric requirements from text + explicit dict.

    Only extracts high-confidence explicit specifications; any unrecognized geometric
    modifiers (fillets, chamfers, threads, oblique angles) are recorded honestly under
    `review_items` so acceptance never over-claims coverage.
    """
    req: dict[str, Any] = {
        "expected_bodies": 1,
        "expected_primary_axis": None,
        "expected_hole_axis": None,
        "expected_bounds_mm": None,       # list of 6 floats or None per element
        "expected_dims_mm": None,         # list of 3 floats or None per element
        "expected_outer_steps": [],       # [{diameter_mm, height_mm}]
        "expected_holes": [],             # [{center_2d_mm?, diameter_mm, through?, depth_mm?, axis?, label?}]
        "expected_pockets": [],           # [{bounds_2d_mm?, size_2d_mm?, depth_mm?, axis?, label?}]
        "min_floor_thickness_mm": None,
        "min_wall_thickness_mm": None,
        "review_items": [],
        "source_text": str(prompt_text or "").strip(),
    }

    text = str(prompt_text or "")
    if text:
        # 1. Explicit primary / hole axis declarations (R12.2: don't let a multi-axis hole clause hijack primary axis!)
        text_no_hole_axes = re.sub(r"[（(][^）)]*沿\s*[+-]?\s*[XYZxyz]\s*轴[^）)]*[）)]", "", text, flags=re.I)
        text_no_hole_axes = re.sub(r"(?:立墙|侧面|侧壁)[^。；;\n]{0,30}沿\s*[+-]?\s*[XYZxyz]\s*轴[^。；;\n]{0,20}(?:孔|通孔|盲孔)", "", text_no_hole_axes, flags=re.I)
        m_ax = re.search(
            r"(?:以|绕|沿)(?:全局|世界)?\s*[+-]?\s*([XYZxyz])\s*轴(?:为中心|方向|旋转|回转|拉伸|对称|向上|向下|延伸)?|(?:along|around)\s+[+-]?\s*([XYZxyz])[-\s]*axis",
            text_no_hole_axes,
            re.I,
        )
        all_clause_axes = {m.group(1).lower() for m in re.finditer(r"(?:沿|along)\s*[+-]?\s*([XYZxyz])\s*(?:轴|axis)", text, re.I)}
        if re.search(r"竖直(?:通孔|盲孔|孔)", text):
            all_clause_axes.add("z")
        if m_ax and not (len(all_clause_axes) >= 2 and re.search(r"L\s*形|支座|立墙|bracket", text, re.I)):
            req["expected_primary_axis"] = (m_ax.group(1) or m_ax.group(2) or "").lower()
        m_hax = re.search(r"(?:所有)?孔轴(?:均|都)?(?:沿|平行于)(?:全局|世界)?\s*([XYZxyz])", text)
        if m_hax:
            req["expected_hole_axis"] = m_hax.group(1).lower()
        elif req["expected_primary_axis"] and len(all_clause_axes) <= 1:
            req["expected_hole_axis"] = req["expected_primary_axis"]

        # 2. Explicit coordinate ranges: supports BOTH `X 从0到154` AND `X∈[0, 100]` / `X=[0..130]` / `X in [0, 100]`
        # R12.2: Takes the UNION across multi-subbody additive clauses (e.g. L-bracket base + wall) instead of overwriting!
        bounds: list[float | None] = [None, None, None, None, None, None]
        dims: list[float | None] = [None, None, None]

        # Split out pocket clauses first so pocket `X 范围31至114` doesn't overwrite blank bounds!
        sentences = [s.strip() for s in re.split(r"[。；;\n]+", text) if s.strip()]
        _RANGE_PAT_TMPL = (
            r"(?<![A-Za-z]){ax}\s*(?:(?:从|范围|由|from)\s*({num})\s*(?:到|至|~|-|—|to|\.\.)\s*(?:{ax}\s*=\s*)?({num})"
            r"|(?:∈|in|=)\s*\[\s*({num})\s*(?:,|，|\.\.|到|至|~|-|—)\s*({num})\s*\])"
        )

        for sent in sentences:
            is_pocket_sent = bool(re.search(r"(?:盲腔|型腔|盲槽|凹槽|浅腔|矩形槽|方槽|切一个|向下切|向上切|blind\s+pocket|recessed\s+pocket|pocket\s+cut)", sent, re.I))
            is_hole_only_sent = bool(re.search(r"(?:通孔|盲孔|沉孔|沉头|through[-\s]*all|through\s+holes?|blind\s+holes?)", sent, re.I)) and not re.search(r"(?:底板|立墙|外形|毛坯|主体|block|plate|baseplate|bracket|支座|块)", sent, re.I)
            if not is_pocket_sent and not is_hole_only_sent:
                for ai, ax_ch in enumerate(("X", "Y", "Z")):
                    pat_r = _RANGE_PAT_TMPL.format(ax=ax_ch, num=_NUM)
                    for m_rng in re.finditer(pat_r, sent, re.I):
                        g1 = m_rng.group(1) if m_rng.group(1) is not None else m_rng.group(3)
                        g2 = m_rng.group(2) if m_rng.group(2) is not None else m_rng.group(4)
                        v0, v1 = float(g1), float(g2)
                        lo_v, hi_v = min(v0, v1), max(v0, v1)
                        bounds[ai] = lo_v if bounds[ai] is None else min(bounds[ai], lo_v)
                        bounds[ai + 3] = hi_v if bounds[ai + 3] is None else max(bounds[ai + 3], hi_v)
                        dims[ai] = round(abs(bounds[ai + 3] - bounds[ai]), 4)
                    # `沿 X 长137`, `沿 Y 宽73`, `沿正 Z 厚9`
                    m_dir = re.search(rf"沿\s*(?:正\s*)?{ax_ch}\s*(?:方向)?\s*(?:长|宽|厚|高|深)?\s*({_POS_NUM})", sent, re.I)
                    if m_dir and dims[ai] is None:
                        dims[ai] = float(m_dir.group(1))
                # `底面在 Z=0` / `sitting on Z=0` / `底面在 XY 平面，左下角为原点`
                m_z0 = re.search(r"(?:底面在|底端面在|sitting\s+on|bottom\s+(?:face\s+)?at)\s*Z\s*=\s*(" + _NUM + r")", sent, re.I)
                if m_z0 and bounds[2] is None:
                    bounds[2] = float(m_z0.group(1))
                if re.search(r"底面在\s*XY\s*平面", sent, re.I) and bounds[2] is None:
                    bounds[2] = 0.0
                if re.search(r"左下角(?:为|在)原点", sent):
                    if bounds[0] is None:
                        bounds[0] = 0.0
                    if bounds[1] is None:
                        bounds[1] = 0.0

        # Front view X/Z, top view X/Y. An explicit axis takes precedence.
        for m in re.finditer(
            rf"总([宽高长])(?:度)?\s*(?:[（(]?\s*([XYZ])\s*轴?\s*[)）]?)?\s*(?:为|是|[:：=])?\s*({_POS_NUM})",
            text, re.I,
        ):
            ai = "xyz".index(m[2].lower()) if m[2] else "宽高长".index(m[1])
            dims[ai] = float(m[3])

        # Complete bounds when origin + dims are known
        for ai in range(3):
            if bounds[ai] is not None and bounds[ai + 3] is None and dims[ai] is not None:
                bounds[ai + 3] = round(bounds[ai] + dims[ai], 4)

        # 3. R12.1 Outer circular steps (stepped shafts, hollow shafts, flanges & revolved bodies)
        # Supports CN + EN + Ø prefix + axial span Z=0..35 / X=0..50 + coaxial center X=0, Y=0!
        ax_p = req["expected_primary_axis"] or "z"
        ax_p_up = ax_p.upper()
        u_p_i, v_p_i = _PERP_AXES[ax_p]
        u_p_ch, v_p_ch = _AXIS_NAMES[u_p_i].upper(), _AXIS_NAMES[v_p_i].upper()
        coax_center: list[float] | None = None
        m_coax = re.search(
            rf"(?:中心轴线|轴线|同轴中心)(?:为|在|位于)?\s*{u_p_ch}\s*=\s*({_NUM})\s*[、,，与和\s]+{v_p_ch}\s*=\s*({_NUM})",
            text,
            re.I,
        )
        if m_coax:
            coax_center = [float(m_coax.group(1)), float(m_coax.group(2))]

        outer_steps: list[dict[str, Any]] = []
        for sent in sentences:
            if re.search(r"^(?:.*)?(?:通孔|盲孔|沉孔|螺纹孔|打.*孔)", sent) and not re.search(r"(?:外径|轴段|大端|小端|轴颈|圆台|底盘|阶梯|step|OD)", sent, re.I):
                continue
            for clause_st in re.split(r"[；;]+", sent):
                cl = clause_st.strip()
                if not cl:
                    continue
                if re.search(r"(?:中心.*(?:通孔|内孔|盲孔)|贯通.*孔|through\s+bore)", cl, re.I) and not re.search(r"(?:外径|大端|小端|轴颈|圆台|底盘|OD)", cl, re.I):
                    continue
                # Pattern A: Explicit outer diameter + optional axial span + length/height/thickness
                # e.g. '下段大端圆柱外径 Ø44，轴向范围 Z=0 到 Z=35（长 35 mm）' or '底盘外径112，厚13' or 'OD 44 length 35'
                for m_st in re.finditer(
                    rf"(?:外径|圆盘外径|底盘外径|圆柱外径|圆台外径|轴段外径|轴颈外径|直径|OD)\s*(?:为|是)?\s*[ØΦφ]?\s*({_POS_NUM})\s*(?:mm|毫米)?"
                    rf"(?:[^；;。]{{0,36}}?(?:{ax_p_up}\s*(?:=|从|范围|∈\[?)\s*({_NUM})\s*(?:到|至|~|-|—|\.\.|,)\s*(?:{ax_p_up}\s*=\s*)?({_NUM})\s*\]?))?"
                    rf"(?:[^；;。]{{0,24}}?(?:厚|厚度|高|高度|长|长度|轴向长|length|height)\s*(?:为|是)?\s*({_POS_NUM}))?",
                    cl,
                    re.I,
                ):
                    ctx = cl[max(0, m_st.start() - 12):min(len(cl), m_st.end() + 8)]
                    if re.search(r"(?:通孔|盲孔|孔径|沉孔|螺纹孔|分度圆|分布圆|PCD|打.*孔|内孔|bore)", ctx, re.I):
                        continue
                    dia_v = float(m_st.group(1))
                    sp_lo = float(m_st.group(2)) if m_st.group(2) is not None else None
                    sp_hi = float(m_st.group(3)) if m_st.group(3) is not None else None
                    len_v = float(m_st.group(4)) if m_st.group(4) is not None else (
                        round(abs(sp_hi - sp_lo), 4) if (sp_lo is not None and sp_hi is not None) else None
                    )
                    if len_v is None or len_v <= 0:
                        continue
                    st_entry: dict[str, Any] = {
                        "diameter_mm": dia_v,
                        "height_mm": len_v,
                        "axis": ax_p,
                    }
                    if sp_lo is not None and sp_hi is not None:
                        st_entry["span_mm"] = [min(sp_lo, sp_hi), max(sp_lo, sp_hi)]
                    if coax_center is not None:
                        st_entry["center_2d_mm"] = list(coax_center)
                    outer_steps.append(st_entry)
                # Pattern B: Compact notation 'Ø44×35' / 'Ø26x55' when in shaft/step context
                if re.search(r"(?:轴|阶梯|轴段|轴颈|圆台|凸台|法兰|shaft|step|flange|boss)", cl, re.I):
                    for m_cmp in re.finditer(rf"[ØΦφ]\s*({_POS_NUM})\s*[×xX*]\s*({_POS_NUM})(?!\s*[×xX*])", cl):
                        ctx = cl[max(0, m_cmp.start() - 10):min(len(cl), m_cmp.end() + 8)]
                        if re.search(r"(?:沉头|沉孔|盲孔|通孔|螺|孔|counterbore|hole|bore)", ctx, re.I):
                            continue
                        dia_v, len_v = float(m_cmp.group(1)), float(m_cmp.group(2))
                        if not any(abs(s["diameter_mm"] - dia_v) < 1e-3 and abs(s["height_mm"] - len_v) < 1e-3 for s in outer_steps):
                            st_entry = {"diameter_mm": dia_v, "height_mm": len_v, "axis": ax_p}
                            if coax_center is not None:
                                st_entry["center_2d_mm"] = list(coax_center)
                            outer_steps.append(st_entry)
        if outer_steps:
            req["expected_outer_steps"] = outer_steps
            ai_p = _AXIS_NAMES.index(ax_p)
            u_i, v_i = _PERP_AXES[ax_p]
            max_od = max(s["diameter_mm"] for s in outer_steps)
            sp_los = [s["span_mm"][0] for s in outer_steps if isinstance(s.get("span_mm"), list)]
            sp_his = [s["span_mm"][1] for s in outer_steps if isinstance(s.get("span_mm"), list)]
            tot_h = round(max(sp_his) - min(sp_los), 4) if (sp_los and sp_his) else round(sum(s["height_mm"] for s in outer_steps), 4)
            if dims[ai_p] is None:
                dims[ai_p] = tot_h
            if dims[u_i] is None:
                dims[u_i] = max_od
            if dims[v_i] is None:
                dims[v_i] = max_od
            if sp_los and sp_his:
                if bounds[ai_p] is None:
                    bounds[ai_p] = min(sp_los)
                if bounds[ai_p + 3] is None:
                    bounds[ai_p + 3] = max(sp_his)
            elif bounds[ai_p] is not None and bounds[ai_p + 3] is None:
                bounds[ai_p + 3] = round(bounds[ai_p] + tot_h, 4)
            if coax_center is not None:
                r_max = round(max_od * 0.5, 4)
                if bounds[u_i] is None:
                    bounds[u_i] = round(coax_center[0] - r_max, 4)
                if bounds[u_i + 3] is None:
                    bounds[u_i + 3] = round(coax_center[0] + r_max, 4)
                if bounds[v_i] is None:
                    bounds[v_i] = round(coax_center[1] - r_max, 4)
                if bounds[v_i + 3] is None:
                    bounds[v_i + 3] = round(coax_center[1] + r_max, 4)

        if any(v is not None for v in bounds):
            req["expected_bounds_mm"] = bounds
        if any(v is not None for v in dims):
            req["expected_dims_mm"] = dims

        # 4. Rectangular blind pockets per sentence (R10.3 + R12.2: CN + EN + bracket ranges + entry_side!)
        hole_axis_default = req["expected_hole_axis"] or req["expected_primary_axis"] or "z"
        for sent in sentences:
            if not re.search(r"(?:盲腔|型腔|盲槽|凹槽|浅腔|矩形槽|方槽|切一个|向下切|向上切|blind\s+pocket|recessed\s+pocket|rectangular\s+(?:blind\s+)?pocket|pocket\s+cut)", sent, re.I):
                continue
            p_bounds: dict[str, tuple[float, float]] = {}
            for ax_ch in ("X", "Y", "Z"):
                m_pr = re.search(_RANGE_PAT_TMPL.format(ax=ax_ch, num=_NUM), sent, re.I)
                if m_pr:
                    g1 = m_pr.group(1) if m_pr.group(1) is not None else m_pr.group(3)
                    g2 = m_pr.group(2) if m_pr.group(2) is not None else m_pr.group(4)
                    a, b = float(g1), float(g2)
                    p_bounds[ax_ch.lower()] = (min(a, b), max(a, b))
            m_dep = nl_constraint_parser.FEATURE_DEPTH_RE.search(sent)
            dep_val_p = float(m_dep.group(1) or m_dep.group(2)) if m_dep else None
            p_ax_dir, p_entry_side = _extract_entry_direction(sent, hole_axis_default)
            floor_mm = None
            m_floor = re.search(
                rf"\bfrom\s+([XYZ])\s*=\s*({_NUM})\s*(?:mm\s*)?(?:(?:down|up)\s+)?"
                rf"to\s+(?:(?:the\s+)?floor\s+)?\1\s*=\s*({_NUM})",
                sent, re.I,
            )
            if m_floor:
                entry_mm, target_mm = map(float, m_floor.group(2, 3))
                if entry_mm != target_mm:
                    floor_mm = target_mm
                    p_ax_dir = m_floor.group(1).lower()
                    p_entry_side = "max" if entry_mm > floor_mm else "min"
                    if dep_val_p is None:
                        dep_val_p = round(abs(entry_mm - floor_mm), 4)
            eff_pax = p_ax_dir or hole_axis_default
            if p_bounds or dep_val_p is not None:
                p_item: dict[str, Any] = {"axis": eff_pax, "label": "矩形盲腔/盲槽"}
                if p_entry_side in ("max", "min"):
                    p_item["entry_side"] = p_entry_side
                pu_i, pv_i = _PERP_AXES.get(eff_pax, (0, 1))
                pu_k, pv_k = _AXIS_NAMES[pu_i], _AXIS_NAMES[pv_i]
                if pu_k in p_bounds and pv_k in p_bounds:
                    p_item["bounds_2d_mm"] = [p_bounds[pu_k][0], p_bounds[pv_k][0], p_bounds[pu_k][1], p_bounds[pv_k][1]]
                    p_item["size_2d_mm"] = [round(p_bounds[pu_k][1] - p_bounds[pu_k][0], 4), round(p_bounds[pv_k][1] - p_bounds[pv_k][0], 4)]
                if dep_val_p is not None:
                    p_item["depth_mm"] = dep_val_p
                if floor_mm is not None:
                    p_item["level_mm"] = floor_mm
                req["expected_pockets"].append(p_item)

        # 5. Explicit holes per sentence (clause-aware, CN+EN, multi-axis & named coordinates!)
        def _split_clauses_outside_parens(s: str) -> list[str]:
            parts: list[str] = []
            buf: list[str] = []
            depth_p = 0
            for ch in s:
                if ch in "(（":
                    depth_p += 1
                    buf.append(ch)
                elif ch in ")）":
                    depth_p = max(0, depth_p - 1)
                    buf.append(ch)
                elif depth_p == 0 and ch in "，,；;":
                    seg = "".join(buf).strip()
                    if seg:
                        parts.append(seg)
                    buf = []
                else:
                    buf.append(ch)
            tail = "".join(buf).strip()
            if tail:
                parts.append(tail)
            return parts

        for sent in sentences:
            if not re.search(r"孔|holes?|bore", sent, re.I):
                continue

            # Split multi-clause sentences cleanly when multiple distinct hole specs appear in one sentence
            raw_parts = _split_clauses_outside_parens(sent)
            def _cb_continuation(fragment: str) -> bool:
                spec_text = re.sub(r"^(?:(?:with|and|top|bottom|flat)\s+)+", "", fragment, flags=re.I)
                return bool(_COUNTERBORE_EN_RE.match(spec_text) and _extract_counterbore_spec(fragment)[0] is None)

            dia_hits = sum(1 for p in raw_parts if not _cb_continuation(p) and re.search(
                r"(?:直径|孔径|Ø|Φ|φ)\s*" + _POS_NUM, _without_pitch_and_outer_diameters(p)))
            dep_hits = sum(1 for p in raw_parts if nl_constraint_parser.FEATURE_DEPTH_RE.search(p))
            if len(raw_parts) > 1 and (
                dia_hits >= 2
                or dep_hits >= 2
                or (re.search(r"通孔|贯通|through", sent, re.I) and re.search(r"盲孔|blind", sent, re.I))
            ):
                # Re-attach modifier fragments that lack a coordinate/diameter/PCD to the preceding clause
                sub_clauses: list[str] = []
                for p in raw_parts:
                    has_spec = bool(
                        _find_coord_pairs(p)
                        or re.search(r"(?:直径|孔径|Ø|Φ|φ|分度圆|分布圆|PCD|径向距离)", p, re.I)
                    )
                    if sub_clauses and (not has_spec or _cb_continuation(p)):
                        sub_clauses[-1] = sub_clauses[-1] + "，" + p
                    else:
                        sub_clauses.append(p)
            elif re.search(r"(?:中心|轴线上)", sent) and re.search(r"(?:分度圆|分布圆|PCD|径向距离)", sent, re.I):
                m_split = re.search(r"[，,]\s*(?=(?:分度圆|分布圆|PCD|另有|外圈|周边|圆周|[一两二三四五六七八\d]+\s*个))", sent, re.I)
                sub_clauses = [sent[:m_split.start()].strip(), sent[m_split.end():].strip()] if m_split else [sent]
            else:
                sub_clauses = [sent]

            for clause in sub_clauses:
                if not re.search(r"孔|holes?|bore", clause, re.I):
                    continue
                # Extract hole diameter ONLY from non-PCD / non-outer-diameter tokens
                clause_no_pcd = _without_pitch_and_outer_diameters(clause)
                m_dia = re.search(rf"(?:直径|孔径|Ø|Φ|φ)\s*({_POS_NUM})", clause_no_pcd)
                dia = float(m_dia.group(1)) if m_dia else None
                is_blind = bool(re.search(r"盲孔|blind\s+holes?", clause, re.I))
                is_through = bool(re.search(r"(?:通孔|贯通|穿到底面|贯穿|through[-\s]*all|through[-\s]+(?:holes?|bore)|\bpierc(?:e[sd]?|ing)\b)", clause, re.I)) and not is_blind
                m_dep = nl_constraint_parser.FEATURE_DEPTH_RE.search(clause)
                dep = float(m_dep.group(1) or m_dep.group(2)) if (m_dep and not is_through) else None
                if dep is not None and not is_through:
                    is_blind = True

                # Extract counterbore + inner diameter when clause describes a counterbored hole
                cb_spec, cb_inner_d = _extract_counterbore_spec(clause_no_pcd)
                if cb_spec is not None and cb_inner_d is not None:
                    dia = cb_inner_d
                    if not is_blind and re.search(r"通孔|贯通|贯穿|through", clause, re.I):
                        is_through = True
                        dep = None

                # R10.3 + R12.2: Extract explicit per-clause axis & machining entry face/direction
                clause_ax = _extract_clause_hole_axis(clause)
                dir_ax, entry_side = _extract_entry_direction(clause, clause_ax or hole_axis_default)
                if dir_ax is None and entry_side is None and clause_ax is None:
                    # Inherit sentence-level entry direction when clause was split from a multi-clause sentence
                    dir_ax, entry_side = _extract_entry_direction(sent, hole_axis_default)
                eff_hax = clause_ax or dir_ax or hole_axis_default
                if cb_spec is not None:
                    m_cb_face = re.search(r"\b(top|bottom)\s+(?:flat\s+)?(?:counterbore|CB)\b", clause, re.I)
                    cb_side = ("max" if m_cb_face.group(1).lower() == "top" else "min") if m_cb_face else entry_side
                    if cb_side in ("max", "min"):
                        cb_spec = {**cb_spec, "entry_side": cb_side}

                def _attach_entry(d_entry: dict[str, Any]) -> dict[str, Any]:
                    d_entry["axis"] = eff_hax
                    if entry_side in ("max", "min") and (d_entry.get("through") is False or d_entry.get("depth_mm") is not None or cb_spec is not None):
                        d_entry["entry_side"] = entry_side
                    return d_entry

                # Case 5a: Explicit coordinate pairs `(x, y)`, `(X=25, Y=22)`, `X=50、Z=38`, or multi-point along fixed line
                coords = _find_coord_pairs(clause, axis=eff_hax)
                spans = _extract_disjoint_through_spans(clause, eff_hax) if is_through else []
                if spans and dia is not None:
                    for pt in coords or [None]:
                        for span in spans:
                            entry = {"axis": eff_hax, "diameter_mm": dia, "through": True, "span_mm": span}
                            if pt is not None:
                                entry["center_2d_mm"] = pt
                            req["expected_holes"].append(entry)
                    continue
                is_array_origin_clause = bool(
                    coords
                    and len(coords) == 1
                    and re.search(r"阵列|网格|孔阵|孔距|间距|步距|起点|起始点|首孔|阵列中心|孔阵中心", clause)
                )
                if coords and dia is not None and not is_array_origin_clause:
                    for pt in coords:
                        entry_h: dict[str, Any] = {
                            "center_2d_mm": pt,
                            "diameter_mm": dia,
                            "through": True if is_through else (False if is_blind else None),
                            "depth_mm": dep,
                            "axis": eff_hax,
                            "from_pocket_floor": bool(re.search(r"(?:腔底|槽底)", clause)),
                        }
                        if cb_spec is not None:
                            entry_h["counterbore"] = dict(cb_spec)
                        req["expected_holes"].append(_attach_entry(entry_h))
                    continue

                # Case 5b: Center coaxial bore (`轴线上直径26的通孔` / `中心沿 Z 轴贯通一个 Ø12 通孔`)
                if dia is not None and not _PCD_DIAMETER.search(clause) and re.search(r"(?:轴线上|中心|正中|同轴|axial\s+through\s+bore)", clause, re.I) and not re.search(r"(?:分度圆|径向距离|圆周均布|四角|阵列|排|列|孔距|间距|中心线上?)", clause):
                    u_i, v_i = _PERP_AXES.get(eff_hax, (0, 1))
                    if coax_center is not None and eff_hax == ax_p:
                        c_pt = list(coax_center)
                    elif (
                        bounds[u_i] is not None and bounds[u_i + 3] is not None
                        and bounds[v_i] is not None and bounds[v_i + 3] is not None
                    ):
                        c_pt = [
                            round(0.5 * (bounds[u_i] + bounds[u_i + 3]), 4),
                            round(0.5 * (bounds[v_i] + bounds[v_i + 3]), 4),
                        ]
                    else:
                        c_pt = [0.0, 0.0]
                    entry_h = {
                        "center_2d_mm": c_pt,
                        "diameter_mm": dia,
                        "through": True if is_through else (False if is_blind else None),
                        "depth_mm": dep,
                        "axis": eff_hax,
                    }
                    if cb_spec is not None:
                        entry_h["counterbore"] = dict(cb_spec)
                    req["expected_holes"].append(_attach_entry(entry_h))
                    continue

                # Case 5c: Cardinal 4 holes on ±X and ±Y at radial distance R
                m_rad = re.search(rf"径向距离(?:为|是)?\s*({_POS_NUM})", clause)
                if m_rad and dia is not None and re.search(r"X\s*轴.*Y\s*轴", clause, re.I):
                    r_dist = float(m_rad.group(1))
                    for pt in ([r_dist, 0.0], [-r_dist, 0.0], [0.0, r_dist], [0.0, -r_dist]):
                        entry_h = {
                            "center_2d_mm": pt,
                            "diameter_mm": dia,
                            "through": True if is_through else (False if is_blind else None),
                            "depth_mm": dep,
                            "axis": hole_axis_default,
                        }
                        if cb_spec is not None:
                            entry_h["counterbore"] = dict(cb_spec)
                        req["expected_holes"].append(_attach_entry(entry_h))
                    continue

                # Case 5d: Pitch-circle diameter (PCD) N holes (`分度圆直径106...四个` / `PCD 100`)
                m_pcd = _PCD_DIAMETER.search(clause)
                if m_pcd:
                    r_pcd = float(m_pcd.group(1) or m_pcd.group(2)) * 0.5
                    m_cnt = re.search(r"([一两二三四五六七八九十\d]+)\s*(?:个|处|[×xX-]\s*(?=[ØΦφ]))", clause_no_pcd)
                    cnt = _parse_cn_or_int(m_cnt.group(1)) if m_cnt else None
                    if cnt is None or cnt < 2 or dia is None or r_pcd <= 0:
                        req["review_items"].append("分度圆孔组的数量、孔径或分度圆直径不明确，请核对原始标注。")
                        continue
                    entry_h = {
                        "pcd_radius_mm": round(r_pcd, 4),
                        "count": cnt,
                        "diameter_mm": dia,
                        "through": True if is_through else (False if is_blind else None),
                        "depth_mm": dep,
                        "axis": hole_axis_default,
                        "equally_spaced": bool(re.search(r"均布|均匀分布|等分|等间距", clause))
                        and not re.search(r"非均布|不均布|不均匀分布|不等分|不等间距", clause),
                    }
                    if cb_spec is not None:
                        entry_h["counterbore"] = dict(cb_spec)
                    req["expected_holes"].append(_attach_entry(entry_h))
                    continue

                # Case 5d-2 (R8.1 + R9.1): 2D Rectangular / 4-corner Grid Hole Array with symmetry, start, center & absolute coords
                m_px = re.search(rf"(?:横向|X\s*向?|长度方向)\s*(?:孔距|间距|中心距)\s*(?:为|是)?\s*({_POS_NUM})", clause, re.I)
                m_py = re.search(rf"(?:纵向|Y\s*向?|宽度方向)\s*(?:孔距|间距|中心距)\s*(?:为|是)?\s*({_POS_NUM})", clause, re.I)
                m_grid = re.search(r"(?<![.\d])(\d+)\s*[×xX]\s*(\d+)\s*(?:阵列|孔阵|网格|排|列)?", clause_no_pcd)
                if m_grid and re.search(r"[×xX]\s*[ØΦφM]", m_grid.group(0)):
                    m_grid = None
                m_rc = re.search(r"([一两二三四五六七八\d]+)\s*行\s*([一两二三四五六七八\d]+)\s*列", clause_no_pcd)
                if dia is not None and ((m_px and m_py) or m_grid or m_rc):
                    nx = ny = None
                    if m_grid:
                        g1, g2 = int(m_grid.group(1)), int(m_grid.group(2))
                        if 2 <= g1 <= 16 and 2 <= g2 <= 16:
                            nx, ny = g1, g2
                    elif m_rc:
                        r_n = _parse_cn_or_int(m_rc.group(1))
                        c_n = _parse_cn_or_int(m_rc.group(2))
                        if r_n and c_n and r_n >= 2 and c_n >= 2:
                            ny, nx = r_n, c_n
                    elif re.search(r"四角|4\s*个|四个", clause_no_pcd):
                        nx, ny = 2, 2
                    cnt = (nx * ny) if (nx and ny) else _extract_hole_count(clause_no_pcd)
                    if cnt is None and m_px and m_py:
                        nx, ny, cnt = 2, 2, 4
                    if cnt is not None and cnt >= 2:
                        px_v = float(m_px.group(1)) if m_px else None
                        py_v = float(m_py.group(1)) if m_py else None
                        # R9.1: Extract start coordinates, explicit center, edge margins & symmetry qualifiers
                        m_start_pt = re.search(rf"(?:起点|起始点|首孔(?:在|位于)?)\s*[（(]\s*({_NUM})\s*[,，]\s*({_NUM})\s*[)）]", clause)
                        m_ctr_pt = re.search(rf"(?:阵列中心|孔阵中心|中心(?:在|位于))\s*[（(]\s*({_NUM})\s*[,，]\s*({_NUM})\s*[)）]", clause)
                        m_sx = re.search(rf"(?:X\s*(?:起始|起点|开始)|(?:从|首孔)\s*X\s*=)\s*(?:为|在|=)?\s*({_NUM})", clause, re.I)
                        m_sy = re.search(rf"(?:Y\s*(?:起始|起点|开始)|(?:从|首孔)\s*Y\s*=)\s*(?:为|在|=)?\s*({_NUM})", clause, re.I)
                        m_mx = re.search(rf"(?:(?:横向|左右|X\s*向?)\s*边距|距(?:左右|X)边(?:缘)?)\s*(?:为|是)?\s*({_POS_NUM})", clause, re.I)
                        m_my = re.search(rf"(?:(?:纵向|上下|Y\s*向?)\s*边距|距(?:上下|Y)边(?:缘)?)\s*(?:为|是)?\s*({_POS_NUM})", clause, re.I)
                        m_mall = re.search(rf"(?:四周|统一|孔)?边距\s*(?:为|是)?\s*({_POS_NUM})", clause) if not (m_mx or m_my) else None
                        start_x = float(m_start_pt.group(1)) if m_start_pt else (float(m_sx.group(1)) if m_sx else None)
                        start_y = float(m_start_pt.group(2)) if m_start_pt else (float(m_sy.group(1)) if m_sy else None)
                        ctr_pt = [float(m_ctr_pt.group(1)), float(m_ctr_pt.group(2))] if m_ctr_pt else None
                        margin_x = float(m_mx.group(1)) if m_mx else (float(m_mall.group(1)) if m_mall else None)
                        margin_y = float(m_my.group(1)) if m_my else (float(m_mall.group(1)) if m_mall else None)
                        sym_all = bool(re.search(r"居中对称|中心对称|居中布置|对称布置|居中|四周对称", clause))
                        sym_x = sym_all or bool(re.search(r"左右对称|X\s*向?对称|横向对称|X\s*居中", clause, re.I))
                        sym_y = sym_all or bool(re.search(r"上下对称|Y\s*向?对称|纵向对称|Y\s*居中", clause, re.I))
                        if start_x is not None and not re.search(r"左右对称|X\s*向?对称", clause, re.I):
                            sym_x = False
                        if start_y is not None and not re.search(r"上下对称|Y\s*向?对称", clause, re.I):
                            sym_y = False

                        entry_h = {
                            "group_kind": "rect_grid",
                            "count": cnt,
                            "nx": nx,
                            "ny": ny,
                            "pitch_x_mm": px_v,
                            "pitch_y_mm": py_v,
                            "diameter_mm": dia,
                            "through": True if is_through else (False if is_blind else None),
                            "depth_mm": dep,
                            "axis": hole_axis_default,
                        }
                        if start_x is not None:
                            entry_h["start_x_mm"] = start_x
                        if start_y is not None:
                            entry_h["start_y_mm"] = start_y
                        if start_x is not None and start_y is not None:
                            entry_h["start_2d_mm"] = [start_x, start_y]
                        if ctr_pt is not None:
                            entry_h["center_2d_mm"] = ctr_pt
                        if margin_x is not None:
                            entry_h["margin_x_mm"] = margin_x
                        if margin_y is not None:
                            entry_h["margin_y_mm"] = margin_y
                        if sym_x:
                            entry_h["symmetric_x"] = True
                        if sym_y:
                            entry_h["symmetric_y"] = True
                        if sym_x and sym_y:
                            entry_h["centered"] = True
                        # Derive exact expected_centers_2d_mm when fully specified
                        if nx and ny and px_v is not None and py_v is not None:
                            u_i, v_i = _PERP_AXES.get(hole_axis_default, (0, 1))
                            u_lo, u_hi = bounds[u_i], bounds[u_i + 3]
                            v_lo, v_hi = bounds[v_i], bounds[v_i + 3]
                            xs_exp: list[float] | None = None
                            ys_exp: list[float] | None = None
                            if start_x is not None:
                                xs_exp = [round(start_x + k * px_v, 4) for k in range(nx)]
                            elif ctr_pt is not None:
                                x0_c = ctr_pt[0] - 0.5 * (nx - 1) * px_v
                                xs_exp = [round(x0_c + k * px_v, 4) for k in range(nx)]
                            elif margin_x is not None and u_lo is not None:
                                xs_exp = [round(u_lo + margin_x + k * px_v, 4) for k in range(nx)]
                            elif sym_x and u_lo is not None and u_hi is not None:
                                x0_c = 0.5 * (u_lo + u_hi) - 0.5 * (nx - 1) * px_v
                                xs_exp = [round(x0_c + k * px_v, 4) for k in range(nx)]
                            if start_y is not None:
                                ys_exp = [round(start_y + k * py_v, 4) for k in range(ny)]
                            elif ctr_pt is not None:
                                y0_c = ctr_pt[1] - 0.5 * (ny - 1) * py_v
                                ys_exp = [round(y0_c + k * py_v, 4) for k in range(ny)]
                            elif margin_y is not None and v_lo is not None:
                                ys_exp = [round(v_lo + margin_y + k * py_v, 4) for k in range(ny)]
                            elif sym_y and v_lo is not None and v_hi is not None:
                                y0_c = 0.5 * (v_lo + v_hi) - 0.5 * (ny - 1) * py_v
                                ys_exp = [round(y0_c + k * py_v, 4) for k in range(ny)]
                            if xs_exp is not None and ys_exp is not None:
                                entry_h["expected_centers_2d_mm"] = [[xv, yv] for yv in ys_exp for xv in xs_exp]
                        if cb_spec is not None:
                            entry_h["counterbore"] = dict(cb_spec)
                        req["expected_holes"].append(_attach_entry(entry_h))
                        continue

                # Case 5d-3 (R8.1 + R9.1): 1D Linear Hole Array with start, centerline, symmetry & absolute coords
                m_lpitch = re.search(rf"(?:间距|孔距|步距|中心距)\s*(?:为|是)?\s*({_POS_NUM})", clause)
                if dia is not None and m_lpitch and re.search(r"阵列|一排|一行|一列|直线|线性|均布|排布", clause):
                    cnt = _extract_hole_count(clause_no_pcd)
                    if cnt is not None and cnt >= 2:
                        m_lax = re.search(r"沿\s*(?:正|负)?\s*([XYZxyz])\s*(?:轴|方向)?", clause)
                        arr_ax = m_lax.group(1).lower() if m_lax else None
                        if arr_ax is None:
                            if re.search(r"横向|水平排布", clause):
                                arr_ax = _AXIS_NAMES[_PERP_AXES[hole_axis_default][0]]
                            elif re.search(r"纵向|竖直排布", clause):
                                arr_ax = _AXIS_NAMES[_PERP_AXES[hole_axis_default][1]]
                        dir_sign = -1 if re.search(r"沿\s*负\s*[XYZxyz]", clause) else 1
                        pitch_v = float(m_lpitch.group(1))
                        u_i, v_i = _PERP_AXES.get(hole_axis_default, (0, 1))
                        u_name, v_name = _AXIS_NAMES[u_i], _AXIS_NAMES[v_i]

                        # Extract explicit start coordinate & centerline coordinate
                        m_start_pt = re.search(rf"(?:起点|起始点|首孔(?:在|位于)?)\s*[（(]\s*({_NUM})\s*[,，]\s*({_NUM})\s*[)）]", clause)
                        start_mm: float | None = None
                        centerline_ax: str | None = None
                        centerline_mm: float | None = None
                        if m_start_pt:
                            s2d = [float(m_start_pt.group(1)), float(m_start_pt.group(2))]
                            if arr_ax == u_name or arr_ax is None:
                                start_mm = s2d[0]
                                centerline_ax, centerline_mm = v_name, s2d[1]
                                if arr_ax is None:
                                    arr_ax = u_name
                            else:
                                start_mm = s2d[1]
                                centerline_ax, centerline_mm = u_name, s2d[0]
                        else:
                            # Explicit centerline `在 Y=18 中心线上` / `Y=18 线上` / `沿 Y=18`
                            for m_cl in re.finditer(
                                rf"(?:在|沿|位于|于)?\s*([XYZxyz])\s*=\s*({_NUM})\s*(?:mm|毫米)?\s*(?:的)?(中心线上?|中线上?|直线上?|线上|处)?",
                                clause,
                            ):
                                ax_c = m_cl.group(1).lower()
                                val_c = float(m_cl.group(2))
                                has_line_kw = bool(m_cl.group(3))
                                if ax_c in (u_name, v_name) and (ax_c != arr_ax or has_line_kw):
                                    centerline_ax = ax_c
                                    centerline_mm = val_c
                                    if arr_ax is None:
                                        arr_ax = v_name if ax_c == u_name else u_name
                                    break
                            # Explicit start `X 起始 25` / `从 X=25 开始` / `首孔在 X=25` / `起始 25`
                            m_st_ax = re.search(
                                rf"(?:([XYZxyz])\s*(?:起始|起点|开始|首孔)|(?:从|起始|起点|首孔(?:在|位于)?)\s*([XYZxyz])\s*=)\s*(?:为|在|=)?\s*({_NUM})",
                                clause,
                                re.I,
                            )
                            if m_st_ax:
                                st_ax = (m_st_ax.group(1) or m_st_ax.group(2)).lower()
                                if st_ax in (u_name, v_name):
                                    if arr_ax is None:
                                        arr_ax = st_ax
                                    if st_ax == arr_ax:
                                        start_mm = float(m_st_ax.group(3))
                                    elif centerline_mm is None:
                                        centerline_ax, centerline_mm = st_ax, float(m_st_ax.group(3))
                            else:
                                m_st_bare = re.search(rf"(?:起始位置|起始坐标|起始|起点|首孔(?:位置|坐标)?|距左端|距底边)\s*(?:为|在|=)?\s*({_NUM})", clause)
                                if m_st_bare:
                                    start_mm = float(m_st_bare.group(1))

                        on_part_cl = bool(
                            centerline_mm is None
                            and re.search(r"中心线上?|中线上?|宽度居中|纵向居中|横向居中|居中对称|居中布置", clause)
                        )
                        sym_along = bool(
                            start_mm is None
                            and re.search(r"居中对称|中心对称|居中布置|对称布置|左右对称|上下对称", clause)
                        )

                        entry_h = {
                            "group_kind": "linear_array",
                            "count": cnt,
                            "pitch_mm": pitch_v,
                            "array_axis": arr_ax,
                            "direction": dir_sign,
                            "diameter_mm": dia,
                            "through": True if is_through else (False if is_blind else None),
                            "depth_mm": dep,
                            "axis": hole_axis_default,
                        }
                        if start_mm is not None:
                            entry_h["start_mm"] = start_mm
                        if m_start_pt:
                            entry_h["start_2d_mm"] = [float(m_start_pt.group(1)), float(m_start_pt.group(2))]
                        if centerline_mm is not None:
                            entry_h["centerline_axis"] = centerline_ax
                            entry_h["centerline_mm"] = centerline_mm
                        elif on_part_cl:
                            entry_h["on_part_centerline"] = True
                        if sym_along:
                            entry_h["symmetric_along"] = True

                        # Derive exact expected_centers_2d_mm when both along and orthogonal coordinates are determined
                        eff_along = arr_ax
                        if eff_along in (u_name, v_name):
                            along_w = u_i if eff_along == u_name else v_i
                            ortho_w = v_i if eff_along == u_name else u_i
                            a_vals: list[float] | None = None
                            if start_mm is not None:
                                a_vals = [round(start_mm + dir_sign * k * pitch_v, 4) for k in range(cnt)]
                            elif sym_along and bounds[along_w] is not None and bounds[along_w + 3] is not None:
                                a0 = 0.5 * (bounds[along_w] + bounds[along_w + 3]) - 0.5 * (cnt - 1) * pitch_v
                                a_vals = [round(a0 + k * pitch_v, 4) for k in range(cnt)]
                            o_val: float | None = centerline_mm
                            if o_val is None and on_part_cl and bounds[ortho_w] is not None and bounds[ortho_w + 3] is not None:
                                o_val = round(0.5 * (bounds[ortho_w] + bounds[ortho_w + 3]), 4)
                            if a_vals is not None and o_val is not None:
                                if eff_along == u_name:
                                    entry_h["expected_centers_2d_mm"] = [[av, o_val] for av in a_vals]
                                else:
                                    entry_h["expected_centers_2d_mm"] = [[o_val, av] for av in a_vals]

                        if cb_spec is not None:
                            entry_h["counterbore"] = dict(cb_spec)
                        req["expected_holes"].append(_attach_entry(entry_h))
                        continue

                # Case 5e (R8.1 + R9.1): Counted ordinary hole group OR single unpositioned hole
                if dia is not None:
                    cnt = _extract_hole_count(clause_no_pcd)
                    entry_h = {
                        "diameter_mm": dia,
                        "through": True if is_through else (False if is_blind else None),
                        "depth_mm": dep,
                        "axis": hole_axis_default,
                    }
                    if cnt is not None and cnt >= 2:
                        entry_h["group_kind"] = "hole_group"
                        entry_h["count"] = cnt
                        if re.search(r"居中对称|中心对称|居中布置|对称布置", clause):
                            entry_h["symmetric_x"] = True
                            entry_h["symmetric_y"] = True
                            entry_h["centered"] = True
                        else:
                            if re.search(r"左右对称|X\s*向?对称|横向对称", clause, re.I):
                                entry_h["symmetric_x"] = True
                            if re.search(r"上下对称|Y\s*向?对称|纵向对称", clause, re.I):
                                entry_h["symmetric_y"] = True
                        m_cl_g = re.search(rf"(?:在|沿|位于)\s*([XYZxyz])\s*=\s*({_NUM})\s*(?:mm|毫米)?\s*(?:中心线上?|中线上?|线上)", clause)
                        if m_cl_g:
                            entry_h["centerline_axis"] = m_cl_g.group(1).lower()
                            entry_h["centerline_mm"] = float(m_cl_g.group(2))
                    if cb_spec is not None:
                        entry_h["counterbore"] = dict(cb_spec)
                    req["expected_holes"].append(_attach_entry(entry_h))

        # 6. Explicit minimum floor / wall thickness constraints
        m_fl = re.search(r"(?:留底|剩余底厚|底厚)(?:至少|不少于|不小于|>=|≥)?\s*(" + _POS_NUM + r")", text)
        if m_fl:
            req["min_floor_thickness_mm"] = float(m_fl.group(1))
        m_wl = re.search(r"(?:最小壁厚|剩余壁厚|壁厚)(?:至少|不少于|不小于|>=|≥)\s*(" + _POS_NUM + r")", text)
        if m_wl:
            req["min_wall_thickness_mm"] = float(m_wl.group(1))

        # R10.7 + R11.2: Populate L×W×H dims & forbidden/allowed modifiers directly from unified Constraint IR
        parsed_nl = nl_constraint_parser.parse_engineering_constraints(text)
        nl_items = parsed_nl.get("constraints") or []
        if not req.get("expected_dims_mm") and not req.get("expected_bounds_mm"):
            for c in nl_items:
                if c.get("kind") == "lwh_dims" and isinstance(c.get("value"), list) and len(c["value"]) == 3:
                    req["expected_dims_mm"] = [float(v) for v in c["value"]]
                    break
        has_explicit_geom = bool(
            req.get("expected_bounds_mm")
            or req.get("expected_dims_mm")
            or req.get("expected_outer_steps")
            or req.get("expected_holes")
            or req.get("expected_pockets")
        )
        req_kinds = {
            c.get("kind") for c in nl_items if c.get("polarity", "required") == "required"
        }
        forb_kinds = {
            c.get("kind") for c in nl_items if c.get("polarity") == "forbidden"
        }
        if has_explicit_geom:
            req["allowed_modifiers"] = [
                m for m in ("fillet", "chamfer") if m in req_kinds and m not in forb_kinds
            ]
        elif forb_kinds & {"fillet", "chamfer"}:
            req["allowed_modifiers"] = [
                m for m in ("fillet", "chamfer") if m not in forb_kinds
            ]

        # 7. R10.4 + R11.2 Unified Natural-Language Constraint IR, Provenance & Omission Detection
        constraint_ir = nl_constraint_parser.build_constraint_ir(text=text, explicit_requirements=req)
        coverage = constraint_ir["coverage"]
        req["constraint_ir"] = constraint_ir
        req["parsed_constraints"] = constraint_ir["constraints"]
        req["constraint_coverage"] = coverage
        for rmsg in coverage["review_messages"]:
            if rmsg not in req["review_items"]:
                req["review_items"].append(rmsg)

    # Merge explicit structured requirements dict (overrides text extraction when supplied)
    if isinstance(explicit_req, dict):
        explicit_req = dict(explicit_req)
        if explicit_req.get("bbox_mm") is not None:
            box = explicit_req.pop("bbox_mm")
            if not isinstance(box, (list, tuple)) or len(box) not in (3, 6):
                raise ValueError("bbox_mm 须为 XYZ 三向尺寸或六项坐标界限")
            key = "expected_dims_mm" if len(box) == 3 else "expected_bounds_mm"
            if any(v is not None and not math.isfinite(float(v)) for v in box) or all(v is None for v in box):
                raise ValueError("bbox_mm 须包含有效尺寸")
            if key in explicit_req and explicit_req[key] != box:
                raise ValueError(f"bbox_mm 与 {key} 冲突")
            explicit_req[key] = list(box)
        if explicit_req.get("hole_groups") is not None:
            groups = explicit_req.pop("hole_groups")
            if not isinstance(groups, list):
                raise ValueError("hole_groups 须为数组")
            normalized = list(explicit_req.get("expected_hole_groups") or [])
            for group in groups:
                if not isinstance(group, dict):
                    raise ValueError("孔组须为对象")
                g = dict(group)
                g["axis"] = str(g.get("axis") or req.get("expected_hole_axis") or "z").lower()
                side = str(g.get("entry_side") or "").lower()
                if g["axis"] not in _PERP_AXES or side not in ("", "max", "min", "through", "interior"):
                    raise ValueError("孔组轴向或进刀面无效")
                if side:
                    g["entry_side"] = side
                for field in ("positions", "centers_2d_mm", "positions_mm"):
                    if field in g:
                        g.setdefault("expected_centers_2d_mm", g[field])
                points = g.get("expected_centers_2d_mm")
                if points is not None:
                    if not isinstance(points, list) or any(not isinstance(p, (list, tuple)) or len(p) != 2 for p in points):
                        raise ValueError("孔组坐标须为二维坐标数组")
                    g.setdefault("count", len(points))
                    if len(points) != g["count"]:
                        raise ValueError("孔组数量与坐标数量不符")
                if (not isinstance(g.get("count"), int) or g["count"] <= 0
                        or not math.isfinite(float(g.get("diameter_mm") or 0))
                        or float(g.get("diameter_mm") or 0) <= 0):
                    raise ValueError("孔组须指定正孔径及数量")
                if "pcd_radius_mm" not in g:
                    g.setdefault("group_kind", "hole_group")
                if isinstance(g.get("counterbore"), dict):
                    cb = dict(g["counterbore"])
                    for field in ("diameter_mm", "depth_mm"):
                        if field in cb:
                            cb.setdefault("cb_" + field, cb[field])
                    if cb.get("entry_side"):
                        cb["entry_side"] = str(cb["entry_side"]).lower()
                    if float(cb.get("cb_diameter_mm") or 0) <= float(g["diameter_mm"]):
                        raise ValueError("锪孔直径须大于主孔")
                    g["counterbore"] = cb
                normalized.append(g)
            explicit_req["expected_hole_groups"] = normalized
        for k, v in explicit_req.items():
            if k == "review_items" and isinstance(v, list):
                # Structured measurements must not discard outstanding manual checks.
                req[k].extend(item for item in v if item not in req[k])
            elif v is not None:
                req[k] = v
        # Re-audit Constraint IR coverage after explicit structured requirements merge
        constraint_ir = nl_constraint_parser.build_constraint_ir(text=text or None, explicit_requirements=req)
        coverage = constraint_ir["coverage"]
        req["constraint_ir"] = constraint_ir
        req["parsed_constraints"] = constraint_ir["constraints"]
        req["constraint_coverage"] = coverage
        if text:
            req["review_items"] = list(dict.fromkeys([
                *(item for item in req["review_items"] if not item.startswith(("遗漏约束提醒：", "专项复核提醒："))),
                *coverage["review_messages"],
            ]))

    return req
