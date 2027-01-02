# -*- coding: utf-8 -*-
"""Production-Grade SolidWorks Manufacturing Primitives & Metadata Engine (v3.7.0).

Bridges conceptual CAD geometry to shop-floor manufacturable CAD deliverables:
  1. Real SolidWorks Material Database Assignment & Native Mass-Property Readback
     (auto-discovers installed `.sldmat` XML and maps GB grades to exact SW names).
  2. Enterprise Custom Properties Writer/Reader (CAD -> Drawing Title Block / BOM / ERP).
  3. GB/ISO Hole Wizard & Tapped-Hole Specification Resolver (exact tap drill diameter,
     3.5*P blind tap lead-in depth, counterbore/countersink dimensions).
  4. SKF / GB/T 6403.5-2008 Grinding Undercut & Shaft Shoulder Fillet Spec Generator
     (enforces ra <= rs_min and builds exact revolve-cut undercut profiles).
  5. Native SolidWorks Sheet-Metal Base/Edge Flange + K-Factor Flat-Pattern Calculator
     + 1:1 Flat-Pattern DXF Export (`ExportToDWG2`) for laser cutting & press brakes.
  6. Unicode-Safe STEP AP214/AP242 Export (pure-ASCII temp relay prevents SolidWorks
     COM path bugs on non-ASCII Windows user profiles).
"""

from __future__ import annotations

import math
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any
from uuid import uuid4
import xml.etree.ElementTree as ET

try:
    from validation.dfm_audit import SKF_BEARING_MOUNTING_TABLE, STANDARD_SHEET_THICKNESSES_MM
except ImportError:
    from src.validation.dfm_audit import SKF_BEARING_MOUNTING_TABLE, STANDARD_SHEET_THICKNESSES_MM


# ===========================================================================
# 1. Real SolidWorks Material DB Mapping (GB Grade -> Installed .sldmat Name)
# ===========================================================================
# Ordered candidates per canonical material key: tries Chinese-Simplified first, then English!
SW_MATERIAL_MAP: dict[str, dict[str, Any]] = {
    "Q235": {
        "gb_grade": "Q235A / Q235B (GB/T 700)",
        "base_grade_display": "Q235 碳素结构钢 (GB/T 700)",
        "standard_ref": "GB/T 700",
        "requires_condition_confirmation": False,
        "density_kg_m3": 7850.0,
        "sw_candidates_zh": ("普通碳钢", "AISI 1020", "1023 碳钢板 (SS)"),
        "sw_candidates_en": ("Plain Carbon Steel", "AISI 1020", "1023 Carbon Steel Sheet (SS)"),
        "default_heat_treatment": "热轧/正火态",
        "default_surface_finish": "喷塑 / 发黑防锈",
    },
    "Q355": {
        "gb_grade": "Q355B (GB/T 1591)",
        "base_grade_display": "Q355B 低合金钢 (GB/T 1591)",
        "standard_ref": "GB/T 1591",
        "requires_condition_confirmation": False,
        "density_kg_m3": 7850.0,
        "sw_candidates_zh": ("普通碳钢", "合金钢"),
        "sw_candidates_en": ("Plain Carbon Steel", "Alloy Steel"),
        "default_heat_treatment": "热轧正火",
        "default_surface_finish": "喷砂涂漆 / 镀锌",
    },
    "45": {
        "gb_grade": "45 钢 (GB/T 699)",
        "base_grade_display": "45 钢 (GB/T 699)",
        "standard_ref": "GB/T 699",
        "requires_condition_confirmation": False,
        "density_kg_m3": 7850.0,
        "sw_candidates_zh": ("AISI 1045 钢，冷拔", "普通碳钢"),
        "sw_candidates_en": ("AISI 1045 Steel, cold drawn", "Plain Carbon Steel"),
        "default_heat_treatment": "调质 220~250 HBS",
        "default_surface_finish": "机加工去毛刺防锈油",
    },
    "40Cr": {
        "gb_grade": "40Cr (GB/T 3077)",
        "base_grade_display": "40Cr (GB/T 3077)",
        "standard_ref": "GB/T 3077",
        "requires_condition_confirmation": False,
        "density_kg_m3": 7850.0,
        "sw_candidates_zh": ("合金钢", "AISI 1045 钢，冷拔"),
        "sw_candidates_en": ("Alloy Steel", "AISI 1045 Steel, cold drawn"),
        "default_heat_treatment": "调质 250~280 HBS",
        "default_surface_finish": "精磨轴颈 / 表面发黑",
    },
    "304": {
        "gb_grade": "06Cr19Ni10 / SUS304 (GB/T 20878)",
        "base_grade_display": "06Cr19Ni10 / SUS304 (GB/T 20878)",
        "standard_ref": "GB/T 20878",
        "requires_condition_confirmation": False,
        "density_kg_m3": 7930.0,
        "sw_candidates_zh": ("AISI 304",),
        "sw_candidates_en": ("AISI 304",),
        "default_heat_treatment": "固溶态",
        "default_surface_finish": "本色酸洗钝化",
    },
    "6061": {
        "gb_grade": "6061 铝合金 (GB/T 3190)",
        "base_grade_display": "6061 铝合金 (GB/T 3190)",
        "standard_ref": "GB/T 3190",
        "requires_condition_confirmation": True,
        "density_kg_m3": 2700.0,
        "sw_candidates_zh": ("6061 合金", "6061-T6 (SS)"),
        "sw_candidates_en": ("6061 Alloy", "6061-T6 (SS)"),
        "default_heat_treatment": "T6 固溶时效",
        "default_surface_finish": "本色阳极氧化 (10~15 μm)",
    },
    "7075": {
        "gb_grade": "7075 铝合金 (GB/T 3190)",
        "base_grade_display": "7075 铝合金 (GB/T 3190)",
        "standard_ref": "GB/T 3190",
        "requires_condition_confirmation": True,
        "density_kg_m3": 2810.0,
        "sw_candidates_zh": ("7075-T6 (SN)", "7075-T6，板材(SS)"),
        "sw_candidates_en": ("7075-T6 (SN)", "7075-T6, Sheet (SS)"),
        "default_heat_treatment": "T6 时效",
        "default_surface_finish": "硬质阳极氧化",
    },
    "HT200": {
        "gb_grade": "HT200 灰铸铁 (GB/T 9439)",
        "base_grade_display": "HT200 灰铸铁 (GB/T 9439)",
        "standard_ref": "GB/T 9439",
        "requires_condition_confirmation": False,
        "density_kg_m3": 7200.0,
        "sw_candidates_zh": ("灰铸铁", "灰铸铁 (SN)"),
        "sw_candidates_en": ("Gray Cast Iron", "Gray Cast Iron (SN)"),
        "default_heat_treatment": "人工时效去应力",
        "default_surface_finish": "非加工面喷涂防锈底漆",
    },
    "HT250": {
        "gb_grade": "HT250 灰铸铁 (GB/T 9439)",
        "base_grade_display": "HT250 灰铸铁 (GB/T 9439)",
        "standard_ref": "GB/T 9439",
        "requires_condition_confirmation": False,
        "density_kg_m3": 7200.0,
        "sw_candidates_zh": ("灰铸铁", "灰铸铁 (SN)"),
        "sw_candidates_en": ("Gray Cast Iron", "Gray Cast Iron (SN)"),
        "default_heat_treatment": "人工时效去应力",
        "default_surface_finish": "非加工面喷涂防锈底漆",
    },
    "C360": {
        "gb_grade": "C36000 / C360 易切黄铜 (ASTM B16)",
        "base_grade_display": "C36000 / C360 易切黄铜 (ASTM B16)",
        "standard_ref": "ASTM B16 / GB/T 5231",
        "requires_condition_confirmation": False,
        "density_kg_m3": 8500.0,
        "sw_candidates_zh": ("黄铜", "C36000 易切黄铜"),
        "sw_candidates_en": ("Brass", "C36000 Free-Cutting Brass"),
        "default_heat_treatment": "无（拉拔态）",
        "default_surface_finish": "机加工本色去毛刺",
    },
    "POM": {
        "gb_grade": "POM 聚甲醛 / 赛钢 (GB/T 22271)",
        "base_grade_display": "POM 聚甲醛 / 赛钢 (GB/T 22271)",
        "standard_ref": "GB/T 22271",
        "requires_condition_confirmation": False,
        "density_kg_m3": 1410.0,
        "sw_candidates_zh": ("POM 缩醛共聚物", "缩醛树脂"),
        "sw_candidates_en": ("POM Acetal Copolymer", "Acetal Resin"),
        "default_heat_treatment": "无（去应力退火）",
        "default_surface_finish": "机加工本色",
    },
    "ABS": {
        "gb_grade": "ABS 工程塑料",
        "base_grade_display": "ABS 工程塑料",
        "standard_ref": "GB/T 12672",
        "requires_condition_confirmation": False,
        "density_kg_m3": 1050.0,
        "sw_candidates_zh": ("ABS",),
        "sw_candidates_en": ("ABS",),
        "default_heat_treatment": "无",
        "default_surface_finish": "哑光晒纹 VDI 27",
    },
}

_UNCONFIRMED_MATERIAL_TOKENS = frozenset({
    "", "none", "null", "n/a", "na", "tbd", "todo", "unknown", "unspecified",
    "未指定", "待确认", "待定", "未知", "默认", "按默认", "按国标/默认", "未确认",
})

