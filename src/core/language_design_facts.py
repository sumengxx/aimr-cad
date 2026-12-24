# -*- coding: utf-8 -*-
"""Deterministic Engineering NLP Fact Extractor, Route Classifier & Clarification Planner.

Extracted from `workbench_language_design.py` (P2 modular architecture):
  - Classifies natural-language engineering design requests across the 6 Level-2 case families,
    custom registered cases, and Open-Domain synthesis (`_classify_route`).
  - Extracts structured loads, geometry, interfaces, material grades (preserving unknown grades
    without silent downgrade), unit conversions (kW/rpm -> N·m, kg -> N), and quotes
    (`extract_engineering_facts`).
  - Computes missing critical questions (`_compute_missing_questions`, `_followup_questions`),
    merges user clarifications (`_merge_confirmed`), and builds flat optimization requests
    (`_build_flat_req_from_confirmed`).

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

import math
import re
from typing import Any

try:
    from core import engineering_materials as matlib
    from core import standard_parts
    from core import workbench_case_library as case_lib
    from core import workbench_open_domain as open_domain
except ImportError:
    from src.core import engineering_materials as matlib
    from src.core import standard_parts
    from src.core import workbench_case_library as case_lib
    from src.core import workbench_open_domain as open_domain


GRAVITY_M_S2 = 9.80665
OPEN_DOMAIN_CASE_ID = "__open_domain__"

# Quick-start Level 1 example prompts for the Workbench UI (case library + open-domain + controls!)
LEVEL1_EXAMPLES: list[dict[str, str]] = [
    {
        "id": "open_asm_clevis_hinge",
        "tag": "开放域 · 3件铰链",
        "title": "3 件式双耳铰链机构总成（±45° 摆动 + 零干涉运动）",
        "prompt": "设计一套3件式U型双耳铰链机构总成（双耳支座+连杆叉头+销轴），销轴 Ø16 mm，双耳内距 28 mm，H7/g6 间隙配合，承受 4000 N 铰接拉力，45钢调质，优先轻量化。",
    },
    {
        "id": "open_asm_motor_coupling",
        "tag": "开放域 · 3件传动",
        "title": "3 件式电机座-刚性联轴器-从动轴总成（360° + GB/T 1095 平键）",
        "prompt": "设计一套3件式电机座-刚性联轴器-从动轴传动总成，配 NEMA 23 电机止口 Ø38.5 mm，轴径 Ø20 mm，传递扭矩 35 N·m、径向力 800 N，45钢调质，安全系数至少 2.0，优先轻量化。",
    },
    {
        "id": "open_asm_linear_slider",
        "tag": "开放域 · 2件滑台",
        "title": "2 件式精密直线导轨滑台总成（Z向全行程 7 姿态运动）",
        "prompt": "设计一套2件式精密直线导轨与滑块小车移动总成，导轨总长 180 mm，导轨宽 28 mm，有效行程 90 mm，承受 2000 N 垂直工作载荷，45钢调质，优先轻量化。",
    },
    {
        "id": "open_stepped_gear_hub",
        "tag": "开放域 · 平键齿轮坯",
        "title": "带 GB/T 1095 平键槽阶梯齿轮坯（平键校核 + 0%体积误差）",
        "prompt": "设计一个带 GB/T 1095 平键槽的阶梯齿轮坯，外径 Ø110 mm，齿宽 24 mm，轴孔 Ø28 mm（H7/k6），传递扭矩 120 N·m，45钢调质，安全系数至少 2.0，优先轻量化。",
    },
    {
        "id": "open_u_clevis",
        "tag": "开放域 · 单件双耳",
        "title": "U 型气缸双耳铰接支座（开放域合成 + 精扫优化）",
        "prompt": "设计一个U型气缸双耳铰接支座，底板 100×60 mm、四角 M8 固定孔，立耳中心高 55 mm 各开 Ø16 销轴孔，承受 3000 N 拉力，45钢调质，优先轻量化。",
    },
    {
        "id": "open_pocketed_adapter",
        "tag": "开放域 · 减重腔",
        "title": "伺服电机减重腔过渡板（开放域板厚+槽深双寻优）",
        "prompt": "做一个带减重腔的伺服电机过渡安装板，外形 140×100 mm，四角 M8 通孔，中心 Ø42 定位止口孔，沉槽深 6 mm，承重 150 kg，用 6061 铝合金，安全系数至少 2.0，优先轻量化。",
    },
    {
        "id": "open_pipe_clamp",
        "tag": "开放域 · 管夹",
        "title": "Ø32 液压管夹固定座（开放域开口槽鞍座）",
        "prompt": "设计一个液压管夹固定座，夹紧 Ø32 液压管，底脚 2 个 M8 螺栓孔，Q235B 钢，承受 1200 N 外载，安全系数至少 2.0，优先轻量化。",
    },
    {
        "id": "servo_cantilever_bracket",
        "tag": "案例库 · 单件",
        "title": "壁挂伺服电机悬臂支座（含澄清与轻量化优化）",
        "prompt": "帮我设计一个壁挂式悬臂安装支座，用来承重 180 kg 的伺服电机，悬臂伸出 85 mm，用 6061 铝合金轻量化，安全系数至少 2.0，端挠度不超过 0.5 mm。",
    },
    {
        "id": "shaft_bearing_system_6206",
        "tag": "案例库 · 3件总成",
        "title": "3 件式 6206 轴承立式轴系总成（多件装配 + 360° 运动）",
        "prompt": "设计一套带 6206 轴承的立式支承座与传动轴 3 件总成，45钢调质，传递扭矩 50 N·m、径向力 3500 N，总宽不超过 195 mm，优先轻量化。",
    },
    {
        "id": "motor_drive_shaft_kw",
        "tag": "案例库 · 功率换算",
        "title": "电机直连阶梯传动轴（功率/转速自动折算扭矩）",
        "prompt": "设计一根连接 3 kW、960 rpm 减速电机的阶梯传动轴，配 6205 轴承，跨距 80 mm，径向力 1500 N，45钢调质，安全系数至少 2.0。",
    },
    {
        "id": "incomplete_clarification_demo",
        "tag": "主动澄清演示",
        "title": "欠条件需求演示（验证主动追问补齐工况）",
        "prompt": "帮我做一个悬臂承重支架，安装在墙面上固定设备，尽量轻一点。",
    },
    {
        "id": "infeasible_physics_control",
        "tag": "无解物理对照",
        "title": "物理超限无解反例（验证不妥协拒绝与瓶颈报告）",
        "prompt": "设计一个壁挂悬臂安装支座，悬臂伸出 140 mm，承受 45000 N 垂直载荷，用 Q235B 钢，总质量不超过 0.5 kg，安全系数至少 3.0。",
    },
]


# ---------------------------------------------------------------------------
# 1. Deterministic Engineering NLP Requirement Extractor (Zero-COM, Offline)
# ---------------------------------------------------------------------------

_ROUTE_KEYWORDS: list[tuple[str, list[str]]] = [
    (
        "bearing_shaft_support_assembly",
        ["3件", "三件", "轴系总成", "轴承座与传动轴", "轴承座与轴", "轴承-支承座", "支承座与传动轴", "轴承支承总成", "带轴承的支承座总成"],
    ),
    (
        "coaxial_housing_shaft_assembly",
        ["同轴定位", "法兰座与轴", "套筒座与轴", "同轴装配", "套筒与轴总成", "轴套与轴总成", "定位座总成"],
    ),
    (
        "bearing_pedestal_block",
        ["轴承座", "支承座", "立式轴承", "轴承支座", "pillow", "pedestal"],
    ),
    (
        "stepped_drive_shaft",
        ["阶梯轴", "传动轴", "主轴", "电机轴", "转轴", "drive shaft", "stepped shaft"],
    ),
    (
        "bolted_flange_coupling",
        ["法兰盘", "螺栓法兰", "连接法兰", "联轴法兰", "安装法兰", "flange"],
    ),
    (
        "cantilever_mount_bracket",
        ["悬臂", "壁挂", "L型支座", "L形支座", "墙面支架", "承重支架", "承重支座", "悬臂支架", "悬臂支座", "bracket", "cantilever"],
    ),
]


_OPEN_NOUN_HINTS = (
    "板", "块", "座", "架", "盒", "壳", "钩", "臂", "夹", "叉", "环", "盖", "筒", "槽", "托", "耳", "块",
    "plate", "block", "housing", "clamp", "lug", "clevis", "enclosure", "slider", "holder", "mount",
)


def _classify_route(
    text: str,
    custom_cases: list[dict[str, Any]] | None = None,
    *,
    route_mode: str = "auto",
) -> dict[str, Any]:
    """Rank candidate Level 2 schemes vs Open-Domain synthesis and return transparent rationale."""
    low = text.lower()
    mode = str(route_mode or "auto").strip().lower()
    if mode not in ("auto", "case_library", "open_domain"):
        mode = "auto"

    od = open_domain.detect_open_domain_intent(text)
    od_asm = open_domain.detect_open_domain_assembly_intent(text)
    scores: list[tuple[int, str, list[str]]] = []

    for cid, kws in _ROUTE_KEYWORDS:
        hits = [kw for kw in kws if kw.lower() in low]
        score = len(hits) * 10
        # Multi-clue boosts
        if cid == "bearing_shaft_support_assembly":
            if ("轴承" in text and "轴" in text and ("支座" in text or "支承座" in text or "总成" in text or "装配" in text)):
                score += 18
                hits.append("复合线索:轴承+支座+轴装配")
        elif cid == "coaxial_housing_shaft_assembly":
            if ("同轴" in text and ("装配" in text or "总成" in text or "轴" in text)):
                score += 14
                hits.append("复合线索:同轴+装配")
        elif cid == "stepped_drive_shaft":
            if ("扭矩" in text or "kw" in low or "rpm" in low) and "轴" in text and "总成" not in text and "座" not in text:
                score += 12
                hits.append("复合线索:扭矩/功率+轴")
        elif cid == "bolted_flange_coupling":
            if "分度圆" in text or ("螺栓" in text and "法兰" in text):
                score += 12
                hits.append("复合线索:分度圆/螺栓法兰")
        elif cid == "cantilever_mount_bracket":
            if ("悬臂" in text or "壁挂" in text or "墙面" in text or "支架" in text or "支座" in text) and "轴承" not in text:
                score += 8
                hits.append("复合线索:悬臂/墙面承重")
        scores.append((score, cid, list(dict.fromkeys(hits))))

    # Also check registered custom parametric cases by title/function match
    for rec in custom_cases or []:
        title = str(rec.get("title") or "")
        if title and title.lower() in low:
            scores.append((30, rec["id"], [f"命中自定义沉淀案例:{title}"]))

    scores.sort(key=lambda item: (-item[0], item[1]))
    top_score, top_id, top_hits = scores[0]
    alternatives = []
    for sc, cid, hits in scores:
        case_meta = case_lib.BUILTIN_CASES.get(cid)
        title = case_meta["title"] if case_meta else cid
        alternatives.append({
            "case_id": cid,
            "title": title,
            "kind": case_meta["kind"] if case_meta else "custom_part",
            "score": sc,
            "matched_clues": hits,
            "selected": False,
            "rationale": (
                f"备选工程案例（命中：{'、'.join(hits)}）" if hits else "未命中当前功能描述线索"
            ),
        })

    # Decide Open-Domain (Multi-Part Assembly OR Single Part) vs Built-In Case Library
    has_open_noun = any(n in low for n in _OPEN_NOUN_HINTS)
    od_asm_wins = bool(od_asm["detected"])
    od_best_score = max(od_asm["score"], od["score"]) if od_asm_wins else od["score"]
    choose_open = False
    if mode == "open_domain":
        choose_open = True
    elif mode == "auto":
        if (od_asm["detected"] or od["detected"]) and od_best_score >= top_score:
            choose_open = True
        elif top_score <= 0 and has_open_noun:
            choose_open = True

    if choose_open:
        if od_asm_wins:
            clues = list(od_asm["matched_clues"]) or ["开放域多件机构装配"]
            alternatives.insert(0, {
                "case_id": OPEN_DOMAIN_CASE_ID,
                "title": f"开放域多件装配 · {od_asm['archetype_title']}",
                "kind": "open_domain_assembly",
                "score": max(od_asm["score"], top_score + 12, 24),
                "matched_clues": clues,
                "selected": True,
                "rationale": "超出 6 类固定案例族的多件机构装配，启用等级 1 开放域多件装配双引擎（原生配合 + 多姿态零干涉运动 + 受控寻优）",
            })
            return {
                "matched": True,
                "route_mode": "open_domain",
                "case_id": OPEN_DOMAIN_CASE_ID,
                "archetype_id": od_asm["archetype_id"],
                "case_title": f"开放域多件装配 · {od_asm['archetype_title']}",
                "function": f"open_domain_{od_asm['archetype_id']}",
                "route_kind": "assembly",
                "confidence": round(min(0.97, 0.74 + od_asm["score"] / 55.0), 2),
                "matched_clues": clues,
                "alternatives": alternatives,
                "rationale": (
                    f"识别为开放域多件装配「{od_asm['archetype_title']}」（命中：{'、'.join(clues)}），"
                    "已自动启用「等级 1 开放域多件装配合成 + 声明式配合/运动校核 + 受控多轮寻优」路线。"
                ),
            }

        clues = list(od["matched_clues"]) or (["开放域自定义机械结构"] if has_open_noun else ["用户指定开放域模式"])
        alternatives.insert(0, {
            "case_id": OPEN_DOMAIN_CASE_ID,
            "title": f"开放域从零设计 · {od['archetype_title']}",
            "kind": "open_domain_part",
            "score": max(od["score"], top_score + 10, 20),
            "matched_clues": clues,
            "selected": True,
            "rationale": "超出 6 类固定案例族，启用等级 1 开放域双引擎从零合成 + 受控多轮寻优",
        })
        return {
            "matched": True,
            "route_mode": "open_domain",
            "case_id": OPEN_DOMAIN_CASE_ID,
            "archetype_id": od["archetype_id"],
            "case_title": f"开放域从零设计 · {od['archetype_title']}",
            "function": f"open_domain_{od['archetype_id']}",
            "route_kind": "part",
            "confidence": round(min(0.96, 0.72 + od["score"] / 50.0), 2),
            "matched_clues": clues,
            "alternatives": alternatives,
            "rationale": (
                f"识别为开放域结构「{od['archetype_title']}」（命中：{'、'.join(clues)}），"
                "不强行套用 6 类固定案例模板，已自动切换「等级 1 开放域双引擎从零合成 + 多轮寻优」路线。"
            ),
        }

    if top_score <= 0:
        return {
            "matched": False,
            "route_mode": "auto",
            "case_id": None,
            "route_kind": "needs_clarification",
            "confidence": 0.0,
            "matched_clues": [],
            "alternatives": alternatives,
            "rationale": "当前描述尚未明确机械零件或装配结构类型，请补充具体结构形式（支持任意机械结构开放域从零设计或 6 类标准工程案例）。",
        }

    for alt in alternatives:
        if alt["case_id"] == top_id:
            alt["selected"] = True
            alt["rationale"] = f"命中关键词/功能线索（{'、'.join(top_hits)}），匹配度最高"
            break

    meta = case_lib.BUILTIN_CASES.get(top_id)
    return {
        "matched": True,
        "route_mode": "case_library",
        "case_id": top_id,
        "case_title": meta["title"] if meta else top_id,
        "function": meta["function"] if meta else "custom_part_reuse",
        "route_kind": "assembly" if (meta and meta["kind"] == "assembly") else "part",
        "confidence": round(min(0.98, 0.55 + top_score / 40.0), 2),
        "matched_clues": top_hits,
        "alternatives": alternatives,
        "rationale": f"基于功能描述命中「{'、'.join(top_hits)}」，优先选用工程案例族「{meta['title'] if meta else top_id}」进入受控参数优化。",
    }


# Normalize full-width ASCII one character at a time so source spans stay valid.
_WIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}
_DECIMAL = r"(?:\d+(?:\.\d+)?|\.\d+)"
_ASSIGN = r"\s*(?:改成|改为|调整为|更改为|[=:为约])?\s*"
_END_UNIT = r"(?![a-zA-Z0-9/²³])"
_LENGTH = {"mm": 1, "毫米": 1, "cm": 10, "厘米": 10, "m": 1000, "米": 1000}
_FORCE = {"n": 1, "牛": 1, "牛顿": 1, "kn": 1000, "千牛": 1000, "千牛顿": 1000}
_WEIGHT = {"kg": GRAVITY_M_S2, "公斤": GRAVITY_M_S2, "千克": GRAVITY_M_S2}
_TORQUE = {"nmm": 0.001, "nm": 1, "knm": 1000, "牛米": 1, "牛毫米": 0.001, "千牛米": 1000}
_POWER = {"kw": 1, "千瓦": 1, "w": 0.001, "瓦": 0.001}
_SPEED = {"rpm": 1, "r/min": 1, "转/分": 1, "转/分钟": 1, "转每分": 1, "转每分钟": 1}


def _quantity(text: str, units: dict, prefix: str = "", *, exact: bool = False) -> tuple[float, str] | None:
    """Match a complete dimensioned quantity. Never read the m of mm as metres."""
    alternatives = "|".join(re.escape(u) for u in sorted(units, key=len, reverse=True))
    if units is _TORQUE:
        alternatives = r"(?:k?n\s*[·.*-]?\s*mm?|牛毫米|牛米|千牛米)"
    suffix = _END_UNIT
    if "n" in units:
        suffix += r"(?!\s*[·.*-]?\s*m|米)"
    pattern = rf"{prefix}(?<![\d.+-])({_DECIMAL})\s*({alternatives}){suffix}"
    match = (re.fullmatch if exact else re.search)(pattern, text, re.I)
    if not match:
        return None
    unit = re.sub(r"[\s·.*-]", "", match[2].lower()) if units is _TORQUE else match[2].lower()
    factor = units.get(unit)
    if factor is None:
        return None
    value = float(match[1]) * factor
    value = round(value, 8)
    return (value, match[0].strip()) if math.isfinite(value) and value > 0 else None


def _bearing_options(text: str) -> list[str]:
    # Unicode word boundaries do not separate CJK text and ASCII identifiers.
    matches = re.finditer(
        r"(?<![a-zA-Z0-9_.])6[023]\d{2}(?![a-zA-Z0-9_.]|\s*(?:rpm|r/min|转/分|k?n(?![a-z])|k?w(?![a-z])|kg|mm|厘米|毫米|千瓦|千牛|牛))",
        text.translate(_WIDTH), re.I,
    )
    options = []
    end = 0
    for match in matches:
        if re.search(r"(?:改为|改成|换成|更换为|更正为)\s*$", text[end:match.start()]):
            options.clear()
        if match[0] in standard_parts.BEARING_GB276 and match[0] not in options:
            options.append(match[0])
        end = match.end()
    return options


def _motor_torque(power: dict, speed: dict) -> dict:
    torque = round(9550.0 * power["value"] / speed["value"], 2)
    if not math.isfinite(torque) or torque <= 0:
        raise ValueError("无法从给定功率和转速得到有效扭矩，请核对单位。")
    return {
        "value": torque,
        "quote": f"{power['quote']} @ {speed['quote']}",
        "note": f"由 T = 9550 × P({power['value']:g} kW) / n({speed['value']:g} rpm) 折算",
        "origin": "derived_from_power_speed",
        "derived_from": ["drive.power_kw", "drive.speed_rpm"],
    }


def _match_first_number(text: str, patterns: list[str]) -> tuple[float, str] | None:
    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            val = float(m.group(1))
            if math.isfinite(val):
                return val, m.group(0).strip()
    return None


# Explicit non-library alloy/material grades that MUST NEVER be silently downgraded by generic words
# ("不锈钢" -> 304, "铝合金" -> 6061_T6, "钢" -> Q235B)!
_UNKNOWN_LANGUAGE_MATERIAL_RE = re.compile(
    r"(?<![A-Za-z0-9_])("
    r"316L?|301|303|310S?|321|410|420|430|440C?|17-4PH|SUS(?!304(?![A-Za-z0-9]))\d{3}[A-Z]?"
    r"|7075(?:-?T\d+)?|2024(?:-?T\d+)?|5052|5083|6063|6082|7050|ADC12|A356|LY12|2A12"
    r"|Q355[ABCDE]?|Q345[ABCDE]?|Q275|Q460|20CrMnTi|20CrMo|35CrMo|42CrMo|GCr15|Cr12MoV|SKD11|H13|P20|S136|65Mn"
    r"|TC\d{1,2}|TA\d{1,2}|Ti-?6Al-?4V|Inconel\s*\d+|Monel\s*\d+|Hastelloy"
    r"|HT150|HT200|HT300|QT\d{3}(?:-\d+)?"
    r"|H59|H62|H68|C360\d?|QSn\d+-\d+|CuBe2|T2紫铜"
    r"|PEEK|POM|PA66?|PTFE|PC|PMMA|UHMWPE|PVC|PETG|PLA|TPU|ABS|钛合金|黄铜|青铜|紫铜|铜合金|尼龙|赛钢|聚甲醛|聚四氟乙烯"
    r")(?![A-Za-z0-9_])",
    re.I,
)


def _extract_unknown_material(text: str) -> tuple[str, str] | None:
    """Detect explicit material grades outside matlib.MATERIALS so they are NEVER silently downgraded."""
    m = _UNKNOWN_LANGUAGE_MATERIAL_RE.search(text)
    if not m:
        return None
    grade = m.group(1).strip()
    # Grab adjacent Chinese family suffix if present (e.g. "316L 不锈钢", "7075 铝合金", "TC4 钛合金")
    tail = text[m.end():m.end() + 8]
    m_suf = re.match(r"\s*(?:不锈钢|铝合金|钛合金|合金钢|灰铸铁|球墨铸铁|工程塑料|塑料|黄铜|青铜|紫铜|钢)", tail)
    quote = (m.group(0) + (m_suf.group(0) if m_suf else "")).strip()
    return grade, quote


def _extract_material(text: str) -> tuple[str, str] | None:
    # R10.1: Check explicit catalog grades first, then block generic words if an explicit unknown grade is present!
    explicit_rules = [
        ("6061_T6", [r"(?<![\d.])6061(?:-?T6)?(?![\d.]|\s*(?:kg|k?n|mm|cm|公斤|千克|牛|毫米|厘米|转/分|rpm))"]),
        ("40Cr_QT", [r"(?<![A-Za-z0-9_])40Cr(?:_?QT)?(?![A-Za-z0-9_])"]),
        ("45_QT", [r"(?<![\d.])45#?号?钢(?:调质)?", r"(?<![\d.])45\s*钢"]),
        ("304", [r"(?<![\d.])(?:SUS\s*)?304(?![\d.A-Za-z]|\s*(?:kg|k?n|mm|cm|公斤|千克|牛|毫米|厘米|转/分|rpm))", r"06Cr19Ni10"]),
        ("HT250", [r"(?<![A-Za-z0-9_])HT\s*250(?![A-Za-z0-9_])"]),
        ("Q235B", [r"(?<![A-Za-z0-9_])Q235[AB]?(?![A-Za-z0-9_])"]),
    ]
    for mat_id, pats in explicit_rules:
        for pat in pats:
            m = re.search(pat, text, re.I)
            if m:
                return mat_id, m.group(0).strip()

    # If user explicitly named a non-library grade (e.g. 316L, 7075, TC4, 20CrMnTi, Q355B, PEEK),
    # DO NOT let generic family words silently downgrade it!
    if _UNKNOWN_LANGUAGE_MATERIAL_RE.search(text):
        return None

    generic_rules = [
        ("6061_T6", [r"铝合金", r"铝制", r"铝材"]),
        ("40Cr_QT", [r"合金钢", r"高强钢"]),
        ("45_QT", [r"调质钢", r"中碳钢"]),
        ("304", [r"不锈钢"]),
        ("HT250", [r"灰铸铁", r"铸铁"]),
        ("Q235B", [r"碳素?钢", r"普通钢", r"钢板", r"钢制"]),
    ]
    for mat_id, pats in generic_rules:
        for pat in pats:
            m = re.search(pat, text, re.I)
            if m:
                return mat_id, m.group(0).strip()
    return None


def _extract_ranking_mode(text: str) -> tuple[str, str] | None:
    if any(k in text for k in ("轻量化", "尽量轻", "最轻", "减重", "重量最小", "质量最小")):
        return "min_mass", "用户要求轻量化/最小质量优先"
    if any(k in text for k in ("最大安全", "安全裕度最高", "最稳妥", "保守", "刚度最大", "强度最高")):
        return "max_safety_factor", "用户要求最大安全裕度优先"
    if any(k in text for k in ("均衡", "平衡", "综合最优", "折中")):
        return "balanced", "用户要求轻量化与安全裕度均衡"
    return None


def _open_dimensions(text: str) -> dict:
    """Reuse both open-domain parsers, preserving metric scale for named interfaces."""
    dims = {**open_domain.extract_open_domain_dims(text),
            **open_domain.extract_open_domain_assembly_dims(text)}
    labels = {
        "clamp_d_mm": "管外径|管径|夹紧|夹持|抱紧|管道|液压管|油管",
        "pin_d_mm": "销轴孔|销轴|销孔|铰接孔|吊孔",
        "rail_len_mm": "导轨长度|导轨长",
        "stroke_mm": "行程",
        "shaft_d_mm": "轴径",
        "od_mm": "外径",
        "bore_d_mm": "轴孔|内孔|中心孔",
    }
    for key, label in labels.items():
        length = _quantity(text, _LENGTH, rf"(?:{label})(?:直径)?{_ASSIGN}[ØΦφ]?\s*")
        if length:
            dims[key] = {"value": length[0], "quote": length[1], "note": "长度统一为 mm"}
    return dims


def extract_engineering_facts(text: str, *, case_id: str | None = None) -> dict[str, Any]:
    """Extract structured engineering fields + provenance quotes from CN/EN text."""
    original = text
    text = text.translate(_WIDTH)
    extracted: dict[str, dict[str, Any]] = {}

    def put(
        bucket: str,
        key: str,
        value: Any,
        quote: str,
        note: str = "",
        origin: str = "user_stated",
        derived_from: list[str] | None = None,
    ) -> None:
        pos = text.find(quote)
        if pos >= 0:
            quote = original[pos:pos + len(quote)]
        rec_item: dict[str, Any] = {
            "value": value,
            "quote": quote,
            "note": note,
            "origin": origin,
        }
        if derived_from:
            rec_item["derived_from"] = list(derived_from)
        extracted.setdefault(bucket, {})[key] = rec_item

    # 1. Material & ranking preference (R10.1: preserve explicit non-library material grades without silent downgrade!)
    mat = _extract_material(text)
    if mat:
        put("meta", "material_id", mat[0], mat[1])
    else:
        unk_mat = _extract_unknown_material(text)
        if unk_mat:
            put(
                "meta",
                "unknown_material_grade",
                unk_mat[0],
                unk_mat[1],
                note=f"材料牌号「{unk_mat[0]}」不在内置力学材料库中，未静默替换；请确认改用库内牌号或人工补充力学参数。",
                origin="unknown_grade_unconfirmed",
            )
    rank = _extract_ranking_mode(text)
    if rank:
        put("meta", "ranking_mode", rank[0], rank[1])

    # 2. Bearing code (GB/T 276)
    codes = _bearing_options(text)
    if len(codes) == 1:
        code = codes[0]
        d, D, B = standard_parts.BEARING_GB276[code]
        put("interface", "bearing_code", code, code, f"查 GB/T 276 得 d=Ø{d:g}, D=Ø{D:g}, B={B:g} mm")

    # 3. Fit code (GB/T 1800.1/2)
    m_fit = re.search(r"(?<![a-zA-Z0-9_])([A-Z]{1,2}\d{1,2}\s*/\s*[a-z]{1,2}\d{1,2})(?![a-zA-Z0-9_])", text)
    if m_fit:
        fit_clean = re.sub(r"\s+", "", m_fit.group(1))
        put("interface", "fit_code", fit_clean, m_fit.group(0))

    # 4. Bolt spec & count
    m_bolt = re.search(r"(?<![a-zA-Z0-9_])(?:([一两二三四五六七八\d]+)\s*[×xX个颗]\s*)?(M(?:6|8|10|12|16))(?![a-zA-Z0-9_])", text, re.I)
    if m_bolt:
        spec = m_bolt.group(2).upper()
        if case_id == "cantilever_mount_bracket":
            put("interface", "wall_bolt_spec", spec, m_bolt.group(0))
        elif case_id in ("bolted_flange_coupling", "bearing_pedestal_block", "bearing_shaft_support_assembly"):
            put("interface", "bolt_spec", spec, m_bolt.group(0))
        if m_bolt.group(1) and case_id == "bolted_flange_coupling":
            cnt = {"四": 4, "六": 6, "八": 8}.get(m_bolt[1], m_bolt[1])
            if isinstance(cnt, str) and cnt.isdigit():
                cnt = int(cnt)
            if cnt in (4, 6, 8):
                put("interface", "bolt_count", cnt, m_bolt.group(0))

    # 5. Loads (N, kN, kg -> N, N·m, kW + rpm -> N·m)
    torque = _quantity(text, _TORQUE)
    if torque:
        put("loads", "torque_nm", torque[0], torque[1], "扭矩统一为 N·m")
    for key, units in (("power_kw", _POWER), ("speed_rpm", _SPEED)):
        quantity = _quantity(text, units)
        if quantity:
            put("drive", key, quantity[0], quantity[1])
    drive = extracted.get("drive", {})
    if not torque and "power_kw" in drive and "speed_rpm" in drive:
        extracted.setdefault("loads", {})["torque_nm"] = _motor_torque(drive["power_kw"], drive["speed_rpm"])

    for key, label in (("radial_load_n", "径向力|径向载荷|径向承载|Fr"),
                       ("axial_load_n", "轴向力|轴向载荷|轴向拉力|轴向推力|拉力|Fa")):
        force = _quantity(text, _FORCE, rf"(?:{label}){_ASSIGN}")
        if force:
            put("loads", key, force[0], force[1], "力统一为 N")

    general = _quantity(text, _FORCE, rf"(?<!径向)(?<!轴向)(?:垂直载荷|垂向力|承重|承受|挂载|载荷|受力|外力){_ASSIGN}")
    m_mass_load = _match_first_number(text, [
        r"(?:挂|挂载|承重|承受|垂直载荷|载荷|吊装|支撑|载重|负载|重)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:kg|公斤|千克)(?!\s*(?:以内|以下|上限))",
        r"(\d+(?:\.\d+)?)\s*(?:kg|公斤|千克)\s*的?(?:电机|设备|负载|重物|工件|模块)",
    ])
    force_val: tuple[float, str, str, str] | None = None
    if general:
        force_val = (general[0], general[1], "力统一为 N", "user_stated")
    elif m_mass_load and m_mass_load[0] > 0:
        force_val = (
            round(m_mass_load[0] * GRAVITY_M_S2, 2),
            m_mass_load[1],
            f"由重力 F = {m_mass_load[0]:g} kg × 9.80665 m/s² 精确折算",
            "derived_from_mass_gravity",
        )
    if force_val:
        if case_id == OPEN_DOMAIN_CASE_ID:
            put("loads", "design_load_n", force_val[0], force_val[1], force_val[2], origin=force_val[3])
        elif case_id in ("cantilever_mount_bracket", None):
            put("loads", "vertical_load_n", force_val[0], force_val[1], force_val[2], origin=force_val[3])
        elif case_id in ("coaxial_housing_shaft_assembly", "bearing_pedestal_block", "bearing_shaft_support_assembly"):
            if "radial_load_n" not in extracted.get("loads", {}):
                put("loads", "radial_load_n", force_val[0], force_val[1], force_val[2], origin=force_val[3])
        elif case_id == "bolted_flange_coupling":
            if "axial_load_n" not in extracted.get("loads", {}):
                put("loads", "axial_load_n", force_val[0], force_val[1], force_val[2], origin=force_val[3])
        else:
            put("loads", "nominal_load_n", force_val[0], force_val[1], force_val[2], origin=force_val[3])

    # For open-domain mode, also map explicit axial/radial force into unified design_load_n if not yet set
    if case_id == OPEN_DOMAIN_CASE_ID:
        lmap = extracted.get("loads") or {}
        if "design_load_n" not in lmap:
            for alt_k in ("axial_load_n", "radial_load_n", "vertical_load_n"):
                if alt_k in lmap:
                    put(
                        "loads",
                        "design_load_n",
                        lmap[alt_k]["value"],
                        lmap[alt_k]["quote"],
                        lmap[alt_k].get("note", ""),
                        origin="derived_exact",
                        derived_from=[f"loads.{alt_k}"],
                    )
                    break
        for dk, dv in _open_dimensions(text).items():
            put("open_domain", dk, dv["value"], dv["quote"], dv.get("note", ""))

    # 6. Key Geometric Interfaces
    lengths = {
        "arm_reach": "悬臂伸出|悬臂距|悬臂长|伸出|力臂",
    }
    if case_id == "cantilever_mount_bracket":
        lengths.update(base_width="安装宽度|支座宽度|板宽|宽度", wall_h="立板高度|墙面高度|安装高度")
    if case_id == "stepped_drive_shaft":
        lengths["main_span"] = "跨距|支承距|主段长"
    if case_id in ("bolted_flange_coupling", "coaxial_housing_shaft_assembly"):
        lengths.update(bore_d="中心孔|配合孔|内孔|孔径", bolt_pcd="分度圆(?:直径)?|分布圆(?:直径)?|PCD")
    if case_id in ("bearing_pedestal_block", "bearing_shaft_support_assembly"):
        lengths.update(center_h="中心高|轴心高", mount_pitch_x="安装孔距|底脚孔距|孔距")
    for key, label in lengths.items():
        length = _quantity(text, _LENGTH, rf"(?:{label}){_ASSIGN}[ØΦφ]?\s*")
        if length:
            put("interface", key, length[0], length[1], "长度统一为 mm")

    # 7. Performance Limits & Spatial Envelope
    m_sf = _match_first_number(text, [
        r"(?:安全系数|SF)\s*(?:至少|不低于|大于等于|>=|≥|[=:：为])?\s*(\d+(?:\.\d+)?)",
    ])
    if m_sf:
        put("limits", "min_safety_factor", round(m_sf[0], 3), m_sf[1])

    deflection = _quantity(text, _LENGTH, r"(?:端挠度|挠度|变形)\s*(?:不超过|小于等于|<=|≤|以内|[=:为])?\s*")
    if deflection:
        put("limits", "max_deflection_mm", deflection[0], deflection[1], "长度统一为 mm")

    m_twist = _match_first_number(text, [
        r"(?:扭转角|扭角)\s*(?:不超过|<=|≤|[=:：为])?\s*(\d+(?:\.\d+)?)\s*(?:°/m|度/米)",
    ])
    if m_twist:
        put("limits", "max_twist_deg_per_m", round(m_twist[0], 4), m_twist[1])

    m_max_mass = _match_first_number(text, [
        r"(?:总质量|质量|总重量|重量|自重)\s*(?:不超过|小于等于|<=|≤|控制在|上限)\s*(\d+(?:\.\d+)?)\s*(?:kg|公斤|千克)",
        r"(?:总质量|质量|重量)\s*[=:：为]?\s*(\d+(?:\.\d+)?)\s*(?:kg|公斤|千克)\s*(?:以内|以下)",
    ])
    if m_max_mass:
        put("limits", "max_mass_kg", round(m_max_mass[0], 4), m_max_mass[1])

    for key, label in (("max_x_mm", "总宽|X向?|外径|外形长度?"),
                       ("max_y_mm", "总高|高度|Y向?"), ("max_z_mm", "总长|轴向长|Z向?|总厚")):
        limit = _quantity(text, _LENGTH, rf"(?:{label})\s*(?:不超过|<=|≤|上限|小于)\s*")
        if limit:
            put("envelope", key, limit[0], limit[1], "长度统一为 mm")
            if key == "max_x_mm" and case_id in ("bolted_flange_coupling", "coaxial_housing_shaft_assembly"):
                put("envelope", "max_y_mm", limit[0], limit[1], "圆形外径同步约束 Y 包络", origin="derived_exact", derived_from=["envelope.max_x_mm"])

    return extracted


# Critical required fields per engineering case before unlocking autonomous optimization
_CASE_CRITICAL_QUESTIONS: dict[str, list[dict[str, Any]]] = {
    "cantilever_mount_bracket": [
        {
            "bucket": "loads", "key": "vertical_load_n",
            "question": "悬臂端承受的垂直工作载荷是多少？（可直接回答 N / kN 或重物质量 kg）",
            "rationale": "决定弯矩、等效应力与端挠度校核，缺失时不得臆造载荷。",
            "suggestions": ["1500 N", "180 kg", "3000 N"],
        },
        {
            "bucket": "interface", "key": "arm_reach",
            "question": "载荷作用点距离安装墙面的悬臂伸出距离是多少 mm？",
            "rationale": "悬臂力臂直接决定根部弯矩与挠度的三次方增长。",
            "suggestions": ["65 mm", "85 mm", "110 mm"],
        },
        {
            "bucket": "meta", "key": "material_id",
            "question": "希望选用哪种国标工程材料？",
            "rationale": "决定弹性模量、屈服强度与密度，直接影响质量与安全系数。",
            "suggestions": ["Q235B 钢", "6061-T6 铝合金", "45钢调质"],
        },
    ],
    "stepped_drive_shaft": [
        {
            "bucket": "loads", "key": "torque_nm",
            "question": "传动轴需传递的额定扭矩是多少 N·m？（或提供电机功率 kW + 转速 rpm）",
            "rationale": "决定圆轴扭转剪应力与扭转刚度（°/m）。",
            "suggestions": ["45 N·m", "3 kW 960 rpm", "80 N·m"],
        },
        {
            "bucket": "interface", "key": "bearing_code",
            "question": "配套支承轴承型号是什么？（GB/T 276 深沟球轴承，如 6205 / 6206）",
            "rationale": "自动锁定轴承轴颈直径 d 与轴肩定位高度。",
            "suggestions": ["6205", "6206", "6305"],
        },
        {
            "bucket": "meta", "key": "material_id",
            "question": "轴材选用哪种国标材料？",
            "rationale": "决定许用弯扭屈服强度与剪切模量 G。",
            "suggestions": ["45钢调质", "40Cr调质", "304不锈钢"],
        },
    ],
    "bolted_flange_coupling": [
        {
            "bucket": "loads", "key": "axial_load_n",
            "question": "法兰连接承受的轴向拉力是多少 N？",
            "rationale": "用于校核法兰环板弯曲应力与螺栓组拉力。",
            "suggestions": ["6000 N", "8000 N", "12000 N"],
        },
        {
            "bucket": "meta", "key": "material_id",
            "question": "法兰盘选用哪种国标材料？",
            "rationale": "决定许用弯曲屈服强度与零件质量。",
            "suggestions": ["45钢调质", "Q235B 钢", "304不锈钢"],
        },
    ],
    "coaxial_housing_shaft_assembly": [
        {
            "bucket": "loads", "key": "radial_load_n",
            "question": "同轴定位总成承受的径向载荷是多少 N？",
            "rationale": "用于校核滑动支承比压与轴剪弯强度。",
            "suggestions": ["2000 N", "2400 N", "4000 N"],
        },
        {
            "bucket": "meta", "key": "material_id",
            "question": "法兰座与轴总成选用哪种材料？",
            "rationale": "决定许用比压、屈服强度与总成质量。",
            "suggestions": ["45钢调质", "Q235B 钢", "40Cr调质"],
        },
    ],
    "bearing_pedestal_block": [
        {
            "bucket": "loads", "key": "radial_load_n",
            "question": "轴承支承座承受的径向轴承力是多少 N？",
            "rationale": "决定轴承接触比压、环壁拉伸与底脚抗弯应力。",
            "suggestions": ["3500 N", "4500 N", "6000 N"],
        },
        {
            "bucket": "interface", "key": "bearing_code",
            "question": "需要安装的 GB/T 276 轴承型号是什么？",
            "rationale": "自动锁定轴承座孔径 D 与最小座宽 B。",
            "suggestions": ["6205", "6206", "6305"],
        },
        {
            "bucket": "meta", "key": "material_id",
            "question": "轴承座选用哪种材料？",
            "rationale": "决定抗拉/抗弯屈服基准与自重。",
            "suggestions": ["HT250 灰铸铁", "Q235B 钢", "45钢调质"],
        },
    ],
    "bearing_shaft_support_assembly": [
        {
            "bucket": "loads", "key": "torque_nm",
            "question": "轴系总成需传递的扭矩是多少 N·m？（或提供功率 kW + 转速 rpm）",
            "rationale": "决定传动轴弯扭强度与扭转角。",
            "suggestions": ["40 N·m", "50 N·m", "75 N·m"],
        },
        {
            "bucket": "loads", "key": "radial_load_n",
            "question": "轴承支承承受的径向载荷是多少 N？",
            "rationale": "同时校核轴悬臂弯矩、轴承比压与底座抗弯。",
            "suggestions": ["2800 N", "3500 N", "5000 N"],
        },
        {
            "bucket": "interface", "key": "bearing_code",
            "question": "配套 GB/T 276 滚动轴承型号是什么？",
            "rationale": "联动锁定支承座孔径 D、轴承宽度 B 与轴颈直径 d。",
            "suggestions": ["6205", "6206", "6305"],
        },
        {
            "bucket": "meta", "key": "material_id",
            "question": "轴系总成选用哪种国标材料？",
            "rationale": "决定轴弯扭与底座强度基准。",
            "suggestions": ["45钢调质", "40Cr调质", "Q235B 钢"],
        },
    ],
}


def _compute_missing_questions(case_id: str | None, confirmed: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    if not case_id:
        return [
            {
                "bucket": "route",
                "key": "case_id",
                "question": "请说明需要设计的机械结构类型（支持任意开放域机械结构如 U 型双耳支座/管夹/减重过渡板/防护盒，或 6 类标准工程案例）。",
                "rationale": "不同结构对应的力学传力路径与几何拓扑完全不同，需先确定设计形式。",
                "suggestions": ["U型双耳铰接支座", "带减重腔过渡安装板", "液压管夹固定座", "壁挂悬臂安装支座"],
            }
        ]
    if case_id == OPEN_DOMAIN_CASE_ID:
        missing_od: list[dict[str, Any]] = []
        lmap = confirmed.get("loads") or {}
        has_load = any(lmap.get(k) is not None for k in ("design_load_n", "vertical_load_n", "axial_load_n", "radial_load_n", "torque_nm"))
        if not has_load:
            missing_od.append({
                "bucket": "loads",
                "key": "design_load_n",
                "question": "该开放域零件需承受的工作载荷是多少？（可直接回答 N / kN 或重物质量 kg）",
                "rationale": "决定开放域解析校核的应力与安全系数基准，缺失时不得臆造外载。",
                "suggestions": ["1200 N", "150 kg", "3000 N"],
            })
        if (confirmed.get("meta") or {}).get("material_id") is None:
            missing_od.append({
                "bucket": "meta",
                "key": "material_id",
                "question": "希望选用哪种国标工程材料？",
                "rationale": "决定屈服强度、弹性模量与密度，直接影响轻量化与安全系数。",
                "suggestions": ["6061-T6 铝合金", "45钢调质", "Q235B 钢"],
            })
        od_map = confirmed.get("open_domain") or {}
        env_map = confirmed.get("envelope") or {}
        has_dims = any(
            od_map.get(k) is not None
            for k in (
                "length_mm", "width_mm", "clamp_d_mm", "pin_d_mm", "bore_d_mm",
                "od_mm", "pilot_d_mm", "rail_len_mm", "rail_w_mm", "stroke_mm",
                "shaft_d_mm", "inner_span_mm", "rod_len_mm",
            )
        ) or any(
            env_map.get(k) is not None for k in ("max_x_mm", "max_y_mm", "max_z_mm")
        )
        if not has_dims:
            missing_od.append({
                "bucket": "open_domain",
                "key": "length_mm",
                "question": "零件或总成的目标外形/主要接口尺寸是多少 mm？（例如：底板 120×80 mm、销轴 Ø16、导轨长 180 mm 或外径 Ø110）",
                "rationale": "锁定几何包络基准与安装接口尺寸，防止从零合成尺寸失真。",
                "suggestions": ["120×80 mm", "销轴 Ø16 mm", "导轨长 180 mm 行程 90 mm", "外径 Ø110 轴孔 Ø28"],
            })
        return missing_od
    specs = _CASE_CRITICAL_QUESTIONS.get(case_id) or []
    missing: list[dict[str, Any]] = []
    for q in specs:
        val = (confirmed.get(q["bucket"]) or {}).get(q["key"])
        if val is None:
            missing.append(dict(q))
    return missing


def _quantity_for_field(bucket: str, key: str, raw: str, *, bare: bool) -> float | None:
    """A number without units needs a single unambiguous question or a named form field."""
    text = raw.translate(_WIDTH).strip()
    units = None
    if bucket == "loads" and key.endswith("_n"):
        units = {**_FORCE, **_WEIGHT}
    elif bucket == "loads" and key == "torque_nm":
        units = _TORQUE
    elif bucket == "drive":
        units = {"speed_rpm": _SPEED, "power_kw": _POWER}.get(key)
    elif bucket == "envelope" or key.endswith("_mm") or key in (
        "arm_reach", "base_width", "wall_h", "main_span", "center_h", "bore_d", "bolt_pcd", "mount_pitch_x",
    ):
        units = _LENGTH
    if units:
        quantity = _quantity(text, units, exact=True)
        if quantity:
            value = quantity[0]
            return round(value, 2) if key.endswith("_n") else value
    if bare and re.fullmatch(_DECIMAL, text):
        value = float(text)
        if math.isfinite(value) and value > 0:
            return value
    return None


def _bind_short_answer(text: str, questions: list[dict], facts: dict) -> None:
    """Resolve a unit-bearing answer only when its dimension identifies one pending field."""
    matches = []
    for q in questions:
        bucket, key = q["bucket"], q["key"]
        if bucket not in ("loads", "interface", "drive", "open_domain") or key == "bearing_code":
            continue
        value = _quantity_for_field(bucket, key, text, bare=len(questions) == 1)
        if value is not None:
            matches.append((bucket, key, value))
    if len(matches) == 1 and not facts:
        bucket, key, value = matches[0]
        facts[bucket] = {key: {"value": value, "quote": text, "note": "按本轮唯一匹配的追问换算"}}


def _form_fact(bucket: str, key: str, value: Any, case_id: str | None) -> Any:
    text = str(value).strip().translate(_WIDTH)
    if key == "material_id":
        material = _extract_material(text)
        result = text if text in matlib.MATERIALS else (material[0] if material else None)
        if result is None:
            raise ValueError("未识别材料，请选择材料库中的牌号。")
        return result
    if key == "bearing_code":
        if text not in standard_parts.BEARING_GB276:
            raise ValueError("轴承型号未收录，请核对四位型号，例如 6206。")
        return text
    if key in ("fit_code", "shaft_fit_code", "wall_bolt_spec", "bolt_spec", "bolt_grade") or bucket == "meta":
        return text
    number = _quantity_for_field(bucket, key, text, bare=True)
    if number is not None:
        return number
    # The torque chip can specify the power and speed together.
    if bucket == "loads" and key == "torque_nm":
        torque = extract_engineering_facts(text, case_id=case_id).get("loads", {}).get(key)
        if torque:
            return torque["value"]
    raise ValueError(f"请核对 {bucket}.{key} 的数值和单位，需填写与该项匹配的正数。")


def _update_drive_torque(confirmed: dict, ledger: list, turn: int) -> None:
    drive = confirmed.get("drive", {})
    power, speed = drive.get("power_kw"), drive.get("speed_rpm")
    if not power or not speed or turn not in (power["turn"], speed["turn"]):
        return
    torque = confirmed.get("loads", {}).get("torque_nm")
    if torque and (torque["turn"] == turn or not torque.get("note", "").startswith("由 T =")):
        return
    item = _motor_torque(power, speed)
    ledger.extend(_merge_confirmed(confirmed, {"loads": {"torque_nm": item}}, turn))


_INTERFACE_QUESTIONS = {
    "pipe_clamp_block": ("clamp_d_mm", "管夹需要夹住的管子外径是多少 mm？",
                         "管外径决定夹持孔的尺寸。", ["管径 20 mm", "管径 32 mm", "管径 50 mm"]),
    "clevis_pin_hinge_assembly": ("pin_d_mm", "铰链销轴直径是多少 mm？",
                                   "销轴和两侧耳孔需要匹配。", ["销轴 Ø12 mm", "销轴 Ø16 mm", "销轴 Ø20 mm"]),
    "linear_rail_slider_assembly": ("rail_len_mm", "导轨总长是多少 mm？已知行程也可以一起填写。",
                                     "导轨长度和行程共同限制滑块的位置。", ["导轨长 180 mm 行程 90 mm", "导轨长 240 mm"]),
    "motor_coupling_shaft_assembly": ("shaft_d_mm", "联轴器连接的轴径是多少 mm？",
                                       "轴径决定联轴器的配合孔尺寸。", ["轴径 Ø20 mm", "轴径 Ø25 mm"]),
    "stepped_gear_blank_hub": ("od_mm", "齿轮坯外径是多少 mm？也可以一起给出轴孔直径。",
                               "外径和轴孔决定轮毂的可用空间。", ["外径 Ø110 轴孔 Ø28", "外径 Ø90 轴孔 Ø25"]),
    "u_clevis_bracket": ("length_mm", "底板长宽或销轴孔直径是多少 mm？",
                          "底板限定安装空间，销轴孔限定铰接接口。", ["120×80 mm", "销轴孔 Ø16 mm"]),
    "pocketed_adapter_plate": ("length_mm", "过渡板底面的长宽是多少 mm？",
                               "外形约束限制安装孔和减重腔的布置。", ["120×80 mm", "140×100 mm"]),
}


def _followup_questions(scheme: dict, confirmed: dict, options: list[str]) -> list[dict]:
    questions = _compute_missing_questions(scheme.get("case_id"), confirmed)
    drive = confirmed.get("drive", {})
    for q in questions:
        if q["bucket"] == "open_domain" and scheme.get("archetype_id") in _INTERFACE_QUESTIONS:
            key, question, rationale, suggestions = _INTERFACE_QUESTIONS[scheme["archetype_id"]]
            q.update(key=key, question=question, rationale=rationale, suggestions=suggestions,
                     requires_choice=key != "length_mm")
        if q["key"] == "bearing_code" and len(options) > 1:
            q.update(question="提到了多个轴承型号，这处接口最终使用哪一个？", suggestions=options, requires_choice=True,
                     rationale="型号决定轴颈、座孔和安装宽度，不能任选其一。")
        if q["key"] == "torque_nm" and drive:
            if "power_kw" in drive and "speed_rpm" not in drive:
                q.update(bucket="drive", key="speed_rpm", suggestions=["960 rpm", "1450 rpm"],
                         question=f"已知功率 {drive['power_kw']['value']:g} kW，额定转速是多少 rpm？也可直接说明扭矩。")
            elif "speed_rpm" in drive and "power_kw" not in drive:
                q.update(bucket="drive", key="power_kw", suggestions=["1.5 kW", "3 kW"],
                         question=f"已知转速 {drive['speed_rpm']['value']:g} rpm，额定功率是多少 kW？也可直接说明扭矩。")
    return questions


def _merge_confirmed(
    confirmed: dict[str, dict[str, Any]],
    new_facts: dict[str, dict[str, Any]],
    turn_index: int,
) -> list[dict[str, Any]]:
    """Merge extracted facts into confirmed ledger, preserving derived vs user-stated provenance."""
    added_rows: list[dict[str, Any]] = []
    for bucket, kv in new_facts.items():
        bmap = confirmed.setdefault(bucket, {})
        for key, item in kv.items():
            eff_origin = str(item.get("origin") or "user_stated")
            rec: dict[str, Any] = {
                "value": item["value"],
                "quote": item["quote"],
                "note": item.get("note", ""),
                "turn": turn_index,
                "origin": eff_origin,
            }
            if item.get("derived_from"):
                rec["derived_from"] = list(item["derived_from"])
            bmap[key] = rec
            row_out: dict[str, Any] = {
                "turn": turn_index,
                "bucket": bucket,
                "key": key,
                "value": item["value"],
                "quote": item["quote"],
                "note": item.get("note", ""),
                "origin": eff_origin,
            }
            if item.get("derived_from"):
                row_out["derived_from"] = list(item["derived_from"])
            added_rows.append(row_out)
    return added_rows


def _build_flat_req_from_confirmed(
    case_def: dict[str, Any],
    confirmed: dict[str, dict[str, Any]],
    task_name: str,
    *,
    variants_override: dict[str, list[float]] | None = None,
    material_override: str | None = None,
) -> dict[str, Any]:
    meta = confirmed.get("meta") or {}
    mat_id = material_override or (meta.get("material_id") or {}).get("value") or case_def["default_material"]
    ranking_mode = (meta.get("ranking_mode") or {}).get("value") or "min_mass"

    iface = {k: v["value"] for k, v in (confirmed.get("interface") or {}).items()}
    loads = {k: v["value"] for k, v in (confirmed.get("loads") or {}).items()}
    limits = {k: v["value"] for k, v in (confirmed.get("limits") or {}).items()}
    envelope = {k: v["value"] for k, v in (confirmed.get("envelope") or {}).items()}

    # Ensure sensible envelope expansion when user specifies larger custom interface (e.g. 6206 bearing or larger reach)
    if case_def["id"] == "cantilever_mount_bracket" and "arm_reach" in iface and "max_x_mm" not in envelope:
        reach = float(iface["arm_reach"])
        envelope["max_x_mm"] = round(max(180.0, reach + 45.0), 1)
    if case_def["id"] in ("bearing_pedestal_block", "bearing_shaft_support_assembly") and "bearing_code" in iface:
        info = standard_parts.lookup_bearing(str(iface["bearing_code"]))
        if info.get("found"):
            D_brg = float(info["D"])
            d_brg = float(info["d"])
            B_brg = float(info["B"])
            # Auto-adapt dependent nominal interface defaults when bearing size grows beyond 6205
            if "mount_pitch_x" not in iface:
                iface["mount_pitch_x"] = round(max(116.0, D_brg + 68.0), 1)
            if "center_h" not in iface:
                iface["center_h"] = round(max(54.0, D_brg / 2.0 + 30.0), 1)
            if case_def["id"] == "bearing_shaft_support_assembly":
                if "shoulder_d" not in iface:
                    iface["shoulder_d"] = round(d_brg + max(7.0, (D_brg - d_brg) * 0.28), 1)
                if "housing_w" not in iface:
                    iface["housing_w"] = round(max(22.0, B_brg + 6.0), 1)
            if "max_x_mm" not in envelope:
                envelope["max_x_mm"] = round(max(185.0, float(iface["mount_pitch_x"]) + 45.0), 1)
            if "max_y_mm" not in envelope:
                envelope["max_y_mm"] = round(max(120.0, float(iface["center_h"]) + D_brg / 2.0 + 25.0), 1)
    if case_def["id"] == "stepped_drive_shaft" and "bearing_code" in iface:
        info = standard_parts.lookup_bearing(str(iface["bearing_code"]))
        if info.get("found"):
            d_brg = float(info["d"])
            if variants_override is None:
                variants_override = {
                    "drive_d": sorted({round(max(12.0, d_brg - 6.0), 1), round(max(14.0, d_brg - 2.0), 1), round(d_brg, 1)}),
                    "shoulder_d": [round(d_brg + 6.0, 1), round(d_brg + 10.0, 1)],
                }

    req: dict[str, Any] = {
        "task_name": task_name,
        "case_id": case_def["id"],
        "function": case_def["function"],
        "material_id": mat_id,
        "ranking_mode": ranking_mode,
        "interface": iface,
        "loads": loads,
        "limits": limits,
        "envelope": envelope,
    }
    if variants_override:
        req["variants"] = variants_override
    return req

