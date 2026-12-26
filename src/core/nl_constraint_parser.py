# -*- coding: utf-8 -*-
"""Unified Structured Engineering Constraint IR & Original-Text Provenance Engine (R10.4 + R11.2).

Single source of truth for parsing and tracing explicit engineering constraints across:
  - Natural-language user specifications (CN / EN / mixed expressions) with exact 0-based
    character spans (`start`, `end`, `line`, verbatim `quote`),
  - Stage-1 drawing blueprints (`dimensions_read`, `features_plan`, `overall_bbox_mm`),
  - Structured geometry requirements & manufacturing process confirmations.

Guarantees:
  1. Every extracted constraint carries a canonical IR envelope (`aimr.constraint_ir.v1`):
     `id`, `category`, `kind`, `polarity` (`required` | `forbidden`), `value`, `unit`,
     `verifiable_by_brep`, `detail`, and `source_span` (`source_kind`, `start`, `end`, `line`, `quote`, `path`).
  2. Equal-length negation masking preserves exact character offsets in the original text while
     also capturing explicit negative constraints (e.g. `不要圆角`, `无倒角`, `no fillet`).
  3. Multi-direction machining entry constraints are ALL captured (never stopping at the first face),
     supporting dual-sided and multi-axis parts.
  4. `audit_constraint_coverage()` & `attach_failure_provenance()` link every verification gate
     and every failure back to its exact originating text span or drawing mark.

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

import re
from typing import Any

try:
    from core import manufacturing_primitives as mfg_prim
except ImportError:
    from src.core import manufacturing_primitives as mfg_prim


IR_SCHEMA_VERSION = "aimr.constraint_ir.v1"
_NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
_POS_NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
FEATURE_DEPTH_RE = re.compile(
    rf"(?:孔深|沉深|盲深|深度?|\bdepth\b)\s*(?:为|是|of\b|is\b|=|:)?\s*({_POS_NUM})\s*(?:mm|毫米)?"
    rf"|({_POS_NUM})\s*(?:mm|毫米)?\s*deep\b",
    re.I,
)
_WIDTH_MAP = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}
_NEGATION_CLAUSE_RE = re.compile(
    r"(?:无需|不要|不加|不含|不做|不带|没有|无|禁止添加|严禁添加|do\s+not\s+add|no\s+|without\s+)[^。；;，,\n]{0,18}",
    re.I,
)


def _mask_negated_clauses(text: str) -> str:
    """Replace negated clauses with EQUAL-LENGTH spaces so character offsets match `raw` 1-to-1!"""
    return _NEGATION_CLAUSE_RE.sub(lambda m: " " * len(m.group(0)), text)


def _strip_negated_clauses(text: str) -> str:
    """Backward-compatible alias preserving exact character length."""
    return _mask_negated_clauses(text)


def _line_number_at(text: str, pos: int) -> int:
    return text.count("\n", 0, max(0, pos)) + 1


def _make_text_span(raw: str, start: int, end: int, *, source_kind: str = "user_text", path: str | None = None) -> dict[str, Any]:
    s = max(0, min(len(raw), int(start)))
    e = max(s, min(len(raw), int(end)))
    while s < e and raw[s].isspace():
        s += 1
    while e > s and raw[e - 1].isspace():
        e -= 1
    return {
        "source_kind": source_kind,
        "start": s,
        "end": e,
        "line": _line_number_at(raw, s),
        "quote": raw[s:e],
        "path": path,
    }


def _add_constraint(
    items: list[dict[str, Any]],
    *,
    cid: str,
    category: str,
    kind: str,
    value: Any,
    quote: str,
    verifiable_by_brep: bool,
    detail: str = "",
    unit: str | None = None,
    polarity: str = "required",
    source_span: dict[str, Any] | None = None,
) -> None:
    q_clean = quote.strip()
    if any(
        it["kind"] == kind
        and it["polarity"] == polarity
        and it["quote"] == q_clean
        and (it.get("source_span") or {}).get("start") == (source_span or {}).get("start")
        for it in items
    ):
        return
    items.append({
        "id": cid,
        "schema_version": IR_SCHEMA_VERSION,
        "category": category,
        "kind": kind,
        "polarity": polarity,
        "value": value,
        "unit": unit,
        "quote": q_clean,
        "verifiable_by_brep": verifiable_by_brep,
        "detail": detail or q_clean,
        "source_span": source_span or {
            "source_kind": "user_text",
            "start": None,
            "end": None,
            "line": None,
            "quote": q_clean,
            "path": None,
        },
    })


def parse_engineering_constraints(
    text: str | None,
    *,
    source_kind: str = "user_text",
) -> dict[str, Any]:
    """Parse all explicit engineering constraints from CN/EN/mixed text into a traceable Constraint IR."""
    raw = str(text or "")
    if not raw.strip():
        return {
            "schema_version": IR_SCHEMA_VERSION,
            "source_kind": source_kind,
            "source_text": "",
            "constraints": [],
            "by_category": {},
            "count": 0,
            "required_count": 0,
            "forbidden_count": 0,
        }
    norm = raw.translate(_WIDTH_MAP)
    pos_text = _mask_negated_clauses(norm)
    items: list[dict[str, Any]] = []
    seq = 0

    def push(
        category: str,
        kind: str,
        value: Any,
        match_or_quote: Any,
        verifiable: bool,
        detail: str = "",
        *,
        unit: str | None = None,
        polarity: str = "required",
    ) -> None:
        nonlocal seq
        seq += 1
        if isinstance(match_or_quote, re.Match):
            sp = _make_text_span(raw, match_or_quote.start(), match_or_quote.end(), source_kind=source_kind)
            q_str = sp["quote"] or match_or_quote.group(0)
        else:
            q_str = str(match_or_quote or "").strip()
            idx = norm.find(q_str) if q_str else -1
            sp = (
                _make_text_span(raw, idx, idx + len(q_str), source_kind=source_kind)
                if idx >= 0
                else {"source_kind": source_kind, "start": None, "end": None, "line": None, "quote": q_str, "path": None}
            )
        _add_constraint(
            items,
            cid=f"C{seq:02d}",
            category=category,
            kind=kind,
            value=value,
            quote=q_str,
            verifiable_by_brep=verifiable,
            detail=detail,
            unit=unit,
            polarity=polarity,
            source_span=sp,
        )

    # 0. Explicit forbidden modifier / process constraints ('不要圆角', '无倒角', 'no fillet', '不热处理')
    for m_neg in _NEGATION_CLAUSE_RE.finditer(norm):
        seg = m_neg.group(0)
        if re.search(r"圆角|倒圆|fillet", seg, re.I):
            push("local_modifiers", "fillet", False, m_neg, True, f"明确禁止圆角（{seg.strip()}）", polarity="forbidden")
        if re.search(r"倒角|倒斜角|chamfer", seg, re.I):
            push("local_modifiers", "chamfer", False, m_neg, True, f"明确禁止倒角（{seg.strip()}）", polarity="forbidden")
        if re.search(r"热处理|淬火|调质|heat\s*treatment", seg, re.I):
            push("manufacturing_specs", "heat_treatment", "无", m_neg, False, f"明确不热处理（{seg.strip()}）", polarity="forbidden")

    # 1. Geometry envelope, axis ranges, shaft steps, multi-body merge & named dims (CN + EN, R12.3)
    for ax in ("X", "Y", "Z"):
        for m in re.finditer(
            rf"(?<![A-Za-z]){ax}\s*(?:(?:从|范围|由|=|from)\s*({_NUM})\s*(?:到|至|~|-|—|to|\.\.)\s*(?:{ax}\s*=\s*)?({_NUM})|(?:∈|in|=)\s*\[\s*({_NUM})\s*(?:,|，|\.\.|到|至|~|-|—)\s*({_NUM})\s*\])",
            norm,
            re.I,
        ):
            g1 = m.group(1) if m.group(1) is not None else m.group(3)
            g2 = m.group(2) if m.group(2) is not None else m.group(4)
            push("geometry_envelope", f"axis_range_{ax.lower()}", [float(g1), float(g2)], m, True, unit="mm")
    m_ax = re.search(r"(?:以|绕|沿)(?:全局|世界)?\s*[+-]?\s*([XYZxyz])\s*轴(?:为中心|方向|旋转|回转|拉伸|对称|向上|向下|延伸)?|(?:along|around)\s+[+-]?\s*([XYZxyz])[-\s]*axis", norm, re.I)
    if m_ax:
        ax_val = (m_ax.group(1) or m_ax.group(2) or "").lower()
        push("geometry_envelope", "primary_axis", ax_val, m_ax, True)
    m_lwh = re.search(rf"(?<![A-Za-z0-9.])({_POS_NUM})\s*[×xX*]\s*({_POS_NUM})\s*[×xX*]\s*({_POS_NUM})\s*(?:mm|毫米)?", norm)
    if m_lwh:
        push("geometry_envelope", "lwh_dims", [float(m_lwh.group(1)), float(m_lwh.group(2)), float(m_lwh.group(3))], m_lwh, True, unit="mm")
    for m_step in re.finditer(
        rf"(?:外径|圆柱外径|轴段外径|轴颈外径|底盘外径|圆台外径|OD)\s*(?:为|是)?\s*[ØΦφ]?\s*({_POS_NUM})\s*(?:mm|毫米)?"
        rf"(?:[^。；;\n]{{0,36}}?(?:长|长度|高|高度|厚|厚度|length|height)\s*(?:为|是)?\s*({_POS_NUM})\s*(?:mm|毫米)?)",
        pos_text,
        re.I,
    ):
        push("geometry_envelope", "shaft_step", {"diameter_mm": float(m_step.group(1)), "length_mm": float(m_step.group(2))}, m_step, True, unit="mm")
    for m_coax in re.finditer(
        rf"(?:中心轴线|轴线|同轴中心)(?:为|在|位于)?\s*([XYZxyz])\s*=\s*({_NUM})\s*[、,，与和\s]+([XYZxyz])\s*=\s*({_NUM})",
        norm,
        re.I,
    ):
        push("geometry_envelope", "coaxial_axis", {m_coax.group(1).lower(): float(m_coax.group(2)), m_coax.group(3).lower(): float(m_coax.group(4))}, m_coax, True, unit="mm")
    m_merge = re.search(r"合并为单实体|整体式|单一实体|single\s+solid\s+body", norm, re.I)
    if m_merge:
        push("geometry_envelope", "single_body_merge", True, m_merge, True, "单一合并实体约束")
    for m_named in re.finditer(
        rf"(?:外形长|总[宽高长](?:度)?(?:\s*[（(]?\s*[XYZ]\s*轴?\s*[)）]?)?|板长|底板长|型腔长|立墙厚|板厚|总厚|外形宽|板宽|底板宽|型腔宽|底面在\s*Z\s*=|sitting\s+on\s+Z\s*=|floor\s+Z\s*=|(?<!wall\s)(?<!floor\s)(?:length|width|height|thickness))\s*(?:为|是|:|：|=)?\s*({_NUM})\s*(?:mm|毫米)?",
        pos_text,
        re.I,
    ):
        push("geometry_envelope", "named_dimension", float(m_named.group(1)), m_named, True, unit="mm")

    # 2. Holes, arrays, counterbores, countersinks & ALL machining entry directions (CN + EN)
    m_cb = re.search(r"沉头|沉孔|平底沉|counterbore|\bCB\b", pos_text, re.I)
    if m_cb:
        push("holes_and_arrays", "counterbore", True, m_cb, True, "沉头孔特征")
    m_csk = re.search(r"锪孔|沉锥孔|锥形沉头|countersink|\bCSK\b", pos_text, re.I)
    if m_csk:
        push("holes_and_arrays", "countersink", m_csk.group(0), m_csk, False, f"锪孔/沉锥孔特征（{m_csk.group(0)}）")

    # Mask datum anchors ('底面在 Z=0') and through-hole exit phrases with equal-length spaces to preserve exact spans!
    s_dir = re.sub(r"底面在\s*(?:Z\s*=\s*" + _NUM + r"|XY\s*平面)|bottom\s+(?:face\s+)?at\s+Z\s*=\s*" + _NUM, lambda m: " " * len(m.group(0)), pos_text, flags=re.I)
    s_dir = re.sub(r"(?:穿到|贯通到?|打穿|穿透)\s*(?:底面|顶面)", lambda m: " " * len(m.group(0)), s_dir)
    if re.search(r"盲孔|沉头|沉孔|盲腔|型腔|盲槽|凹槽|浅腔|矩形槽|方槽|切|打|钻|铣|blind|pocket|slot|counterbore|drill", s_dir, re.I):
        seen_dirs: set[tuple[str, str]] = set()
        for pat, dval, dlabel in (
            (r"右侧面|右端面|从右侧|从右向左|\+\s*X\s*(?:面|端面?|侧面?)|from\s+(?:the\s+)?right(?:\s+face)?", ("x", "max"), "右侧面 (+X) 进刀"),
            (r"左侧面|左端面|从左侧|从左向右|-\s*X\s*(?:面|端面?|侧面?)|from\s+(?:the\s+)?left(?:\s+face)?", ("x", "min"), "左侧面 (-X) 进刀"),
            (r"后侧面|后端面|从背面|从后向前|\+\s*Y\s*(?:面|端面?|侧面?)|from\s+(?:the\s+)?back(?:\s+face)?", ("y", "max"), "背面 (+Y) 进刀"),
            (r"前侧面|前端面|从正面|从前向后|-\s*Y\s*(?:面|端面?|侧面?)|from\s+(?:the\s+)?front(?:\s+face)?", ("y", "min"), "正面 (-Y) 进刀"),
            (r"从底面|由底面|反面|在底面(?:打|钻|切|开|沉|盲|槽|腔)|底面(?:打|钻|切|开|沉|向|盲|槽|腔)|下表面|下端面|从下向上|向上(?:切|钻|打|铣)|-\s*Z\s*(?:面|端面?|侧面?)|from\s+(?:the\s+)?bottom(?:\s+face)?", ("z", "min"), "底面 (-Z) 进刀"),
            (r"顶面|上表面|上端面|从顶面|由顶面|从上向下|向下(?:切|钻|打|铣)|\+\s*Z\s*(?:面|端面?|侧面?)|from\s+(?:the\s+)?top(?:\s+face)?", ("z", "max"), "顶面 (+Z) 进刀"),
        ):
            m_d = re.search(pat, s_dir, re.I)
            if m_d and dval not in seen_dirs:
                seen_dirs.add(dval)
                push("holes_and_arrays", "machining_entry_direction", {"axis": dval[0], "entry_side": dval[1]}, m_d, True, dlabel)

    m_b = re.search(r"(?:盲孔|blind\s+holes?)[^。；;，,\n]{0,18}", pos_text, re.I)
    if m_b:
        push("holes_and_arrays", "blind_hole", True, m_b, True, "盲孔特征")
    m_t = re.search(r"(?:通孔|贯通|贯穿|through[-\s]*all(?:\s+holes?)?|through\s+holes?|through\s+bore)[^。；;，,\n]{0,14}", pos_text, re.I)
    if m_t:
        push("holes_and_arrays", "through_hole", True, m_t, True, "通孔特征")
    m_a = re.search(r"(?:线性阵列|矩形阵列|孔阵|网格|分度圆|PCD|四角|bolt\s+circle|linear\s+array|hole\s+grid)[^。；;，,\n]{0,14}", pos_text, re.I)
    if m_a:
        push("holes_and_arrays", "hole_array", True, m_a, True, "孔阵列布局")
    # R12.3: Capture explicit hole diameters, depths, pitches & coordinates for complete dimension span tracking
    def _span_covered(st: int, en: int, kinds: tuple[str, ...]) -> bool:
        for it in items:
            if it["kind"] not in kinds:
                continue
            sp = it.get("source_span") or {}
            cst, cen = sp.get("start"), sp.get("end")
            if isinstance(cst, int) and isinstance(cen, int) and cst <= st and en <= cen:
                return True
        return False

    for m_hd in re.finditer(rf"(?<!外径)(?<!外径\s)(?:[ØΦφ]|孔径|直径)\s*({_POS_NUM})\s*(?:mm|毫米)?", pos_text):
        if _span_covered(m_hd.start(), m_hd.end(), ("shaft_step",)):
            continue
        push("holes_and_arrays", "hole_diameter", float(m_hd.group(1)), m_hd, True, unit="mm")
    for m_hdep in FEATURE_DEPTH_RE.finditer(pos_text):
        dv = float(m_hdep.group(1) or m_hdep.group(2))
        push("holes_and_arrays", "feature_depth", dv, m_hdep, True, unit="mm")
    for m_hp in re.finditer(rf"(?:横向孔距|纵向孔距|中心距|孔距|间距|步距|径向距离|分布圆半径|分度圆直径?|分布圆|PCD|pitch|spacing)\s*(?:为|是|=)?\s*[ØΦφ]?\s*({_POS_NUM})(?:\s*(?:mm|毫米))?", pos_text, re.I):
        push("holes_and_arrays", "hole_pitch", float(m_hp.group(1)), m_hp, True, unit="mm")
    for m_hc in re.finditer(
        rf"[（(]\s*(?:[XYZxyz]\s*=\s*)?({_NUM})\s*[,，]\s*(?:[XYZxyz]\s*=\s*)?({_NUM})\s*[)）]"
        rf"|(?<![A-Za-z])([XYZxyz])\s*=\s*({_NUM})(?!\s*(?:到|至|~|-|—|\.\.))",
        pos_text,
    ):
        if _span_covered(m_hc.start(), m_hc.end(), ("axis_range_x", "axis_range_y", "axis_range_z", "coaxial_axis", "named_dimension")):
            continue
        if m_hc.group(1) is not None and m_hc.group(2) is not None:
            push("holes_and_arrays", "hole_coord", [float(m_hc.group(1)), float(m_hc.group(2))], m_hc, True, unit="mm")
        elif m_hc.group(3) is not None and m_hc.group(4) is not None:
            push("holes_and_arrays", "coord_ordinate", {m_hc.group(3).lower(): float(m_hc.group(4))}, m_hc, True, unit="mm")

    # 3. Pockets, slots & keyways
    m_pk = re.search(r"(?:盲腔|型腔|盲槽|凹槽|浅腔|矩形槽|方槽|blind\s+pocket|recessed\s+pocket|pocket)[^。；;，,\n]{0,16}", pos_text, re.I)
    if m_pk:
        push("pockets_and_slots", "blind_pocket", True, m_pk, True, "盲腔/型腔特征")
    m_kw = re.search(r"(?:平键槽|键槽|keyway)[^。；;，,\n]{0,18}", pos_text, re.I)
    if m_kw:
        push("pockets_and_slots", "keyway_slot", m_kw.group(0).strip(), m_kw, False, f"键槽特征（{m_kw.group(0).strip()}）")
    m_ts = re.search(r"(?:T\s*型槽|T\s*形槽|燕尾槽|环形槽|退刀槽|越程槽|O型圈槽|T-slot|undercut)[^。；;，,\n]{0,16}", pos_text, re.I)
    if m_ts:
        push("pockets_and_slots", "special_slot", m_ts.group(0).strip(), m_ts, False, f"异形槽特征（{m_ts.group(0).strip()}）")

    # 4. Local geometric modifiers
    m_fil = re.search(
        r"(?:圆角|倒圆|圆弧过渡|未注圆角|fillet)\s*(?:R\s*" + _POS_NUM + r")?"
        r"|(?<!半径)(?<!半径\s)(?<![A-Za-z0-9_])R\s*(?:0?\.\d+|[1-8](?:\.\d+)?)(?![A-Za-z0-9_.])\s*(?:圆角|倒圆)?",
        pos_text,
        re.I,
    )
    if m_fil:
        push("local_modifiers", "fillet", m_fil.group(0).strip(), m_fil, False, f"圆角特征（{m_fil.group(0).strip()}）需专项/目视复核")
    m_chf = re.search(
        r"(?:倒角|倒斜角|倒棱|去毛刺|未注倒角|chamfer)\s*(?:C\s*" + _POS_NUM + r"|" + _POS_NUM + r"\s*[×xX]\s*45°?)?"
        r"|(?<![A-Za-z0-9_])C\s*(?:0?\.\d+|[1-9](?:\.\d+)?|1[0-5](?:\.\d+)?)(?![A-Za-z0-9_.])\s*(?:倒角)?",
        pos_text,
        re.I,
    )
    if m_chf:
        push("local_modifiers", "chamfer", m_chf.group(0).strip(), m_chf, False, f"倒角特征（{m_chf.group(0).strip()}）需专项复核")
    m_thr = re.search(r"(?:螺纹孔?|内螺纹|外螺纹|攻丝|tapped\s+hole|thread(?:ed)?|(?<![A-Za-z0-9])M\s*(?:[3-9]|[1-4]\d)(?:\s*[×xX]\s*" + _POS_NUM + r")?\s*(?:螺纹|牙)?)", pos_text, re.I)
    if m_thr and (re.search(r"螺纹|攻丝|牙|tap|thread", m_thr.group(0), re.I) or re.search(r"螺纹|攻丝|tapped|thread", pos_text, re.I)):
        push("local_modifiers", "thread", m_thr.group(0).strip(), m_thr, False, f"螺纹特征（{m_thr.group(0).strip()}）牙型与旋合公差需另行核实")
    m_slp = re.search(r"(?:斜面|斜孔|倾斜\s*" + _POS_NUM + r"|加强筋|筋板|肋板|拔模|draft|rib)", pos_text, re.I)
    if m_slp:
        push("local_modifiers", "complex_surface_or_rib", m_slp.group(0).strip(), m_slp, False, f"复杂表面/加强筋（{m_slp.group(0).strip()}）需人工复核")

    # 5. Wall & floor thickness guards
    m_fl = re.search(r"(?:留底|剩余底厚|底厚|floor\s+thickness)(?:至少|不少于|不小于|>=|≥|\s*at\s+least)?\s*(" + _POS_NUM + r")", pos_text, re.I)
    if m_fl:
        push("wall_and_floor", "min_floor_thickness_mm", float(m_fl.group(1)), m_fl, True, f"最小剩余底厚 >= {m_fl.group(1)} mm", unit="mm")
    m_wl = re.search(r"(?:最小壁厚|剩余壁厚|壁厚|wall\s+thickness)(?:至少|不少于|不小于|>=|≥|\s*at\s+least)\s*(" + _POS_NUM + r")", pos_text, re.I)
    if m_wl:
        push("wall_and_floor", "min_wall_thickness_mm", float(m_wl.group(1)), m_wl, True, f"最小壁厚 >= {m_wl.group(1)} mm", unit="mm")

    # 6. Manufacturing specs: material (with R11.1 grade/condition decomposition!), heat treatment, finish, Ra, tolerances, fits, GD&T
    mat_token_pats = (
        mfg_prim._DISTINCT_UNKNOWN_GRADE_RE.pattern,
        r"(?<![A-Za-z0-9_])(?:Q235[ABCD]?|Q355[ABCDE]?|Q345[ABCDE]?|40Cr(?:_?QT)?|45#?号?钢|45#|06Cr19Ni10|SUS\s*304|304不锈钢|6061(?:-?[A-Za-z]\d*)?|7075(?:-?[A-Za-z]\d*)?|HT\s*200|HT\s*250|ABS工程塑料|铝合金|不锈钢|灰铸铁|碳素?钢)(?![A-Za-z0-9_])",
    )
    mat_match: re.Match | None = None
    mat_end = 0
    for mp in mat_token_pats:
        m_m = re.search(mp, pos_text, re.I)
        if m_m:
            mat_match = m_m
            tail = pos_text[m_m.end():m_m.end() + 8]
            m_suf = re.match(r"\s*(?:不锈钢|铝合金|钛合金|合金钢|灰铸铁|球墨铸铁|工程塑料|塑料|钢)", tail)
            mat_end = m_m.end() + (m_suf.end() if m_suf else 0)
            break
    if mat_match is not None:
        mat_hit = raw[mat_match.start():mat_end].strip() or mat_match.group(0).strip()
        m_res = mfg_prim.resolve_sw_material(mat_hit)
        sp_mat = _make_text_span(raw, mat_match.start(), mat_end, source_kind=source_kind)
        seq += 1
        _add_constraint(
            items,
            cid=f"C{seq:02d}",
            category="manufacturing_specs",
            kind="material_grade",
            value={
                "raw": mat_hit,
                "canonical_key": m_res.get("canonical_key"),
                "base_grade": m_res.get("base_grade"),
                "supply_condition": m_res.get("supply_condition"),
                "grade_status": m_res.get("grade_status"),
                "known_in_catalog": m_res.get("known_in_catalog"),
            },
            quote=mat_hit,
            verifiable_by_brep=False,
            detail=f"材料牌号：{mat_hit}（{'内置库已知' if m_res.get('known_in_catalog') else '非内置库牌号·需人工核实材证/密度'}）",
            source_span=sp_mat,
        )
        if m_res.get("supply_condition"):
            seq += 1
            _add_constraint(
                items,
                cid=f"C{seq:02d}",
                category="manufacturing_specs",
                kind="material_condition",
                value=m_res["supply_condition"],
                quote=mat_hit,
                verifiable_by_brep=False,
                detail=f"材料强化/交货状态：{m_res['supply_condition']}",
                source_span=sp_mat,
            )

    m_ht = re.search(
        r"(?:调质(?:\s*\d+[~-]\d+\s*HB[SW]?)?|淬火(?:\s*\d+[~-]\d+\s*HRC)?|渗碳淬火|渗碳|氮化|正火|去应力退火|退火|固溶时效|T6\s*时效|HRC\s*\d+(?:[~-]\d+)?|HB[SW]?\s*\d+(?:[~-]\d+)?|quenched\s+and\s+tempered|anodiz\w*)",
        pos_text,
        re.I,
    )
    if m_ht and not re.match(r"anodiz", m_ht.group(0), re.I):
        push("manufacturing_specs", "heat_treatment", m_ht.group(0).strip(), m_ht, False, f"热处理要求（{m_ht.group(0).strip()}）")

    m_sf = re.search(r"(?:硬质阳极氧化|本色阳极氧化|阳极氧化|发黑|镀锌|镀铬|镀镍|喷塑|喷砂|酸洗钝化|钝化|磷化|anodized|black\s+oxide|zinc\s+plated)", pos_text, re.I)
    if m_sf:
        push("manufacturing_specs", "surface_finish", m_sf.group(0).strip(), m_sf, False, f"表面处理要求（{m_sf.group(0).strip()}）")

    m_ra = re.search(r"(?<![A-Za-z])Ra\s*(?:<=|≤)?\s*(" + _POS_NUM + r")\s*(?:μm|um)?", pos_text, re.I)
    if m_ra:
        push("manufacturing_specs", "surface_roughness", float(m_ra.group(1)), m_ra, False, f"表面粗糙度 Ra {m_ra.group(1)} μm", unit="μm")

    # Capture ALL tolerance specs (general tolerance class + explicit ±X / +a/-b bilateral limits!)
    for m_gtol in re.finditer(
        r"(?:GB/T\s*1804-[fmcv]|ISO\s*2768-[fmcv][HKL]?|±\s*" + _POS_NUM + r"\s*(?:mm)?|\+\s*" + _POS_NUM + r"\s*/\s*-\s*" + _POS_NUM + r"\s*(?:mm)?)",
        pos_text,
        re.I,
    ):
        push("manufacturing_specs", "tolerance_spec", m_gtol.group(0).strip(), m_gtol, False, f"公差要求（{m_gtol.group(0).strip()}）", unit="mm")

    m_fit = re.search(r"(?<![A-Za-z0-9_])([A-Z]{1,2}\d{1,2}\s*/\s*[a-z]{1,2}\d{1,2})(?![A-Za-z0-9_])", pos_text)
    if m_fit:
        push("manufacturing_specs", "mating_fit", re.sub(r"\s+", "", m_fit.group(1)), m_fit, False, f"配合公差（{m_fit.group(0)}）")

    for m_gdt in re.finditer(r"(?:平面度|圆柱度|圆度|垂直度|平行度|同轴度|位置度|圆跳动|全跳动|对称度)\s*(?:<=|≤|不大于)?\s*[ØΦφ]?\s*(" + _POS_NUM + r")?", pos_text):
        push("manufacturing_specs", "gdt_tolerance", m_gdt.group(0).strip(), m_gdt, False, f"形位公差要求（{m_gdt.group(0).strip()}）", unit="mm")

    # 7. Loads, performance limits & environmental conditions
    m_sfac = re.search(r"安全系数\s*(?:至少|不小于|不少于|>=|≥|为)?\s*(" + _POS_NUM + r")", pos_text)
    if m_sfac:
        push("loads_and_performance", "min_safety_factor", float(m_sfac.group(1)), m_sfac, False, f"安全系数 >= {m_sfac.group(1)}")
    m_defl = re.search(r"(?:端?挠度|最大变形|变形量?)\s*(?:不超过|不大于|<=|≤)\s*(" + _POS_NUM + r")\s*(?:mm|毫米)?", pos_text)
    if m_defl:
        push("loads_and_performance", "max_deflection_mm", float(m_defl.group(1)), m_defl, False, f"挠度上限 <= {m_defl.group(1)} mm", unit="mm")
    m_mass = re.search(r"(?:总?质量|总?重量|总重)\s*(?:不超过|不大于|不得超过|<=|≤)\s*(" + _POS_NUM + r")\s*(kg|公斤|千克|g|克)", pos_text, re.I)
    if m_mass:
        push("loads_and_performance", "max_mass_limit", m_mass.group(0).strip(), m_mass, False, f"质量上限（{m_mass.group(0).strip()}）", unit=m_mass.group(2))
    m_temp = re.search(r"(?:工作温度|使用温度|环境温度|耐温|高温|低温)\s*(?:达|至|为|<=|>=)?\s*([+-]?\d+(?:\.\d+)?)\s*(?:°C|℃|度)", pos_text, re.I)
    if m_temp:
        push("loads_and_performance", "operating_temperature_c", float(m_temp.group(1)), m_temp, False, f"温度工况（{m_temp.group(0).strip()}）", unit="°C")
    m_fat = re.search(r"(?:疲劳|交变载荷|循环寿命|脉动载荷|冲击载荷)", pos_text)
    if m_fat:
        push("loads_and_performance", "fatigue_or_impact", m_fat.group(0).strip(), m_fat, False, f"动态/疲劳工况（{m_fat.group(0).strip()}）")

    unrecognized = detect_unrecognized_dimensions(raw, items)
    by_cat: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        by_cat.setdefault(it["category"], []).append(it)

    return {
        "schema_version": IR_SCHEMA_VERSION,
        "source_kind": source_kind,
        "source_text": raw,
        "constraints": items,
        "by_category": by_cat,
        "count": len(items),
        "required_count": sum(1 for it in items if it["polarity"] == "required"),
        "forbidden_count": sum(1 for it in items if it["polarity"] == "forbidden"),
        "unrecognized_dimensions": unrecognized,
        "unrecognized_dimension_count": len(unrecognized),
    }


_STANDARD_OR_GRADE_NUM_RE = re.compile(
    r"(?:GB/T\s*\d+(?:\.\d+)?(?:-\d+)?|ISO\s*\d+(?:\.\d+)?(?:-\d+)?|ASTM\s*[A-Z]?\d+|Schema\s*v\d+(?:\.\d+)?|"
    r"6061(?:-?T\d+)?|7075(?:-?T\d+)?|5052(?:-?H\d+)?|2024(?:-?T\d+)?|Q235[A-D]?|Q345[A-D]?|Q355[A-D]?|"
    r"45#|45号|40Cr|304|316L?|HT200|HT250|QT\d+(?:-\d+)?|TC4|20CrMnTi|GCr15|38CrMoAl|SUS\d+|"
    r"(?<![A-Za-z0-9_])(?:H|h|k|g|m|p|f|e|d|js|JS|IT)\d{1,2}(?![A-Za-z0-9_]))",
    re.I,
)

_CANDIDATE_DIM_RE = re.compile(
    r"(?:"
    r"[ØΦφ]\s*\d+(?:\.\d+)?(?:\s*[×xX*]\s*\d+(?:\.\d+)?)?"
    r"|(?<![A-Za-z0-9_])(?:R|C)\s*(?:0?\.\d+|\d+(?:\.\d+)?)(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_])M\s*(?:[1-9]|[1-4]\d)(?:\s*[×xX]\s*\d+(?:\.\d+)?)?(?![A-Za-z0-9_])"
    r"|(?:长|宽|高|厚|深|径|半径|孔距|间距|边距|壁厚|底厚|槽宽|槽深|沉深|键槽|偏置|距离|角度|斜角|斜度|倾角|拔模角?|锥度|螺距|模数|齿数|分度圆|凸筋|加强筋|筋厚|筋宽|筋高|length|width|height|thickness|depth|diameter|radius|pitch|spacing|offset|angle|taper|draft|rib)\s*(?:为|是|:|=|约)?\s*[+-]?\d+(?:\.\d+)?(?::\d+(?:\.\d+)?)?\s*(?:mm|毫米|°|度)?"
    r"|\b\d+(?:\.\d+)?\s*(?:mm|毫米|cm|厘米|in|inch|°|度|μm|um)\b"
    r"|(?<![A-Za-z])[XYZxyz]\s*(?:=|∈)\s*\[?\s*[+-]?\d+(?:\.\d+)?"
    r")",
    re.I,
)


def detect_unrecognized_dimensions(raw: str, constraints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """R12.3 Detect explicit numeric engineering dimensions in `raw` NOT covered by ANY recognized constraint."""
    if not raw or not raw.strip():
        return []
    norm = raw.translate(_WIDTH_MAP)
    covered_spans: list[tuple[int, int]] = []
    for c in constraints:
        sp = c.get("source_span") or {}
        st, en = sp.get("start"), sp.get("end")
        if isinstance(st, int) and isinstance(en, int) and en > st:
            covered_spans.append((st, en))
    # Exclude known material grades, standard numbers, ISO fit codes & schema version tags
    for m_std in _STANDARD_OR_GRADE_NUM_RE.finditer(norm):
        covered_spans.append((m_std.start(), m_std.end()))
    # Exclude negated phrases ("不要圆角 R2" already captured as forbidden constraint)
    for m_neg in _NEGATION_CLAUSE_RE.finditer(norm):
        covered_spans.append((m_neg.start(), m_neg.end()))

    unrecognized: list[dict[str, Any]] = []
    seen_spans: set[tuple[int, int]] = set()
    for m in _CANDIDATE_DIM_RE.finditer(norm):
        s, e = m.start(), m.end()
        m_num = re.search(r"[+-]?\d+(?:\.\d+)?", m.group(0))
        if not m_num:
            continue
        ns, ne = s + m_num.start(), s + m_num.end()
        if any(cs <= ns and ne <= ce for cs, ce in covered_spans):
            continue
        if any(max(ns, cs) < min(ne, ce) for cs, ce in covered_spans):
            continue
        if (ns, ne) in seen_spans:
            continue
        seen_spans.add((ns, ne))
        while s < e and raw[s].isspace():
            s += 1
        while e > s and raw[e - 1].isspace():
            e -= 1
        quote = raw[s:e]
        unit = "deg" if re.search(r"°|度|angle|角|斜度|拔模", quote, re.I) else (
            "ratio" if ":" in quote else (
                "μm" if re.search(r"μm|um", quote, re.I) else "mm"
            )
        )
        unrecognized.append({
            "value": float(m_num.group(0)),
            "unit": unit,
            "quote": quote,
            "start": s,
            "end": e,
            "line": _line_number_at(raw, s),
            "context": raw[max(0, s - 12):min(len(raw), e + 12)].strip(),
            "reason": "未绑定到任何已知工程约束规则的显式数值尺寸",
        })
    return unrecognized


def build_constraint_ir(
    *,
    text: str | None = None,
    blueprint: dict[str, Any] | None = None,
    explicit_requirements: dict[str, Any] | None = None,
    language_facts: dict[str, Any] | None = None,
    manufacturing_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """R11.2 Build a unified multi-source Constraint IR fusing user text, drawing blueprint & structured overrides."""
    parsed = parse_engineering_constraints(text, source_kind="user_text")
    constraints: list[dict[str, Any]] = list(parsed["constraints"])
    seq = len(constraints)
    source_kinds: list[str] = ["user_text"] if constraints else []

    # Fuse drawing blueprint dimensions_read & features_plan with exact JSON-path provenance
    if isinstance(blueprint, dict) and blueprint and not blueprint.get("out_of_scope"):
        if "drawing_blueprint" not in source_kinds:
            source_kinds.append("drawing_blueprint")
        bbox = blueprint.get("overall_bbox_mm")
        if isinstance(bbox, list) and len(bbox) == 3:
            seq += 1
            _add_constraint(
                constraints,
                cid=f"C{seq:02d}",
                category="geometry_envelope",
                kind="lwh_dims",
                value=[float(x) for x in bbox],
                quote=f"overall_bbox_mm={bbox}",
                verifiable_by_brep=True,
                detail=f"蓝图三向总外包络 {bbox[0]:g}×{bbox[1]:g}×{bbox[2]:g} mm",
                unit="mm",
                source_span={"source_kind": "drawing_blueprint", "start": None, "end": None, "line": None, "quote": str(bbox), "path": "overall_bbox_mm"},
            )
        for idx_dm, dm in enumerate(blueprint.get("dimensions_read") or []):
            s_dm = str(dm or "").strip()
            if not s_dm:
                continue
            sub_p = parse_engineering_constraints(s_dm, source_kind="drawing_blueprint")
            for sc in sub_p["constraints"]:
                seq += 1
                sp = dict(sc.get("source_span") or {})
                sp["source_kind"] = "drawing_blueprint"
                sp["path"] = f"dimensions_read[{idx_dm}]"
                _add_constraint(
                    constraints,
                    cid=f"C{seq:02d}",
                    category=sc["category"],
                    kind=sc["kind"],
                    value=sc["value"],
                    quote=s_dm,
                    verifiable_by_brep=sc["verifiable_by_brep"],
                    detail=sc["detail"],
                    unit=sc.get("unit"),
                    polarity=sc.get("polarity", "required"),
                    source_span=sp,
                )

    # Fuse explicit structured requirement overrides
    if isinstance(explicit_requirements, dict) and explicit_requirements:
        if "structured_override" not in source_kinds:
            source_kinds.append("structured_override")
        for idx_h, eh in enumerate(explicit_requirements.get("expected_holes") or []):
            if isinstance(eh, dict) and eh.get("entry_side") in ("max", "min"):
                seq += 1
                _add_constraint(
                    constraints,
                    cid=f"C{seq:02d}",
                    category="holes_and_arrays",
                    kind="machining_entry_direction",
                    value={"axis": str(eh.get("axis") or "z"), "entry_side": eh["entry_side"]},
                    quote=f"expected_holes[{idx_h}].entry_side={eh['entry_side']}",
                    verifiable_by_brep=True,
                    detail=f"结构化孔进刀面 ({eh.get('axis', 'z')}, {eh['entry_side']})",
                    source_span={"source_kind": "structured_override", "start": None, "end": None, "line": None, "quote": str(eh.get("entry_side")), "path": f"expected_holes[{idx_h}]"},
                )

    merged_parsed = {
        "schema_version": IR_SCHEMA_VERSION,
        "source_text": parsed["source_text"],
        "constraints": constraints,
        "count": len(constraints),
        "unrecognized_dimensions": parsed.get("unrecognized_dimensions") or [],
        "unrecognized_dimension_count": int(parsed.get("unrecognized_dimension_count") or 0),
    }
    coverage = audit_constraint_coverage(
        merged_parsed,
        acceptance_req=explicit_requirements,
        language_facts=language_facts,
        manufacturing_spec=manufacturing_spec,
    )

    by_cat: dict[str, list[dict[str, Any]]] = {}
    for it in constraints:
        by_cat.setdefault(it["category"], []).append(it)
    return {
        "schema_version": IR_SCHEMA_VERSION,
        "source_kinds": source_kinds,
        "source_text": parsed["source_text"],
        "constraints": constraints,
        "by_category": by_cat,
        "count": len(constraints),
        "required_count": sum(1 for it in constraints if it["polarity"] == "required"),
        "forbidden_count": sum(1 for it in constraints if it["polarity"] == "forbidden"),
        "with_text_span_count": sum(1 for it in constraints if (it.get("source_span") or {}).get("start") is not None),
        "unrecognized_dimensions": merged_parsed["unrecognized_dimensions"],
        "unrecognized_dimension_count": merged_parsed["unrecognized_dimension_count"],
        "coverage": coverage,
    }


def audit_constraint_coverage(
    parsed: dict[str, Any],
    *,
    acceptance_req: dict[str, Any] | None = None,
    language_facts: dict[str, Any] | None = None,
    manufacturing_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit which parsed constraints are bound to active gates vs review-required vs omitted."""
    constraints = list((parsed or {}).get("constraints") or [])
    verified_or_bound: list[dict[str, Any]] = []
    review_required: list[dict[str, Any]] = []
    omitted: list[dict[str, Any]] = []
    review_messages: list[str] = []

    req = acceptance_req if isinstance(acceptance_req, dict) else {}
    lfacts = language_facts if isinstance(language_facts, dict) else {}
    mspec = manufacturing_spec if isinstance(manufacturing_spec, dict) else {}

    exp_holes = list(req.get("expected_holes") or []) + list(req.get("expected_hole_groups") or [])
    exp_pockets = list(req.get("expected_pockets") or [])
    exp_steps = list(req.get("expected_outer_steps") or [])
    has_req_ctx = acceptance_req is not None
    has_lang_ctx = language_facts is not None

    def _lang_has(bucket: str, key: str) -> bool:
        return isinstance(lfacts.get(bucket), dict) and key in lfacts[bucket]

    for c in constraints:
        kind = c["kind"]
        cat = c["category"]
        pol = c.get("polarity") or "required"
        bound = False
        bound_gate = None
        is_omission = False

        if has_req_ctx:
            if pol == "forbidden" and kind in ("fillet", "chamfer"):
                allowed_m = req.get("allowed_modifiers")
                if isinstance(allowed_m, list) and kind not in allowed_m:
                    bound = True
                    bound_gate = "occ_acceptance.UNREQUESTED_MODIFIER_FEATURE"
            elif kind.startswith("axis_range_") or kind == "lwh_dims":
                bound = bool(req.get("expected_bounds_mm") or req.get("expected_dims_mm"))
                bound_gate = "occ_acceptance.BOUNDS_OR_DIMS" if bound else None
                if not bound:
                    is_omission = True
            elif kind in ("shaft_step", "coaxial_axis"):
                bound = bool(exp_steps)
                bound_gate = "occ_acceptance.OUTER_STEP_GATE" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "single_body_merge":
                bound = req.get("expected_bodies") == 1
                bound_gate = "occ_acceptance.BODY_COUNT" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "named_dimension":
                bound = bool(req.get("expected_bounds_mm") or req.get("expected_dims_mm") or exp_pockets or exp_steps)
                bound_gate = "occ_acceptance.NAMED_DIM" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "primary_axis":
                bound = bool(req.get("expected_primary_axis"))
                bound_gate = "occ_acceptance.AXIS_MISMATCH" if bound else None
                if not bound:
                    bound = any(f.get("axis") == c.get("value") for f in (*exp_holes, *exp_pockets))
                    bound_gate = "occ_acceptance.HOLE_OR_POCKET_AXIS" if bound else None
                    is_omission = not bound
            elif kind == "counterbore":
                bound = any(isinstance(h.get("counterbore"), dict) for h in exp_holes) or bool(req.get("expected_counterbore_marks"))
                bound_gate = "occ_acceptance.COUNTERBORE" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "machining_entry_direction":
                c_val = c.get("value") if isinstance(c.get("value"), dict) else {}
                c_ax = c_val.get("axis")
                c_es = c_val.get("entry_side")
                bound = any(
                    h.get("entry_side") == c_es and (not c_ax or h.get("axis") == c_ax)
                    for h in exp_holes
                ) or any(
                    p.get("entry_side") == c_es and (not c_ax or p.get("axis") == c_ax)
                    for p in exp_pockets
                ) or any(
                    isinstance(h.get("counterbore"), dict) and h["counterbore"].get("entry_side") == c_es and (not c_ax or h.get("axis") == c_ax)
                    for h in exp_holes
                )
                bound_gate = "occ_acceptance.DIRECTION_GATE" if bound else None
                if not bound:
                    is_omission = True
            elif kind in ("blind_hole", "through_hole", "hole_array", "hole_pitch"):
                bound = bool(exp_holes)
                bound_gate = "occ_acceptance.HOLE_GATE" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "hole_diameter":
                bound = bool(exp_holes or exp_steps)
                bound_gate = "occ_acceptance.HOLE_OR_STEP_DIAMETER" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "feature_depth":
                bound = bool(exp_holes or exp_pockets)
                bound_gate = "occ_acceptance.DEPTH_GATE" if bound else None
                if not bound:
                    is_omission = True
            elif kind in ("hole_coord", "coord_ordinate"):
                bound = bool(exp_holes or exp_pockets or req.get("expected_bounds_mm") or exp_steps)
                bound_gate = "occ_acceptance.COORD_GATE" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "blind_pocket":
                bound = bool(exp_pockets)
                bound_gate = "occ_acceptance.POCKET_GATE" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "min_floor_thickness_mm":
                bound = req.get("min_floor_thickness_mm") is not None
                bound_gate = "occ_acceptance.THIN_FLOOR" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "min_wall_thickness_mm":
                bound = req.get("min_wall_thickness_mm") is not None
                bound_gate = "occ_acceptance.THIN_WALL" if bound else None
                if not bound:
                    is_omission = True

        if has_lang_ctx and not bound:
            if kind == "material_grade":
                if _lang_has("meta", "material_id"):
                    bound = True
                    bound_gate = "language_design.meta.material_id"
                elif _lang_has("meta", "unknown_material_grade"):
                    bound = False
                else:
                    is_omission = True
            elif kind == "mating_fit":
                bound = _lang_has("interface", "fit_code")
                bound_gate = "language_design.interface.fit_code" if bound else None
            elif kind == "min_safety_factor":
                bound = _lang_has("limits", "min_safety_factor")
                bound_gate = "language_design.limits.min_safety_factor" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "max_deflection_mm":
                bound = _lang_has("limits", "max_deflection_mm")
                bound_gate = "language_design.limits.max_deflection_mm" if bound else None
                if not bound:
                    is_omission = True
            elif kind == "max_mass_limit":
                bound = _lang_has("limits", "max_mass_kg")
                bound_gate = "language_design.limits.max_mass_kg" if bound else None
                if not bound:
                    is_omission = True
            elif cat in ("geometry_envelope", "holes_and_arrays", "pockets_and_slots", "wall_and_floor"):
                bound = bool(lfacts.get("envelope") or lfacts.get("interface") or lfacts.get("open_domain"))
                bound_gate = "language_design.geometry" if bound else None

        if mspec and not bound:
            mconf = mspec.get("manufacturing_confirmation") if isinstance(mspec.get("manufacturing_confirmation"), dict) else {}
            if kind == "material_grade" and mconf.get("material_confirmed"):
                bound = True
                bound_gate = "mfg_spec.grade"
            elif kind == "material_condition" and mconf.get("supply_condition_confirmed"):
                bound = True
                bound_gate = "mfg_spec.supply_condition"
            elif kind == "heat_treatment" and mconf.get("heat_treatment_confirmed"):
                bound = True
                bound_gate = "mfg_spec.heat_treatment"
            elif kind == "surface_finish" and mconf.get("surface_finish_confirmed"):
                bound = True
                bound_gate = "mfg_spec.surface_finish"
            elif kind == "tolerance_spec" and mconf.get("general_tolerance_confirmed"):
                bound = True
                bound_gate = "mfg_spec.general_tolerance"

        sp = c.get("source_span") or {}
        span_tag = f" [原文 {sp['start']}..{sp['end']}]" if sp.get("start") is not None else ""
        c_annotated = dict(c)
        if bound:
            c_annotated["binding_status"] = "verified_or_bound"
            c_annotated["bound_gate"] = bound_gate
            verified_or_bound.append(c_annotated)
        elif is_omission:
            c_annotated["binding_status"] = "omitted"
            c_annotated["bound_gate"] = None
            omitted.append(c_annotated)
            review_messages.append(f"遗漏约束提醒：需求中明确提及「{c['detail']}」{span_tag}，但当前阶段未解析绑定到自动核验项，请人工复核。")
        else:
            c_annotated["binding_status"] = "review_required"
            c_annotated["bound_gate"] = None
            review_required.append(c_annotated)
            review_messages.append(f"专项复核提醒：需求提及「{c['detail']}」{span_tag}，超出当前自动几何核验范围，须人工或专项工艺确认。")

    unrec = list((parsed or {}).get("unrecognized_dimensions") or [])
    if not unrec and isinstance((parsed or {}).get("source_text"), str) and (parsed or {}).get("source_text").strip():
        unrec = detect_unrecognized_dimensions(parsed["source_text"], constraints)
    for u in unrec:
        review_messages.append(
            f"未识别尺寸提醒：原文提及「{u['quote']}」[原文 {u['start']}..{u['end']}]，但未绑定到任何已知几何或工艺约束，请人工复核是否遗漏。"
        )

    total = len(constraints)
    cov_pct = round(100.0 * len(verified_or_bound) / total, 2) if total > 0 else 100.0
    denom_complete = total + len(unrec)
    completeness_pct = round(100.0 * len(verified_or_bound) / denom_complete, 2) if denom_complete > 0 else 100.0
    return {
        "schema_version": IR_SCHEMA_VERSION,
        "total_constraints": total,
        "verified_or_bound_count": len(verified_or_bound),
        "review_required_count": len(review_required),
        "omitted_count": len(omitted),
        "unrecognized_dimension_count": len(unrec),
        "has_unrecognized_dimensions": len(unrec) > 0,
        "unrecognized_dimensions": unrec,
        "coverage_pct": cov_pct,
        "completeness_score_pct": completeness_pct,
        "has_omissions": len(omitted) > 0,
        "verified_or_bound": verified_or_bound,
        "review_required": review_required,
        "omitted": omitted,
        "review_messages": review_messages,
    }