# Exact normalized keys (whitespace stripped, lowercased)
_MATERIAL_EXACT_ALIASES: dict[str, str] = {
    "q235": "Q235", "q235a": "Q235", "q235b": "Q235", "q235a/q235b(gb/t700)": "Q235",
    "碳钢": "Q235", "普通碳钢": "Q235", "碳素钢": "Q235", "碳素结构钢": "Q235",
    "q355": "Q355", "q355b": "Q355", "q355b(gb/t1591)": "Q355", "q345": "Q355", "q345b": "Q355",
    "45": "45", "45钢": "45", "45#": "45", "45号钢": "45", "45#钢": "45", "c45": "45",
    "1045": "45", "aisi1045": "45", "45_qt": "45", "45钢调质": "45", "45钢(gb/t699)": "45",
    "40cr": "40Cr", "40cr_qt": "40Cr", "40cr调质": "40Cr", "40cr(gb/t3077)": "40Cr", "4140": "40Cr",
    "304": "304", "sus304": "304", "aisi304": "304", "304不锈钢": "304", "sus304不锈钢": "304",
    "06cr19ni10": "304", "06cr19ni10/sus304(gb/t20878)": "304",
    "6061": "6061", "6061-t6": "6061", "6061_t6": "6061", "al6061": "6061", "6061铝合金": "6061",
    "6061-t6铝合金": "6061", "6061-t6铝合金(gb/t3190)": "6061",
    "7075": "7075", "7075-t6": "7075", "7075_t6": "7075", "al7075": "7075", "7075铝合金": "7075",
    "7075-t6铝合金": "7075", "7075-t6航空铝合金(gb/t3190)": "7075",
    "ht200": "HT200", "灰铸铁ht200": "HT200", "ht200灰铸铁": "HT200", "ht200灰铸铁(gb/t9439)": "HT200",
    "ht250": "HT250", "灰铸铁ht250": "HT250", "ht250灰铸铁": "HT250", "ht250灰铸铁(gb/t9439)": "HT250",
    "c360": "C360", "c36000": "C360", "c360_brass": "C360", "c360brass": "C360", "c360黄铜": "C360", "易切黄铜": "C360",
    "pom": "POM", "pom塑料": "POM", "pom工程塑料": "POM", "赛钢": "POM", "聚甲醛": "POM", "delrin": "POM", "acetal": "POM",
    "abs": "ABS", "abs塑料": "ABS", "abs工程塑料": "ABS",
}

# Detect explicit distinct non-catalog alloy/material designations so generic family words
# (e.g. "不锈钢", "铝合金", "合金钢", "塑料", "铸铁") NEVER silently downgrade them!
_DISTINCT_UNKNOWN_GRADE_RE = re.compile(
    r"(?<![A-Za-z0-9_])("
    r"316L?|301|303|310S?|321|410|420|430|440C?|17-4PH|SUS(?!304(?![A-Za-z0-9]))\d{3}[A-Z]?"
    r"|2024|5052|5083|6063|6082|7050|ADC12|A356|LY12|2A12|ZL10[1-9]"
    r"|TC\d{1,2}|TA\d{1,2}|Ti-?6Al-?4V|Inconel\s*\d+|Monel\s*\d+|Hastelloy"
    r"|20CrMnTi|20CrMo|35CrMo|42CrMo|GCr15|Cr12MoV|SKD11|H13|P20|S136|DC53|65Mn|Q275|Q460|20#|20号钢|S45C"
    r"|QT\d{3}(?:-\d+)?|HT150|HT300|HT350"
    r"|H59|H62|H68|QSn\d+-\d+|ZCuSn\d+-\d+|CuBe2|T2紫铜"
    r"|PEEK|PA66?|PTFE|PC|PMMA|UHMWPE|PVC|PETG|PLA|TPU|尼龙|聚四氟乙烯|亚克力|钛合金|黄铜|青铜|紫铜|铜合金"
    r")(?![A-Za-z0-9_])",
    re.I,
)

# Boundary-safe explicit catalog grade patterns (checked only after rejecting distinct non-catalog grades)
_CATALOG_GRADE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("Q235", r"(?<![A-Za-z0-9_])Q235[ABCD]?(?![A-Za-z0-9_])"),
    ("Q355", r"(?<![A-Za-z0-9_])(?:Q355|Q345)[ABCDE]?(?![A-Za-z0-9_])"),
    ("40Cr", r"(?<![A-Za-z0-9_])(?:40Cr(?:_?QT)?|AISI\s*4140|4140)(?![A-Za-z0-9_])"),
    ("45", r"(?<![A-Za-z0-9_.])(?:45#?号?钢|45#|45_QT|C45|AISI\s*1045|1045)(?![A-Za-z0-9_])"),
    ("304", r"(?<![A-Za-z0-9_.])(?:06Cr19Ni10|SUS\s*304|AISI\s*304|304不锈钢|304)(?![A-Za-z0-9_.])"),
    ("7075", r"(?<![A-Za-z0-9_.])(?:AL\s*)?7075(?:-?T\d+)?(?![A-Za-z0-9_.])"),
    ("6061", r"(?<![A-Za-z0-9_.])(?:AL\s*)?6061(?:-?T\d+)?(?![A-Za-z0-9_.])"),
    ("HT250", r"(?<![A-Za-z0-9_])HT\s*250(?![A-Za-z0-9_])"),
    ("HT200", r"(?<![A-Za-z0-9_])HT\s*200(?![A-Za-z0-9_])"),
    ("C360", r"(?<![A-Za-z0-9_])C360(?:00)?(?:_?Brass)?(?![A-Za-z0-9_])"),
    ("POM", r"(?<![A-Za-z0-9_])(?:POM|Delrin|聚甲醛|赛钢)(?![A-Za-z0-9_])"),
    ("ABS", r"(?<![A-Za-z0-9_])ABS(?![A-Za-z0-9_])"),
)

# Pure generic family words (ONLY matched when no explicit grade token appears at all!)
_GENERIC_FAMILY_ALIASES: dict[str, str] = {
    "普通碳钢": "Q235",
    "碳钢": "Q235",
    "碳素钢": "Q235",
    "不锈钢": "304",
    "铝合金": "6061",
    "灰铸铁": "HT200",
    "铸铁": "HT200",
}

_SLDMAT_CACHE: dict[str, set[str]] = {}


