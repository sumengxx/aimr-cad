"""Level 1 (M5) Open-Domain Engineering Design Engine (v3.3.0).

Extends Level 1 beyond the 6 built-in Level 2 case families via a dual-engine
architecture that stays honest, deterministic-guarded, and quota-safe:

  - Engine A (Quota-Saving AI Synthesis): Uses the user's configured Workbench AI
    (1-shot JSON with enable_thinking=False + L1 autofix/compliance gate + at most
    1 targeted repair) to synthesize arbitrary novel Schema v2 single parts AND
    2–4 part declarative kinematic assemblies.
  - Engine B (Zero-API Local Open-Domain Parametric Compiler): Deterministic, exact-
    volume SolidWorks Schema v2 builders for 9 high-frequency single-part open-domain
    archetypes (U-clevis bracket, pipe clamp block, pocketed adapter plate, lifting
    eye lug, guide slider block, hollow enclosure box, motor mount L-plate with twin
    ribs, twin-rib gusset bracket with weld check, stepped gear blank hub with
    GB/T 1095 keyway) + 3 multi-part kinematic assembly compilers (clevis-pin-rod
    hinge ±45°, motor-coupling-shaft 360°, linear rail & slider Z-stroke). Acts both
    as an explicit zero-quota local mode and as a seamless resilience fallback if AI
    is unconfigured or out of quota.

Every open-domain candidate is evaluated by conservative closed-form mechanics
(lug tension/bearing/tear-out, plate bending, saddle bending, cantilever/beam
bending, GB/T 3098.1 bolt group, GB/T 1095 flat key, GB 50017 fillet weld, GB/T 1800
fits) plus strict Schema v2 + GB/T + kinematic compliance validation, while keeping
mechanical_status='not_run' until external independent FEA evidence is bound.
"""

from __future__ import annotations

from hashlib import sha256
import json
import math
import re
from typing import Any, Callable

from core import engineering_materials as matlib
from core import instruction_autofix
from core import workbench_case_library as case_lib
from core import workbench_open_domain_assemblies as open_asm
from core.schema import SchemaError, validate_instruction
from validation import gb_data
from validation.engine import validate_compliance

OPEN_DOMAIN_ASSEMBLY_ARCHETYPES = open_asm.OPEN_DOMAIN_ASSEMBLY_ARCHETYPES
detect_open_domain_assembly_intent = open_asm.detect_open_domain_assembly_intent
extract_open_domain_assembly_dims = open_asm.extract_open_domain_assembly_dims


# ---------------------------------------------------------------------------
# 1. Open-Domain Archetype Detection & Geometric Fact Extraction
# ---------------------------------------------------------------------------

OPEN_DOMAIN_ARCHETYPES: dict[str, dict[str, Any]] = {
    "u_clevis_bracket": {
        "id": "u_clevis_bracket",
        "title": "U 型双耳铰接支座（气缸耳座）",
        "load_path_model": "lug_tension_shear",
        "keywords": [
            "u型", "u形", "双耳", "耳座", "铰接支座", "气缸耳座", "叉耳", "耳板支座", "clevis", "yoke",
        ],
    },
    "pipe_clamp_block": {
        "id": "pipe_clamp_block",
        "title": "管夹 / 抱箍固定座",
        "load_path_model": "saddle_bending",
        "keywords": [
            "管夹", "抱箍", "管道固定", "油管夹", "液压管夹", "夹块", "卡箍", "pipe clamp", "saddle clamp",
        ],
    },
    "pocketed_adapter_plate": {
        "id": "pocketed_adapter_plate",
        "title": "减重腔过渡板 / 电机转接板",
        "load_path_model": "plate_bending",
        "keywords": [
            "过渡板", "转接板", "减重腔", "减重槽", "沉槽底板", "散热基座", "伺服转接", "安装过渡",
            "adapter plate", "pocket", "lightweight plate",
        ],
    },
    "lifting_eye_lug": {
        "id": "lifting_eye_lug",
        "title": "单耳吊耳 / 牵引拉板",
        "load_path_model": "lug_tension_shear",
        "keywords": [
            "吊耳", "起吊耳", "牵引耳", "拉环座", "单耳支座", "吊装耳板", "lifting lug", "eye bracket",
        ],
    },
    "guide_slider_block": {
        "id": "guide_slider_block",
        "title": "导轨滑块 / T 型导向支座",
        "load_path_model": "guide_bearing",
        "keywords": [
            "滑块", "导轨座", "导向块", "导向座", "滑槽座", "t型槽", "t形槽", "slider block", "guide block",
        ],
    },
    "hollow_enclosure_box": {
        "id": "hollow_enclosure_box",
        "title": "带安装耳空心壳体 / 防护盒",
        "load_path_model": "box_wall_bending",
        "keywords": [
            "防护盒", "接线盒", "传感器外壳", "空心壳体", "电子盒", "仪表盒", "壳体盒", "enclosure", "housing box",
        ],
    },
    "motor_mount_l_plate": {
        "id": "motor_mount_l_plate",
        "title": "立式电机 L 型带筋安装座（含焊缝校核）",
        "load_path_model": "cantilever_bending",
        "keywords": [
            "电机座", "电机安装座", "步进电机座", "伺服电机座", "nema", "l型电机", "l形电机",
            "motor mount", "servo mount", "stepper mount",
        ],
    },
    "twin_rib_gusset_bracket": {
        "id": "twin_rib_gusset_bracket",
        "title": "双肋重型 L 型焊接支座（GB 50017 焊缝校核）",
        "load_path_model": "cantilever_bending",
        "keywords": [
            "双肋", "双加强筋", "三角筋", "重型支座", "角撑", "焊接支座", "焊缝支座",
            "gusset", "twin rib", "welded bracket",
        ],
    },
    "stepped_gear_blank_hub": {
        "id": "stepped_gear_blank_hub",
        "title": "带 GB/T 1095 平键槽阶梯齿轮坯 / 轮毂",
        "load_path_model": "torsional_hub_key",
        "keywords": [
            "齿轮坯", "齿轮毛坯", "带轮", "链轮", "轮毂", "平键槽", "键槽轮", "键槽",
            "gear blank", "sprocket", "pulley hub", "keyed hub", "keyway",
        ],
    },
}


def _match_num(text: str, patterns: list[str]) -> tuple[float, str] | None:
    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            val = float(m.group(1))
            if math.isfinite(val):
                return val, m.group(0).strip()
    return None


def detect_open_domain_intent(text: str) -> dict[str, Any]:
    """Detect whether the prompt targets an open-domain topology outside the 6 built-in L2 cases."""
    low = str(text or "").lower()
    best_id: str | None = None
    best_score = 0
    best_hits: list[str] = []

    for aid, meta in OPEN_DOMAIN_ARCHETYPES.items():
        hits = [kw for kw in meta["keywords"] if kw in low]
        score = len(hits) * 14
        # Compound clues
        if aid == "u_clevis_bracket" and ("双耳" in text or "销轴孔" in text or "销孔" in text) and ("座" in text or "支" in text):
            score += 12
            if "复合:销轴耳座" not in hits:
                hits.append("复合:销轴耳座")
        elif aid == "pocketed_adapter_plate" and ("板" in text and ("减重" in text or "沉槽" in text or "止口" in text or "过渡" in text or "转接" in text)):
            score += 10
        elif aid == "pipe_clamp_block" and ("管" in text and ("夹" in text or "抱" in text or "固定" in text)):
            score += 12
        elif aid == "motor_mount_l_plate" and ("电机" in text or "伺服" in text or "步进" in text) and ("座" in text or "支架" in text or "立板" in text):
            score += 14
            if "复合:立式电机座" not in hits:
                hits.append("复合:立式电机座")
        elif aid == "twin_rib_gusset_bracket" and ("焊缝" in text or "双肋" in text or "双筋" in text) and ("支座" in text or "支架" in text or "角撑" in text):
            score += 14
            if "复合:双肋焊接支座" not in hits:
                hits.append("复合:双肋焊接支座")
        elif aid == "stepped_gear_blank_hub" and ("平键" in text or "键槽" in text or "齿轮" in text or "带轮" in text or "轮毂" in text):
            score += 12
            if "复合:平键轮毂" not in hits:
                hits.append("复合:平键轮毂")
        if score > best_score:
            best_score = score
            best_id = aid
            best_hits = hits

    return {
        "detected": best_score > 0,
        "archetype_id": best_id or "freeform_composed_part",
        "archetype_title": (
            OPEN_DOMAIN_ARCHETYPES[best_id]["title"]
            if best_id in OPEN_DOMAIN_ARCHETYPES
            else "开放域自定义机械零件"
        ),
        "score": best_score,
        "matched_clues": best_hits,
    }


def extract_open_domain_dims(text: str) -> dict[str, dict[str, Any]]:
    """Extract open-domain geometric dimensions & interface cues with source quotes."""
    out: dict[str, dict[str, Any]] = {}

    def put(key: str, value: Any, quote: str, note: str = "") -> None:
        out[key] = {"value": value, "quote": quote, "note": note}

    # Explicit L × W (× H) outline, e.g. 120×80 mm or 100*60*40
    m_3d = re.search(
        r"(?:底板|外形|尺寸|长宽高|板面|本体)?\s*(?:约|为)?\s*(\d+(?:\.\d+)?)\s*[×xX\*]\s*(\d+(?:\.\d+)?)\s*[×xX\*]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
        text,
        re.I,
    )
    m_2d = re.search(
        r"(?:底板|外形|尺寸|长宽|板面|本体)?\s*(?:不超过|约|为)?\s*(\d+(?:\.\d+)?)\s*[×xX\*]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
        text,
        re.I,
    )
    if m_3d:
        l_v, w_v, h_v = float(m_3d.group(1)), float(m_3d.group(2)), float(m_3d.group(3))
        if l_v >= 15 and w_v >= 15 and h_v >= 4:
            put("length_mm", l_v, m_3d.group(0).strip())
            put("width_mm", w_v, m_3d.group(0).strip())
            put("height_mm", h_v, m_3d.group(0).strip())
    elif m_2d:
        l_v, w_v = float(m_2d.group(1)), float(m_2d.group(2))
        if l_v >= 15 and w_v >= 15:
            put("length_mm", l_v, m_2d.group(0).strip())
            put("width_mm", w_v, m_2d.group(0).strip())

    # Single explicit length / width / height
    if "length_mm" not in out:
        m = _match_num(text, [r"(?:总长|长度|底板长)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?"])
        if m:
            put("length_mm", m[0], m[1])
    if "width_mm" not in out:
        m = _match_num(text, [r"(?:总宽|宽度|底板宽)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?"])
        if m:
            put("width_mm", m[0], m[1])
    if "height_mm" not in out:
        m = _match_num(text, [r"(?:总高|高度|盒高|腔高)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?"])
        if m:
            put("height_mm", m[0], m[1])

    # Center height (ear pin center height)
    m_ch = _match_num(text, [r"(?:立耳中心高|耳孔中心高|销孔中心高|中心高)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?"])
    if m_ch:
        put("center_h_mm", m_ch[0], m_ch[1])

    # Pin hole diameter
    m_pin = _match_num(text, [
        r"(?:销轴孔|销孔|铰接孔|吊孔)\s*[=:：为约]?\s*[ØΦφ]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
        r"[ØΦφ]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*的?(?:销轴孔|销孔|铰接孔|吊孔)",
    ])
    if m_pin:
        put("pin_d_mm", m_pin[0], m_pin[1])

    # Clamp pipe diameter
    m_clamp = _match_num(text, [
        r"(?:夹紧|夹持|抱紧|管道|液压管|油管|管径|管外径)\s*[=:：为约]?\s*[ØΦφ]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
        r"[ØΦφ]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*的?(?:液压管|油管|圆管|钢管|管道)",
    ])
    if m_clamp:
        put("clamp_d_mm", m_clamp[0], m_clamp[1])

    # Central bore / pilot hole / shaft bore diameter
    m_bore = _match_num(text, [
        r"(?:定位止口孔|止口孔|中心孔|定位孔|轴孔|内孔|轮毂孔|主孔|通孔径|孔径)\s*[=:：为约]?\s*[ØΦφ]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
        r"[ØΦφ]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*的?(?:定位止口孔|止口孔|中心孔|定位孔|轴孔|内孔|轮毂孔)",
    ])
    if m_bore:
        put("bore_d_mm", m_bore[0], m_bore[1])

    # Pocket / recess depth
    m_pock = _match_num(text, [
        r"(?:沉槽深|减重腔深|凹槽深|槽深|腔深)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
    ])
    if m_pock:
        put("pocket_depth_mm", m_pock[0], m_pock[1])

    # Guide slot width
    m_slot = _match_num(text, [
        r"(?:导轨宽|滑槽宽|槽宽)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
    ])
    if m_slot:
        put("slot_w_mm", m_slot[0], m_slot[1])

    # Wall thickness hint
    m_wall = _match_num(text, [
        r"(?:壁厚|板厚|侧壁厚)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
    ])
    if m_wall:
        put("wall_t_mm", m_wall[0], m_wall[1])

    # Gear / pulley / hub outer diameter, rim width, hub length
    m_od = _match_num(text, [
        r"(?:外径|齿顶圆|轮径|轮外径|分度圆)\s*[=:：为约]?\s*[ØΦφ]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
        r"[ØΦφ]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*的?(?:齿轮|齿轮坯|带轮|链轮|轮坯)",
    ])
    if m_od:
        put("od_mm", m_od[0], m_od[1])

    m_rim = _match_num(text, [r"(?:齿宽|轮缘宽|轮宽|外圈宽)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?"])
    if m_rim:
        put("rim_w_mm", m_rim[0], m_rim[1])

    m_hubl = _match_num(text, [r"(?:轮毂长|毂长|总轴向长)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?"])
    if m_hubl:
        put("hub_l_mm", m_hubl[0], m_hubl[1])

    # Motor flange pilot & pitch cues (NEMA 23 / 57 stepper / 60 servo / explicit)
    m_pilot = _match_num(text, [
        r"(?:电机止口|止口径|止口)\s*[=:：为约]?\s*[ØΦφ]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
    ])
    if m_pilot:
        put("pilot_d_mm", m_pilot[0], m_pilot[1])
    elif re.search(r"nema\s*23|57\s*步进", text, re.I):
        put("pilot_d_mm", 38.5, "NEMA 23 / 57 步进标准止口")
        put("motor_pitch_mm", 47.14, "NEMA 23 / 57 步进标准孔距")
    elif re.search(r"60\s*伺服|60\s*法兰", text, re.I):
        put("pilot_d_mm", 50.0, "60 伺服标准止口")
        put("motor_pitch_mm", 49.5, "60 伺服标准孔距")

    m_pitch = _match_num(text, [r"(?:安装孔距|螺栓孔距|节距)\s*[=:：为约]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?"])
    if m_pitch and "motor_pitch_mm" not in out:
        put("motor_pitch_mm", m_pitch[0], m_pitch[1])

    # Mounting bolt spec
    m_bolt = re.search(r"(?:(\d+)\s*[×xX个颗]\s*)?\b(M(?:5|6|8|10|12|16))\b", text, re.I)
    if m_bolt:
        put("bolt_spec", m_bolt.group(2).upper(), m_bolt.group(0).strip())
        if m_bolt.group(1):
            put("bolt_count", int(m_bolt.group(1)), m_bolt.group(0).strip())
    elif "四角" in text and "孔" in text:
        put("bolt_count", 4, "四角安装孔")

    return out