_FAILURE_CODE_TO_KINDS: dict[str, tuple[str, ...]] = {
    "BOUNDS_MISMATCH": ("axis_range_x", "axis_range_y", "axis_range_z", "lwh_dims", "named_dimension"),
    "DIMS_MISMATCH": ("axis_range_x", "axis_range_y", "axis_range_z", "lwh_dims", "named_dimension"),
    "BODY_COUNT_MISMATCH": ("single_body_merge",),
    "AXIS_MISMATCH": ("primary_axis",),
    "BOSS_STEP_MISMATCH": ("shaft_step", "hole_diameter"),
    "BOSS_HEIGHT_MISMATCH": ("shaft_step", "named_dimension"),
    "BOSS_SPAN_MISMATCH": ("shaft_step", "axis_range_z"),
    "BOSS_CONCENTRICITY_MISMATCH": ("coaxial_axis", "shaft_step"),
    "HOLE_MISSING": ("blind_hole", "through_hole", "hole_array", "hole_diameter", "hole_coord"),
    "HOLE_SPAN_MISMATCH": ("through_hole", "axis_range_x", "axis_range_y", "axis_range_z"),
    "HOLE_COUNT_MISMATCH": ("hole_array", "blind_hole", "through_hole"),
    "HOLE_DEPTH_MISMATCH": ("blind_hole", "feature_depth"),
    "BLIND_HOLE_PIERCED": ("blind_hole", "feature_depth"),
    "BLIND_HOLE_DIRECTION_MISMATCH": ("machining_entry_direction", "blind_hole"),
    "COUNTERBORE_MISSING": ("counterbore",),
    "COUNTERBORE_DEPTH_MISMATCH": ("counterbore", "feature_depth"),
    "COUNTERBORE_DIRECTION_MISMATCH": ("machining_entry_direction", "counterbore"),
    "POCKET_MISSING": ("blind_pocket",),
    "POCKET_DEPTH_MISMATCH": ("blind_pocket", "feature_depth"),
    "POCKET_DIRECTION_MISMATCH": ("machining_entry_direction", "blind_pocket"),
    "THIN_FLOOR": ("min_floor_thickness_mm",),
    "THIN_EDGE_WALL": ("min_wall_thickness_mm",),
    "THIN_HOLE_LIGAMENT": ("min_wall_thickness_mm",),
    "THIN_POCKET_WALL": ("min_wall_thickness_mm",),
    "UNREQUESTED_MODIFIER_FEATURE": ("fillet", "chamfer"),
    "FILLET_MISSING": ("fillet",),
    "FILLET_RADIUS_MISMATCH": ("fillet",),
    "CHAMFER_MISSING": ("chamfer",),
    "CHAMFER_SIZE_MISMATCH": ("chamfer",),
}


def attach_failure_provenance(
    failures: list[dict[str, Any]],
    constraints: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """R11.2 Link each acceptance failure back to its exact originating constraint IDs and text spans."""
    if not failures or not constraints:
        return failures
    for f in failures:
        if not isinstance(f, dict):
            continue
        code = str(f.get("code") or "")
        target_kinds = _FAILURE_CODE_TO_KINDS.get(code)
        if not target_kinds:
            continue
        linked = [
            {
                "id": c["id"],
                "kind": c["kind"],
                "polarity": c.get("polarity", "required"),
                "quote": c.get("quote"),
                "source_span": c.get("source_span"),
            }
            for c in constraints
            if c.get("kind") in target_kinds
        ]
        if linked:
            f["source_constraints"] = linked[:4]
    return failures