def discover_sw_material_db() -> tuple[Path | None, str]:
    """Locate the installed SolidWorks default `.sldmat` database (prefers chinese-simplified)."""
    roots = [
        Path(r"D:\solidworks\SOLIDWORKS (2)\lang"),
        Path(r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\lang"),
        Path(r"D:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\lang"),
    ]
    for root in roots:
        if not root.is_dir():
            continue
        for lang, tag in (("chinese-simplified", "zh"), ("chinese", "zh"), ("english", "en")):
            cand = root / lang / "sldmaterials" / "solidworks materials.sldmat"
            if cand.is_file():
                return cand, tag
    return None, "zh"


def _load_sldmat_names(db_path: Path) -> set[str]:
    key = str(db_path.resolve())
    if key not in _SLDMAT_CACHE:
        names: set[str] = set()
        try:
            tree = ET.parse(db_path)
            for elem in tree.findall(".//material"):
                nm = elem.attrib.get("name")
                if nm:
                    names.add(nm)
        except Exception:
            pass
        _SLDMAT_CACHE[key] = names
    return _SLDMAT_CACHE[key]


def _is_unconfirmed_material_str(material: str | None) -> bool:
    if material is None:
        return True
    s = str(material).strip()
    if not s:
        return True
    if s.lower() in _UNCONFIRMED_MATERIAL_TOKENS:
        return True
    return s.startswith(("待确认", "未指定", "未确认"))


_TEMPER_SUFFIX_RE = re.compile(
    r"(?:[-_\s]+)(T\d{1,4}|H\d{2,3}|O|F|QT)(?![A-Za-z0-9])",
    re.I,
)
_SUPPLY_CONDITION_ZH_RE = re.compile(
    r"(热轧正火态?|热轧态?|冷轧态?|冷拔态?|固溶态|退火态|正火态|调质态|铸态|锻态|时效态|交货态|软态|硬态|半硬态)",
)
_EMBEDDED_HT_RE = re.compile(
    r"(调质(?:\s*\d+(?:[~-]\d+)?\s*HB[SW]?)?|淬火(?:\s*\d+(?:[~-]\d+)?\s*HRC)?|渗碳淬火|渗碳|氮化|去应力退火|固溶时效|人工时效|正火|退火|HRC\s*\d+(?:[~-]\d+)?|HB[SW]?\s*\d+(?:[~-]\d+)?)",
    re.I,
)
_EMBEDDED_SF_RE = re.compile(
    r"(硬质阳极氧化|本色阳极氧化|阳极氧化|喷砂涂漆|酸洗钝化|发黑|镀锌|镀铬|镀镍|喷塑|喷砂|钝化|磷化)",
)


def parse_material_designation(raw: str | None) -> dict[str, Any]:
    """R11.1 Decompose a composite material designation into base grade, supply condition, heat treatment & finish."""
    s = "" if raw is None else str(raw).strip()
    if _is_unconfirmed_material_str(s):
        return {
            "raw_input": s,
            "base_grade_text": "",
            "supply_condition": "",
            "embedded_heat_treatment": "",
            "embedded_surface_finish": "",
        }
    condition = ""
    embedded_ht = ""
    embedded_sf = ""
    work = s

    # 1. Extract aluminum / alloy temper suffixes (e.g. 6061-T651, 7075-T6, 6061-O, 5052-H32, 40Cr_QT)
    m_tmp = _TEMPER_SUFFIX_RE.search(work)
    if m_tmp:
        tok = m_tmp.group(1).upper()
        if tok == "QT":
            condition = "调质态"
            embedded_ht = "调质"
        else:
            condition = tok
        work = (work[:m_tmp.start()] + " " + work[m_tmp.end():]).strip()

    # 2. Extract explicit Chinese supply/delivery condition phrases
    m_cz = _SUPPLY_CONDITION_ZH_RE.search(work)
    if m_cz:
        if not condition:
            condition = m_cz.group(1)
        work = (work[:m_cz.start()] + " " + work[m_cz.end():]).strip()

    # 3. Extract embedded heat treatment clauses (e.g. '40Cr 调质 250~280 HBS', '45# 淬火 HRC50')
    m_ht = _EMBEDDED_HT_RE.search(work)
    if m_ht:
        embedded_ht = m_ht.group(1).strip()
        work = (work[:m_ht.start()] + " " + work[m_ht.end():]).strip()

    # 4. Extract embedded surface finish phrases (e.g. '6061-T6 阳极氧化')
    m_sf = _EMBEDDED_SF_RE.search(work)
    if m_sf:
        embedded_sf = m_sf.group(1).strip()
        work = (work[:m_sf.start()] + " " + work[m_sf.end():]).strip()

    base_clean = re.sub(r"[\s,，;；/]+", " ", work).strip()
    return {
        "raw_input": s,
        "base_grade_text": base_clean or s,
        "supply_condition": condition,
        "embedded_heat_treatment": embedded_ht,
        "embedded_surface_finish": embedded_sf,
    }


def resolve_sw_material(
    material: str | None,
    *,
    supply_condition: str = "",
    custom_density_kg_m3: float | None = None,
) -> dict[str, Any]:
    """Resolve a material designation cleanly: base grade, supply condition, and heat treatment managed independently.

    R11.1 guarantees:
      - NEVER silently downgrades unknown or empty grades to Q235.
      - NEVER fabricates `-T6` temper for bare `6061` / `7075` or overwrites `6061-O` / `6061-T4` with `-T6`.
      - Decomposes and preserves `base_grade`, `supply_condition`, `embedded_heat_treatment`, and `standard_ref`.
    """
    if _is_unconfirmed_material_str(material):
        return {
            "input": "" if material is None else str(material).strip(),
            "canonical_key": None,
            "base_grade": "",
            "supply_condition": "",
            "condition_confirmed_in_input": False,
            "embedded_heat_treatment": "",
            "embedded_surface_finish": "",
            "standard_ref": "",
            "requires_condition_confirmation": False,
            "gb_grade": "待确认（未指定）",
            "grade_status": "unconfirmed",
            "known_in_catalog": False,
            "is_generic_family_alias": False,
            "density_kg_m3": None,
            "density_source": "unconfirmed",
            "sw_database_path": None,
            "sw_material_name": None,
            "verified_in_installed_db": False,
            "default_heat_treatment": "",
            "default_surface_finish": "",
            "requires_manual_material_cert": True,
        }

    raw = str(material).strip()
    parsed = parse_material_designation(raw)
    explicit_cond = str(supply_condition or "").strip() if not _is_unconfirmed_material_str(supply_condition) else ""
    eff_cond = explicit_cond or parsed["supply_condition"]
    cond_confirmed_in_input = bool(eff_cond)

    base_candidate = parsed["base_grade_text"] or raw
    low_compact = re.sub(r"\s+", "", raw.lower())
    base_compact = re.sub(r"\s+", "", base_candidate.lower())
    canon: str | None = _MATERIAL_EXACT_ALIASES.get(base_compact) or _MATERIAL_EXACT_ALIASES.get(low_compact)
    is_generic = (base_compact in _GENERIC_FAMILY_ALIASES) or (low_compact in _GENERIC_FAMILY_ALIASES)

    # Never let a generic word ("不锈钢", "铝合金") hijack an explicit non-catalog grade ("316L不锈钢", "TC4钛合金")
    if canon is None:
        m_unknown = _DISTINCT_UNKNOWN_GRADE_RE.search(base_candidate) or _DISTINCT_UNKNOWN_GRADE_RE.search(raw)
        if m_unknown is None:
            for c_key, pat in _CATALOG_GRADE_PATTERNS:
                if re.search(pat, base_candidate, re.I) or re.search(pat, raw, re.I):
                    canon = c_key
                    break
        if canon is None and m_unknown is None:
            if base_compact in _GENERIC_FAMILY_ALIASES:
                canon = _GENERIC_FAMILY_ALIASES[base_compact]
                is_generic = True

    if canon is None:
        cd = float(custom_density_kg_m3) if isinstance(custom_density_kg_m3, (int, float)) and float(custom_density_kg_m3) > 0 else None
        base_disp = parsed["base_grade_text"] or raw
        disp_full = f"{base_disp}-{eff_cond}" if (eff_cond and eff_cond.lower() not in base_disp.lower() and re.match(r"^[A-Za-z0-9]+$", eff_cond)) else (
            f"{base_disp} ({eff_cond})" if (eff_cond and eff_cond not in base_disp) else base_disp
        )
        return {
            "input": raw,
            "canonical_key": None,
            "base_grade": base_disp,
            "supply_condition": eff_cond,
            "condition_confirmed_in_input": cond_confirmed_in_input,
            "embedded_heat_treatment": parsed["embedded_heat_treatment"],
            "embedded_surface_finish": parsed["embedded_surface_finish"],
            "standard_ref": "",
            "requires_condition_confirmation": False,
            "gb_grade": disp_full,  # Preserve exact user/drawing grade verbatim — NEVER overwrite with Q235!
            "grade_status": "unknown_grade",
            "known_in_catalog": False,
            "is_generic_family_alias": False,
            "density_kg_m3": cd,
            "density_source": "user_custom_density" if cd is not None else "unknown",
            "sw_database_path": None,
            "sw_material_name": None,
            "verified_in_installed_db": False,
            "default_heat_treatment": "",
            "default_surface_finish": "",
            "requires_manual_material_cert": True,
        }

    spec = SW_MATERIAL_MAP[canon]
    db_path, lang = discover_sw_material_db()
    candidates = spec["sw_candidates_zh"] if lang == "zh" else spec["sw_candidates_en"]
    chosen = candidates[0]
    verified_in_db = False
    if db_path is not None:
        names = _load_sldmat_names(db_path)
        for cand in (*candidates, *spec["sw_candidates_en"], *spec["sw_candidates_zh"]):
            if cand in names:
                chosen = cand
                verified_in_db = True
                break

    # Build honest grade display WITHOUT fabricating temper (-T6) when user only gave bare alloy ('6061')!
    std_ref = str(spec.get("standard_ref") or "")
    base_disp = str(spec.get("base_grade_display") or spec["gb_grade"])
    if canon in ("6061", "7075"):
        if eff_cond:
            gb_display = f"{canon}-{eff_cond} 铝合金 ({std_ref})" if re.match(r"^[A-Za-z0-9]+$", eff_cond) else f"{canon} {eff_cond} 铝合金 ({std_ref})"
        else:
            gb_display = base_disp  # Strictly '6061 铝合金 (GB/T 3190)' — NEVER fake '-T6'!
    elif canon == "Q235":
        m_sub = re.search(r"Q235([ABCD])", raw, re.I)
        sub_g = f"Q235{m_sub.group(1).upper()}" if m_sub else "Q235"
        gb_display = f"{sub_g} ({std_ref})" + (f" [{eff_cond}]" if eff_cond else "")
    elif eff_cond and eff_cond not in base_disp:
        gb_display = f"{base_disp} [{eff_cond}]"
    else:
        gb_display = base_disp

    return {
        "input": raw,
        "canonical_key": canon,
        "base_grade": canon,
        "supply_condition": eff_cond,
        "condition_confirmed_in_input": cond_confirmed_in_input,
        "embedded_heat_treatment": parsed["embedded_heat_treatment"],
        "embedded_surface_finish": parsed["embedded_surface_finish"],
        "standard_ref": std_ref,
        "requires_condition_confirmation": bool(spec.get("requires_condition_confirmation")),
        "gb_grade": gb_display,
        "grade_status": "catalog_known",
        "known_in_catalog": True,
        "is_generic_family_alias": is_generic,
        "density_kg_m3": spec["density_kg_m3"],
        "density_source": "catalog_gb_table",
        "sw_database_path": str(db_path) if db_path else None,
        "sw_material_name": chosen,
        "verified_in_installed_db": verified_in_db,
        "default_heat_treatment": spec["default_heat_treatment"],
        "default_surface_finish": spec["default_surface_finish"],
        "requires_manual_material_cert": False,
    }


def apply_sw_material(model, material: str | None) -> dict[str, Any]:
    """Assign real SolidWorks material to an active IPartDoc and read back applied name."""
    from bridge.sw_session import cast

    info = resolve_sw_material(material)
    if not info.get("known_in_catalog") or not info.get("sw_material_name"):
        return {
            **info,
            "applied": False,
            "sw_readback_name": "",
            "error": f"材料牌号 {info.get('input')!r} 未在内置 SolidWorks 材料库中确认（status={info.get('grade_status')}），拒绝默认套用 Q235。",
        }
    part = cast(model, "IPartDoc")
    db_path = info["sw_database_path"] or "solidworks materials.sldmat"
    applied = False
    actual_name = ""
    err = None
    try:
        # ConfigName="" applies to active/default configuration
        part.SetMaterialPropertyName2("", str(db_path), str(info["sw_material_name"]))
        raw_rb = part.GetMaterialPropertyName2("")
        if isinstance(raw_rb, (tuple, list)):
            actual_name = str(raw_rb[0] or "")
        else:
            actual_name = str(raw_rb or "")
        applied = bool(actual_name)
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"
    return {
        **info,
        "applied": applied,
        "sw_readback_name": actual_name,
        "error": err,
    }


def read_sw_mass_properties(model) -> dict[str, Any]:
    """Read native SolidWorks mass, density, volume, surface area & center of mass via CreateMassProperty2."""
    from bridge.sw_session import cast

    ext = cast(model.Extension, "IModelDocExtension")
    mp = cast(ext.CreateMassProperty2(), "IMassProperty2")
    if mp is None:
        return {"ok": False, "error": "CreateMassProperty2 returned None"}
    try:
        # UseSystemUnits = True forces SolidWorks SI units (kg, kg/m^3, m^3, m^2, m)
        # regardless of document mm/inch template units!
        mp.UseSystemUnits = True
        mp.Recalculate()
    except Exception:
        pass
    mass_kg = float(mp.Mass)
    density = float(getattr(mp, "Density", 0.0) or 0.0)
    vol_mm3 = float(mp.Volume) * 1e9
    area_mm2 = float(mp.SurfaceArea) * 1e6
    com = list(mp.CenterOfMass or (0.0, 0.0, 0.0))
    com_mm = [round(float(v) * 1000.0, 3) for v in com[:3]]
    return {
        "ok": vol_mm3 > 0.0,
        "mass_kg": round(mass_kg, 5),
        "density_kg_m3": round(density, 2),
        "volume_mm3": round(vol_mm3, 2),
        "surface_area_mm2": round(area_mm2, 2),
        "center_of_mass_mm": com_mm,
    }


# ===========================================================================
# 2. Enterprise Custom Properties (CAD -> Title Block / BOM / ERP)
# ===========================================================================
def build_standard_custom_properties(
    *,
    part_name: str,
    material: str | None = None,
    drawing_no: str = "",
    heat_treatment: str = "",
    surface_finish: str = "",
    general_tolerance: str = "GB/T 1804-m",
    surface_roughness: str = "Ra 3.2",
    process: str = "CNC 机加工",
    revision: str = "Rev.A",
    designer: str = "AIMR-v3.7",
    model_filename: str = "",
) -> dict[str, str]:
    """Build standard Chinese industrial custom properties dict for SolidWorks title-block binding."""
    mat = resolve_sw_material(material)
    mass_expr = f'"SW-Mass@{model_filename}"' if model_filename else '"SW-Mass"'
    return {
        "图号": str(drawing_no or f"AIMR-{part_name[:16]}"),
        "DrawingNo": str(drawing_no or f"AIMR-{part_name[:16]}"),
        "零件名称": str(part_name),
        "PartName": str(part_name),
        "材料": mat["gb_grade"],
        "Material": mat["gb_grade"],
        "重量": mass_expr,
        "Mass": mass_expr,
        "热处理": str(heat_treatment or mat["default_heat_treatment"]),
        "HeatTreatment": str(heat_treatment or mat["default_heat_treatment"]),
        "表面处理": str(surface_finish or mat["default_surface_finish"]),
        "SurfaceFinish": str(surface_finish or mat["default_surface_finish"]),
        "未注公差": str(general_tolerance or "GB/T 1804-m"),
        "GeneralTolerance": str(general_tolerance or "GB/T 1804-m"),
        "默认粗糙度": str(surface_roughness or "Ra 3.2"),
        "加工工艺": str(process or "CNC 机加工"),
        "版本": str(revision or "Rev.A"),
        "Revision": str(revision or "Rev.A"),
        "设计": str(designer or "AIMR-v3.7"),
    }


def apply_sw_custom_properties(model, props: dict[str, str], config_name: str = "") -> dict[str, Any]:
    """Write enterprise custom properties into SolidWorks CustomPropertyManager and read back."""
    from bridge.sw_session import cast

    ext = cast(model.Extension, "IModelDocExtension")
    mgr = cast(ext.CustomPropertyManager(str(config_name)), "ICustomPropertyManager")
    written = 0
    errors: list[str] = []
    for k, v in props.items():
        try:
            # Add3(FieldName, FieldType=30(Text), FieldValue, OverwriteExisting=1(Replace))
            res = mgr.Add3(str(k), 30, str(v), 1)
            if int(res) in (0, 1, 2):  # 0=Added, 1=CustomInfo2Overwrite / OK
                written += 1
            else:
                mgr.Set2(str(k), str(v))
                written += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{k}: {exc}")
    return {"ok": len(errors) == 0 and written == len(props), "written": written, "total": len(props), "errors": errors}


def read_sw_custom_properties(model, keys: list[str] | None = None, config_name: str = "") -> dict[str, dict[str, str]]:
    """Read raw & evaluated custom property values back from an open SolidWorks document."""
    from bridge.sw_session import cast

    ext = cast(model.Extension, "IModelDocExtension")
    mgr = cast(ext.CustomPropertyManager(str(config_name)), "ICustomPropertyManager")
    names = list(keys) if keys is not None else list(mgr.GetNames() or ())
    out: dict[str, dict[str, str]] = {}
    for k in names:
        try:
            res = mgr.Get6(str(k), False)
            # Get6 returns (status, val_out, resolved_val_out, was_resolved, link_to_prop)
            if isinstance(res, (tuple, list)) and len(res) >= 3:
                out[str(k)] = {"raw": str(res[1] or ""), "resolved": str(res[2] or "")}
            else:
                out[str(k)] = {"raw": str(res or ""), "resolved": str(res or "")}
        except Exception:
            try:
                val = mgr.Get(str(k))
                out[str(k)] = {"raw": str(val or ""), "resolved": str(val or "")}
            except Exception:
                pass
    return out


# ===========================================================================
# 3. GB/ISO Hole Wizard & Tapped-Hole Standard Resolver (GB/T 196 & GB/T 5277)
# ===========================================================================
# (nominal_d, pitch, tap_drill_d, clearance_medium_d, cbore_d_gb70_1, cbore_depth_gb70_1)
GB_METRIC_HOLE_CATALOG: dict[str, dict[str, float]] = {
    "M3":  {"nominal_d": 3.0,  "pitch": 0.50, "tap_drill_d": 2.5,  "clearance_d": 3.4,  "cbore_d": 6.0,  "cbore_depth": 3.3},
    "M4":  {"nominal_d": 4.0,  "pitch": 0.70, "tap_drill_d": 3.3,  "clearance_d": 4.5,  "cbore_d": 8.0,  "cbore_depth": 4.4},
    "M5":  {"nominal_d": 5.0,  "pitch": 0.80, "tap_drill_d": 4.2,  "clearance_d": 5.5,  "cbore_d": 9.5,  "cbore_depth": 5.4},
    "M6":  {"nominal_d": 6.0,  "pitch": 1.00, "tap_drill_d": 5.0,  "clearance_d": 6.6,  "cbore_d": 11.0, "cbore_depth": 6.4},
    "M8":  {"nominal_d": 8.0,  "pitch": 1.25, "tap_drill_d": 6.8,  "clearance_d": 9.0,  "cbore_d": 14.5, "cbore_depth": 8.6},
    "M10": {"nominal_d": 10.0, "pitch": 1.50, "tap_drill_d": 8.5,  "clearance_d": 11.0, "cbore_d": 17.5, "cbore_depth": 10.6},
    "M12": {"nominal_d": 12.0, "pitch": 1.75, "tap_drill_d": 10.2, "clearance_d": 13.5, "cbore_d": 20.0, "cbore_depth": 12.6},
    "M14": {"nominal_d": 14.0, "pitch": 2.00, "tap_drill_d": 12.0, "clearance_d": 15.5, "cbore_d": 23.0, "cbore_depth": 14.6},
    "M16": {"nominal_d": 16.0, "pitch": 2.00, "tap_drill_d": 14.0, "clearance_d": 17.5, "cbore_d": 26.0, "cbore_depth": 16.6},
    "M20": {"nominal_d": 20.0, "pitch": 2.50, "tap_drill_d": 17.5, "clearance_d": 22.0, "cbore_d": 32.0, "cbore_depth": 20.6},
}


def resolve_gb_hole_wizard_spec(
    spec: str,
    *,
    hole_kind: str = "tapped",
    thread_depth_mm: float | None = None,
    through: bool = False,
) -> dict[str, Any]:
    """Compute factory-compliant GB/ISO tap drill, 3.5*P lead-in allowance, and HoleWizard5 spec."""
    key = str(spec or "").strip().upper().split("X")[0]
    if key not in GB_METRIC_HOLE_CATALOG:
        raise ValueError(f"不支持的公制螺纹规格：{spec!r}（支持：{', '.join(GB_METRIC_HOLE_CATALOG)}）")
    row = GB_METRIC_HOLE_CATALOG[key]
    kind = str(hole_kind or "tapped").strip().lower()
    pitch = row["pitch"]
    nom = row["nominal_d"]

    if kind in ("tapped", "threaded"):
        eff_t = float(thread_depth_mm) if (thread_depth_mm is not None and not through) else round(1.5 * nom, 1)
        lead_in = round(3.5 * pitch, 2)
        drill_d = None if through else round(eff_t + lead_in, 2)
        return {
            "spec": key,
            "hole_kind": "tapped",
            "standard": "GB/T 196 / ISO 261 (6H)",
            "nominal_diameter_mm": nom,
            "pitch_mm": pitch,
            "tap_drill_diameter_mm": row["tap_drill_d"],
            "through": bool(through),
            "effective_thread_depth_mm": None if through else eff_t,
            "recommended_drill_depth_mm": drill_d,
            "lead_in_allowance_mm": 0.0 if through else lead_in,
            "drawing_callout": f"{key}-6H 贯通" if through else f"{key}-6H 有效深 {eff_t:g} / 底孔 Ø{row['tap_drill_d']:g} 深 {drill_d:g}",
            # SolidWorks ISO standard enum defaults (swStandardISO=7, swStandardISOTappedHole=139, swWzdTap=3)
            "sw_hole_wizard_hint": {
                "hole_type": 3,
                "standard_index": 7,
                "fastener_type_index": 139,
                "size": key,
                "thread_class": "6H",
            },
        }
    if kind == "counterbore":
        return {
            "spec": key,
            "hole_kind": "counterbore",
            "standard": "GB/T 70.1 / GB/T 5277 (中等装配)",
            "nominal_diameter_mm": nom,
            "clearance_diameter_mm": row["clearance_d"],
            "cbore_diameter_mm": row["cbore_d"],
            "cbore_depth_mm": row["cbore_depth"],
            "through": True,
            "drawing_callout": f"Ø{row['clearance_d']:g} 贯通 / ⌴Ø{row['cbore_d']:g} 深 {row['cbore_depth']:g} ({key} 内六角)",
            "sw_hole_wizard_hint": {
                "hole_type": 0,
                "standard_index": 7,
                "fastener_type_index": 135,
                "size": key,
            },
        }
    # clearance through hole
    return {
        "spec": key,
        "hole_kind": "clearance",
        "standard": "GB/T 5277-1985 (中等系列)",
        "nominal_diameter_mm": nom,
        "clearance_diameter_mm": row["clearance_d"],
        "through": True,
        "drawing_callout": f"Ø{row['clearance_d']:g} 贯通 ({key} 通孔)",
    }


# ===========================================================================
# 4. SKF / GB/T 6403.5-2008 Grinding Undercut & Shaft Shoulder Spec Generator
# ===========================================================================
# GB/T 6403.5-2008 Form E/F grinding relief undercut dimensions by shaft diameter range
# (d_min_excl, d_max_incl, groove_width_b, groove_depth_t, corner_radius_r)
_GB6403_5_UNDERCUTS: tuple[tuple[float, float, float, float, float], ...] = (
    (0.0,   18.0, 2.0, 0.2, 0.4),
    (18.0,  30.0, 2.5, 0.3, 0.6),
    (30.0,  50.0, 3.0, 0.4, 0.8),
    (50.0,  80.0, 4.0, 0.5, 1.0),
    (80.0, 120.0, 5.0, 0.5, 1.2),
    (120.0, 250.0, 6.0, 0.6, 1.6),
)


def skf_shaft_shoulder_spec(
    *,
    shaft_d_mm: float,
    bearing_code: str | None = None,
    z_shoulder_mm: float = 0.0,
    journal_side: str = "negative",  # 'negative' (journal Z < z_shoulder) or 'positive' (journal Z > z_shoulder)
    shoulder_d_mm: float | None = None,
    undercut_form: str = "F",  # E = cylindrical grinding only (GB Fig 1a), F = cylindrical + shoulder face grinding (GB Fig 1e)
    b1_mm: float | None = None,
    b2_mm: float | None = None,
    h_mm: float | None = None,
    r_mm: float | None = None,
) -> dict[str, Any]:
    """Generate GB/T 6403.5 grinding undercut geometry & SKF-compliant shaft fillet / fit baseline."""
    d = float(shaft_d_mm)
    if d <= 2.0:
        raise ValueError("轴径必须 > 2 mm")
    brg = SKF_BEARING_MOUNTING_TABLE.get(str(bearing_code or "").strip().upper())
    if brg and abs(brg["d_mm"] - d) > 0.5:
        # Keep explicit shaft_d_mm but note mismatch
        brg_note = f"注意：输入轴径 Ø{d:g} 与轴承 {bearing_code} 内径 Ø{brg['d_mm']:g} 不一致"
    else:
        brg_note = None

    b_u, t_u, r_u = 3.0, 0.4, 0.8
    for lo, hi, bv, tv, rv in _GB6403_5_UNDERCUTS:
        if lo < d <= hi:
            b_u, t_u, r_u = bv, tv, rv
            break

    if b1_mm is not None:
        b_u = float(b1_mm)
    if h_mm is not None:
        t_u = float(h_mm)
    if r_mm is not None:
        r_u = float(r_mm)

    form = str(undercut_form or "F").upper()
    if form == "F":
        face_depth_f = round(t_u, 4) if h_mm is not None else round(t_u * 0.6, 2)
    else:
        face_depth_f = 0.0
    ra_max = float(brg["ra_max_mm"]) if brg else round(min(r_u * 1.25, 2.0), 2)
    rec_fillet_r = round(min(ra_max, max(0.5, ra_max * 0.8)), 2)

    # Build exact 2D polygon profile (legacy compatibility) + true analytical circular-arc path (S10 GB/T 6403.5 Fig 1a/1e!)
    r_j = d * 0.5
    r_bot = r_j - t_u
    r_outer = float(shoulder_d_mm) * 0.5 if shoulder_d_mm and float(shoulder_d_mm) > d else (r_j + 4.0)
    z0 = float(z_shoulder_mm)
    sgn = -1.0 if str(journal_side).lower().startswith("neg") else 1.0
    # Journal sits on side `sgn` from z0; shoulder sits on side `-sgn`
    r_air = min(r_j + max(0.5, min(1.5, (r_outer - r_j) * 0.4)), r_outer - 0.1)
    pts_rz = [
        [round(r_air, 4), round(z0 + sgn * b_u, 4)],
        [round(r_j, 4),   round(z0 + sgn * b_u, 4)],
        [round(r_bot, 4), round(z0 + sgn * (b_u - t_u * 1.5), 4)],
        [round(r_bot, 4), round(z0 - sgn * face_depth_f, 4)],
        [round(r_air, 4), round(z0 - sgn * face_depth_f, 4)],
    ]

    # Exact analytical circular-arc relief path in (r, z): 45° lead-in + flat floor + tangent quarter arc `r_u` + shoulder relief!
    z_entry = z0 + sgn * b_u
    z_bevel = z0 + sgn * (b_u - t_u)
    z_face = z0 - sgn * face_depth_f
    r_c = r_bot + r_u
    z_c = z_face + sgn * r_u
    # Ensure arc center lies between bevel and shoulder face (avoid self-intersection if custom r is huge)
    floor_ok = (sgn * (z_bevel - z_c)) >= -1e-6
    r_sh_target = (r_j + float(b2_mm)) if b2_mm is not None else max(r_air, r_c + face_depth_f + 0.4)
    r_sh_top = min(r_sh_target, r_outer - 0.1)
    if r_sh_top <= r_c + face_depth_f + 0.05:
        r_sh_top = min(r_outer - 0.05, r_c + face_depth_f + 0.25)

    if floor_ok and r_u > 1e-4:
        buf = 0.25
        # Start slightly outside journal on the 45° bevel extension so Boolean cut leaves zero tangent sliver
        p0 = [round(r_j + buf, 4), round(z_entry + sgn * buf, 4)]
        segs: list[dict[str, Any]] = [
            {"type": "line", "to": [round(r_bot, 4), round(z_bevel, 4)]},
        ]
        if abs(z_bevel - z_c) > 1e-5:
            segs.append({"type": "line", "to": [round(r_bot, 4), round(z_c, 4)]})
        segs.append({
            "type": "arc",
            "center": [round(r_c, 4), round(z_c, 4)],
            "to": [round(r_c, 4), round(z_face, 4)],
            "clockwise": bool(sgn < 0.0),
        })
        if face_depth_f > 1e-5:
            r_sh_bevel = max(r_c + 0.05, r_sh_top - face_depth_f)
            segs.append({"type": "line", "to": [round(r_sh_bevel, 4), round(z_face, 4)]})
            # Exit shoulder face along 45° bevel into outside air (z0 + sgn*buf)
            r_exit = min(r_outer - 0.05, r_sh_top + buf)
            z_exit = z0 + sgn * (r_exit - r_sh_top)
            segs.append({"type": "line", "to": [round(r_exit, 4), round(z_exit, 4)]})
            segs.append({"type": "line", "to": [round(r_exit, 4), round(z_entry + sgn * buf, 4)]})
        else:
            r_exit = min(r_outer - 0.05, max(r_air, r_c + 0.5))
            segs.append({"type": "line", "to": [round(r_exit, 4), round(z0, 4)]})
            segs.append({"type": "line", "to": [round(r_exit, 4), round(z_entry + sgn * buf, 4)]})
        segs.append({"type": "line", "to": p0})
        profile_path: dict[str, Any] = {"type": "path", "start": p0, "segments": segs}
    else:
        profile_path = {"type": "polygon", "points": pts_rz}

    return {
        "standard": f"GB/T 6403.5-2008 Form {form} / SKF Bearing Mounting",
        "gb_figure": "Fig 1e (external cylinder + shoulder)" if form == "F" else "Fig 1a (external cylinder)",
        "shaft_d_mm": d,
        "bearing_code": str(bearing_code or "").upper() or None,
        "bearing_info": brg,
        "bearing_mismatch_note": brg_note,
        "undercut_form": form,
        "groove_width_b_mm": b_u,
        "groove_depth_t_mm": t_u,
        "face_relief_depth_f_mm": face_depth_f,
        "groove_radius_r_mm": r_u,
        "groove_root_diameter_mm": round(d - 2.0 * t_u, 3),
        "recommended_fillet_r_mm": rec_fillet_r,
        "max_allowed_fillet_ra_mm": ra_max,
        "recommended_shoulder_d_mm": (
            [brg["shoulder_d_min_mm"], brg["shoulder_d_max_mm"]] if brg else [round(d + 6.0, 1), round(d + 12.0, 1)]
        ),
        "recommended_shaft_fit": brg["shaft_fit"] if brg else "k6 / js6",
        "recommended_housing_fit": brg["housing_fit"] if brg else "H7",
        "recommended_roughness_ra_um": "Ra 0.8 (轴颈精磨) / Ra 1.6 (轴肩端面)",
        "revolve_profile_rz_mm": pts_rz,
        "revolve_profile_path": profile_path,
    }


# ===========================================================================
# 5. Native SolidWorks Sheet-Metal + K-Factor Flat Blank & 1:1 DXF Exporter
# ===========================================================================
def compute_sheet_metal_flat_blank(
    *,
    thickness_mm: float,
    legs_mm: list[float],
    bend_angles_deg: list[float] | None = None,
    bend_radius_mm: float | None = None,
    k_factor: float = 0.42,
    width_mm: float = 60.0,
) -> dict[str, Any]:
    """Exact sheet-metal bend allowance (BA), bend deduction (BD), flat blank length & DFM guardrails.

    Formula (standard sheet metal neutral-axis theory):
      BA_i = (pi / 180) * theta_i * (R_in + K * t)
      OSSB_i = (R_in + t) * tan(theta_i / 2)
      BD_i = 2 * OSSB_i - BA_i
      Flat_Length = sum(outside_legs) - sum(BD_i)
    """
    t = float(thickness_mm)
    if t <= 0.0:
        raise ValueError("钣金板厚必须 > 0")
    if not legs_mm or len(legs_mm) < 1:
        raise ValueError("至少需要 1 段外包边长度")
    legs = [float(x) for x in legs_mm]
    n_bends = len(legs) - 1
    angles = [float(a) for a in (bend_angles_deg or [90.0] * n_bends)]
    if len(angles) != n_bends:
        raise ValueError(f"折弯角数量 ({len(angles)}) 必须等于 边段数-1 ({n_bends})")
    r_in = float(bend_radius_mm) if bend_radius_mm is not None else t
    k = float(k_factor)
    if not (0.2 <= k <= 0.6):
        raise ValueError("K 因子必须在 [0.2, 0.6] 合理范围内")

    bends_out = []
    tot_ba = 0.0
    tot_bd = 0.0
    bend_lines_from_start: list[float] = []
    ossb_list = [(r_in + t) * math.tan(math.radians(angles[idx] * 0.5)) for idx in range(n_bends)]
    cursor = 0.0
    for idx in range(n_bends):
        th = angles[idx]
        ba = math.radians(th) * (r_in + k * t)
        ossb = ossb_list[idx]
        bd = 2.0 * ossb - ba
        tot_ba += ba
        tot_bd += bd
        # Flat distance to bend center line from start of blank (supports mixed bend angles!)
        prev_ossb = ossb_list[idx - 1] if idx > 0 else 0.0
        leg_flat = legs[idx] - (prev_ossb + ossb)
        cursor += max(leg_flat, 0.0) + 0.5 * ba
        bend_lines_from_start.append(round(cursor, 3))
        cursor += 0.5 * ba
        bends_out.append({
            "bend_index": idx + 1,
            "angle_deg": th,
            "bend_radius_mm": r_in,
            "bend_allowance_mm": round(ba, 3),
            "outside_setback_mm": round(ossb, 3),
            "bend_deduction_mm": round(bd, 3),
        })

    flat_len = sum(legs) - tot_bd
    min_hole_to_bend = round(2.5 * t + r_in, 2)
    min_flange = round(4.0 * t + r_in, 2)
    std_thick = any(abs(t - st) < 0.06 for st in STANDARD_SHEET_THICKNESSES_MM)
    return {
        "thickness_mm": t,
        "is_standard_gb708_thickness": std_thick,
        "width_mm": float(width_mm),
        "bend_radius_mm": r_in,
        "k_factor": k,
        "outside_legs_mm": legs,
        "bends": bends_out,
        "total_bend_allowance_mm": round(tot_ba, 3),
        "total_bend_deduction_mm": round(tot_bd, 3),
        "flat_blank_length_mm": round(flat_len, 3),
        "flat_blank_area_mm2": round(flat_len * float(width_mm), 2),
        "bend_line_positions_mm": bend_lines_from_start,
        "dfm_limits": {
            "min_bend_radius_mm": t,
            "bend_radius_ok": r_in >= t - 1e-6,
            "min_hole_to_bend_mm": min_hole_to_bend,
            "min_flange_height_mm": min_flange,
            "all_flanges_ok": all(lg >= min_flange - 1e-6 for lg in legs),
            "recommended_relief_width_mm": round(max(t, 1.5), 2),
            "recommended_relief_depth_mm": round(t + r_in + 0.5, 2),
        },
    }


def compute_bent_polyline_flat_blank(
    *,
    bend_points: list[list[float]],
    thickness_mm: float,
    bend_radius_mm: float | None = None,
    k_factor: float = 0.42,
    width_mm: float = 60.0,
    leg_cutouts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Exact neutral-axis K-factor flat pattern for ANY open multi-bend polyline (L/U/Z/hat-channel/oblique bends)
    plus exact 1:1 unfolding & hole-to-bend DFM clearance audit of bent-leg cutouts."""
    pts = [(float(p[0]), float(p[1])) for p in bend_points]
    t = float(thickness_mm)
    if t <= 0.0 or len(pts) < 2:
        raise ValueError("钣金折弯路径至少需要 2 个点且板厚 > 0")
    r_in = max(float(bend_radius_mm) if bend_radius_mm is not None else t, 0.1)
    k = float(k_factor)
    if not (0.2 <= k <= 0.6):
        raise ValueError("K 因子必须在 [0.2, 0.6] 合理范围内")

    n_seg = len(pts) - 1
    dirs: list[tuple[float, float]] = []
    seg_lens: list[float] = []
    for a, b in zip(pts[:-1], pts[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        ln = math.hypot(dx, dy)
        if ln < 1e-6:
            raise ValueError("钣金折弯路径包含零长度线段")
        dirs.append((dx / ln, dy / ln))
        seg_lens.append(ln)

    cross_sum = sum(d0[0] * d1[1] - d0[1] * d1[0] for d0, d1 in zip(dirs[:-1], dirs[1:]))
    ref_sign = 1.0 if cross_sum >= 0.0 else -1.0

    # Per-corner setback along Side-A (the input polyline itself)
    sb_a = [0.0] * (n_seg + 1)
    bend_angles_deg: list[float] = []
    bend_dirs: list[str] = []
    bend_bas: list[float] = []
    bend_ossbs: list[float] = []
    bend_bds: list[float] = []
    for i in range(1, n_seg):
        d0, d1 = dirs[i - 1], dirs[i]
        cross_i = d0[0] * d1[1] - d0[1] * d1[0]
        dot_i = max(-1.0, min(1.0, d0[0] * d1[0] + d0[1] * d1[1]))
        turn_rad = math.acos(dot_i)
        same_side = (cross_i * ref_sign) >= 0.0
        r_a = r_in if same_side else (r_in + t)
        sb_a[i] = r_a * math.tan(turn_rad * 0.5)
        ba = turn_rad * (r_in + k * t)
        ossb = (r_in + t) * math.tan(turn_rad * 0.5)
        bd = 2.0 * ossb - ba
        bend_angles_deg.append(round(math.degrees(turn_rad), 3))
        bend_dirs.append("UP" if same_side else "DOWN")
        bend_bas.append(ba)
        bend_ossbs.append(ossb)
        bend_bds.append(bd)

    straight_lens = [seg_lens[j] - sb_a[j] - sb_a[j + 1] for j in range(n_seg)]
    for j, sl in enumerate(straight_lens):
        if sl < -1e-4:
            raise ValueError(f"钣金第 {j} 段直边长度不足以容纳相邻折弯圆角（剩余 {sl:.2f} mm）")

    leg_flat_starts: list[float] = []
    bend_lines: list[float] = []
    bends_out: list[dict[str, Any]] = []
    cursor = 0.0
    for j in range(n_seg):
        leg_flat_starts.append(cursor)
        cursor += max(straight_lens[j], 0.0)
        if j < n_seg - 1:
            ba = bend_bas[j]
            bend_mid = cursor + 0.5 * ba
            bend_lines.append(round(bend_mid, 3))
            bends_out.append({
                "bend_index": j + 1,
                "angle_deg": bend_angles_deg[j],
                "direction": bend_dirs[j],
                "bend_radius_mm": r_in,
                "bend_allowance_mm": round(ba, 3),
                "outside_setback_mm": round(bend_ossbs[j], 3),
                "bend_deduction_mm": round(bend_bds[j], 3),
                "flat_position_mm": round(bend_mid, 3),
            })
            cursor += ba

    flat_len = cursor
    min_hole_to_bend = round(2.5 * t + r_in, 2)
    min_flange = round(4.0 * t + r_in, 2)
    # Effective outside leg lengths for flange DFM reporting
    eff_legs = [
        round(straight_lens[j] + (bend_ossbs[j - 1] if j > 0 else 0.0) + (bend_ossbs[j] if j < n_seg - 1 else 0.0), 3)
        for j in range(n_seg)
    ]

    flat_cutouts: list[dict[str, Any]] = []
    cutout_dfm_issues: list[dict[str, Any]] = []
    for c_idx, rc in enumerate(leg_cutouts or []):
        leg_i = int(rc["leg"])
        ctype = str(rc["type"]).lower()
        s_mm = float(rc["s_mm"])
        w_mm = float(rc["w_mm"])
        x_flat = leg_flat_starts[leg_i] + (s_mm - sb_a[leg_i])
        y_flat = w_mm
        if ctype == "circle":
            half_s = float(rc["diameter"]) * 0.5
            half_w = half_s
        else:
            ang_r = math.radians(float(rc.get("angle_deg") or 0.0))
            hl = float(rc["length"]) * 0.5
            hw = float(rc["width"]) * 0.5
            half_s = abs(hl * math.cos(ang_r)) + abs(hw * math.sin(ang_r))
            half_w = abs(hl * math.sin(ang_r)) + abs(hw * math.cos(ang_r))

        clearances: list[float] = []
        if leg_i > 0:
            clearances.append((s_mm - half_s) - sb_a[leg_i])
        if leg_i < n_seg - 1:
            clearances.append((seg_lens[leg_i] - sb_a[leg_i + 1]) - (s_mm + half_s))
        min_bend_clr = round(min(clearances), 3) if clearances else None
        edge_clr = round(min(w_mm - half_w, float(width_mm) - (w_mm + half_w)), 3)
        bend_ok = (min_bend_clr is None) or (min_bend_clr >= min_hole_to_bend - 1e-6)
        edge_ok = edge_clr >= (1.5 * t - 1e-6)
        cid = str(rc.get("id") or f"CUT_{c_idx + 1}")
        rec = {
            "id": cid,
            "leg": leg_i,
            "type": ctype,
            "s_mm": s_mm,
            "w_mm": w_mm,
            "flat_center_mm": [round(x_flat, 4), round(y_flat, 4)],
            **({k: rc[k] for k in ("diameter", "length", "width", "angle_deg", "fillet_r") if k in rc}),
            "min_bend_clearance_mm": min_bend_clr,
            "min_width_edge_clearance_mm": edge_clr,
            "bend_clearance_ok": bend_ok,
            "edge_clearance_ok": edge_ok,
        }
        flat_cutouts.append(rec)
        if not bend_ok:
            cutout_dfm_issues.append({
                "code": "HOLE_TOO_CLOSE_TO_BEND",
                "cutout_id": cid,
                "leg": leg_i,
                "actual_mm": min_bend_clr,
                "required_mm": min_hole_to_bend,
                "message": f"孔/槽 {cid}（第 {leg_i} 边）距折弯切线仅 {min_bend_clr} mm < 推荐最小间距 {min_hole_to_bend} mm（2.5t+R），折弯时易拉裂变形。",
            })
        if not edge_ok:
            cutout_dfm_issues.append({
                "code": "HOLE_TOO_CLOSE_TO_EDGE",
                "cutout_id": cid,
                "leg": leg_i,
                "actual_mm": edge_clr,
                "required_mm": round(1.5 * t, 2),
                "message": f"孔/槽 {cid}（第 {leg_i} 边）距板边仅 {edge_clr} mm < 1.5t（{1.5 * t:.1f} mm）。",
            })

    std_thick = any(abs(t - st) < 0.06 for st in STANDARD_SHEET_THICKNESSES_MM)
    return {
        "thickness_mm": t,
        "is_standard_gb708_thickness": std_thick,
        "width_mm": float(width_mm),
        "bend_radius_mm": r_in,
        "k_factor": k,
        "outside_legs_mm": eff_legs,
        "straight_legs_mm": [round(x, 3) for x in straight_lens],
        "leg_flat_starts_mm": [round(x, 3) for x in leg_flat_starts],
        "setbacks_side_a_mm": [round(x, 3) for x in sb_a],
        "bends": bends_out,
        "total_bend_allowance_mm": round(sum(bend_bas), 3),
        "total_bend_deduction_mm": round(sum(bend_bds), 3),
        "flat_blank_length_mm": round(flat_len, 3),
        "flat_blank_area_mm2": round(flat_len * float(width_mm), 2),
        "bend_line_positions_mm": bend_lines,
        "bend_directions": bend_dirs,
        "cutouts": flat_cutouts,
        "cutout_dfm_issues": cutout_dfm_issues,
        "dfm_limits": {
            "min_bend_radius_mm": t,
            "bend_radius_ok": r_in >= t - 1e-6,
            "min_hole_to_bend_mm": min_hole_to_bend,
            "min_flange_height_mm": min_flange,
            "all_flanges_ok": all(lg >= min_flange - 1e-6 for lg in eff_legs),
            "all_cutouts_ok": len(cutout_dfm_issues) == 0,
            "recommended_relief_width_mm": round(max(t, 1.5), 2),
            "recommended_relief_depth_mm": round(t + r_in + 0.5, 2),
        },
    }


def _insert_base_flange_from_selected_sketch(
    model,
    *,
    sk_name: str | None,
    t_m: float,
    r_m: float,
    w_m: float,
    k_factor: float,
    relief_ratio: float,
    reverse_thickness: bool = False,
):
    """Create native SolidWorks Base Flange via modern IBaseFlangeFeatureData (swFmBaseFlange=34)
    with automatic fallback to InsertSheetMetalBaseFlange2 using verified swFlangeOffsetBlind=1.
    """
    from bridge.sw_session import cast
    from core import api_functions as api

    fm = cast(model.FeatureManager, "IFeatureManager")
    rw = max(t_m * float(relief_ratio), 0.0005)
    rd = rw

    # Attempt 1: Modern SW 2024 IFeatureManager.CreateDefinition(swFmBaseFlange=34)
    attempt_errors: list[str] = []
    try:
        if sk_name:
            api._select_sketch(model, sk_name)
        bfd_raw = fm.CreateDefinition(34)  # swFeatureNameID_e.swFmBaseFlange = 34
        if bfd_raw is not None:
            bfd = cast(bfd_raw, "IBaseFlangeFeatureData")
            cba = None
            try:
                cba_raw = bfd.GetCustomBendAllowance()
                if cba_raw is not None:
                    cba = cast(cba_raw, "ICustomBendAllowance")
            except Exception:
                cba = None
            if cba is None:
                cba = cast(fm.CreateCustomBendAllowance(), "ICustomBendAllowance")
            if cba is not None:
                cba.Type = 2  # swBendAllowanceKFactor
                cba.KFactor = float(k_factor)
            # Initialize(UseMaterialSheetMetalParameters, OverrideDefaultBendAllowance,
            #   CustomBendAllowance, OverrideDefaultBendRelief, ReliefType(1=Rectangular),
            #   UseReliefRatio, ReliefRatio, ReliefWidth, ReliefDepth)
            bfd.Initialize(False, True, cba, True, 1, True, float(relief_ratio), rw, rd)
            bfd.Thickness = t_m
            bfd.BendRadius = r_m
            bfd.ReverseThickness = bool(reverse_thickness)
            if w_m > 0.0:
                bfd.OffsetDirections = 1
                bfd.D1EndConditionType = 1  # swFlangeOffsetTypes_e.swFlangeOffsetBlind = 1
                bfd.D1EndConditionDistance = w_m
            feat = fm.CreateFeature(bfd)
            if feat is not None:
                print("[sheet-metal] Created via CreateDefinition(swFmBaseFlange)")
                return feat
            attempt_errors.append("CreateDefinition(34)->CreateFeature returned None")
    except Exception as exc:
        attempt_errors.append(f"CreateDefinition(34): {type(exc).__name__}: {exc}")

    # Attempt 2: InsertSheetMetalBaseFlange2 across verified end-condition / direction variants
    for end_cond, dir_to_use in ((0, 1), (1, 1), (0, 0), (1, 0)):
        try:
            if sk_name:
                api._select_sketch(model, sk_name)
            cba = cast(fm.CreateCustomBendAllowance(), "ICustomBendAllowance")
            if cba is not None:
                cba.Type = 2  # swBendAllowanceKFactor
                cba.KFactor = float(k_factor)
            feat = fm.InsertSheetMetalBaseFlange2(
                t_m,
                bool(reverse_thickness),
                r_m,
                w_m,
                0.0,
                False,
                end_cond,
                end_cond,
                dir_to_use,
                cba,
                False,
                1,  # swSheetMetalReliefRectangular = 1
                rw,
                rd,
                float(relief_ratio),
                True,
                True,   # Merge
                False,  # UseFeatScope
                True,   # UseAutoSelect
            )
            if feat is not None:
                print(f"[sheet-metal] Created via InsertSheetMetalBaseFlange2(end_cond={end_cond}, dir={dir_to_use})")
                return feat
            attempt_errors.append(f"BaseFlange2(ec={end_cond},dir={dir_to_use}) returned None")
        except Exception as exc:
            attempt_errors.append(f"BaseFlange2(ec={end_cond},dir={dir_to_use}): {type(exc).__name__}: {exc}")
    if attempt_errors:
        print("[sheet-metal] All attempts failed:", " | ".join(attempt_errors))
    return None


def create_sheet_metal_base_flange(
    model,
    *,
    plane: str = "front",
    profile: dict[str, Any],
    thickness_mm: float,
    bend_radius_mm: float | None = None,
    k_factor: float = 0.42,
    relief_ratio: float = 0.5,
    reverse_thickness: bool = False,
):
    """Create a native SolidWorks Sheet-Metal Base Flange from a closed flat profile."""
    from core import api_functions as api

    t_m = float(thickness_mm) / 1000.0
    r_m = float(bend_radius_mm if bend_radius_mm is not None else thickness_mm) / 1000.0
    api.sketch_profile_only(model, plane, profile)
    sk_name = api.last_sketch_name(model)
    feat = _insert_base_flange_from_selected_sketch(
        model,
        sk_name=sk_name,
        t_m=t_m,
        r_m=r_m,
        w_m=0.0,
        k_factor=k_factor,
        relief_ratio=relief_ratio,
        reverse_thickness=reverse_thickness,
    )
    if feat is None:
        raise RuntimeError(f"InsertSheetMetalBaseFlange2 失败 (t={thickness_mm} mm, R={bend_radius_mm})")
    return feat


def create_sheet_metal_open_profile_flange(
    model,
    *,
    plane: str = "front",
    points_mm: list[list[float]],
    width_mm: float,
    thickness_mm: float,
    bend_radius_mm: float | None = None,
    k_factor: float = 0.42,
    relief_ratio: float = 0.5,
):
    """Create a native bent Sheet-Metal Base Flange from an open polyline (e.g., L/U/Z bracket).

    Draws the open cross-section polyline on `plane` with `AddToDB=False` so SolidWorks
    automatically merges coincident bend corner endpoints into a single connected chain,
    then extrudes it by `width_mm` as a true SolidWorks Sheet-Metal Base Flange!
    """
    from bridge.sw_session import cast
    from core import api_functions as api

    if len(points_mm) < 2:
        raise ValueError("折弯开放截面至少需要 2 个点")
    t_m = float(thickness_mm) / 1000.0
    r_m = float(bend_radius_mm if bend_radius_mm is not None else thickness_mm) / 1000.0
    w_m = float(width_mm) / 1000.0

    api.select_plane(model, plane)
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    # Crucial: AddToDB=False ensures SolidWorks automatically merges shared endpoints
    # between consecutive CreateLine segments into ONE continuous open bend contour!
    prev_add_to_db = None
    try:
        prev_add_to_db = sk.AddToDB
        sk.AddToDB = False
    except Exception:
        pass
    try:
        for p1, p2 in zip(points_mm[:-1], points_mm[1:]):
            seg = sk.CreateLine(float(p1[0]) / 1000.0, float(p1[1]) / 1000.0, 0.0,
                                float(p2[0]) / 1000.0, float(p2[1]) / 1000.0, 0.0)
            if seg is None:
                raise RuntimeError(f"钣金折弯草图线段绘制失败: {p1} -> {p2}")
    finally:
        if prev_add_to_db is not None:
            try:
                sk.AddToDB = prev_add_to_db
            except Exception:
                pass
    sk.InsertSketch(True)
    sk_name = api.last_sketch_name(model)
    feat = _insert_base_flange_from_selected_sketch(
        model,
        sk_name=sk_name,
        t_m=t_m,
        r_m=r_m,
        w_m=w_m,
        k_factor=k_factor,
        relief_ratio=relief_ratio,
        reverse_thickness=False,
    )
    if feat is None:
        raise RuntimeError(f"开放轮廓钣金折弯基体法兰失败 (t={thickness_mm}, w={width_mm}, R={bend_radius_mm})")
    return feat


def _ascii_temp_dir() -> Path:
    for cand in (Path("C:/Users/Public/Documents"), Path("C:/Windows/Temp")):
        if cand.is_dir():
            return cand
    return Path(tempfile.gettempdir())


def export_sheet_metal_flat_dxf(model, part_sldprt_path: Path, dxf_out_path: Path) -> dict[str, Any]:
    """Export 1:1 flat-pattern laser-cutting DXF (with bend lines) via IPartDoc.ExportToDWG2.

    Uses a pure-ASCII temp relay path + proper win32com VARIANT marshaling so SolidWorks
    never fails on Chinese user directories or empty COM array params.
    """
    import pythoncom
    import win32com.client
    from bridge.sw_session import cast

    dxf_target = Path(dxf_out_path).resolve()
    dxf_target.parent.mkdir(parents=True, exist_ok=True)
    part_p = Path(part_sldprt_path).resolve()
    tmp_dir = _ascii_temp_dir()
    tmp_dxf = tmp_dir / f"aimr_flat_{uuid4().hex}.dxf"
    part = cast(model, "IPartDoc")

    # SheetMetalOptions bitmask:
    #   bit 0 (1) = export geometry
    #   bit 1 (2) = include hidden edges (0)
    #   bit 2 (4) = include bend lines (4)
    #   bit 3 (8) = include sketches (0)
    #   => 1 + 4 = 5 (geometry + bend lines!)
    options_mask = 5
    ok = False
    err = None
    try:
        model_name = str(model.GetPathName() or part_p)
        align_var = win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [0.0] * 12)
        views_var = win32com.client.VARIANT(pythoncom.VT_EMPTY, None)
        # Action = 1 (swExportToDWG_ExportSheetMetal)
        res = part.ExportToDWG2(
            str(tmp_dxf), model_name, 1, True, align_var, False, False, options_mask, views_var
        )
        ok = bool(res) and tmp_dxf.is_file() and tmp_dxf.stat().st_size > 0
        if ok:
            if dxf_target.exists():
                dxf_target.unlink()
            shutil.move(str(tmp_dxf), str(dxf_target))
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"
    finally:
        if tmp_dxf.exists():
            try:
                tmp_dxf.unlink()
            except OSError:
                pass
    return {
        "ok": bool(ok and dxf_target.is_file() and dxf_target.stat().st_size > 0),
        "dxf_path": str(dxf_target) if dxf_target.is_file() else None,
        "bytes": dxf_target.stat().st_size if dxf_target.is_file() else 0,
        "options_mask": options_mask,
        "error": err,
    }


def export_step_unicode_safe(model, step_out_path: Path) -> bool:
    """Export STEP AP214/AP242 via pure-ASCII temp relay so non-ASCII folders never fail."""
    target = Path(step_out_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_step = _ascii_temp_dir() / f"aimr_step_{uuid4().hex}.step"
    try:
        res = model.SaveAs4(str(tmp_step), 0, 1, 0, 0)
        ok = bool(res[0]) if isinstance(res, (tuple, list)) else bool(res)
        if ok and tmp_step.is_file() and tmp_step.stat().st_size > 0:
            if target.exists():
                target.unlink()
            shutil.move(str(tmp_step), str(target))
            return True
    except Exception:
        pass
    finally:
        if tmp_step.exists():
            try:
                tmp_step.unlink()
            except OSError:
                pass
    return False


def get_mfg_primitives_catalog() -> dict[str, Any]:
    """Return full v3.7.0 manufacturing primitives reference catalog (zero-COM)."""
    db_path, lang = discover_sw_material_db()
    return {
        "engine_version": "3.7.0",
        "installed_sw_material_db": str(db_path) if db_path else None,
        "installed_sw_material_lang": lang,
        "materials": {k: resolve_sw_material(k) for k in SW_MATERIAL_MAP},
        "gb_metric_holes": GB_METRIC_HOLE_CATALOG,
        "gb6403_5_undercuts": [
            {"d_range_mm": [lo, hi], "width_b_mm": b, "depth_t_mm": t, "radius_r_mm": r}
            for lo, hi, b, t, r in _GB6403_5_UNDERCUTS
        ],
        "standard_sheet_thicknesses_mm": list(STANDARD_SHEET_THICKNESSES_MM),
    }