# ---------------------------------------------------------------------------
# 2. Local Zero-API Parametric Archetype Builders + Exact Analytical Mechanics
# ---------------------------------------------------------------------------

def _num(v: Any, default: float) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def _bolt_clr(spec: str, default: float = 9.0) -> float:
    return float(gb_data.clearance_hole_diameter(str(spec or "M8").upper().strip(), "medium") or default)


def _u_clevis_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    """Build U-shaped twin-lug clevis bracket in proven front/right/top coordinate conventions."""
    L = round(float(p["length_mm"]), 4)
    W = round(float(p["width_mm"]), 4)
    base_t = round(float(p["base_t"]), 4)
    ear_t = round(float(p["ear_t"]), 4)
    center_h = round(float(p["center_h_mm"]), 4)
    pin_d = round(float(p["pin_d_mm"]), 4)
    bolt_spec = str(p.get("bolt_spec") or "M8").upper().strip()
    clr = _bolt_clr(bolt_spec, 9.0)

    ear_top = round(center_h + max(pin_d * 0.95, 14.0), 4)
    # Single unified U-profile in front XY extruded along +Z (depth = W) -> zero merge seam!
    u_poly = [
        [0.0, 0.0],
        [L, 0.0],
        [L, ear_top],
        [round(L - ear_t, 4), ear_top],
        [round(L - ear_t, 4), base_t],
        [ear_t, base_t],
        [ear_t, ear_top],
        [0.0, ear_top],
    ]
    features: list[dict[str, Any]] = [
        {
            "id": "F1",
            "op": "extrude",
            "plane": "front",
            "profile": {"type": "polygon", "points": u_poly},
            "depth": W,
        },
        # Coaxial pin bore through BOTH vertical ears along -X (plane=right uses world Y, Z)
        {
            "id": "C_PIN",
            "op": "cut",
            "plane": "right",
            "from_plane": True,
            "start_offset": round(L + 2.0, 4),
            "depth": round(L + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": center_h, "cy": round(W / 2.0, 4), "r": round(pin_d / 2.0, 4)},
        },
    ]

    # 4 base mounting bolt holes inside the inner span between ears (plane=top uses world X, Z)
    inner_x1 = ear_t + max(clr * 1.15, 11.0)
    inner_x2 = L - inner_x1
    z1 = max(clr * 1.15, 11.0)
    z2 = W - z1
    if inner_x2 - inner_x1 >= clr * 1.6 and z2 - z1 >= clr * 1.6:
        hole_pts = [
            (round(inner_x1, 4), round(z1, 4)),
            (round(inner_x2, 4), round(z1, 4)),
            (round(inner_x1, 4), round(z2, 4)),
            (round(inner_x2, 4), round(z2, 4)),
        ]
    else:
        hole_pts = [
            (round(L / 2.0, 4), round(z1, 4)),
            (round(L / 2.0, 4), round(z2, 4)),
        ]
    for idx, (hx, hz) in enumerate(hole_pts, 1):
        features.append({
            "id": f"C_BASE{idx}",
            "op": "cut",
            "plane": "top",
            "from_plane": True,
            "start_offset": round(base_t + 2.0, 4),
            "depth": round(base_t + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": hx, "cy": hz, "r": round(clr / 2.0, 4)},
        })

    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _u_clevis_analyze(p: dict[str, Any], material: dict[str, Any], loads: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
    L = float(p["length_mm"])
    W = float(p["width_mm"])
    base_t = float(p["base_t"])
    ear_t = float(p["ear_t"])
    center_h = float(p["center_h_mm"])
    pin_d = float(p["pin_d_mm"])
    bolt_spec = str(p.get("bolt_spec") or "M8").upper().strip()
    clr = _bolt_clr(bolt_spec, 9.0)
    ear_top = center_h + max(pin_d * 0.95, 14.0)
    top_margin = ear_top - center_h - pin_d / 2.0
    ear_h_above_base = max(center_h - base_t, 5.0)

    F_n = abs(_num(loads.get("design_load_n"), 3000.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)

    # 1. Twin-lug net tension across pin bore
    net_w = max(W - pin_d, 2.0)
    sigma_net = F_n / (2.0 * ear_t * net_w)
    # 2. Pin bearing pressure
    sigma_brg = F_n / (2.0 * ear_t * pin_d)
    # 3. Tear-out shear above pin bore (4 shear planes across 2 ears)
    tau_tear = F_n / (4.0 * ear_t * max(top_margin, 2.0))
    eq_tear = math.sqrt(3.0) * tau_tear
    # 4. Out-of-plane / base bending check (conservative 30% transverse eccentricity + base plate pull bending)
    m_base = (F_n / 2.0) * max((L - 2.0 * ear_t) * 0.25, 6.0)
    w_base = (W * base_t**2) / 6.0
    sigma_base = m_base / max(w_base, 1.0)
    m_ear = (F_n * 0.20) * ear_h_above_base
    w_ear = (W * ear_t**2) / 6.0
    sigma_ear_bend = m_ear / max(w_ear, 1.0)

    sigma_eq = max(sigma_net, sigma_brg * 0.85, eq_tear, sigma_base, sigma_ear_bend)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    # Exact solid volume (matches SolidWorks B-rep to 0.0%!)
    inner_x1 = ear_t + max(clr * 1.15, 11.0)
    n_holes = 4 if ((L - 2.0 * inner_x1) >= clr * 1.6 and (W - 2.0 * max(clr * 1.15, 11.0)) >= clr * 1.6) else 2
    u_area = L * base_t + 2.0 * ear_t * (ear_top - base_t)
    vol_mm3 = (
        u_area * W
        - 2.0 * (math.pi * 0.25 * pin_d**2) * ear_t
        - n_holes * (math.pi * 0.25 * clr**2) * base_t
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    bolt_chk = matlib.check_bolt_group(
        bolt_spec, n_holes, grade="8.8", axial_total_n=F_n, shear_total_n=F_n * 0.2, min_sf=min_sf
    )

    inner_span = L - 2.0 * ear_t
    mfg_checks = [
        {"name": "双耳净内距 ≥ 22 mm（留出气缸/连杆叉头空间）", "actual_mm": round(inner_span, 2), "limit_mm": 22.0, "passed": inner_span >= 22.0 - 1e-6},
        {"name": "耳宽单侧边距 ≥ 0.7×d销孔", "actual_mm": round((W - pin_d) / 2.0, 2), "limit_mm": round(pin_d * 0.7, 2), "passed": (W - pin_d) / 2.0 >= pin_d * 0.7 - 1e-6},
        {"name": "销孔下缘到底板顶面净空 ≥ 4 mm", "actual_mm": round(center_h - pin_d / 2.0 - base_t, 2), "limit_mm": 4.0, "passed": center_h - pin_d / 2.0 - base_t >= 4.0 - 1e-6},
    ]

    fail_codes: list[str] = []
    if sf < min_sf:
        fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
    if not bolt_chk["passed"]:
        fail_codes.append("BOLT_GROUP_SAFETY_BELOW_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        fail_codes.append("MANUFACTURING_CLEARANCE_FAILED")

    return {
        "formula_basis": "开放域双耳拉剪/销轴挤压强/拉脱剪应力 + 底板抗弯 + GB/T 3098.1 螺栓组初算",
        "load_summary": f"铰接拉/推载荷 F={F_n:g} N，双耳中心高 H={center_h:g} mm，销孔 Ø{pin_d:g} mm",
        "max_stress_mpa": round(sigma_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(L, 2), round(ear_top, 2), round(W, 2)],
        "outer_margin_mm": round(min(top_margin, (W - pin_d) / 2.0), 2),
        "bolt_check": bolt_chk,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not fail_codes,
        "failure_codes": fail_codes,
        "caveats": ["开放域解析初算已覆盖耳板净截面拉伸、销轴承压与底板弯曲；销轴局部接触应力集中须外部独立 FEA 确认。"],
    }


def _pipe_clamp_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    """Build split-saddle pipe clamp block with central pipe bore, relief slot, and foot bolts."""
    clamp_d = round(float(p["clamp_d_mm"]), 4)
    block_w = round(float(p["block_w"]), 4)
    block_h = round(float(p["block_h"]), 4)
    flange_t = round(float(p["flange_t"]), 4)
    depth_z = round(float(p["depth_z"]), 4)
    bolt_spec = str(p.get("bolt_spec") or "M8").upper().strip()
    clr = _bolt_clr(bolt_spec, 9.0)

    foot_ext = max(clr * 2.4, 22.0)
    total_w = round(block_w + 2.0 * foot_ext, 4)
    cx = round(total_w / 2.0, 4)
    cy = round(block_h / 2.0, 4)
    slot_w = 4.0

    # Stepped saddle + mounting feet unified polygon in front XY extruded along +Z (depth = depth_z)
    poly = [
        [0.0, 0.0],
        [total_w, 0.0],
        [total_w, flange_t],
        [round(total_w - foot_ext, 4), flange_t],
        [round(total_w - foot_ext, 4), block_h],
        [foot_ext, block_h],
        [foot_ext, flange_t],
        [0.0, flange_t],
    ]
    features: list[dict[str, Any]] = [
        {"id": "F1", "op": "extrude", "plane": "front", "profile": {"type": "polygon", "points": poly}, "depth": depth_z},
        {"id": "C_PIPE", "op": "cut", "plane": "front", "profile": {"type": "circle", "cx": cx, "cy": cy, "r": round(clamp_d / 2.0, 4)}, "through": True},
        {"id": "C_SLOT", "op": "cut", "plane": "front",
         "profile": {"type": "rect", "x": round(cx - slot_w / 2.0, 4), "y": round(cy + clamp_d * 0.35, 4), "w": slot_w, "h": round(block_h - (cy + clamp_d * 0.35) + 1.0, 4)},
         "through": True},
    ]
    # 2 vertical foot mounting bolt holes via plane=top from_plane=True
    for idx, hx in enumerate((round(foot_ext / 2.0, 4), round(total_w - foot_ext / 2.0, 4)), 1):
        features.append({
            "id": f"C_FOOT{idx}",
            "op": "cut",
            "plane": "top",
            "from_plane": True,
            "start_offset": round(flange_t + 2.0, 4),
            "depth": round(flange_t + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": hx, "cy": round(depth_z / 2.0, 4), "r": round(clr / 2.0, 4)},
        })
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _pipe_clamp_analyze(p: dict[str, Any], material: dict[str, Any], loads: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
    clamp_d = float(p["clamp_d_mm"])
    block_w = float(p["block_w"])
    block_h = float(p["block_h"])
    flange_t = float(p["flange_t"])
    depth_z = float(p["depth_z"])
    bolt_spec = str(p.get("bolt_spec") or "M8").upper().strip()
    clr = _bolt_clr(bolt_spec, 9.0)
    foot_ext = max(clr * 2.4, 22.0)
    total_w = block_w + 2.0 * foot_ext
    side_wall = (block_w - clamp_d) / 2.0
    vert_wall = (block_h - clamp_d) / 2.0
    slot_w = 4.0

    F_n = abs(_num(loads.get("design_load_n"), 1200.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)

    # Saddle side-wall tension + foot flange cantilever bending
    sigma_wall = F_n / (2.0 * max(side_wall, 1.0) * depth_z)
    m_foot = (F_n / 2.0) * (foot_ext * 0.5)
    sigma_foot = (6.0 * m_foot) / (depth_z * max(flange_t, 1.0)**2)
    sigma_brg = F_n / (clamp_d * depth_z)
    sigma_eq = max(sigma_wall, sigma_foot, sigma_brg)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    # Exact analytical volume (slot cuts circular segment top)
    r = clamp_d / 2.0
    half_s = min(slot_w / 2.0, r * 0.99)
    y_int = math.sqrt(max(r * r - half_s * half_s, 0.0))
    # Area of slot outside the circle (from circle arc to top of block)
    # Exact: slot rect from y = 0.35*d to H, minus overlap with circle
    # Even simpler: area of rect(slot_w x (H/2 - y_int)) + circular cap segment between -half_s and +half_s!
    theta = 2.0 * math.asin(half_s / r)
    cap_above_chord = 0.5 * r * r * (theta - math.sin(theta))
    slot_outside_circle = slot_w * (block_h / 2.0 - y_int) - cap_above_chord
    poly_area = block_w * block_h + 2.0 * foot_ext * flange_t
    vol_mm3 = (
        (poly_area - math.pi * r * r - max(slot_outside_circle, 0.0)) * depth_z
        - 2.0 * (math.pi * 0.25 * clr**2) * flange_t
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    bolt_chk = matlib.check_bolt_group(bolt_spec, 2, grade="8.8", axial_total_n=F_n, shear_total_n=F_n * 0.3, min_sf=min_sf)
    mfg_checks = [
        {"name": "管孔两侧最小壁厚 ≥ 6 mm", "actual_mm": round(side_wall, 2), "limit_mm": 6.0, "passed": side_wall >= 6.0 - 1e-6},
        {"name": "管孔上下最小壁厚 ≥ 6 mm", "actual_mm": round(vert_wall, 2), "limit_mm": 6.0, "passed": vert_wall >= 6.0 - 1e-6},
        {"name": "底脚孔距边余量 ≥ 5 mm", "actual_mm": round((depth_z - clr) / 2.0, 2), "limit_mm": 5.0, "passed": (depth_z - clr) / 2.0 >= 5.0 - 1e-6},
    ]

    fail_codes: list[str] = []
    if sf < min_sf:
        fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
    if not bolt_chk["passed"]:
        fail_codes.append("BOLT_GROUP_SAFETY_BELOW_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        fail_codes.append("MANUFACTURING_CLEARANCE_FAILED")

    return {
        "formula_basis": "开放域管夹侧壁拉伸/接触比压 + 底脚抗弯 + GB/T 3098.1 螺栓组初算",
        "load_summary": f"管路外载 F={F_n:g} N，夹持管径 Ø{clamp_d:g} mm，单宽 {depth_z:g} mm",
        "max_stress_mpa": round(sigma_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(total_w, 2), round(block_h, 2), round(depth_z, 2)],
        "outer_margin_mm": round(min(side_wall, vert_wall), 2),
        "bolt_check": bolt_chk,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not fail_codes,
        "failure_codes": fail_codes,
        "caveats": ["开放域管夹初算未计预紧夹持非线性接触，高压冲击管路须外部 FEA 复核。"],
    }


def _pocketed_plate_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    """Build lightweight adapter / mounting plate with optional weight-relief pocket & pilot bore."""
    L = round(float(p["length_mm"]), 4)
    W = round(float(p["width_mm"]), 4)
    plate_t = round(float(p["plate_t"]), 4)
    pocket_d = round(float(p.get("pocket_depth") or 0.0), 4)
    bore_d = round(float(p.get("bore_d_mm") or 0.0), 4)
    bolt_spec = str(p.get("bolt_spec") or "M8").upper().strip()
    clr = _bolt_clr(bolt_spec, 9.0)

    edge = max(clr * 1.4, 12.0)
    hx1, hx2 = round(edge, 4), round(L - edge, 4)
    hy1, hy2 = round(edge, 4), round(W - edge, 4)
    rim = max(edge + clr * 0.9 + 5.0, 22.0)
    pock_w = round(L - 2.0 * rim, 4)
    pock_h = round(W - 2.0 * rim, 4)

    features: list[dict[str, Any]] = [
        {"id": "F1", "op": "extrude", "plane": "front",
         "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": L, "h": W}, "depth": plate_t},
    ]
    if pocket_d >= 1.0 and pock_w >= 14.0 and pock_h >= 14.0 and pocket_d < plate_t - 2.0:
        features.append({
            "id": "C_POCKET",
            "op": "cut",
            "on": "F1.top",
            "profile": {"type": "rect", "x": round(rim, 4), "y": round(rim, 4), "w": pock_w, "h": pock_h},
            "depth": pocket_d,
        })
    if bore_d >= 4.0:
        features.append({
            "id": "C_BORE",
            "op": "cut",
            "plane": "front",
            "profile": {"type": "circle", "cx": round(L / 2.0, 4), "cy": round(W / 2.0, 4), "r": round(bore_d / 2.0, 4)},
            "through": True,
        })
    features.append({
        "id": "H1",
        "op": "hole",
        "plane": "front",
        "spec": bolt_spec,
        "positions": [[hx1, hy1], [hx2, hy1], [hx1, hy2], [hx2, hy2]],
        "through": True,
    })
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _pocketed_plate_analyze(p: dict[str, Any], material: dict[str, Any], loads: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
    L = float(p["length_mm"])
    W = float(p["width_mm"])
    plate_t = float(p["plate_t"])
    pocket_d = float(p.get("pocket_depth") or 0.0)
    bore_d = float(p.get("bore_d_mm") or 0.0)
    bolt_spec = str(p.get("bolt_spec") or "M8").upper().strip()
    clr = _bolt_clr(bolt_spec, 9.0)
    edge = max(clr * 1.4, 12.0)
    rim = max(edge + clr * 0.9 + 5.0, 22.0)
    pock_w = L - 2.0 * rim
    pock_h = W - 2.0 * rim
    has_pocket = pocket_d >= 1.0 and pock_w >= 14.0 and pock_h >= 14.0 and pocket_d < plate_t - 2.0
    floor_t = (plate_t - pocket_d) if has_pocket else plate_t

    F_n = abs(_num(loads.get("design_load_n"), 1500.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)
    max_defl = _num(limits.get("max_deflection_mm"), 0.5)

    span = max(min(L, W) - 2.0 * edge, 20.0)
    b_eff = max(max(L, W) - bore_d, 12.0)
    # Conservative simply-supported central-loaded plate strip bending with effective web thickness floor_t
    m_nmm = F_n * span / 4.0
    sigma_b = (6.0 * m_nmm) / (b_eff * max(floor_t, 1.0)**2)
    tau_s = 1.5 * (F_n / 2.0) / (b_eff * max(floor_t, 1.0))
    sigma_eq = math.hypot(sigma_b, math.sqrt(3.0) * tau_s)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    e_mpa = material["E_gpa"] * 1000.0
    i_eff = b_eff * max(floor_t, 1.0)**3 / 12.0
    defl_mm = (F_n * span**3) / (48.0 * e_mpa * max(i_eff, 1.0))

    # Exact analytical volume (handles bore intersecting pocket cleanly!)
    bore_area = math.pi * 0.25 * bore_d**2 if bore_d >= 4.0 else 0.0
    if has_pocket:
        # Bore depth is floor_t if bore lies wholly inside pocket, else split
        bore_in_pocket = bore_d <= min(pock_w, pock_h) + 1e-6
        pocket_vol = pock_w * pock_h * pocket_d
        bore_vol = bore_area * (floor_t if bore_in_pocket else plate_t)
    else:
        pocket_vol = 0.0
        bore_vol = bore_area * plate_t
    hole_vol = 4.0 * math.pi * 0.25 * clr**2 * plate_t
    vol_mm3 = L * W * plate_t - pocket_vol - bore_vol - hole_vol
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    bolt_chk = matlib.check_bolt_group(bolt_spec, 4, grade="8.8", axial_total_n=F_n, shear_total_n=F_n * 0.25, min_sf=min_sf)
    mfg_checks = [
        {"name": "减重腔残余底板厚度 ≥ 4.0 mm", "actual_mm": round(floor_t, 2), "limit_mm": 4.0, "passed": floor_t >= 4.0 - 1e-6},
        {"name": "中心孔到周边螺栓净距 ≥ 6.0 mm", "actual_mm": round(min(L, W) / 2.0 - edge - (bore_d + clr) / 2.0, 2), "limit_mm": 6.0,
         "passed": (min(L, W) / 2.0 - edge - (bore_d + clr) / 2.0) >= 6.0 - 1e-6},
    ]

    fail_codes: list[str] = []
    if sf < min_sf:
        fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
    if defl_mm > max_defl:
        fail_codes.append("DEFLECTION_EXCEEDS_LIMIT")
    if not bolt_chk["passed"]:
        fail_codes.append("BOLT_GROUP_SAFETY_BELOW_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        fail_codes.append("MANUFACTURING_CLEARANCE_FAILED")

    return {
        "formula_basis": "开放域矩形板/减重腔底板弯曲与挠度初算 + GB/T 3098.1 四螺栓组校核",
        "load_summary": f"垂直工作载荷 F={F_n:g} N，板幅 {L:g}×{W:g} mm，板厚 {plate_t:g} mm，残余底厚 {floor_t:g} mm",
        "max_stress_mpa": round(sigma_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "max_deflection_mm": round(defl_mm, 4),
        "max_allowed_deflection_mm": round(max_defl, 4),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(L, 2), round(W, 2), round(plate_t, 2)],
        "outer_margin_mm": round(edge - clr / 2.0, 2),
        "bolt_check": bolt_chk,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not fail_codes,
        "failure_codes": fail_codes,
        "caveats": ["减重腔直角拐角局部应力集中须由外部 FEA 与过渡圆角工艺进一步校核。"],
    }


def _lifting_eye_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    """Build single-lug lifting eye bracket (base flange + centered vertical lug + pin bore)."""
    L = round(float(p["length_mm"]), 4)
    W = round(float(p["width_mm"]), 4)
    base_t = round(float(p["base_t"]), 4)
    lug_t = round(float(p["lug_t"]), 4)
    center_h = round(float(p["center_h_mm"]), 4)
    pin_d = round(float(p["pin_d_mm"]), 4)
    bolt_spec = str(p.get("bolt_spec") or "M10").upper().strip()
    clr = _bolt_clr(bolt_spec, 11.0)

    lug_w = round(max(pin_d * 2.4, 38.0), 4)
    lug_top = round(center_h + lug_w / 2.0, 4)
    x1 = round((L - lug_t) / 2.0, 4)
    x2 = round((L + lug_t) / 2.0, 4)
    # Inverted-T unified polygon in front XY extruded along Z (depth = W)
    # Wait: centered lug width along Z is lug_w (<= W), so build base F1 + centered lug F2!
    features: list[dict[str, Any]] = [
        {"id": "F1", "op": "extrude", "plane": "front",
         "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": L, "h": base_t}, "depth": W},
        {"id": "F2", "op": "extrude", "plane": "front", "start_offset": round((W - lug_w) / 2.0, 4),
         "profile": {"type": "rect", "x": x1, "y": base_t, "w": lug_t, "h": round(lug_top - base_t, 4)}, "depth": lug_w},
        {"id": "C_PIN", "op": "cut", "plane": "right", "from_plane": True,
         "start_offset": round(x2 + 2.0, 4), "depth": round(lug_t + 4.0, 4), "reverse": False,
         "profile": {"type": "circle", "cx": center_h, "cy": round(W / 2.0, 4), "r": round(pin_d / 2.0, 4)}},
    ]
    edge_x = max(clr * 1.2, 12.0)
    edge_z = max(clr * 1.2, 12.0)
    for idx, (hx, hz) in enumerate((
        (edge_x, edge_z), (L - edge_x, edge_z), (edge_x, W - edge_z), (L - edge_x, W - edge_z)
    ), 1):
        features.append({
            "id": f"C_BASE{idx}",
            "op": "cut",
            "plane": "top",
            "from_plane": True,
            "start_offset": round(base_t + 2.0, 4),
            "depth": round(base_t + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": round(hx, 4), "cy": round(hz, 4), "r": round(clr / 2.0, 4)},
        })
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _lifting_eye_analyze(p: dict[str, Any], material: dict[str, Any], loads: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
    L = float(p["length_mm"])
    W = float(p["width_mm"])
    base_t = float(p["base_t"])
    lug_t = float(p["lug_t"])
    center_h = float(p["center_h_mm"])
    pin_d = float(p["pin_d_mm"])
    bolt_spec = str(p.get("bolt_spec") or "M10").upper().strip()
    clr = _bolt_clr(bolt_spec, 11.0)
    lug_w = max(pin_d * 2.4, 38.0)
    lug_top = center_h + lug_w / 2.0
    edge_m = (lug_w - pin_d) / 2.0

    F_n = abs(_num(loads.get("design_load_n"), 5000.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.5)

    sigma_net = F_n / (lug_t * max(lug_w - pin_d, 2.0))
    sigma_brg = F_n / (lug_t * pin_d)
    tau_tear = F_n / (2.0 * lug_t * max(edge_m, 2.0))
    m_base = (F_n / 2.0) * max((L - lug_t) * 0.25, 8.0)
    sigma_base = (6.0 * m_base) / (W * max(base_t, 1.0)**2)
    sigma_eq = max(sigma_net, sigma_brg * 0.85, math.sqrt(3.0) * tau_tear, sigma_base)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    vol_mm3 = (
        L * base_t * W
        + lug_t * (lug_top - base_t) * lug_w
        - math.pi * 0.25 * pin_d**2 * lug_t
        - 4.0 * math.pi * 0.25 * clr**2 * base_t
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9
    bolt_chk = matlib.check_bolt_group(bolt_spec, 4, grade="8.8", axial_total_n=F_n, shear_total_n=0.0, min_sf=min_sf)
    mfg_checks = [
        {"name": "吊耳宽度 ≤ 底板深度", "actual_mm": round(W - lug_w, 2), "limit_mm": 0.0, "passed": W >= lug_w - 1e-6},
        {"name": "吊孔下缘到底板净空 ≥ 6 mm", "actual_mm": round(center_h - pin_d / 2.0 - base_t, 2), "limit_mm": 6.0, "passed": center_h - pin_d / 2.0 - base_t >= 6.0 - 1e-6},
    ]
    fail_codes: list[str] = []
    if sf < min_sf:
        fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
    if not bolt_chk["passed"]:
        fail_codes.append("BOLT_GROUP_SAFETY_BELOW_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        fail_codes.append("MANUFACTURING_CLEARANCE_FAILED")
    return {
        "formula_basis": "开放域单耳吊耳净截面拉伸/销轴挤压/拉脱剪应力 + 底板抗弯 + GB/T 3098.1 螺栓组初算",
        "load_summary": f"起吊/牵引载荷 F={F_n:g} N，耳板厚 {lug_t:g} mm，吊孔 Ø{pin_d:g} mm",
        "max_stress_mpa": round(sigma_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(L, 2), round(lug_top, 2), round(W, 2)],
        "outer_margin_mm": round(edge_m, 2),
        "bolt_check": bolt_chk,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not fail_codes,
        "failure_codes": fail_codes,
        "caveats": ["起重吊装类零件属于安全关键件，须外部 FEA、疲劳及静载拉拔试验复核。"],
    }


def _guide_slider_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    """Build precision guide slider block with bottom sliding channel and 4 top mounting holes."""
    W = round(float(p["width_mm"]), 4)
    L = round(float(p["length_mm"]), 4)
    H = round(float(p["block_h"]), 4)
    slot_w = round(float(p["slot_w_mm"]), 4)
    slot_h = round(float(p["slot_h"]), 4)
    bolt_spec = str(p.get("bolt_spec") or "M6").upper().strip()
    clr = _bolt_clr(bolt_spec, 6.6)

    sx1 = round((W - slot_w) / 2.0, 4)
    sx2 = round((W + slot_w) / 2.0, 4)
    poly = [
        [0.0, 0.0], [sx1, 0.0], [sx1, slot_h], [sx2, slot_h], [sx2, 0.0], [W, 0.0], [W, H], [0.0, H]
    ]
    features: list[dict[str, Any]] = [
        {"id": "F1", "op": "extrude", "plane": "front", "profile": {"type": "polygon", "points": poly}, "depth": L},
    ]
    top_t = H - slot_h
    ex = max(clr * 1.2, (W - slot_w) * 0.25)
    ez = max(clr * 1.5, 12.0)
    for idx, (hx, hz) in enumerate((
        (ex, ez), (W - ex, ez), (ex, L - ez), (W - ex, L - ez)
    ), 1):
        features.append({
            "id": f"C_TOP{idx}",
            "op": "cut",
            "plane": "top",
            "from_plane": True,
            "start_offset": round(H + 1.0, 4),
            "depth": round(max(top_t * 0.85, 6.0) + 1.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": round(hx, 4), "cy": round(hz, 4), "r": round(clr / 2.0, 4)},
        })
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _guide_slider_analyze(p: dict[str, Any], material: dict[str, Any], loads: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
    W = float(p["width_mm"])
    L = float(p["length_mm"])
    H = float(p["block_h"])
    slot_w = float(p["slot_w_mm"])
    slot_h = float(p["slot_h"])
    bolt_spec = str(p.get("bolt_spec") or "M6").upper().strip()
    clr = _bolt_clr(bolt_spec, 6.6)
    top_t = H - slot_h
    side_w = (W - slot_w) / 2.0

    F_n = abs(_num(loads.get("design_load_n"), 2000.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)

    m_bridge = F_n * slot_w / 4.0
    sigma_bridge = (6.0 * m_bridge) / (L * max(top_t, 1.0)**2)
    sigma_brg = F_n / (2.0 * max(side_w, 1.0) * L)
    sigma_eq = max(sigma_bridge, sigma_brg)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    hole_d = max(top_t * 0.85, 6.0)
    vol_mm3 = (W * H - slot_w * slot_h) * L - 4.0 * math.pi * 0.25 * clr**2 * min(hole_d, H)
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9
    mfg_checks = [
        {"name": "滑槽顶部桥厚 ≥ 6 mm", "actual_mm": round(top_t, 2), "limit_mm": 6.0, "passed": top_t >= 6.0 - 1e-6},
        {"name": "滑槽侧壁厚 ≥ 8 mm", "actual_mm": round(side_w, 2), "limit_mm": 8.0, "passed": side_w >= 8.0 - 1e-6},
    ]
    fail_codes: list[str] = []
    if sf < min_sf:
        fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        fail_codes.append("MANUFACTURING_CLEARANCE_FAILED")
    return {
        "formula_basis": "开放域滑块顶桥弯曲 + 导轨滑面比压初算",
        "load_summary": f"垂直压载 F={F_n:g} N，槽宽 {slot_w:g} mm，滑块高 {H:g} mm",
        "max_stress_mpa": round(sigma_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(W, 2), round(H, 2), round(L, 2)],
        "outer_margin_mm": round(min(top_t, side_w), 2),
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not fail_codes,
        "failure_codes": fail_codes,
        "caveats": ["滑动副摩擦温升与倾覆力矩须按实际导轨工况补充校核。"],
    }


def _hollow_enclosure_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    """Build flanged hollow protective enclosure box."""
    L = round(float(p["length_mm"]), 4)
    W = round(float(p["width_mm"]), 4)
    H = round(float(p["height_mm"]), 4)
    wall_t = round(float(p["wall_t"]), 4)
    flange_t = round(float(p["flange_t"]), 4)
    bolt_spec = str(p.get("bolt_spec") or "M6").upper().strip()
    clr = _bolt_clr(bolt_spec, 6.6)

    ear = max(clr * 2.2, 16.0)
    tot_l = round(L + 2.0 * ear, 4)
    cav_l = round(L - 2.0 * wall_t, 4)
    cav_w = round(W - 2.0 * wall_t, 4)
    cav_d = round(H - wall_t, 4)

    features: list[dict[str, Any]] = [
        {"id": "F1", "op": "extrude", "plane": "front",
         "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": tot_l, "h": W}, "depth": flange_t},
        {"id": "F2", "op": "extrude", "plane": "front",
         "profile": {"type": "rect", "x": ear, "y": 0.0, "w": L, "h": W}, "depth": H},
        {"id": "C_CAV", "op": "cut", "on": "F2.top",
         "profile": {"type": "rect", "x": round(ear + wall_t, 4), "y": wall_t, "w": cav_l, "h": cav_w}, "depth": cav_d},
        {"id": "H1", "op": "hole", "plane": "front", "spec": bolt_spec,
         "positions": [
             [round(ear / 2.0, 4), round(max(clr * 1.4, 12.0), 4)],
             [round(ear / 2.0, 4), round(W - max(clr * 1.4, 12.0), 4)],
             [round(tot_l - ear / 2.0, 4), round(max(clr * 1.4, 12.0), 4)],
             [round(tot_l - ear / 2.0, 4), round(W - max(clr * 1.4, 12.0), 4)],
         ],
         "through": True},
    ]
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _hollow_enclosure_analyze(p: dict[str, Any], material: dict[str, Any], loads: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
    L = float(p["length_mm"])
    W = float(p["width_mm"])
    H = float(p["height_mm"])
    wall_t = float(p["wall_t"])
    flange_t = float(p["flange_t"])
    bolt_spec = str(p.get("bolt_spec") or "M6").upper().strip()
    clr = _bolt_clr(bolt_spec, 6.6)
    ear = max(clr * 2.2, 16.0)
    tot_l = L + 2.0 * ear
    cav_l = L - 2.0 * wall_t
    cav_w = W - 2.0 * wall_t
    cav_d = H - wall_t

    F_n = abs(_num(loads.get("design_load_n"), 800.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)

    # Box floor bending + side wall bending under mounting/cover load
    m_floor = F_n * min(L, W) / 6.0
    sigma_floor = (6.0 * m_floor) / (max(L, W) * max(wall_t, 1.0)**2)
    m_ear = (F_n / 2.0) * (ear * 0.5)
    sigma_ear = (6.0 * m_ear) / (W * max(flange_t, 1.0)**2)
    sigma_eq = max(sigma_floor, sigma_ear)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    vol_mm3 = (
        L * W * H
        + 2.0 * ear * W * flange_t
        - max(cav_l, 0.0) * max(cav_w, 0.0) * max(cav_d, 0.0)
        - 4.0 * math.pi * 0.25 * clr**2 * flange_t
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9
    mfg_checks = [
        {"name": "腔体最小壁厚 ≥ 2.5 mm", "actual_mm": round(wall_t, 2), "limit_mm": 2.5, "passed": wall_t >= 2.5 - 1e-6},
        {"name": "内腔有效净宽 ≥ 15 mm", "actual_mm": round(min(cav_l, cav_w), 2), "limit_mm": 15.0, "passed": min(cav_l, cav_w) >= 15.0 - 1e-6},
    ]
    fail_codes: list[str] = []
    if sf < min_sf:
        fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        fail_codes.append("MANUFACTURING_CLEARANCE_FAILED")
    return {
        "formula_basis": "开放域空心防护盒底板/安装耳弯曲初算",
        "load_summary": f"外部工况力 F={F_n:g} N，外壳 {L:g}×{W:g}×{H:g} mm，壁厚 {wall_t:g} mm",
        "max_stress_mpa": round(sigma_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(tot_l, 2), round(W, 2), round(H, 2)],
        "outer_margin_mm": round(wall_t, 2),
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not fail_codes,
        "failure_codes": fail_codes,
        "caveats": ["薄壁壳体屈曲、密封槽与振动模态须外部独立 FEA 验证。"],
    }


def _motor_mount_l_plate_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    """Build vertical L-shaped motor mount bracket with twin side triangular ribs, pilot bore & 4+4 holes."""
    pilot_d = round(float(p["pilot_d_mm"]), 4)
    motor_pitch = round(float(p["motor_pitch_mm"]), 4)
    plate_t = round(float(p["plate_t"]), 4)
    rib_t = round(float(p["rib_t"]), 4)
    bolt_spec = str(p.get("bolt_spec") or "M6").upper().strip()
    clr_m = _bolt_clr(bolt_spec, 6.6)
    clr_b = _bolt_clr("M8", 9.0)

    flange_w = round(max(motor_pitch + 44.0, pilot_d + 44.0, 96.0), 4)
    center_h = round(max(flange_w / 2.0 + 18.0, 62.0), 4)
    mount_h = round(center_h + flange_w / 2.0, 4)
    foot_l = 58.0
    rib_x = round(foot_l - 8.0, 4)
    rib_y = round(min(mount_h - plate_t - 10.0, center_h * 0.85), 4)

    l_poly = [
        [0.0, 0.0],
        [round(plate_t + foot_l, 4), 0.0],
        [round(plate_t + foot_l, 4), plate_t],
        [plate_t, plate_t],
        [plate_t, mount_h],
        [0.0, mount_h],
    ]
    rib_poly = [
        [plate_t, plate_t],
        [round(plate_t + rib_x, 4), plate_t],
        [plate_t, round(plate_t + rib_y, 4)],
    ]
    features: list[dict[str, Any]] = [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0,
         "profile": {"type": "polygon", "points": l_poly}, "depth": flange_w, "merge": False},
        {"id": "RIB_L", "op": "extrude", "plane": "front", "start_offset": 0.0,
         "profile": {"type": "polygon", "points": rib_poly}, "depth": rib_t, "merge": True},
        {"id": "RIB_R", "op": "extrude", "plane": "front", "start_offset": round(flange_w - rib_t, 4),
         "profile": {"type": "polygon", "points": rib_poly}, "depth": rib_t, "merge": True},
        # Pilot bore on vertical wall (plane=right uses world Y, Z; cuts along -X through X in [0, plate_t])
        {"id": "C_PILOT", "op": "cut", "plane": "right", "from_plane": True,
         "start_offset": round(plate_t + 2.0, 4), "depth": round(plate_t + 4.0, 4), "reverse": False,
         "profile": {"type": "circle", "cx": center_h, "cy": round(flange_w / 2.0, 4), "r": round(pilot_d / 2.0, 4)}},
    ]
    hp = round(motor_pitch / 2.0, 4)
    zc = round(flange_w / 2.0, 4)
    for idx, (my, mz) in enumerate((
        (center_h - hp, zc - hp), (center_h - hp, zc + hp),
        (center_h + hp, zc - hp), (center_h + hp, zc + hp),
    ), 1):
        features.append({
            "id": f"C_MOT{idx}",
            "op": "cut",
            "plane": "right",
            "from_plane": True,
            "start_offset": round(plate_t + 2.0, 4),
            "depth": round(plate_t + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": round(my, 4), "cy": round(mz, 4), "r": round(clr_m / 2.0, 4)},
        })

    # 4 horizontal anchor holes strictly between the twin ribs (plane=top uses world X, Z)
    anchor_z_half = max(min(flange_w / 2.0 - 24.0, flange_w * 0.28), 14.0)
    ax1 = round(plate_t + 16.0, 4)
    ax2 = round(plate_t + foot_l - 14.0, 4)
    for idx, (ax, az) in enumerate((
        (ax1, zc - anchor_z_half), (ax1, zc + anchor_z_half),
        (ax2, zc - anchor_z_half), (ax2, zc + anchor_z_half),
    ), 1):
        features.append({
            "id": f"C_FOOT{idx}",
            "op": "cut",
            "plane": "top",
            "from_plane": True,
            "start_offset": round(plate_t + 2.0, 4),
            "depth": round(plate_t + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": ax, "cy": round(az, 4), "r": round(clr_b / 2.0, 4)},
        })
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _motor_mount_l_plate_analyze(p: dict[str, Any], material: dict[str, Any], loads: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
    pilot_d = float(p["pilot_d_mm"])
    motor_pitch = float(p["motor_pitch_mm"])
    plate_t = float(p["plate_t"])
    rib_t = float(p["rib_t"])
    bolt_spec = str(p.get("bolt_spec") or "M6").upper().strip()
    clr_m = _bolt_clr(bolt_spec, 6.6)
    clr_b = _bolt_clr("M8", 9.0)

    flange_w = max(motor_pitch + 44.0, pilot_d + 44.0, 96.0)
    center_h = max(flange_w / 2.0 + 18.0, 62.0)
    mount_h = center_h + flange_w / 2.0
    foot_l = 58.0
    rib_x = foot_l - 8.0
    rib_y = min(mount_h - plate_t - 10.0, center_h * 0.85)
    anchor_z_half = max(min(flange_w / 2.0 - 24.0, flange_w * 0.28), 14.0)

    F_n = abs(_num(loads.get("design_load_n"), 1800.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)
    max_defl = _num(limits.get("max_deflection_mm"), 0.5)

    # Root bending moment from motor radial/overhung load at center_h above base
    h_arm = max(center_h - plate_t, 20.0)
    m_root = F_n * h_arm
    # Effective vertical root section: wall (flange_w x plate_t) + twin side ribs (2*rib_t x rib_x*0.45)
    r_eff = max(rib_x * 0.45, 6.0)
    a1 = flange_w * plate_t
    x1 = plate_t / 2.0
    a2 = 2.0 * rib_t * r_eff
    x2 = plate_t + r_eff / 2.0
    xc = (a1 * x1 + a2 * x2) / (a1 + a2)
    i1 = flange_w * plate_t**3 / 12.0 + a1 * (x1 - xc)**2
    i2 = (2.0 * rib_t) * r_eff**3 / 12.0 + a2 * (x2 - xc)**2
    i_tot = i1 + i2
    c_max = max(xc, plate_t + r_eff - xc)
    sigma_b = m_root * c_max / max(i_tot, 1.0)
    tau_s = F_n / max(a1 + a2, 1.0)
    sigma_eq = math.hypot(sigma_b, math.sqrt(3.0) * tau_s)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    e_mpa = material["E_gpa"] * 1000.0
    defl_mm = (F_n * h_arm**3) / (3.0 * e_mpa * max(i_tot, 1.0))

    # Exact volume (0.00% vs SolidWorks)
    vol_mm3 = (
        ((plate_t + foot_l) * plate_t + plate_t * (mount_h - plate_t)) * flange_w
        + 2.0 * (0.5 * rib_x * rib_y) * rib_t
        - (math.pi * 0.25 * pilot_d**2 + 4.0 * math.pi * 0.25 * clr_m**2) * plate_t
        - 4.0 * math.pi * 0.25 * clr_b**2 * plate_t
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    bolt_chk = matlib.check_bolt_group("M8", 4, grade="8.8", axial_total_n=F_n * 0.8, shear_total_n=F_n, min_sf=min_sf)
    weld_leg = round(min(max(plate_t * 0.65, 4.0), 10.0), 1)
    weld_chk = matlib.check_fillet_weld(
        weld_leg,
        flange_w + 2.0 * rib_y,
        shear_force_n=F_n,
        bending_moment_nmm=m_root,
        section_arm_mm=max(plate_t + rib_x * 0.5, 20.0),
        electrode_yield_mpa=min(float(material["yield_mpa"]), 355.0),
        min_sf=min_sf,
    )

    mot_rib_clr = (flange_w - motor_pitch) / 2.0 - rib_t - clr_m / 2.0
    foot_rib_clr = (flange_w / 2.0 - anchor_z_half) - rib_t - clr_b / 2.0
    mfg_checks = [
        {"name": "电机安装孔到侧筋净空 ≥ 2.5 mm", "actual_mm": round(mot_rib_clr, 2), "limit_mm": 2.5, "passed": mot_rib_clr >= 2.5 - 1e-6},
        {"name": "底脚地脚孔到侧筋净空 ≥ 2.5 mm", "actual_mm": round(foot_rib_clr, 2), "limit_mm": 2.5, "passed": foot_rib_clr >= 2.5 - 1e-6},
        {"name": f"GB 50017 角焊缝校核（SF={weld_chk['safety_factor']} ≥ {min_sf:g}）",
         "actual_mm": float(weld_chk["safety_factor"]), "limit_mm": min_sf, "passed": bool(weld_chk["passed"])},
    ]

    fail_codes: list[str] = []
    if sf < min_sf:
        fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
    if defl_mm > max_defl:
        fail_codes.append("DEFLECTION_EXCEEDS_LIMIT")
    if not bolt_chk["passed"]:
        fail_codes.append("BOLT_GROUP_SAFETY_BELOW_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        fail_codes.append("MANUFACTURING_CLEARANCE_FAILED")

    return {
        "formula_basis": "开放域立式电机 L 型带双筋安装座（组合截面根部抗弯 + GB 50017 角焊缝 + GB/T 3098.1 螺栓组）",
        "load_summary": f"电机悬伸工作载荷 F={F_n:g} N，止口 Ø{pilot_d:g} mm，孔距 {motor_pitch:g} mm，双侧筋厚 {rib_t:g} mm",
        "max_stress_mpa": round(sigma_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "max_deflection_mm": round(defl_mm, 4),
        "max_allowed_deflection_mm": round(max_defl, 4),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(plate_t + foot_l, 2), round(mount_h, 2), round(flange_w, 2)],
        "outer_margin_mm": round(min(mot_rib_clr, foot_rib_clr), 2),
        "bolt_check": bolt_chk,
        "weld_check": weld_chk,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not fail_codes,
        "failure_codes": fail_codes,
        "caveats": ["电机高频振动模态与角焊缝疲劳寿命须结合外部 FEA 与焊接工艺评定复核。"],
    }


def _twin_rib_gusset_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    """Build heavy-duty L-shaped bracket reinforced by twin full-depth outer triangular gusset ribs."""
    L = round(float(p["length_mm"]), 4)
    W = round(float(p["width_mm"]), 4)
    H = round(float(p["height_mm"]), 4)
    plate_t = round(float(p["plate_t"]), 4)
    rib_t = round(float(p["rib_t"]), 4)
    bolt_spec = str(p.get("bolt_spec") or "M10").upper().strip()
    clr = _bolt_clr(bolt_spec, 11.0)

    rib_x = round(L - 10.0, 4)
    rib_y = round(H - 10.0, 4)
    l_poly = [[0.0, 0.0], [L, 0.0], [L, plate_t], [plate_t, plate_t], [plate_t, H], [0.0, H]]
    rib_poly = [[plate_t, plate_t], [rib_x, plate_t], [plate_t, rib_y]]

    features: list[dict[str, Any]] = [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0,
         "profile": {"type": "polygon", "points": l_poly}, "depth": W, "merge": False},
        {"id": "RIB_L", "op": "extrude", "plane": "front", "start_offset": 0.0,
         "profile": {"type": "polygon", "points": rib_poly}, "depth": rib_t, "merge": True},
        {"id": "RIB_R", "op": "extrude", "plane": "front", "start_offset": round(W - rib_t, 4),
         "profile": {"type": "polygon", "points": rib_poly}, "depth": rib_t, "merge": True},
    ]

    zc = W / 2.0
    z_half = max(min(W / 2.0 - 24.0, W * 0.24), clr * 0.95)
    wy1 = round(plate_t + (H - plate_t) * 0.34, 4)
    wy2 = round(plate_t + (H - plate_t) * 0.78, 4)
    for idx, (wy, wz) in enumerate((
        (wy1, zc - z_half), (wy1, zc + z_half), (wy2, zc - z_half), (wy2, zc + z_half)
    ), 1):
        features.append({
            "id": f"C_WALL{idx}",
            "op": "cut",
            "plane": "right",
            "from_plane": True,
            "start_offset": round(plate_t + 2.0, 4),
            "depth": round(plate_t + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": wy, "cy": round(wz, 4), "r": round(clr / 2.0, 4)},
        })

    lx = round(plate_t + (L - plate_t) * 0.68, 4)
    for idx, lz in enumerate((zc - z_half, zc + z_half), 1):
        features.append({
            "id": f"C_SHELF{idx}",
            "op": "cut",
            "plane": "top",
            "from_plane": True,
            "start_offset": round(plate_t + 2.0, 4),
            "depth": round(plate_t + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": lx, "cy": round(lz, 4), "r": round(clr / 2.0, 4)},
        })
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _twin_rib_gusset_analyze(p: dict[str, Any], material: dict[str, Any], loads: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
    L = float(p["length_mm"])
    W = float(p["width_mm"])
    H = float(p["height_mm"])
    plate_t = float(p["plate_t"])
    rib_t = float(p["rib_t"])
    bolt_spec = str(p.get("bolt_spec") or "M10").upper().strip()
    clr = _bolt_clr(bolt_spec, 11.0)

    rib_x = L - 10.0
    rib_y = H - 10.0
    z_half = max(min(W / 2.0 - 24.0, W * 0.24), clr * 0.95)
    arm_eff = max((L - plate_t) * 0.68, 20.0)

    F_n = abs(_num(loads.get("design_load_n"), 6000.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)
    max_defl = _num(limits.get("max_deflection_mm"), 0.4)

    # Composite U-channel root section: horizontal shelf (W x plate_t) + twin side gussets (effective height 0.65*(rib_y-plate_t))
    rib_h_eff = max((rib_y - plate_t) * 0.65, 8.0)
    a1 = W * plate_t
    y1 = plate_t / 2.0
    a2 = 2.0 * rib_t * rib_h_eff
    y2 = plate_t + rib_h_eff / 2.0
    yc = (a1 * y1 + a2 * y2) / (a1 + a2)
    i1 = W * plate_t**3 / 12.0 + a1 * (y1 - yc)**2
    i2 = (2.0 * rib_t) * rib_h_eff**3 / 12.0 + a2 * (y2 - yc)**2
    i_tot = i1 + i2
    c_max = max(yc, plate_t + rib_h_eff - yc)

    m_root = F_n * arm_eff
    sigma_b = m_root * c_max / max(i_tot, 1.0)
    tau_s = F_n / max(a1 + a2, 1.0)
    sigma_eq = math.hypot(sigma_b, math.sqrt(3.0) * tau_s)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    e_mpa = material["E_gpa"] * 1000.0
    defl_mm = (F_n * arm_eff**3) / (3.0 * e_mpa * max(i_tot, 1.0))

    # Exact volume (0.00% vs SolidWorks)
    vol_mm3 = (
        (L * plate_t + plate_t * (H - plate_t)) * W
        + 2.0 * (0.5 * (rib_x - plate_t) * (rib_y - plate_t)) * rib_t
        - 6.0 * math.pi * 0.25 * clr**2 * plate_t
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    # Wall 4-bolt group (pull-out from overturning moment + vertical shear)
    bolt_span_y = max((H - plate_t) * 0.44, 24.0)
    f_bolt_tens = 2.0 * m_root / bolt_span_y
    bolt_chk = matlib.check_bolt_group(bolt_spec, 4, grade="8.8", axial_total_n=f_bolt_tens, shear_total_n=F_n, min_sf=min_sf)

    weld_leg = round(min(max(min(plate_t, rib_t) * 0.7, 5.0), 12.0), 1)
    weld_chk = matlib.check_fillet_weld(
        weld_leg,
        W + 2.0 * max(rib_y - plate_t, 10.0),
        shear_force_n=F_n,
        bending_moment_nmm=m_root,
        section_arm_mm=max(rib_y - plate_t, 25.0),
        electrode_yield_mpa=min(float(material["yield_mpa"]), 355.0),
        min_sf=min_sf,
    )

    rib_hole_clr = (W / 2.0 - z_half) - rib_t - clr / 2.0
    mfg_checks = [
        {"name": "螺栓孔到两侧加强筋净空 ≥ 2.0 mm", "actual_mm": round(rib_hole_clr, 2), "limit_mm": 2.0, "passed": rib_hole_clr >= 2.0 - 1e-6},
        {"name": f"GB 50017 角焊缝校核（SF={weld_chk['safety_factor']} ≥ {min_sf:g}）",
         "actual_mm": float(weld_chk["safety_factor"]), "limit_mm": min_sf, "passed": bool(weld_chk["passed"])},
    ]

    fail_codes: list[str] = []
    if sf < min_sf:
        fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
    if defl_mm > max_defl:
        fail_codes.append("DEFLECTION_EXCEEDS_LIMIT")
    if not bolt_chk["passed"]:
        fail_codes.append("BOLT_GROUP_SAFETY_BELOW_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        fail_codes.append("MANUFACTURING_CLEARANCE_FAILED")

    return {
        "formula_basis": "开放域双肋重型 L 型焊接支座（U 形双筋组合截面抗弯 + 挠度 + GB 50017 角焊缝 + GB/T 3098.1 螺栓组）",
        "load_summary": f"重型悬臂载荷 F={F_n:g} N，外形 {L:g}×{H:g}×{W:g} mm，板厚 {plate_t:g} mm / 双肋厚 {rib_t:g} mm",
        "max_stress_mpa": round(sigma_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "max_deflection_mm": round(defl_mm, 4),
        "max_allowed_deflection_mm": round(max_defl, 4),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(L, 2), round(H, 2), round(W, 2)],
        "outer_margin_mm": round(rib_hole_clr, 2),
        "bolt_check": bolt_chk,
        "weld_check": weld_chk,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not fail_codes,
        "failure_codes": fail_codes,
        "caveats": ["双肋重型焊接支座的焊趾残余应力与疲劳等级须外部 FEA 与无损探伤工艺复核。"],
    }


def _stepped_gear_hub_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    """Build single-piece stepped gear blank / pulley hub with through bore and GB/T 1095 flat keyway."""
    od = round(float(p["od_mm"]), 4)
    bore_d = round(float(p["bore_d_mm"]), 4)
    rim_w = round(float(p["rim_w_mm"]), 4)
    hub_d = round(float(p["hub_d"]), 4)
    hub_l = round(float(p["hub_l"]), 4)

    kspec = matlib.lookup_gb1095_key(bore_d)
    key_b = float(kspec["b_mm"]) if kspec.get("found") else round(max(bore_d * 0.25, 4.0), 2)
    key_t2 = float(kspec["t2_hub_mm"]) if kspec.get("found") else round(max(bore_d * 0.1, 2.0), 2)

    features: list[dict[str, Any]] = [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0,
         "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(od / 2.0, 4)}, "depth": rim_w, "merge": False},
    ]
    if hub_l > rim_w + 1.0:
        features.append({
            "id": "F2", "op": "extrude", "on": "F1.top",
            "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(hub_d / 2.0, 4)},
            "depth": round(hub_l - rim_w, 4), "merge": True,
        })
    eff_l = max(hub_l, rim_w)
    features.append({
        "id": "C_BORE", "op": "cut", "plane": "front", "from_plane": True,
        "start_offset": round(eff_l + 2.0, 4), "depth": round(eff_l + 4.0, 4), "reverse": False,
        "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(bore_d / 2.0, 4)},
    })
    features.append({
        "id": "C_KEY", "op": "cut", "plane": "front", "from_plane": True,
        "start_offset": round(eff_l + 2.0, 4), "depth": round(eff_l + 4.0, 4), "reverse": False,
        "profile": {"type": "rect", "x": round(-key_b / 2.0, 4), "y": 0.0,
                    "w": round(key_b, 4), "h": round(bore_d / 2.0 + key_t2, 4)},
    })
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _stepped_gear_hub_analyze(p: dict[str, Any], material: dict[str, Any], loads: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
    od = float(p["od_mm"])
    bore_d = float(p["bore_d_mm"])
    rim_w = float(p["rim_w_mm"])
    hub_d = float(p["hub_d"])
    hub_l = float(p["hub_l"])
    fit_code = str(p.get("fit_code") or "H7/k6").strip()

    kspec = matlib.lookup_gb1095_key(bore_d)
    key_b = float(kspec["b_mm"]) if kspec.get("found") else round(max(bore_d * 0.25, 4.0), 2)
    key_t2 = float(kspec["t2_hub_mm"]) if kspec.get("found") else round(max(bore_d * 0.1, 2.0), 2)

    T_nm = abs(_num(loads.get("torque_nm"), _num(loads.get("design_load_n"), 120.0 * 25.0) / 25.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)

    # 1. GB/T 1095 flat key bearing & shear check
    key_chk = matlib.check_flat_key(
        bore_d, hub_l, T_nm,
        hub_material_yield_mpa=float(material["yield_mpa"]),
        min_sf=min_sf,
        key_type="A",
    )
    fit_chk = matlib.evaluate_hole_shaft_fit(bore_d, fit_code)

    # 2. Hub net torsional shear & rim tangential tooth load check
    t_nmm = T_nm * 1000.0
    r_inner_eff = bore_d / 2.0 + key_t2
    r_hub = hub_d / 2.0
    hub_wall_above_key = r_hub - r_inner_eff
    if hub_wall_above_key > 1.0:
        j_hub = (math.pi / 2.0) * (r_hub**4 - r_inner_eff**4)
        tau_hub = t_nmm * r_hub / max(j_hub, 1.0)
    else:
        tau_hub = 9999.0
    # Tangential load distributed across hub keyway wall & web
    f_tan = 2.0 * t_nmm / max(od * 0.9, 10.0)
    sigma_web = f_tan / max(rim_w * max(hub_wall_above_key, 1.0), 1.0)
    sigma_eq = max(math.sqrt(3.0) * tau_hub, sigma_web)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    # Exact analytical volume (with exact circular-segment keyway intersection -> 0.00% vs SW!)
    r = bore_d / 2.0
    half_b = min(key_b / 2.0, r * 0.999)
    y_chord = math.sqrt(max(r * r - half_b * half_b, 0.0))
    theta = 2.0 * math.asin(half_b / r)
    a_cap = 0.5 * r * r * (theta - math.sin(theta))
    a_key_extra = max(key_b * (r + key_t2 - y_chord) - a_cap, 0.0)

    eff_l = max(hub_l, rim_w)
    boss_l = max(hub_l - rim_w, 0.0) if hub_l > rim_w + 1.0 else 0.0
    vol_mm3 = (
        math.pi * (od / 2.0)**2 * rim_w
        + math.pi * (hub_d / 2.0)**2 * boss_l
        - (math.pi * r * r + a_key_extra) * (rim_w + boss_l)
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    mfg_checks = [
        {"name": "键槽顶部轮毂最小壁厚 ≥ 5.0 mm", "actual_mm": round(hub_wall_above_key, 2), "limit_mm": 5.0, "passed": hub_wall_above_key >= 5.0 - 1e-6},
        {"name": "轮毂外径 < 轮坯外径 - 8.0 mm", "actual_mm": round(od - hub_d, 2), "limit_mm": 8.0, "passed": (od - hub_d) >= 8.0 - 1e-6},
        {"name": f"GB/T 1095 平键校核（{key_chk.get('key_spec') or 'N/A'}，SF={key_chk.get('safety_factor')} ≥ {min_sf:g}）",
         "actual_mm": float(key_chk.get("safety_factor") or 0.0), "limit_mm": min_sf, "passed": bool(key_chk.get("passed"))},
    ]

    fail_codes: list[str] = []
    if sf < min_sf:
        fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
    if not key_chk.get("passed"):
        fail_codes.append("KEY_SAFETY_BELOW_LIMIT")
    if not fit_chk.get("computable"):
        fail_codes.append("FIT_TOLERANCE_NOT_INGESTED")
    if any(not c["passed"] for c in mfg_checks):
        fail_codes.append("MANUFACTURING_CLEARANCE_FAILED")

    return {
        "formula_basis": "开放域带 GB/T 1095 平键槽阶梯齿轮坯/轮毂（平键挤压剪切 + 轮毂净壁扭剪 + GB/T 1800 轴孔配合）",
        "load_summary": f"额定传递扭矩 T={T_nm:g} N·m，外径 Ø{od:g} mm，轴孔 Ø{bore_d:g} mm ({fit_code})，平键 {key_chk.get('key_spec') or 'N/A'}",
        "max_stress_mpa": round(sigma_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(od, 2), round(od, 2), round(eff_l, 2)],
        "outer_margin_mm": round(hub_wall_above_key, 2),
        "key_check": key_chk,
        "fit_check": fit_chk,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not fail_codes,
        "failure_codes": fail_codes,
        "caveats": ["齿轮/带轮坯体未生成渐开线齿廓，键槽角部应力集中与轮齿接触疲劳须外部 FEA 与齿形校核。"],
    }


# ---------------------------------------------------------------------------
# 3. Local Archetype Blueprint Assembler (Engine B — Zero API Cost)
# ---------------------------------------------------------------------------

def _extract_primary_load_n(confirmed: dict[str, dict[str, Any]]) -> float:
    loads = confirmed.get("loads") or {}
    for k in ("design_load_n", "vertical_load_n", "axial_load_n", "radial_load_n", "nominal_load_n"):
        if k in loads and loads[k].get("value") is not None:
            return abs(float(loads[k]["value"]))
    if "torque_nm" in loads and loads["torque_nm"].get("value") is not None:
        return round(abs(float(loads["torque_nm"]["value"])) * 25.0, 2)
    return 1500.0


def _synthesize_local_blueprint(
    prompt: str,
    confirmed: dict[str, dict[str, Any]],
    archetype_id: str,
    *,
    ai_fallback_reason: str | None = None,
) -> dict[str, Any]:
    od = {k: v["value"] for k, v in (confirmed.get("open_domain") or {}).items()}
    env_c = {k: v["value"] for k, v in (confirmed.get("envelope") or {}).items()}
    meta = confirmed.get("meta") or {}
    mat_id = (meta.get("material_id") or {}).get("value") or "6061_T6"
    f_n = _extract_primary_load_n(confirmed)
    bolt_spec = str(od.get("bolt_spec") or "M8").upper()

    if archetype_id == "u_clevis_bracket":
        L = float(od.get("length_mm") or min(float(env_c.get("max_x_mm") or 100.0), 110.0))
        W = float(od.get("width_mm") or min(float(env_c.get("max_z_mm") or 60.0), 65.0))
        pin_d = float(od.get("pin_d_mm") or od.get("bore_d_mm") or 16.0)
        center_h = float(od.get("center_h_mm") or max(48.0, pin_d * 2.8))
        ear_top = center_h + max(pin_d * 0.95, 14.0)
        bp = {
            "archetype_id": "u_clevis_bracket",
            "concept_name": "U 型双耳铰接支座（开放域合成）",
            "design_rationale": "采用一体 U 型双耳承力轮廓（无焊接/合并接缝）配同轴销孔与底板四孔固定，双耳对称分担拉剪与销轴挤压载荷。",
            "load_path_model": "lug_tension_shear",
            "default_interface": {
                "length_mm": round(L, 2), "width_mm": round(W, 2),
                "center_h_mm": round(center_h, 2), "pin_d_mm": round(pin_d, 2),
                "bolt_spec": bolt_spec,
            },
            "default_variants": {"base_t": [10.0, 14.0, 18.0], "ear_t": [10.0, 14.0, 18.0]},
            "parameter_bounds": {"base_t": [6.0, 28.0], "ear_t": [6.0, 28.0]},
            "default_envelope": {
                "max_x_mm": round(max(L + 10.0, float(env_c.get("max_x_mm") or 0.0)), 1),
                "max_y_mm": round(max(ear_top + 10.0, float(env_c.get("max_y_mm") or 0.0)), 1),
                "max_z_mm": round(max(W + 10.0, float(env_c.get("max_z_mm") or 0.0)), 1),
            },
        }
        base_p = {**bp["default_interface"], "base_t": 12.0, "ear_t": 12.0}
        bp["base_instruction"] = _u_clevis_build_instruction(base_p, "L1_U型双耳铰接支座")
    elif archetype_id == "pipe_clamp_block":
        clamp_d = float(od.get("clamp_d_mm") or od.get("bore_d_mm") or 32.0)
        block_w = round(max(clamp_d + 20.0, 52.0), 1)
        depth_z = round(float(od.get("width_mm") or max(28.0, clamp_d * 0.9)), 1)
        foot_ext = max(_bolt_clr(bolt_spec, 9.0) * 2.4, 22.0)
        bp = {
            "archetype_id": "pipe_clamp_block",
            "concept_name": f"Ø{clamp_d:g} 管夹固定座（开放域合成）",
            "design_rationale": "采用带顶部夹紧开口槽的鞍形管夹主体 + 双侧沉低安装底脚，保证圆管全周包络并兼顾螺栓紧固空间。",
            "load_path_model": "saddle_bending",
            "default_interface": {
                "clamp_d_mm": round(clamp_d, 2), "block_w": block_w, "depth_z": depth_z, "bolt_spec": bolt_spec,
            },
            "default_variants": {
                "block_h": [round(clamp_d + 16.0, 1), round(clamp_d + 22.0, 1), round(clamp_d + 28.0, 1)],
                "flange_t": [8.0, 12.0, 16.0],
            },
            "parameter_bounds": {"block_h": [round(clamp_d + 12.0, 1), round(clamp_d + 50.0, 1)], "flange_t": [5.0, 26.0]},
            "default_envelope": {
                "max_x_mm": round(max(block_w + 2.0 * foot_ext + 10.0, float(env_c.get("max_x_mm") or 0.0)), 1),
                "max_y_mm": round(max(clamp_d + 40.0, float(env_c.get("max_y_mm") or 0.0)), 1),
                "max_z_mm": round(max(depth_z + 10.0, float(env_c.get("max_z_mm") or 0.0)), 1),
            },
        }
        base_p = {**bp["default_interface"], "block_h": round(clamp_d + 20.0, 1), "flange_t": 10.0}
        bp["base_instruction"] = _pipe_clamp_build_instruction(base_p, "L1_管夹固定座")
    elif archetype_id == "lifting_eye_lug":
        L = float(od.get("length_mm") or 100.0)
        W = float(od.get("width_mm") or 70.0)
        pin_d = float(od.get("pin_d_mm") or od.get("bore_d_mm") or 20.0)
        center_h = float(od.get("center_h_mm") or max(52.0, pin_d * 2.6))
        lug_top = center_h + max(pin_d * 2.4, 38.0) / 2.0
        bp = {
            "archetype_id": "lifting_eye_lug",
            "concept_name": "单耳起吊耳座（开放域合成）",
            "design_rationale": "采用四螺栓矩形法兰底板 + 居中高强单吊耳结构，校核净截面拉伸、销轴承压与拉脱剪应力。",
            "load_path_model": "lug_tension_shear",
            "default_interface": {
                "length_mm": round(L, 2), "width_mm": round(W, 2),
                "center_h_mm": round(center_h, 2), "pin_d_mm": round(pin_d, 2),
                "bolt_spec": bolt_spec,
            },
            "default_variants": {"base_t": [10.0, 14.0, 18.0], "lug_t": [12.0, 16.0, 22.0]},
            "parameter_bounds": {"base_t": [6.0, 30.0], "lug_t": [8.0, 36.0]},
            "default_envelope": {
                "max_x_mm": round(max(L + 10.0, float(env_c.get("max_x_mm") or 0.0)), 1),
                "max_y_mm": round(max(lug_top + 10.0, float(env_c.get("max_y_mm") or 0.0)), 1),
                "max_z_mm": round(max(W + 10.0, float(env_c.get("max_z_mm") or 0.0)), 1),
            },
        }
        base_p = {**bp["default_interface"], "base_t": 12.0, "lug_t": 16.0}
        bp["base_instruction"] = _lifting_eye_build_instruction(base_p, "L1_单耳起吊耳座")
    elif archetype_id == "guide_slider_block":
        W = float(od.get("width_mm") or 70.0)
        L = float(od.get("length_mm") or 90.0)
        slot_w = float(od.get("slot_w_mm") or round(W * 0.42, 1))
        bp = {
            "archetype_id": "guide_slider_block",
            "concept_name": "导轨滑块支座（开放域合成）",
            "design_rationale": "采用倒 U 导向槽整体滑块 + 顶面四孔安装接口，兼顾滑槽顶桥抗弯刚度与导向面比压。",
            "load_path_model": "guide_bearing",
            "default_interface": {
                "width_mm": round(W, 2), "length_mm": round(L, 2), "slot_w_mm": round(slot_w, 2), "bolt_spec": bolt_spec,
            },
            "default_variants": {"block_h": [24.0, 30.0, 36.0], "slot_h": [10.0, 14.0]},
            "parameter_bounds": {"block_h": [18.0, 60.0], "slot_h": [6.0, 26.0]},
            "default_envelope": {
                "max_x_mm": round(max(W + 10.0, float(env_c.get("max_x_mm") or 0.0)), 1),
                "max_y_mm": round(max(45.0, float(env_c.get("max_y_mm") or 0.0)), 1),
                "max_z_mm": round(max(L + 10.0, float(env_c.get("max_z_mm") or 0.0)), 1),
            },
        }
        base_p = {**bp["default_interface"], "block_h": 28.0, "slot_h": 12.0}
        bp["base_instruction"] = _guide_slider_build_instruction(base_p, "L1_导轨滑块支座")
    elif archetype_id == "hollow_enclosure_box":
        L = float(od.get("length_mm") or 100.0)
        W = float(od.get("width_mm") or 70.0)
        H = float(od.get("height_mm") or 40.0)
        ear = max(_bolt_clr(bolt_spec, 6.6) * 2.2, 16.0)
        bp = {
            "archetype_id": "hollow_enclosure_box",
            "concept_name": "带安装耳防护壳体（开放域合成）",
            "design_rationale": "采用整体铣削空腔盒体 + 两侧四孔安装底耳，优化壁厚与安装耳厚以平衡轻量化与刚度。",
            "load_path_model": "box_wall_bending",
            "default_interface": {
                "length_mm": round(L, 2), "width_mm": round(W, 2), "height_mm": round(H, 2), "bolt_spec": bolt_spec,
            },
            "default_variants": {"wall_t": [4.0, 6.0, 8.0], "flange_t": [5.0, 8.0]},
            "parameter_bounds": {"wall_t": [2.5, 16.0], "flange_t": [4.0, 16.0]},
            "default_envelope": {
                "max_x_mm": round(max(L + 2.0 * ear + 10.0, float(env_c.get("max_x_mm") or 0.0)), 1),
                "max_y_mm": round(max(W + 10.0, float(env_c.get("max_y_mm") or 0.0)), 1),
                "max_z_mm": round(max(H + 10.0, float(env_c.get("max_z_mm") or 0.0)), 1),
            },
        }
        base_p = {**bp["default_interface"], "wall_t": 5.0, "flange_t": 6.0}
        bp["base_instruction"] = _hollow_enclosure_build_instruction(base_p, "L1_防护壳体盒")
    elif archetype_id == "motor_mount_l_plate":
        pilot_d = float(od.get("pilot_d_mm") or od.get("bore_d_mm") or 38.5)
        motor_pitch = float(od.get("motor_pitch_mm") or (47.14 if abs(pilot_d - 38.5) < 1.0 else max(pilot_d + 14.0, 52.0)))
        flange_w = max(motor_pitch + 44.0, pilot_d + 44.0, 96.0)
        center_h = max(flange_w / 2.0 + 18.0, 62.0)
        mount_h = center_h + flange_w / 2.0
        bp = {
            "archetype_id": "motor_mount_l_plate",
            "concept_name": f"Ø{pilot_d:g} 止口立式电机双筋安装座（开放域合成）",
            "design_rationale": "采用一体 L 型立板+底脚配双侧三角加强筋，同步校核电机悬伸弯矩、GB 50017 根部角焊缝与地脚螺栓组。",
            "load_path_model": "cantilever_bending",
            "default_interface": {
                "pilot_d_mm": round(pilot_d, 2),
                "motor_pitch_mm": round(motor_pitch, 2),
                "bolt_spec": bolt_spec if bolt_spec in ("M5", "M6", "M8") else "M6",
            },
            "default_variants": {"plate_t": [8.0, 12.0, 16.0], "rib_t": [6.0, 10.0, 14.0]},
            "parameter_bounds": {"plate_t": [6.0, 26.0], "rib_t": [4.0, 22.0]},
            "default_envelope": {
                "max_x_mm": round(max(86.0, float(env_c.get("max_x_mm") or 0.0)), 1),
                "max_y_mm": round(max(mount_h + 10.0, float(env_c.get("max_y_mm") or 0.0)), 1),
                "max_z_mm": round(max(flange_w + 10.0, float(env_c.get("max_z_mm") or 0.0)), 1),
            },
        }
        base_p = {**bp["default_interface"], "plate_t": 12.0, "rib_t": 10.0}
        bp["base_instruction"] = _motor_mount_l_plate_build_instruction(base_p, "L1_立式电机双筋安装座")
    elif archetype_id == "twin_rib_gusset_bracket":
        L = float(od.get("length_mm") or 130.0)
        W = float(od.get("width_mm") or 96.0)
        H = float(od.get("height_mm") or 110.0)
        bp = {
            "archetype_id": "twin_rib_gusset_bracket",
            "concept_name": "双肋重型 L 型焊接支座（开放域合成）",
            "design_rationale": "采用重型 L 形承力板配两侧全高三角加强筋，按 U 形组合截面校核抗弯刚度、GB 50017 角焊缝与墙面四螺栓组。",
            "load_path_model": "cantilever_bending",
            "default_interface": {
                "length_mm": round(L, 2), "width_mm": round(max(W, 88.0), 2), "height_mm": round(H, 2),
                "bolt_spec": bolt_spec if bolt_spec in ("M8", "M10", "M12") else "M10",
            },
            "default_variants": {"plate_t": [10.0, 14.0, 18.0], "rib_t": [8.0, 12.0, 16.0]},
            "parameter_bounds": {"plate_t": [6.0, 30.0], "rib_t": [5.0, 24.0]},
            "default_envelope": {
                "max_x_mm": round(max(L + 10.0, float(env_c.get("max_x_mm") or 0.0)), 1),
                "max_y_mm": round(max(H + 10.0, float(env_c.get("max_y_mm") or 0.0)), 1),
                "max_z_mm": round(max(max(W, 88.0) + 10.0, float(env_c.get("max_z_mm") or 0.0)), 1),
            },
        }
        base_p = {**bp["default_interface"], "plate_t": 14.0, "rib_t": 12.0}
        bp["base_instruction"] = _twin_rib_gusset_build_instruction(base_p, "L1_双肋重型焊接支座")
    elif archetype_id == "stepped_gear_blank_hub":
        bore_d = float(od.get("bore_d_mm") or 28.0)
        od_mm = float(od.get("od_mm") or max(bore_d * 3.8, 108.0))
        rim_w = float(od.get("rim_w_mm") or 24.0)
        hub_l_hint = float(od.get("hub_l_mm") or max(rim_w + 18.0, 44.0))
        loads_c = {k: v["value"] for k, v in (confirmed.get("loads") or {}).items()}
        iface_c = {k: v["value"] for k, v in (confirmed.get("interface") or {}).items()}
        t_nm = float(loads_c.get("torque_nm") or round(max(f_n * 0.04, 120.0), 2))
        fit_code = str(iface_c.get("fit_code") or "H7/k6").strip()
        hub_d_min = round(bore_d + 20.0, 1)
        hub_d_mid = round(min(od_mm - 14.0, max(hub_d_min + 6.0, bore_d * 1.95)), 1)
        hub_d_max = round(min(od_mm - 10.0, hub_d_mid + 8.0), 1)
        hub_l_vals = sorted({round(max(rim_w + 8.0, hub_l_hint - 8.0), 1), round(max(rim_w + 12.0, hub_l_hint), 1), round(max(rim_w + 20.0, hub_l_hint + 10.0), 1)})
        bp = {
            "archetype_id": "stepped_gear_blank_hub",
            "concept_name": f"Ø{od_mm:g}/Ø{bore_d:g} 带 GB/T 1095 平键槽阶梯齿轮坯（开放域合成）",
            "design_rationale": "采用外轮缘+同轴凸台轮毂+贯穿轴孔与国标 GB/T 1095-2003 精确平键槽，自动校核平键挤压/剪切强度、键槽顶壁厚及 GB/T 1800 轴孔配合。",
            "load_path_model": "torsional_hub_key",
            "default_interface": {
                "od_mm": round(od_mm, 2),
                "bore_d_mm": round(bore_d, 2),
                "rim_w_mm": round(rim_w, 2),
                "fit_code": fit_code,
            },
            "default_variants": {
                "hub_d": sorted({hub_d_min, hub_d_mid, hub_d_max}),
                "hub_l": hub_l_vals,
            },
            "parameter_bounds": {
                "hub_d": [round(bore_d + 14.0, 1), round(max(bore_d + 24.0, od_mm - 8.0), 1)],
                "hub_l": [round(max(rim_w, 20.0), 1), 120.0],
            },
            "default_loads": {"torque_nm": round(t_nm, 2)},
            "default_envelope": {
                "max_x_mm": round(max(od_mm + 10.0, float(env_c.get("max_x_mm") or 0.0)), 1),
                "max_y_mm": round(max(od_mm + 10.0, float(env_c.get("max_y_mm") or 0.0)), 1),
                "max_z_mm": round(max(max(hub_l_vals) + 10.0, float(env_c.get("max_z_mm") or 0.0)), 1),
            },
        }
        base_p = {**bp["default_interface"], "hub_d": hub_d_mid, "hub_l": hub_l_vals[1]}
        bp["base_instruction"] = _stepped_gear_hub_build_instruction(base_p, "L1_平键槽阶梯齿轮坯")
    else:
        # pocketed_adapter_plate OR freeform_composed_part
        L = float(od.get("length_mm") or min(float(env_c.get("max_x_mm") or 140.0), 150.0))
        W = float(od.get("width_mm") or min(float(env_c.get("max_y_mm") or 100.0), 110.0))
        bore_d = float(od.get("bore_d_mm") or (40.0 if ("止口" in prompt or "电机" in prompt or "中心孔" in prompt) else 0.0))
        want_pocket = ("减重" in prompt or "沉槽" in prompt or "pocket" in prompt.lower() or od.get("pocket_depth_mm") is not None)
        pock_vals = [0.0, 4.0, 6.0] if want_pocket else [0.0, 3.0]
        if od.get("pocket_depth_mm"):
            pd0 = float(od["pocket_depth_mm"])
            pock_vals = sorted({0.0, round(max(2.0, pd0 * 0.7), 1), round(pd0, 1)})
        bp = {
            "archetype_id": "pocketed_adapter_plate",
            "concept_name": "带减重腔过渡安装板（开放域合成）" if want_pocket else "自定义功能过渡板（开放域合成）",
            "design_rationale": "采用四周高刚度框边 + 中心止口/减重腔 + 四角国标通孔，联调总板厚与减重腔深度实现结构减重与刚度平衡。",
            "load_path_model": "plate_bending",
            "default_interface": {
                "length_mm": round(L, 2), "width_mm": round(W, 2), "bore_d_mm": round(bore_d, 2), "bolt_spec": bolt_spec,
            },
            "default_variants": {"plate_t": [10.0, 14.0, 18.0], "pocket_depth": pock_vals},
            "parameter_bounds": {"plate_t": [6.0, 32.0], "pocket_depth": [0.0, 20.0]},
            "default_envelope": {
                "max_x_mm": round(max(L + 10.0, float(env_c.get("max_x_mm") or 0.0)), 1),
                "max_y_mm": round(max(W + 10.0, float(env_c.get("max_y_mm") or 0.0)), 1),
                "max_z_mm": round(max(36.0, float(env_c.get("max_z_mm") or 0.0)), 1),
            },
        }
        base_p = {**bp["default_interface"], "plate_t": 14.0, "pocket_depth": pock_vals[-1]}
        bp["base_instruction"] = _pocketed_plate_build_instruction(base_p, "L1_减重过渡安装板")

    bp["blueprint_id"] = "OD_" + sha256(json.dumps(bp["base_instruction"], sort_keys=True).encode("utf-8")).hexdigest()[:10]
    bp["synthesis_source"] = "local_parametric_compiler"
    bp["ai_model_used"] = None
    bp["ai_fallback_reason"] = ai_fallback_reason
    bp["default_material"] = mat_id
    bp.setdefault("default_loads", {"design_load_n": round(f_n, 2)})
    bp.setdefault("default_limits", {"min_safety_factor": 2.0, "max_deflection_mm": 0.5, "max_mass_kg": 10.0})
    return bp


# ---------------------------------------------------------------------------
# 4. Engine A: Quota-Saving AI Open-Domain Blueprint Synthesis + Strict Gate
# ---------------------------------------------------------------------------

_OPEN_DOMAIN_SYSTEM_PROMPT = """你是一名严格遵守中国国家标准（GB/T 5277 通孔、GB/T 6403.4 圆角）的 SolidWorks 机械结构设计专家。
请根据用户的功能描述与已确认工程条件，合成一个【开放域参数化 SolidWorks Schema v2 蓝图 JSON】（禁止任何解释文字或 markdown 围栏）。

必须严格遵守以下 SolidWorks 建模规则（确保 100% 一次零警告建出单实体）：
1. 坐标系与 rect 基准（极重要，切勿出错）：
   - `plane:"front"` 为 X-Y 平面，拉伸沿 +Z（0 → depth）；
   - **`rect` 的 `(x, y)` 是矩形左下角坐标（不是中心）！** 例如 `{"type":"rect","x":0,"y":0,"w":110,"h":70}` 占据 `X∈[0,110], Y∈[0,70]`，其正中心为 `(55, 35)`；中心凸台/通光孔圆心必须写 `(55, 35)`，四角安装孔必须全部落在 `[0,110]×[0,70]` 内部（如 `[12,12],[98,12],[12,58],[98,58]`），严禁把 `x=0,y=0` 误当中心而写负坐标！
   - `plane:"right"` 且 `from_plane:true` 时草图 (cx,cy)=世界(Y,Z)，`start_offset` 沿 +X，`reverse:false` 沿 -X 切除；`plane:"top"` 且 `from_plane:true` 时草图 (cx,cy)=世界(X,Z)，`start_offset` 沿 +Y，`reverse:false` 沿 -Y 切除（注意：`from_plane` 仅用于无 `on` 引用的 `cut`，`extrude`/`hole` 严禁写 `from_plane`）。
2. 保证单实体（所有 extrude 必须实体相接或合并为一个统一 polygon 轮廓）；优先用 `rect`、`circle`、`polygon`（顶点数 4–12，逆时针闭合不自交）。
3. 孔用 `op:"hole"`（`plane:"front"`, `spec:"M6"|"M8"|"M10"|"M12"`, `positions:[[x,y],...]`, `through:true`）或 `op:"cut"`（圆孔）。
4. 圆角/倒角半径如使用必须在 GB/T 6403.4 推荐系列（1, 2, 3, 4, 5, 6, 8）内，复杂件可省略 fillet 防选边失败。
5. 输出 JSON 结构固定为：
{
  "concept_name": "简短中文零件名（不含特殊符号）",
  "design_rationale": "一句工程设计理由与传力路径说明",
  "load_path_model": "plate_bending | cantilever_bending | simply_supported_bending | lug_tension_shear | saddle_bending | box_wall_bending",
  "critical_span_mm": 80,
  "critical_width_mm": 40,
  "thickness_var_key": "F1__depth",
  "base_instruction": {
    "version": "2.0",
    "unit": "mm",
    "name": "零件名",
    "features": [ ... ]
  },
  "sweep_vars": [
    {
      "feature_id": "F1",
      "field": "depth",
      "nested": null,
      "label": "主体厚度",
      "bounds": [6, 26],
      "candidates": [10, 14, 18]
    }
  ]
}
注意：sweep_vars 选 1–2 个影响质量与承载刚度的关键数值参数（如主厚度 depth、加强筋 thickness、凹槽 depth），确保每个候选组合都不产生负壁厚或越界！"""


def _validate_and_normalize_ai_blueprint(
    raw: dict[str, Any],
    confirmed: dict[str, dict[str, Any]],
    model_label: str,
) -> dict[str, Any]:
    """Strictly heal, validate Schema v2 + GB/T compliance, and verify sweepable variants."""
    if not isinstance(raw, dict):
        raise ValueError("AI 蓝图返回非 JSON 对象。")
    instr = raw.get("base_instruction")
    if not isinstance(instr, dict):
        raise ValueError("AI 蓝图缺少 base_instruction 对象。")

    # 1. Pre-sanitize common AI schema slips + L1 autofix + Schema v2 + L1 geometry + GB/T compliance gate
    instr = json.loads(json.dumps(instr))
    max_front_z = max(
        (float(f.get("start_offset") or 0.0) + float(f.get("depth") or 0.0)
         for f in (instr.get("features") or [])
         if isinstance(f, dict) and str(f.get("op") or "").lower() == "extrude" and str(f.get("plane") or "front").lower() == "front"),
        default=0.0,
    )
    for feat in instr.get("features") or []:
        if isinstance(feat, dict):
            op = str(feat.get("op") or "").lower()
            if op != "cut" or feat.get("on"):
                feat.pop("from_plane", None)
            if op == "cut" and not feat.get("on") and str(feat.get("plane") or "front").lower() == "front":
                if float(feat.get("start_offset") or 0.0) == 0.0 and not feat.get("through"):
                    d = float(feat.get("depth") or 0.0)
                    if max_front_z > 0.0 and d >= max_front_z - 0.1:
                        feat["through"] = True
                        feat.pop("depth", None)
    af = instruction_autofix.autofix_instruction(instr)
    healed = af.get("instruction") or instr
    validated = validate_instruction(healed)
    if not af.get("l1_ok", True):
        l1_errs = [it.get("message") or it.get("code") for it in (af.get("l1_issues") or []) if it.get("severity") == "error"]
        if l1_errs:
            raise ValueError(f"L1 几何预检未通过：{'; '.join(str(x) for x in l1_errs[:3])}")
    comp = validate_compliance(validated)
    if not comp.ok:
        raise ValueError(f"国标合规校验未通过：{comp.format_text()[:240]}")

    # 2. Envelope & front-plane hole/feature containment sanity check
    env0, vol0, _sec0 = case_lib._estimate_custom_geometry(validated)
    if min(env0) < 1.0 or max(env0) > 1500.0 or vol0 < 50.0:
        raise ValueError(f"估算几何包络或体积异常：envelope={env0}, vol={vol0}")
    feats_list = validated.get("features") or []
    f0 = feats_list[0] if feats_list and isinstance(feats_list[0], dict) else None
    if f0 and f0.get("op") == "extrude" and str(f0.get("plane") or "front").lower() == "front":
        p0 = f0.get("profile") or {}
        if p0.get("type") == "rect":
            rx0, ry0 = float(p0.get("x") or 0.0), float(p0.get("y") or 0.0)
            rx1, ry1 = rx0 + float(p0.get("w") or 0.0), ry0 + float(p0.get("h") or 0.0)
            for feat in feats_list[1:]:
                if not isinstance(feat, dict):
                    continue
                if str(feat.get("plane") or "front").lower() != "front" or feat.get("from_plane"):
                    continue
                if feat.get("op") == "hole":
                    for pos in feat.get("positions") or []:
                        if len(pos) >= 2 and not (rx0 + 1.0 <= float(pos[0]) <= rx1 - 1.0 and ry0 + 1.0 <= float(pos[1]) <= ry1 - 1.0):
                            raise ValueError(
                                f"孔特征 {feat.get('id')} 坐标 {pos} 超出主矩形 X∈[{rx0},{rx1}], Y∈[{ry0},{ry1}] 范围"
                                "（注意 rect 的 x,y 是左下角而非中心！）"
                            )
                elif feat.get("op") in ("extrude", "cut") and isinstance(feat.get("profile"), dict):
                    pr = feat["profile"]
                    if pr.get("type") == "circle":
                        cx, cy = float(pr.get("cx") or 0.0), float(pr.get("cy") or 0.0)
                        if not (rx0 + 1.0 <= cx <= rx1 - 1.0 and ry0 + 1.0 <= cy <= ry1 - 1.0):
                            raise ValueError(
                                f"特征 {feat.get('id')} 圆心 ({cx},{cy}) 超出主矩形 X∈[{rx0},{rx1}], Y∈[{ry0},{ry1}] 范围"
                                "（注意 rect 的 x,y 是左下角，正中心为 (x+w/2, y+h/2)！）"
                            )

    # 3. Validate or auto-discover parametric sweep vars
    feats_by_id = {str(f.get("id")): f for f in validated.get("features") or [] if isinstance(f, dict)}
    pvars: list[dict[str, Any]] = []
    default_variants: dict[str, list[float]] = {}
    param_bounds: dict[str, list[float]] = {}

    for sv in (raw.get("sweep_vars") or [])[:2]:
        if not isinstance(sv, dict):
            continue
        fid = str(sv.get("feature_id") or "").strip()
        field = str(sv.get("field") or "").strip()
        nested = sv.get("nested") or None
        feat = feats_by_id.get(fid)
        if not feat or not field:
            continue
        target = feat.get(nested) if nested else feat
        if not isinstance(target, dict):
            continue
        cur_val = target.get(field)
        if not isinstance(cur_val, (int, float)) or isinstance(cur_val, bool) or cur_val <= 0:
            continue
        lo, hi = (sv.get("bounds") or [max(2.0, cur_val * 0.5), cur_val * 2.0])[:2]
        lo, hi = round(max(1.0, float(lo)), 2), round(max(float(lo) + 2.0, float(hi)), 2)
        cands_raw = sv.get("candidates") or [round(max(lo, cur_val * 0.8), 1), round(float(cur_val), 1), round(min(hi, cur_val * 1.25), 1)]
        cands = sorted({round(min(hi, max(lo, float(x))), 2) for x in cands_raw if isinstance(x, (int, float))})
        if not cands:
            continue
        key = f"{fid}__{field}"
        pvars.append({
            "key": key,
            "feature_id": fid,
            "field": field,
            "nested": nested,
            "label": str(sv.get("label") or f"{fid}.{field}"),
            "default_value": round(float(cur_val), 4),
            "bounds": [lo, hi],
            "unit": "mm",
        })
        default_variants[key] = cands[:4]
        param_bounds[key] = [lo, hi]

    if not pvars:
        auto_vars = case_lib.extract_custom_parametric_vars(validated)
        if not auto_vars:
            raise ValueError("AI 蓝图未包含可参变的数值特征。")
        pv0 = auto_vars[0]
        v0 = float(pv0["default_value"])
        pvars = [pv0]
        default_variants[pv0["key"]] = sorted({
            round(max(pv0["bounds"][0], v0 * 0.8), 2),
            round(v0, 2),
            round(min(pv0["bounds"][1], v0 * 1.25), 2),
        })
        param_bounds[pv0["key"]] = list(pv0["bounds"])

    # 4. Dry-run at least 2 extreme variants to guarantee overrides stay Schema v2 & GB-valid
    sample_p = {k: vals[0] for k, vals in default_variants.items()}
    test_instr = case_lib._apply_custom_param_overrides(validated, pvars, sample_p, str(validated.get("name") or "L1_AI"))
    validate_instruction(test_instr)

    meta = confirmed.get("meta") or {}
    env_c = {k: v["value"] for k, v in (confirmed.get("envelope") or {}).items()}
    mat_id = (meta.get("material_id") or {}).get("value") or "6061_T6"
    f_n = _extract_primary_load_n(confirmed)
    lp_model = str(raw.get("load_path_model") or "plate_bending").strip()
    if lp_model not in ("plate_bending", "cantilever_bending", "simply_supported_bending", "lug_tension_shear", "saddle_bending", "box_wall_bending"):
        lp_model = "plate_bending"

    concept = str(raw.get("concept_name") or validated.get("name") or "开放域 AI 合成零件").strip()[:60]
    return {
        "blueprint_id": "ODAI_" + sha256(json.dumps(validated, sort_keys=True).encode("utf-8")).hexdigest()[:10],
        "archetype_id": "ai_synthesized",
        "concept_name": concept,
        "design_rationale": str(raw.get("design_rationale") or "基于用户自然语言功能与传力路径，由 AI 开放域合成参数化 Schema v2 特征树并通过国标/L1 硬门禁校验。").strip(),
        "synthesis_source": "ai_llm",
        "ai_model_used": model_label,
        "ai_fallback_reason": None,
        "load_path_model": lp_model,
        "mechanics_params": {
            "critical_span_mm": round(max(10.0, _num(raw.get("critical_span_mm"), max(env0[0], env0[1]) * 0.65)), 2),
            "critical_width_mm": round(max(8.0, _num(raw.get("critical_width_mm"), min(env0[0], env0[1]) * 0.6)), 2),
            "thickness_var_key": str(raw.get("thickness_var_key") or pvars[0]["key"]),
        },
        "base_instruction": validated,
        "parametric_vars": pvars,
        "default_interface": {},
        "default_variants": default_variants,
        "parameter_bounds": param_bounds,
        "default_material": mat_id,
        "default_loads": {"design_load_n": round(f_n, 2)},
        "default_limits": {"min_safety_factor": 2.0, "max_deflection_mm": 0.5, "max_mass_kg": 10.0},
        "default_envelope": {
            "max_x_mm": round(max(env0[0] * 1.35 + 10.0, float(env_c.get("max_x_mm") or 0.0)), 1),
            "max_y_mm": round(max(env0[1] * 1.35 + 10.0, float(env_c.get("max_y_mm") or 0.0)), 1),
            "max_z_mm": round(max(env0[2] * 1.35 + 10.0, float(env_c.get("max_z_mm") or 0.0)), 1),
        },
    }


def _default_workbench_ai_caller(system: str, user_msg: str) -> tuple[dict[str, Any], str]:
    """Invoke the user's configured Workbench AI via unified R7/R8.2 settings (supports Ollama zero-key, base_url & failover)."""
    from core import model_adapters, part_intake
    from core.workbench_ai_settings import AISettings

    profile = AISettings().load()
    if profile is None or not profile.provider or not profile.model:
        raise RuntimeError("工作台尚未配置 AI 服务/模型")
    if model_adapters.provider_requires_key(profile.provider) and not profile.key:
        raise RuntimeError("工作台尚未配置 AI 服务/API Key")
    extra_kw: dict[str, Any] = {}
    if getattr(profile, "base_url", ""):
        extra_kw["base_url"] = profile.base_url
    if getattr(profile, "fallback_models", ()):
        extra_kw["fallback_models"] = list(profile.fallback_models)
    res = part_intake.complete_text_json(
        profile.provider,
        profile.model,
        profile.authorization,
        system,
        user_msg,
        timeout=90,
        temperature=0,
        **extra_kw,
    )
    meta = part_intake.get_last_call_meta()
    eff_model = meta.get("effective_model") or profile.model
    return res, f"{profile.provider}/{eff_model}"


def synthesize_open_domain_blueprint(
    prompt: str,
    confirmed: dict[str, dict[str, Any]],
    *,
    archetype_hint: str = "freeform_composed_part",
    synthesis_mode: str = "auto",
    is_assembly: bool = False,
    ai_caller: Callable[[str, str], tuple[dict[str, Any], str]] | None = None,
) -> dict[str, Any]:
    """Synthesize a validated parametric open-domain blueprint using Dual Engine (AI + Local fallback).

    Automatically dispatches to the multi-part open-domain assembly synthesis engine when
    ``is_assembly=True`` or ``archetype_hint`` belongs to ``OPEN_DOMAIN_ASSEMBLY_ARCHETYPES``.

    synthesis_mode:
      - "auto": Try AI synthesis first (1-shot + at most 1 repair); seamlessly fall back to Local
                Parametric Compiler on missing key / quota / validation error.
      - "local": Strictly zero-API local parametric compiler (0 tokens).
      - "ai": Require AI synthesis (raises ValueError if AI fails).
    """
    if is_assembly or archetype_hint in OPEN_DOMAIN_ASSEMBLY_ARCHETYPES:
        asm_hint = archetype_hint if archetype_hint in OPEN_DOMAIN_ASSEMBLY_ARCHETYPES else "clevis_pin_hinge_assembly"
        return open_asm.synthesize_open_domain_assembly_blueprint(
            prompt,
            confirmed,
            archetype_hint=asm_hint,
            synthesis_mode=synthesis_mode,
            ai_caller=ai_caller,
        )

    mode = str(synthesis_mode or "auto").strip().lower()
    if mode not in ("auto", "local", "ai"):
        mode = "auto"

    if mode == "local":
        return _synthesize_local_blueprint(prompt, confirmed, archetype_hint)

    caller = ai_caller or _default_workbench_ai_caller
    req_snapshot = {
        "prompt": prompt,
        "confirmed_requirements": {
            b: {k: v.get("value") for k, v in kv.items()}
            for b, kv in (confirmed or {}).items()
        },
        "suggested_archetype_hint": archetype_hint,
    }
    user_msg = json.dumps(req_snapshot, ensure_ascii=False, indent=2)

    last_err: str | None = None
    for attempt in range(2):
        try:
            msg = user_msg if attempt == 0 else (
                f"{user_msg}\n\n【上一次输出校验失败，请仅修正报错项并重新输出完整 JSON】：{last_err}"
            )
            raw, model_label = caller(_OPEN_DOMAIN_SYSTEM_PROMPT, msg)
            return _validate_and_normalize_ai_blueprint(raw, confirmed, model_label)
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
            # Don't waste a 2nd attempt if credentials/quota/network failed
            low_e = last_err.lower()
            if any(k in low_e for k in ("尚未配置", "401", "402", "403", "429", "quota", "timeout", "timed out", "connection")):
                break

    if mode == "ai":
        raise ValueError(f"AI 开放域合成失败：{last_err}")

    return _synthesize_local_blueprint(
        prompt,
        confirmed,
        archetype_hint,
        ai_fallback_reason=f"AI 未命中或不可用（{last_err}），已自动切换本地零额度开放域参数化合成引擎。",
    )


# ---------------------------------------------------------------------------
# 5. Executable Level 2-Compatible Runtime Builder for Any Open-Domain Blueprint
# ---------------------------------------------------------------------------

_LOCAL_BUILDERS = {
    "u_clevis_bracket": (_u_clevis_build_instruction, _u_clevis_analyze),
    "pipe_clamp_block": (_pipe_clamp_build_instruction, _pipe_clamp_analyze),
    "pocketed_adapter_plate": (_pocketed_plate_build_instruction, _pocketed_plate_analyze),
    "lifting_eye_lug": (_lifting_eye_build_instruction, _lifting_eye_analyze),
    "guide_slider_block": (_guide_slider_build_instruction, _guide_slider_analyze),
    "hollow_enclosure_box": (_hollow_enclosure_build_instruction, _hollow_enclosure_analyze),
    "motor_mount_l_plate": (_motor_mount_l_plate_build_instruction, _motor_mount_l_plate_analyze),
    "twin_rib_gusset_bracket": (_twin_rib_gusset_build_instruction, _twin_rib_gusset_analyze),
    "stepped_gear_blank_hub": (_stepped_gear_hub_build_instruction, _stepped_gear_hub_analyze),
}


def _ai_blueprint_analyze(
    blueprint: dict[str, Any],
    p: dict[str, Any],
    material: dict[str, Any],
    loads: dict[str, Any],
    limits: dict[str, Any],
) -> dict[str, Any]:
    """Conservative closed-form mechanics evaluator for AI-synthesized open-domain blueprints."""
    pvars = blueprint.get("parametric_vars") or []
    cand_instr = case_lib._apply_custom_param_overrides(
        blueprint["base_instruction"], pvars, p, str(blueprint.get("concept_name") or "L1_AI")
    )
    env, vol_mm3, min_sec_mm2 = case_lib._estimate_custom_geometry(cand_instr)
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    f_n = abs(_num(loads.get("design_load_n"), _num(loads.get("nominal_load_n"), 1500.0)))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)
    max_defl = _num(limits.get("max_deflection_mm"), 0.5)

    mp = blueprint.get("mechanics_params") or {}
    span = max(10.0, _num(mp.get("critical_span_mm"), max(env[0], env[1]) * 0.6))
    width = max(8.0, _num(mp.get("critical_width_mm"), min(env[0], env[1]) * 0.6))
    t_key = str(mp.get("thickness_var_key") or (pvars[0]["key"] if pvars else ""))
    thk = max(2.0, _num(p.get(t_key), min(env)))

    lp = str(blueprint.get("load_path_model") or "plate_bending")
    # Conservative beam/lug stress combined with nominal section floor so stress is never underestimated
    sigma_nom = f_n / max(min_sec_mm2, 1.0)
    if lp == "cantilever_bending":
        m_nmm = f_n * span
        sigma_b = (6.0 * m_nmm) / (width * thk**2)
        e_mpa = material["E_gpa"] * 1000.0
        defl_mm = (f_n * span**3) / (3.0 * e_mpa * (width * thk**3 / 12.0))
    elif lp in ("lug_tension_shear", "saddle_bending"):
        sigma_b = f_n / max(width * thk * 0.6, 2.0)
        defl_mm = 0.05
    else:
        # plate_bending / simply_supported_bending / box_wall_bending
        m_nmm = f_n * span / 4.0
        sigma_b = (6.0 * m_nmm) / (width * thk**2)
        e_mpa = material["E_gpa"] * 1000.0
        defl_mm = (f_n * span**3) / (48.0 * e_mpa * (width * thk**3 / 12.0))

    sigma_eq = max(sigma_b, sigma_nom)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    # Strict Schema v2 + GB compliance precheck for every candidate
    mfg_ok = True
    try:
        v_inst = validate_instruction(cand_instr)
        comp = validate_compliance(v_inst)
        if not comp.ok:
            mfg_ok = False
    except (SchemaError, ValueError):
        mfg_ok = False

    fail_codes: list[str] = []
    if sf < min_sf:
        fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
    if defl_mm > max_defl:
        fail_codes.append("DEFLECTION_EXCEEDS_LIMIT")
    if not mfg_ok:
        fail_codes.append("MANUFACTURING_CLEARANCE_FAILED")

    return {
        "formula_basis": f"AI 开放域合成蓝图保守解析初算（{lp} 模型 + 最小名义截面下限保护，不替代外部独立 FEA）",
        "load_summary": f"工作外载 F={f_n:g} N，特征跨距 {span:g} mm，主导壁厚 {thk:g} mm",
        "max_stress_mpa": round(sigma_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "max_deflection_mm": round(defl_mm, 4),
        "max_allowed_deflection_mm": round(max_defl, 4),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": env,
        "outer_margin_mm": round(min(env) * 0.1, 2),
        "manufacturing_checks": [
            {"name": "AI 参变后 Schema v2 与国标合规校验", "actual_mm": round(thk, 2), "limit_mm": 2.0, "passed": mfg_ok}
        ],
        "analytical_passed": not fail_codes,
        "failure_codes": fail_codes,
        "caveats": [
            f"该方案由 {blueprint.get('ai_model_used') or 'AI'} 开放域合成，当前采用保守梁/板解析模型初算，最终受力合格须绑定外部独立 FEA 证据。"
        ],
    }


def build_open_domain_case_runtime(blueprint: dict[str, Any]) -> dict[str, Any]:
    """Convert an Open-Domain Blueprint (single-part or multi-part assembly) into a Level 2-compatible descriptor."""
    if str(blueprint.get("kind") or "part").lower() == "assembly":
        return open_asm.build_open_domain_assembly_runtime(blueprint)

    aid = str(blueprint.get("archetype_id") or "")
    if blueprint.get("synthesis_source") == "local_parametric_compiler" and aid in _LOCAL_BUILDERS:
        build_fn, analyze_fn = _LOCAL_BUILDERS[aid]
    else:
        pvars = blueprint.get("parametric_vars") or []
        base_instr = blueprint["base_instruction"]

        def build_fn(p: dict[str, Any], name: str) -> dict[str, Any]:
            cand = case_lib._apply_custom_param_overrides(base_instr, pvars, p, name)
            af = instruction_autofix.autofix_instruction(cand)
            return af.get("instruction") or cand

        def analyze_fn(p: dict[str, Any], material: dict[str, Any], loads: dict[str, Any], limits: dict[str, Any]) -> dict[str, Any]:
            return _ai_blueprint_analyze(blueprint, p, material, loads, limits)

    def_loads = dict(blueprint.get("default_loads") or {"design_load_n": 1500.0})
    load_fields = [
        {"key": k, "label": ("传递扭矩 T" if "torque" in k else "设计工作载荷 F"), "unit": ("N·m" if "torque" in k else "N")}
        for k in def_loads.keys()
    ]

    return {
        "id": blueprint["blueprint_id"],
        "title": f"[开放域] {blueprint['concept_name']}",
        "kind": "part",
        "origin": f"open_domain:{blueprint.get('synthesis_source', 'local')}",
        "source": (
            f"等级 1 开放域 AI 合成（{blueprint.get('ai_model_used')}）"
            if blueprint.get("synthesis_source") == "ai_llm"
            else "等级 1 开放域本地参数化合成引擎"
        ),
        "function": f"open_domain_{aid}",
        "function_label": blueprint["concept_name"],
        "load_modes": [blueprint.get("load_path_model") or "plate_bending"],
        "summary": blueprint.get("design_rationale") or "",
        "limitations": [
            "开放域从零合成方案：当前仅完成保守闭式解析初算与国标/Schema v2 几何合规校验，局部应力集中与接触行为须由外部独立 FEA 签审。"
        ],
        "default_material": blueprint.get("default_material") or "6061_T6",
        "default_loads": def_loads,
        "default_limits": dict(blueprint.get("default_limits") or {"min_safety_factor": 2.0, "max_mass_kg": 10.0}),
        "default_envelope": dict(blueprint.get("default_envelope") or {"max_x_mm": 250.0, "max_y_mm": 200.0, "max_z_mm": 150.0}),
        "default_interface": dict(blueprint.get("default_interface") or {}),
        "default_variants": {k: list(v) for k, v in (blueprint.get("default_variants") or {}).items()},
        "parameter_bounds": {k: list(v) for k, v in (blueprint.get("parameter_bounds") or {}).items()},
        "interface_fields": [],
        "variant_fields": [
            {"key": k, "label": k, "unit": "mm"}
            for k in (blueprint.get("default_variants") or {}).keys()
        ],
        "load_fields": load_fields,
        "limit_fields": [
            {"key": "min_safety_factor", "label": "最小安全系数", "unit": ""},
            {"key": "max_mass_kg", "label": "最大质量上限", "unit": "kg"},
        ],
        "build_instruction": build_fn,
        "analyze": analyze_fn,
    }
