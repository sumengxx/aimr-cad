# -*- coding: utf-8 -*-
"""Unified Provider-Agnostic AI Modeling Protocol & 5-Stage State Machine (v4.4 Stage B).

Ensures that ANY connected LLM (OpenAI, DeepSeek, Qwen/DashScope, Gemini/Claude relays,
or local OpenAI-compatible gateways) flows through the EXACT same deterministic funnel:

  1. `INTAKE_PARSE`  — Extract text/content-blocks, strip `<think>` reasoning tags,
                       repair dirty JSON syntax, unwrap common envelopes, apply safe
                       structural alias normalization, and log every mutation.
  2. `CLARIFY`       — Hard-stop gate for missing dimensions, `review_reasons`,
                       `out_of_scope`, or non-mm unit conflicts (NEVER silently guess!).
  3. `SPEC_CONFIRM`  — Run deterministic `instruction_autofix` + Schema v2 validation +
                       GB/T compliance check and emit an auditable Spec Confirmation Card.
  4. `BUILD`         — Optional pluggable CAD build step (OpenCASCADE / SolidWorks),
                       invoked only when `ready_to_build` and `confirmed` are both True.
  5. `AUDIT_REPAIR`  — Strictly bounded auto-repair loop (default `max_repair_rounds=2`),
                       sending structured diagnostics back to the provider adapter when
                       schema/L1/compliance/build errors occur.

Zero network calls by default; 100% deterministic & replay-testable offline.
"""

from __future__ import annotations

from copy import deepcopy
import json
import re
from typing import Any, Callable

from ai.instruction_schema import parse_json_object
from core import instruction_autofix

# Explicit lifecycle constants
STAGE_INTAKE_PARSE = "INTAKE_PARSE"
STAGE_CLARIFY = "CLARIFY"
STAGE_SPEC_CONFIRM = "SPEC_CONFIRM"
STAGE_BUILD = "BUILD"
STAGE_AUDIT_REPAIR = "AUDIT_REPAIR"
STAGE_POST_BUILD_VERIFY = "POST_BUILD_VERIFY"
STAGE_POST_BUILD_REPAIR = "POST_BUILD_REPAIR"

MAX_ALLOWED_REPAIR_ROUNDS = 2

_ENVELOPE_KEYS = ("instruction", "model", "cad_instruction", "result", "spec", "data")

_MM_UNIT_ALIASES = frozenset({"mm", "millimeter", "millimeters", "millimetre", "millimetres", "毫米"})
_REVIEW_FIELDS = {
    "review_reasons": "model_review_required",
    "missing_dimensions": "missing_dimensions",
    "missing_dims": "missing_dimensions",
    "missing_info": "missing_dimensions",
    "clarify_questions": "clarify_requested",
    "questions": "clarify_requested",
    "clarification_needed": "clarify_requested",
    "inferred_dimensions": "ai_inferred_dimension",
    "assumed_dimensions": "unconfirmed_assumption",
}
_NON_MM_UNIT_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(cm|m|in|inch|inches|厘米|米|英寸)\s*$", re.IGNORECASE)
_MM_VALUE_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(?:mm|毫米)?\s*$", re.IGNORECASE)

_OP_ALIASES: dict[str, str] = {
    "boss_extrude": "extrude",
    "extrude_boss": "extrude",
    "pad": "extrude",
    "extrusion": "extrude",
    "cut_extrude": "cut",
    "extrude_cut": "cut",
    "pocket": "cut",
    "revolve_boss": "revolve",
    "revolve_cut": "revolve",
    "holes": "hole",
    "drill": "hole",
    "fillets": "fillet",
    "round": "fillet",
    "chamfers": "chamfer",
    "bevel": "chamfer",
    "linear_pattern": "pattern",
    "circular_pattern": "pattern",
    "shell_out": "shell",
    "hollow": "shell",
    "mirror_body": "mirror",
    "loft_boss": "loft",
    "sweep_boss": "sweep",
    "rib_feature": "rib",
    "helical_sweep": "helix",
    "spring": "helix",
}

_PLANE_ALIASES: dict[str, str] = {
    "front": "front",
    "front plane": "front",
    "前视基准面": "front",
    "前视图": "front",
    "xy": "front",
    "top": "top",
    "top plane": "top",
    "上视基准面": "top",
    "俯视图": "top",
    "xz": "top",
    "right": "right",
    "right plane": "right",
    "右视基准面": "right",
    "右视图": "right",
    "yz": "right",
}

_NUMERIC_FEATURE_KEYS = frozenset({
    "depth", "start_offset", "draft_angle", "tilt_angle", "diameter", "cb_diameter",
    "cb_depth", "cs_diameter", "cs_angle", "thread_diameter", "tap_drill",
    "radius", "distance", "angle", "spacing", "thickness", "pitch", "turns",
    "wire_diameter", "coil_diameter", "major_diameter", "minor_diameter",
    "groove_width", "groove_depth", "bend_radius", "k_factor", "flange_width",
})
_NUMERIC_PROFILE_KEYS = frozenset({"x", "y", "w", "h", "cx", "cy", "r", "width", "height", "radius", "diameter"})


def extract_provider_text(raw_response: Any) -> str:
    """Normalize text output from OpenAI SDK objects, dicts, content-block lists, or plain strings."""
    if raw_response is None:
        return ""
    if isinstance(raw_response, str):
        return raw_response
    if isinstance(raw_response, bytes):
        return raw_response.decode("utf-8", errors="replace")
    # OpenAI SDK ChatCompletion object
    choices = getattr(raw_response, "choices", None)
    if choices:
        msg = getattr(choices[0], "message", None)
        content = getattr(msg, "content", None) if msg is not None else None
        if content is not None:
            return extract_provider_text(content)
    # Dict response payload (OpenAI / Gemini / Claude compatible)
    if isinstance(raw_response, dict):
        if "choices" in raw_response and isinstance(raw_response["choices"], list) and raw_response["choices"]:
            msg = raw_response["choices"][0].get("message") or raw_response["choices"][0].get("delta") or {}
            if isinstance(msg, dict) and msg.get("content") is not None:
                return extract_provider_text(msg["content"])
        if "content" in raw_response and not ("features" in raw_response or "base_feature" in raw_response):
            return extract_provider_text(raw_response["content"])
        return json.dumps(raw_response, ensure_ascii=False)
    # List of multimodal/text content blocks: [{"type": "text", "text": "..."}]
    if isinstance(raw_response, list):
        chunks: list[str] = []
        for item in raw_response:
            if isinstance(item, str):
                chunks.append(item)
            elif isinstance(item, dict):
                itype = str(item.get("type") or "").lower()
                if itype in ("thinking", "reasoning"):
                    continue
                txt = item.get("text")
                if isinstance(txt, str):
                    chunks.append(txt)
        return "\n".join(chunks)
    return str(raw_response)


def extract_provider_json(raw_response: Any) -> dict[str, Any]:
    """Extract a clean JSON dict from any provider response format."""
    if isinstance(raw_response, dict) and any(
        k in raw_response for k in ("features", "base_feature", "version", "ops", *_ENVELOPE_KEYS)
    ) and "choices" not in raw_response:
        return deepcopy(raw_response)
    text = extract_provider_text(raw_response)
    return parse_json_object(text)


def _coerce_mm_scalar(val: Any, path: str, normalizations: list[str], blockers: list[dict[str, Any]]) -> Any:
    """Safely parse `'120 mm'` / `'8毫米'` / `'25'` strings; block non-mm units without guessing."""
    if isinstance(val, bool) or val is None:
        return val
    if isinstance(val, (int, float)):
        return val
    if not isinstance(val, str):
        return val
    s = val.strip()
    if not s:
        return val
    m_non = _NON_MM_UNIT_RE.match(s)
    if m_non:
        blockers.append({
            "code": "field_unit_conflict",
            "path": path,
            "value": s,
            "message": f"字段 {path} 使用了非毫米单位（{s}），为避免换算误判请确认毫米数值。",
        })
        return val
    m_mm = _MM_VALUE_RE.match(s)
    if m_mm:
        num = float(m_mm.group(1))
        if num.is_integer() and "." not in m_mm.group(1):
            num = int(num)
        normalizations.append(f"{path}: '{s}' -> {num}")
        return num
    return val


def _normalize_profile(prof: Any, prefix: str, normalizations: list[str], blockers: list[dict[str, Any]]) -> Any:
    if not isinstance(prof, dict):
        return prof
    out = dict(prof)
    for k in list(out):
        if k in _NUMERIC_PROFILE_KEYS:
            out[k] = _coerce_mm_scalar(out[k], f"{prefix}.{k}", normalizations, blockers)
    ptype = str(out.get("type") or "").lower()
    # Normalize circle aliases: diameter/radius -> r, x/y -> cx/cy
    if ptype == "circle":
        if "r" not in out and isinstance(out.get("diameter"), (int, float)):
            out["r"] = round(float(out.pop("diameter")) / 2.0, 6)
            normalizations.append(f"{prefix}: diameter -> r={out['r']}")
        elif "r" not in out and isinstance(out.get("radius"), (int, float)):
            out["r"] = float(out.pop("radius"))
            normalizations.append(f"{prefix}: radius -> r={out['r']}")
        if "cx" not in out and isinstance(out.get("x"), (int, float)):
            out["cx"] = float(out.pop("x"))
            normalizations.append(f"{prefix}: x -> cx")
        if "cy" not in out and isinstance(out.get("y"), (int, float)):
            out["cy"] = float(out.pop("y"))
            normalizations.append(f"{prefix}: y -> cy")
    if ptype == "rect":
        if "width" in out and "w" not in out:
            out["w"] = out.pop("width")
            normalizations.append(f"{prefix}: width -> w")
        if "height" in out and "h" not in out:
            out["h"] = out.pop("height")
            normalizations.append(f"{prefix}: height -> h")
        if {"x0", "y0", "x1", "y1"} <= out.keys() and "w" not in out:
            if all(isinstance(out[k], (int, float)) for k in ("x0", "y0", "x1", "y1")):
                x0, y0, x1, y1 = float(out.pop("x0")), float(out.pop("y0")), float(out.pop("x1")), float(out.pop("y1"))
                out["x"], out["y"] = min(x0, x1), min(y0, y1)
                out["w"], out["h"] = round(abs(x1 - x0), 6), round(abs(y1 - y0), 6)
                normalizations.append(f"{prefix}: (x0,y0,x1,y1) -> (x,y,w,h)")
    return out


def _unwrap_instruction(data, normalizations, blockers):
    """Keep every layer's constraints, even if the innermost object has empty defaults."""
    layers = [("", data)]
    while "features" not in data and "base_feature" not in data:
        key = next((k for k in _ENVELOPE_KEYS if isinstance(data.get(k), dict)
                    and any(k2 in data[k] for k2 in ("features", "base_feature", *_ENVELOPE_KEYS))), None)
        if key is None:
            break
        data = data[key]
        layers.append((layers[-1][0] + key + ".", data))
        normalizations.append(f"解包外层信封字段 '{key}'")

    reviews = {field: [] for field in _REVIEW_FIELDS}
    scope_reasons = []
    units = []
    for path, layer in layers:
        if layer.get("out_of_scope") is True:
            reason = str(layer.get("out_of_scope_reason") or "模型判定该结构超出参数化建模范围。")
            scope_reasons.append(reason)
            blockers.append({"code": "out_of_scope", "path": path + "out_of_scope", "message": reason})
        # A replayed protocol response may carry the decision outside its feature tree.
        card = layer.get("spec_card")
        if (layer.get("protocol_status") in ("clarify_required", "audit_failed")
                or layer.get("clarify_blockers")
                or (isinstance(card, dict) and card.get("ready_to_build") is False)):
            reason = "该方案还有待确认或未通过的检查项，请复核后重新生成。"
            reviews["review_reasons"].append(reason)
            blockers.append({"code": "unresolved_spec", "path": path + "spec_card", "message": reason})
        for field, code in _REVIEW_FIELDS.items():
            items = layer.get(field)
            for item in items if isinstance(items, list) else [items]:
                text = str(item or "").strip()
                if text and text not in reviews[field]:
                    reviews[field].append(text)
                    blockers.append({"code": code, "path": path + field, "message": text})
        for key in ("unit", "units"):
            if key in layer:
                units.append((path + key, layer[key]))

    if scope_reasons:
        data.update(out_of_scope=True, out_of_scope_reason="；".join(dict.fromkeys(scope_reasons)))
    if units:
        # Never allow a nested mm default to hide an explicit outer declaration.
        declared = {path: str(value or "").strip().lower() for path, value in units}
        distinct = {"mm" if u in _MM_UNIT_ALIASES else u for u in declared.values()}
        if len(distinct) > 1:
            reason = "单位声明冲突，请确认毫米尺寸。" + "，".join(f"{k}={v}" for k, v in units)
            blockers.append({"code": "unit_conflict", "path": "unit", "message": reason})
            reviews["review_reasons"].append(reason)
        data.pop("units", None)
        data["unit"] = units[-1][1]
        if len(units) > 1 or units[0][0] != layers[-1][0] + "unit":
            normalizations.append("核对单位声明 " + "，".join(f"{k}={v}" for k, v in units))
    for field, items in reviews.items():
        if items:
            data[field] = items
    return data


def normalize_instruction_payload(raw_obj: dict[str, Any]) -> dict[str, Any]:
    """Deterministically normalize structural aliases & audit unit/missing-dimension blockers.

    NEVER fabricates missing critical dimensions or silently converts non-mm units.
    Returns:
      {
        "instruction": dict,
        "normalizations": list[str],
        "clarify_blockers": list[dict],
        "provenance": dict,
      }
    """
    if not isinstance(raw_obj, dict):
        raise ValueError("建模协议载荷必须是 JSON 对象。")

    normalizations: list[str] = []
    blockers: list[dict[str, Any]] = []
    data = _unwrap_instruction(deepcopy(raw_obj), normalizations, blockers)

    # 3. Version / name / unit canonicalization
    raw_ver = data.get("version")
    if raw_ver is None and isinstance(data.get("features"), list):
        data["version"] = "2.0"
        normalizations.append("补齐缺失 version='2.0'")
    elif raw_ver is not None:
        vs = str(raw_ver).strip().lower().lstrip("v")
        if vs in ("2", "2.0"):
            if raw_ver != "2.0":
                data["version"] = "2.0"
                normalizations.append(f"version: {raw_ver!r} -> '2.0'")
        elif vs in ("1", "1.0"):
            if raw_ver != "1.0":
                data["version"] = "1.0"
                normalizations.append(f"version: {raw_ver!r} -> '1.0'")

    if "name" not in data:
        for alias in ("part_name", "title", "model_name"):
            if isinstance(data.get(alias), str) and data[alias].strip():
                data["name"] = data.pop(alias).strip()
                normalizations.append(f"{alias} -> name")
                break

    raw_unit = data.get("unit")
    if raw_unit is None:
        if "features" in data or "base_feature" in data:
            blockers.append({"code": "unit_missing", "path": "unit",
                             "message": "建模指令未注明单位，请确认所有长度均为毫米。"})
    else:
        u_norm = str(raw_unit).strip().lower()
        if u_norm in _MM_UNIT_ALIASES:
            if raw_unit != "mm":
                data["unit"] = "mm"
                normalizations.append(f"unit: {raw_unit!r} -> 'mm'")
        else:
            blockers.append({
                "code": "unit_not_mm",
                "path": "unit",
                "value": str(raw_unit),
                "message": f"顶层单位为 '{raw_unit}' 而非毫米 (mm)，请先确认是否统一换算为毫米后再建模。",
            })

    # 4. Feature-tree safe alias normalization (Schema v2)
    features = data.get("features")
    if isinstance(features, list):
        norm_feats: list[Any] = []
        used_ids: set[str] = set()
        for idx, feat in enumerate(features):
            if not isinstance(feat, dict):
                norm_feats.append(feat)
                continue
            f = dict(feat)
            fid = str(f.get("id") or "").strip()
            if not fid:
                candidate = f"F{idx + 1}"
                while candidate in used_ids:
                    candidate += "_"
                f["id"] = candidate
                normalizations.append(f"features[{idx}]: 补齐缺失 id='{candidate}'")
            used_ids.add(str(f["id"]))
            prefix = f"features[{idx}]({f['id']})"
            for node, location in ((f, prefix), (f.get("profile"), prefix + ".profile")):
                if isinstance(node, dict):
                    for key in ("unit", "units"):
                        if key in node and str(node[key]).strip().lower() not in _MM_UNIT_ALIASES:
                            blockers.append({"code": "field_unit_conflict", "path": location + "." + key,
                                             "message": f"{location} 的单位为 {node[key]}，请确认毫米尺寸。"})

            raw_op = str(f.get("op") or "").strip().lower()
            if raw_op in _OP_ALIASES:
                mapped = _OP_ALIASES[raw_op]
                if raw_op in ("linear_pattern", "circular_pattern") and "type" not in f:
                    f["type"] = "linear" if raw_op == "linear_pattern" else "circular"
                if raw_op == "revolve_cut" and "cut" not in f:
                    f["cut"] = True
                f["op"] = mapped
                normalizations.append(f"{prefix}.op: '{raw_op}' -> '{mapped}'")
            elif raw_op and f.get("op") != raw_op:
                f["op"] = raw_op
                normalizations.append(f"{prefix}.op 规范为小写 '{raw_op}'")

            raw_plane = f.get("plane")
            if isinstance(raw_plane, str):
                p_key = raw_plane.strip().lower()
                if p_key in _PLANE_ALIASES and raw_plane != _PLANE_ALIASES[p_key]:
                    f["plane"] = _PLANE_ALIASES[p_key]
                    normalizations.append(f"{prefix}.plane: '{raw_plane}' -> '{f['plane']}'")

            for k in list(f):
                if k in _NUMERIC_FEATURE_KEYS:
                    f[k] = _coerce_mm_scalar(f[k], f"{prefix}.{k}", normalizations, blockers)

            if "profile" in f:
                f["profile"] = _normalize_profile(f["profile"], f"{prefix}.profile", normalizations, blockers)

            if isinstance(f.get("positions"), list):
                if (
                    len(f["positions"]) == 2
                    and all(isinstance(v, (int, float, str)) and not isinstance(v, bool) for v in f["positions"])
                    and not any(isinstance(v, (list, tuple)) for v in f["positions"])
                ):
                    p0 = _coerce_mm_scalar(f["positions"][0], f"{prefix}.positions[0]", normalizations, blockers)
                    p1 = _coerce_mm_scalar(f["positions"][1], f"{prefix}.positions[1]", normalizations, blockers)
                    if isinstance(p0, (int, float)) and isinstance(p1, (int, float)):
                        f["positions"] = [[p0, p1]]
                        normalizations.append(f"{prefix}.positions: 单点 [x,y] -> [[x,y]]")
                else:
                    new_pos = []
                    for pi, pt in enumerate(f["positions"]):
                        if isinstance(pt, (list, tuple)) and len(pt) == 2:
                            new_pos.append([
                                _coerce_mm_scalar(pt[0], f"{prefix}.positions[{pi}][0]", normalizations, blockers),
                                _coerce_mm_scalar(pt[1], f"{prefix}.positions[{pi}][1]", normalizations, blockers),
                            ])
                        else:
                            new_pos.append(pt)
                    f["positions"] = new_pos

            norm_feats.append(f)
        data["features"] = norm_feats

    provenance = {
        "source": "model_output",
        "normalization_count": len(normalizations),
        "blocker_count": len(blockers),
    }
    return {
        "instruction": data,
        "normalizations": normalizations,
        "clarify_blockers": blockers,
        "provenance": provenance,
    }


def build_spec_confirmation_card(
    instruction: dict[str, Any],
    auto_report: dict[str, Any],
    *,
    normalizations: list[str] | None = None,
    clarify_blockers: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create a structured Spec Confirmation Card for UI/API inspection before CAD execution."""
    feats = instruction.get("features") if isinstance(instruction.get("features"), list) else []
    summary = []
    for f in feats:
        if isinstance(f, dict):
            summary.append({
                "id": f.get("id"),
                "op": f.get("op"),
                "plane": f.get("plane") or f.get("on"),
                "depth": f.get("depth"),
            })
    blockers = list(clarify_blockers or [])
    raw_prov = instruction.get("parameter_provenance") if isinstance(instruction.get("parameter_provenance"), list) else []
    prov_counts = {"user_explicit": 0, "drawing_explicit": 0, "derived_exact": 0, "handbook_default": 0, "ai_inferred": 0, "missing": 0}
    for entry in raw_prov:
        if isinstance(entry, dict):
            orig = str(entry.get("origin") or "user_explicit").strip().lower()
            prov_counts[orig] = prov_counts.get(orig, 0) + 1
    if prov_counts.get("ai_inferred", 0) > 0:
        blockers.append({
            "code": "ai_inferred_dimension",
            "path": "parameter_provenance",
            "message": f"存在 {prov_counts['ai_inferred']} 项 AI 推测尺寸未经人工确认，请补充真实尺寸或显式确认后再建模。",
        })
    if prov_counts.get("missing", 0) > 0:
        blockers.append({
            "code": "missing_dimensions",
            "path": "parameter_provenance",
            "message": f"存在 {prov_counts['missing']} 项缺失关键尺寸，请补充完整后再建模。",
        })
    ready = (
        not blockers
        and bool(auto_report.get("l1_ok"))
        and bool(auto_report.get("compliance_ok"))
        and not auto_report.get("schema_errors")
    )
    return {
        "name": instruction.get("name") or "未命名零件",
        "version": instruction.get("version"),
        "unit": instruction.get("unit"),
        "feature_count": len(feats),
        "feature_summary": summary,
        "ready_to_build": ready,
        "schema_errors": list(auto_report.get("schema_errors") or []),
        "l1_ok": bool(auto_report.get("l1_ok")),
        "l1_issues": list(auto_report.get("l1_issues") or []),
        "compliance_ok": bool(auto_report.get("compliance_ok")),
        "compliance_text": str(auto_report.get("compliance_text") or ""),
        "provenance": {
            "normalizations": list(normalizations or []),
            "l1_autofixes": list(auto_report.get("fixes") or []),
            "clarify_blockers": blockers,
            "parameter_counts": prov_counts,
            "parameter_entries": raw_prov,
        },
    }


def _hint_for_protocol_error(code: str, message: str) -> str:
    """R12.6 Generate actionable repair hints for Schema v2 & L1 audit failures."""
    c = str(code or "").upper()
    m = str(message or "")
    if c == "DISJOINT_MERGED_BODY" or "悬空" in m or "分离" in m:
        return "确认 merge=true 的加料实体在起止坐标处与已有实体存在有效面接触（如 L 形立墙底面紧贴底板顶面 Z=底厚），避免悬空产生多实体。"
    if c == "THROUGH_HOLE_BURIED_BY_UPPER_BOSS":
        return "把所有加料凸台/阶梯段（extrude）移到通孔（hole）特征之前，或对需要贯通总高的通孔在全部加料完成后再打孔。"
    if c in ("DATUM_CUT_NO_INTERSECTION", "AIR_CUT_HOLE", "HOLE_OUTSIDE_FACE"):
        return "核对基准面与局部坐标映射（front=(X,Y)沿Z, top=(X,+Z)沿Y, right=(Y,Z)沿X），确认 start_offset、reverse 与轮廓/孔位落在目标实体内部。"
    if "REVOLVE" in m.upper() or "AXIS" in c or "旋转轴" in m:
        return "绕全局 Z 轴回转的同轴阶梯轴/空心轴请用 plane:'right'+axis:'z'，或直接用 plane:'front' 同轴圆形逐段拉伸加通孔。"
    if "PROFILE" in m.upper() or "RECT" in m.upper() or "CIRCLE" in m.upper():
        return "核对 profile 必填字段：rect 须用 {x,y,w,h}，circle 须用 {cx,cy,r}，path 须首尾闭合且无自交。"
    if "GB/T 6403.4" in m or "FILLET" in c or "CHAMFER" in c:
        return "fillet/chamfer 仅允许 GB/T 6403.4 表 1 半径值(0.1~8.0)；>8 mm 圆弧请画入草图 path，且未要求时不得擅自添加圆角/倒角。"
    return "对照报错字段与坐标系映射定点修正对应特征，保留其他正确特征与单位声明。"


def _build_protocol_failure_summary(
    status: str,
    *,
    stage: str = "",
    error: str | None = None,
    blockers: list[dict[str, Any]] | None = None,
    auto: dict[str, Any] | None = None,
    build_result: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], str | None, list[str]]:
    """R12.6 Always produce structured failure_reasons, actionable_hints, and non-empty error summary on failures."""
    reasons: list[dict[str, Any]] = []
    hints: list[str] = []

    def _add_hint(h: str) -> None:
        hs = str(h or "").strip()
        if hs and hs not in hints:
            hints.append(hs)

    if status in ("ready_to_build", "built"):
        return [], None, []

    if error:
        h = _hint_for_protocol_error(status, error)
        reasons.append({
            "stage": stage or STAGE_INTAKE_PARSE,
            "category": status,
            "code": status.upper(),
            "feature": None,
            "message": str(error),
            "hint": h,
        })
        _add_hint(h)

    for b in (blockers or []):
        if not isinstance(b, dict):
            continue
        code = str(b.get("code") or "clarify_blocker")
        msg = str(b.get("message") or code)
        reasons.append({
            "stage": STAGE_CLARIFY,
            "category": "clarify",
            "code": code,
            "feature": b.get("path"),
            "message": msg,
            "hint": "请补充缺失或冲突的原始尺寸/单位，严禁模型自行猜测。",
        })
        _add_hint("请补充缺失或冲突的原始尺寸/单位，严禁模型自行猜测。")

    if isinstance(auto, dict):
        for se in (auto.get("schema_errors") or []):
            msg = str(se)
            h = _hint_for_protocol_error("SCHEMA_ERROR", msg)
            reasons.append({
                "stage": STAGE_SPEC_CONFIRM,
                "category": "schema",
                "code": "SCHEMA_ERROR",
                "feature": None,
                "message": msg,
                "hint": h,
            })
            _add_hint(h)
        for li in (auto.get("l1_issues") or []):
            if not isinstance(li, dict) or li.get("severity") != "error":
                continue
            code = str(li.get("code") or "L1_ERROR")
            msg = str(li.get("message") or code)
            h = _hint_for_protocol_error(code, msg)
            reasons.append({
                "stage": STAGE_SPEC_CONFIRM,
                "category": "l1_audit",
                "code": code,
                "feature": li.get("feature"),
                "message": msg,
                "hint": h,
            })
            _add_hint(h)
        if auto.get("compliance_ok") is False:
            cmsg = str(auto.get("compliance_text") or "国标合规校验未通过").strip()
            h = _hint_for_protocol_error("COMPLIANCE_ERROR", cmsg)
            reasons.append({
                "stage": STAGE_SPEC_CONFIRM,
                "category": "compliance",
                "code": "COMPLIANCE_ERROR",
                "feature": None,
                "message": cmsg,
                "hint": h,
            })
            _add_hint(h)

    if status == "build_failed" and isinstance(build_result, dict):
        berr = str(build_result.get("error") or "").strip()
        if not berr and build_result.get("warnings"):
            berr = "；".join(str(w) for w in build_result["warnings"][:3])
        if berr:
            h = _hint_for_protocol_error("BUILD_ERROR", berr)
            reasons.append({
                "stage": STAGE_BUILD,
                "category": "build",
                "code": "BUILD_ERROR",
                "feature": None,
                "message": berr,
                "hint": h,
            })
            _add_hint(h)

    if reasons:
        summary = "；".join(f"[{r['code']}] {r['message']}" for r in reasons[:6])[:900]
    else:
        summary = f"[{status.upper()}] 协议门禁未通过（未提供具体子错误）"
        reasons.append({
            "stage": stage or STAGE_SPEC_CONFIRM,
            "category": status,
            "code": status.upper(),
            "feature": None,
            "message": summary,
            "hint": "请检查建模指令结构与特征参数。",
        })
    return reasons, summary, hints


def _collect_repair_diagnostics(auto_report: dict[str, Any], build_error: str | None = None) -> tuple[str, dict[str, Any]]:
    reasons, summary, hints = _build_protocol_failure_summary(
        "build_failed" if build_error else "audit_failed",
        stage=STAGE_BUILD if build_error else STAGE_SPEC_CONFIRM,
        auto=auto_report,
        build_result={"error": build_error} if build_error else None,
    )
    msg_parts = [summary] if summary else []
    if hints:
        msg_parts.append("修复指引：" + "；".join(hints[:3]))
    detail = {
        "schema_errors": auto_report.get("schema_errors") or [],
        "l1_issues": auto_report.get("l1_issues") or [],
        "compliance_ok": auto_report.get("compliance_ok"),
        "compliance_text": auto_report.get("compliance_text") or "",
        "build_error": build_error,
        "failure_reasons": reasons,
        "actionable_hints": hints,
    }
    return " | ".join(msg_parts)[:1000], detail


def _is_candidate_better(new_auto: dict[str, Any], old_auto: dict[str, Any]) -> bool:
    def _rank(a: dict[str, Any]) -> tuple[int, int, int, int]:
        schema_ok = 1 if not a.get("schema_errors") else 0
        l1_ok = 1 if a.get("l1_ok") else 0
        comp_ok = 1 if a.get("compliance_ok") else 0
        err_count = len(a.get("schema_errors") or []) + sum(
            1 for i in (a.get("l1_issues") or []) if i.get("severity") == "error"
        )
        return (schema_ok + l1_ok + comp_ok, schema_ok, l1_ok, -err_count)
    return _rank(new_auto) > _rank(old_auto)


def run_modeling_protocol(
    raw_response: Any,
    *,
    provider: str = "unknown",
    model: str = "unknown",
    repair_fn: Callable[[dict[str, Any], str, dict[str, Any], int], Any] | None = None,
    build_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    confirmed: bool = False,
    max_repair_rounds: int = MAX_ALLOWED_REPAIR_ROUNDS,
    require_v2: bool = True,
) -> dict[str, Any]:
    """Execute the unified 5-stage AI modeling protocol deterministically.

    Stages executed in order:
      INTAKE_PARSE -> CLARIFY (stop if blockers) -> SPEC_CONFIRM ->
      AUDIT_REPAIR (bounded 0..2 rounds if errors & repair_fn provided) ->
      BUILD (only if confirmed=True and ready_to_build and build_fn provided).
    """
    max_rounds = max(0, min(int(max_repair_rounds), MAX_ALLOWED_REPAIR_ROUNDS))
    trace: list[dict[str, Any]] = []

    # ---- Stage 1: INTAKE_PARSE ----
    try:
        parsed_dict = extract_provider_json(raw_response)
    except Exception as exc:
        err_msg = f"AI 输出未包含可解析的 JSON 对象：{exc}"
        reasons, summary, hints = _build_protocol_failure_summary("parse_error", stage=STAGE_INTAKE_PARSE, error=err_msg)
        trace.append({"stage": STAGE_INTAKE_PARSE, "ok": False, "error": str(exc)})
        return {
            "ok": False,
            "stage": STAGE_INTAKE_PARSE,
            "status": "parse_error",
            "provider": provider,
            "model": model,
            "error": err_msg,
            "failure_reasons": reasons,
            "actionable_hints": hints,
            "repair_history": [],
            "instruction": None,
            "normalizations": [],
            "clarify_blockers": [],
            "fixes_applied": [],
            "repair_rounds": 0,
            "auto_repaired": False,
            "stage_trace": trace,
        }

    norm = normalize_instruction_payload(parsed_dict)
    instr = norm["instruction"]
    normalizations = list(norm["normalizations"])
    blockers = list(norm["clarify_blockers"])
    trace.append({
        "stage": STAGE_INTAKE_PARSE,
        "ok": True,
        "normalizations": len(normalizations),
        "blockers": len(blockers),
    })

    # ---- Stage 2: CLARIFY (Hard-stop gate; never fabricate missing specs or units) ----
    if blockers:
        reasons, summary, hints = _build_protocol_failure_summary("clarify_required", stage=STAGE_CLARIFY, blockers=blockers)
        trace.append({"stage": STAGE_CLARIFY, "ok": False, "blocker_count": len(blockers)})
        return {
            "ok": False,
            "stage": STAGE_CLARIFY,
            "status": "clarify_required",
            "provider": provider,
            "model": model,
            "error": summary,
            "failure_reasons": reasons,
            "actionable_hints": hints,
            "repair_history": [],
            "instruction": instr,
            "normalizations": normalizations,
            "clarify_blockers": blockers,
            "fixes_applied": [],
            "l1_ok": False,
            "l1_issues": [],
            "compliance_ok": False,
            "compliance_text": "存在待澄清的尺寸/单位或范围问题，已拦截建模。",
            "repair_rounds": 0,
            "auto_repaired": False,
            "spec_card": {
                "name": instr.get("name") or "待澄清零件",
                "ready_to_build": False,
                "clarify_blockers": blockers,
            },
            "stage_trace": trace,
        }

    if require_v2 and (instr.get("version") != "2.0" or not isinstance(instr.get("features"), list)):
        err_msg = "AI 未返回 Schema v2 特征树。请明确描述零件的特征和尺寸后重试。"
        reasons, summary, hints = _build_protocol_failure_summary("invalid_schema_envelope", stage=STAGE_INTAKE_PARSE, error=err_msg)
        trace.append({"stage": STAGE_INTAKE_PARSE, "ok": False, "error": "not_schema_v2"})
        return {
            "ok": False,
            "stage": STAGE_INTAKE_PARSE,
            "status": "invalid_schema_envelope",
            "provider": provider,
            "model": model,
            "error": err_msg,
            "failure_reasons": reasons,
            "actionable_hints": hints,
            "repair_history": [],
            "instruction": instr,
            "normalizations": normalizations,
            "clarify_blockers": [],
            "fixes_applied": [],
            "repair_rounds": 0,
            "auto_repaired": False,
            "stage_trace": trace,
        }

    # ---- Stage 3: SPEC_CONFIRM (Deterministic autofix + Schema + L1 + GB/T Compliance) ----
    auto = instruction_autofix.autofix_instruction(instr)
    instr = auto["instruction"]
    fixes_applied = list(auto["fixes"])
    trace.append({
        "stage": STAGE_SPEC_CONFIRM,
        "ok": bool(auto["l1_ok"] and auto["compliance_ok"] and not auto["schema_errors"]),
        "schema_errors": len(auto["schema_errors"]),
        "l1_ok": bool(auto["l1_ok"]),
        "compliance_ok": bool(auto["compliance_ok"]),
    })

    # ---- Stage 4 / 5 (Pre-build): AUDIT_REPAIR bounded loop ----
    repair_rounds = 0
    auto_repaired = False
    repair_history: list[dict[str, Any]] = []
    while (
        repair_fn is not None
        and repair_rounds < max_rounds
        and (not auto["l1_ok"] or not auto["compliance_ok"] or bool(auto["schema_errors"]))
    ):
        repair_rounds += 1
        before_reasons, before_summary, _ = _build_protocol_failure_summary("audit_failed", stage=STAGE_SPEC_CONFIRM, auto=auto)
        diag_msg, diag_detail = _collect_repair_diagnostics(auto)
        round_entry: dict[str, Any] = {
            "round": repair_rounds,
            "before_error_count": len(before_reasons),
            "before_codes": [r["code"] for r in before_reasons],
            "before_summary": before_summary,
            "improved": False,
        }
        try:
            cand_raw = repair_fn(instr, diag_msg, diag_detail, repair_rounds)
            cand_parsed = extract_provider_json(cand_raw)
            cand_norm = normalize_instruction_payload(cand_parsed)
        except Exception as exc:
            round_entry["candidate_status"] = "repair_call_failed"
            round_entry["error"] = str(exc)
            repair_history.append(round_entry)
            trace.append({"stage": STAGE_AUDIT_REPAIR, "round": repair_rounds, "ok": False, "error": str(exc)})
            continue

        if cand_norm["clarify_blockers"]:
            blockers = list(cand_norm["clarify_blockers"])
            reasons, summary, hints = _build_protocol_failure_summary("clarify_required", stage=STAGE_CLARIFY, blockers=blockers)
            round_entry["candidate_status"] = "clarify_required"
            round_entry["after_summary"] = summary
            repair_history.append(round_entry)
            trace.append({"stage": STAGE_AUDIT_REPAIR, "round": repair_rounds, "status": "clarify_required"})
            return {
                "ok": False,
                "stage": STAGE_CLARIFY,
                "status": "clarify_required",
                "provider": provider,
                "model": model,
                "error": summary,
                "failure_reasons": reasons,
                "actionable_hints": hints,
                "repair_history": repair_history,
                "instruction": cand_norm["instruction"],
                "normalizations": normalizations + cand_norm["normalizations"],
                "clarify_blockers": blockers,
                "fixes_applied": fixes_applied,
                "l1_ok": False,
                "l1_issues": [],
                "compliance_ok": False,
                "compliance_text": "自动返工中发现待确认尺寸/单位问题，已转人工澄清。",
                "repair_rounds": repair_rounds,
                "auto_repaired": auto_repaired,
                "stage_trace": trace,
            }

        cand_instr = cand_norm["instruction"]
        if require_v2 and (cand_instr.get("version") != "2.0" or not isinstance(cand_instr.get("features"), list)):
            round_entry["candidate_status"] = "invalid_schema_envelope"
            round_entry["error"] = "not_schema_v2"
            repair_history.append(round_entry)
            trace.append({"stage": STAGE_AUDIT_REPAIR, "round": repair_rounds, "ok": False, "error": "not_schema_v2"})
            continue

        cand_auto = instruction_autofix.autofix_instruction(cand_instr)
        improved = _is_candidate_better(cand_auto, auto)
        cand_ok = bool(cand_auto["l1_ok"] and cand_auto["compliance_ok"] and not cand_auto["schema_errors"])
        after_reasons, after_summary, _ = _build_protocol_failure_summary("ready_to_build" if cand_ok else "audit_failed", stage=STAGE_AUDIT_REPAIR, auto=cand_auto)
        round_entry.update({
            "candidate_status": "ready_to_build" if cand_ok else "audit_failed",
            "after_error_count": len(after_reasons),
            "after_codes": [r["code"] for r in after_reasons],
            "after_summary": after_summary,
            "improved": improved,
        })
        repair_history.append(round_entry)
        trace.append({
            "stage": STAGE_AUDIT_REPAIR,
            "round": repair_rounds,
            "ok": cand_ok,
            "improved": improved,
        })
        if improved:
            instr = cand_auto["instruction"]
            auto = cand_auto
            normalizations.extend(cand_norm["normalizations"])
            fixes_applied.append(f"AI 已按协议门禁报错完成第 {repair_rounds} 轮自动自纠错")
            fixes_applied.extend(cand_auto["fixes"])
            auto_repaired = True

    spec_card = build_spec_confirmation_card(
        instr, auto, normalizations=normalizations, clarify_blockers=blockers
    )

    # ---- Optional Stage 4: BUILD (only when explicitly confirmed and gate passed) ----
    build_result = None
    final_stage = STAGE_SPEC_CONFIRM
    final_status = "ready_to_build" if spec_card["ready_to_build"] else "audit_failed"

    if build_fn is not None and confirmed and spec_card["ready_to_build"]:
        final_stage = STAGE_BUILD
        try:
            build_result = build_fn(instr)
            build_ok = (bool(build_result.get("ok", True)) and build_result.get("accepted") is not False
                        if isinstance(build_result, dict) else True)
            trace.append({"stage": STAGE_BUILD, "ok": build_ok})
            final_status = "built" if build_ok else "build_failed"
        except Exception as exc:
            trace.append({"stage": STAGE_BUILD, "ok": False, "error": str(exc)})
            final_status = "build_failed"
            build_result = {"ok": False, "error": str(exc)}

    final_blockers = list(spec_card.get("provenance", {}).get("clarify_blockers") or blockers)
    failure_reasons, error_summary, actionable_hints = _build_protocol_failure_summary(
        final_status,
        stage=final_stage,
        blockers=final_blockers,
        auto=auto,
        build_result=build_result if isinstance(build_result, dict) else None,
    )

    return {
        "ok": final_status in ("ready_to_build", "built"),
        "stage": final_stage,
        "status": final_status,
        "provider": provider,
        "model": model,
        "error": error_summary,
        "failure_reasons": failure_reasons,
        "actionable_hints": actionable_hints,
        "repair_history": repair_history,
        "instruction": instr,
        "normalizations": normalizations,
        "clarify_blockers": blockers,
        "fixes_applied": fixes_applied,
        "schema_errors": list(auto["schema_errors"]),
        "l1_ok": bool(auto["l1_ok"]),
        "l1_issues": list(auto["l1_issues"]),
        "compliance_ok": bool(auto["compliance_ok"]),
        "compliance_text": str(auto["compliance_text"]),
        "auto_repaired": auto_repaired,
        "repair_rounds": repair_rounds,
        "spec_card": spec_card,
        "build_result": build_result,
        "stage_trace": trace,
    }


def _compact_measurement_for_ai(meas: dict[str, Any] | None) -> dict[str, Any]:
    """Return a concise, token-efficient summary of measured STEP geometry for AI repair feedback."""
    if not isinstance(meas, dict):
        return {}
    return {
        "body_count": meas.get("body_count"),
        "bounds_mm": meas.get("bounds_mm"),
        "dims_mm": meas.get("dims_mm"),
        "dominant_axis": meas.get("dominant_axis"),
        "bosses": [
            {
                "axis": b.get("axis"),
                "center_2d_mm": b.get("center_2d_mm"),
                "diameter_mm": b.get("diameter_mm"),
                "span_mm": b.get("span_mm"),
                "depth_mm": b.get("depth_mm"),
            }
            for b in (meas.get("bosses") or [])[:12]
        ],
        "holes": [
            {
                "axis": h.get("axis"),
                "center_2d_mm": h.get("center_2d_mm"),
                "diameter_mm": h.get("diameter_mm"),
                "span_mm": h.get("span_mm"),
                "depth_mm": h.get("depth_mm"),
                "is_through": h.get("is_through"),
                "floor_thickness_mm": h.get("floor_thickness_mm"),
                "min_edge_wall_mm": h.get("min_edge_wall_mm"),
            }
            for h in (meas.get("holes") or [])[:24]
        ],
        "pockets": [
            {
                "axis": p.get("axis"),
                "bounds_2d_mm": p.get("bounds_2d_mm"),
                "depth_mm": p.get("depth_mm"),
                "floor_thickness_mm": p.get("floor_thickness_mm"),
                "min_side_wall_mm": p.get("min_side_wall_mm"),
            }
            for p in (meas.get("pockets") or [])[:8]
        ],
        "wall_summary": meas.get("wall_summary") or {},
    }


def _attempt_rank(
    ok: bool,
    accepted: bool,
    acceptance: dict[str, Any] | None,
    warnings: list[str] | None,
) -> tuple[int, int, int, int, float]:
    passed = bool(acceptance.get("passed")) if isinstance(acceptance, dict) else bool(accepted)
    fails = (acceptance.get("failures") or []) if isinstance(acceptance, dict) else []
    delta_sum = sum(abs(float(f["delta_mm"])) for f in fails if isinstance(f.get("delta_mm"), (int, float)))
    return (
        1 if (ok and accepted and passed) else 0,
        1 if passed else 0,
        1 if ok else 0,
        -len(fails) - (0 if acceptance else len(warnings or [])),
        -round(delta_sum, 4),
    )


def _snapshot_build_attempt(
    round_idx: int,
    instruction: dict[str, Any],
    build_res: dict[str, Any] | None,
    acceptance: dict[str, Any] | None,
    *,
    error: str | None = None,
) -> dict[str, Any]:
    br = build_res if isinstance(build_res, dict) else {}
    ok = bool(br.get("ok")) and error is None
    acc_passed = acceptance.get("passed") if isinstance(acceptance, dict) else None
    accepted = bool(ok and br.get("accepted") is True and acc_passed is not False)
    return {
        "round": round_idx,
        "ok": ok,
        "accepted": accepted,
        "error": error,
        "instruction": deepcopy(instruction),
        "build_id": br.get("build_id"),
        "name": br.get("name") or instruction.get("name"),
        "step": br.get("step"),
        "step_sha256": br.get("step_sha256"),
        "dims_mm": br.get("dims_mm"),
        "built_ops": br.get("built_ops") or [],
        "warnings": list(br.get("warnings") or []),
        "acceptance": deepcopy(acceptance) if isinstance(acceptance, dict) else None,
    }


def build_and_verify_with_repair(
    instruction: dict[str, Any],
    *,
    requirements_text: str | None = None,
    geometry_requirements: dict[str, Any] | None = None,
    build_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    repair_fn: Callable[[dict[str, Any], str, dict[str, Any], int], Any] | None = None,
    max_repair_rounds: int = MAX_ALLOWED_REPAIR_ROUNDS,
    min_wall_mm: float = 0.0,
    min_floor_mm: float = 0.0,
    coord_tol_mm: float = 0.05,
    depth_tol_mm: float = 0.05,
    diameter_tol_mm: float = 0.05,
    project_root: Any = None,
    source_task: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build STEP, run independent OpenCASCADE geometric acceptance, and optionally repair deviations via AI.

    Guarantees:
      - Preserves original requirements, initial attempt (even if failed), and every repair round.
      - Never marks `accepted=True` if post-build STEP acceptance fails.
      - Strictly bounds repair iterations to `0..MAX_ALLOWED_REPAIR_ROUNDS` (max 2).
    """
    from core import occ_acceptance, occ_builder

    max_rounds = max(0, min(int(max_repair_rounds), MAX_ALLOWED_REPAIR_ROUNDS))
    has_req = bool(
        (isinstance(requirements_text, str) and requirements_text.strip())
        or isinstance(geometry_requirements, dict)
        or float(min_wall_mm or 0.0) > 0.0
        or float(min_floor_mm or 0.0) > 0.0
    )

    def _run_build_and_accept(cand_instr: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
        try:
            if build_fn is not None:
                br = dict(build_fn(cand_instr))
            else:
                br = occ_builder.build_part_occ(
                    cand_instr,
                    project_root=project_root,
                    source_task=source_task,
                    requirements_text=requirements_text,
                    geometry_requirements=geometry_requirements,
                    min_wall_mm=float(min_wall_mm or 0.0),
                    min_floor_mm=float(min_floor_mm or 0.0),
                )
        except Exception as exc:  # noqa: BLE001
            return None, None, f"{type(exc).__name__}: {exc}"

        acc = br.get("acceptance") if isinstance(br.get("acceptance"), dict) else None
        if acc is None and has_req and br.get("step"):
            acc = occ_acceptance.evaluate_step_acceptance(
                br["step"],
                requirements_text=requirements_text,
                requirements=geometry_requirements,
                instruction=cand_instr,
                build_warnings=list(br.get("warnings") or []),
                coord_tol_mm=coord_tol_mm,
                depth_tol_mm=depth_tol_mm,
                diameter_tol_mm=diameter_tol_mm,
                min_wall_mm=float(min_wall_mm or 0.0),
                min_floor_mm=float(min_floor_mm or 0.0),
            )
            br["acceptance"] = acc
            if acc.get("passed") is False:
                br["accepted"] = False
                warns = list(br.get("warnings") or [])
                for fail in (acc.get("failures") or [])[:8]:
                    f_msg = f"[STEP 验收失败/{fail.get('code')}] {fail.get('message')}"
                    if f_msg not in warns:
                        warns.append(f_msg)
                br["warnings"] = warns
        if isinstance(acc, dict) and acc.get("passed") is False:
            br["accepted"] = False
        return br, acc, None

    trace: list[dict[str, Any]] = []
    cur_instr = deepcopy(instruction)
    init_build, init_acc, init_err = _run_build_and_accept(cur_instr)
    initial_attempt = _snapshot_build_attempt(0, cur_instr, init_build, init_acc, error=init_err)
    trace.append({
        "stage": STAGE_POST_BUILD_VERIFY,
        "round": 0,
        "ok": initial_attempt["ok"],
        "accepted": initial_attempt["accepted"],
        "acceptance_status": (init_acc or {}).get("status"),
        "failure_codes": [f.get("code") for f in ((init_acc or {}).get("failures") or [])],
    })

    best_instr = deepcopy(cur_instr)
    best_build = init_build
    best_acc = init_acc
    best_err = init_err
    best_accepted = initial_attempt["accepted"]
    best_rank = _attempt_rank(
        initial_attempt["ok"],
        best_accepted,
        best_acc,
        (best_build or {}).get("warnings") or [],
    )

    repair_history: list[dict[str, Any]] = []
    repaired_flag = False

    def _needs_repair() -> bool:
        if best_err is not None:
            return True
        if isinstance(best_acc, dict) and best_acc.get("passed") is False:
            return True
        if not best_accepted:
            return True
        return False

    for round_idx in range(1, max_rounds + 1):
        if not _needs_repair() or repair_fn is None:
            break

        failure_codes_before = [f.get("code") for f in ((best_acc or {}).get("failures") or [])]
        prev_reject_note = ""
        if repair_history:
            prev = repair_history[-1]
            if not prev.get("adopted"):
                prev_errs = [
                    str(i.get("message") or i.get("code"))
                    for i in (prev.get("l1_issues") or [])
                    if isinstance(i, dict)
                ]
                prev_errs.extend(str(e) for e in (prev.get("schema_errors") or []))
                if prev.get("error") and not prev_errs:
                    prev_errs.append(str(prev["error"]))
                if prev_errs:
                    prev_reject_note = (
                        f"【第 {prev['round']} 轮修模被拦截，严禁重复相同错误】\n"
                        + "；".join(prev_errs[:4])
                    )

        if isinstance(best_acc, dict) and best_acc.get("failures"):
            fb_lines = [occ_acceptance.format_acceptance_feedback_for_ai(best_acc)]
            if prev_reject_note:
                fb_lines.append(prev_reject_note)
            if requirements_text:
                fb_lines.append(f"【原始设计需求（必须全部同时满足，严禁漏掉原有特征）】\n{requirements_text}")
            feedback_text = "\n\n".join(fb_lines)
            diag_detail = {
                "stage": "step_acceptance",
                "round": round_idx,
                "requirements_text": requirements_text,
                "expected_requirements": best_acc.get("requirements"),
                "measured_summary": _compact_measurement_for_ai(best_acc.get("measurement")),
                "failures": best_acc.get("failures"),
                "warnings": (best_build or {}).get("warnings") or [],
                "previous_rejection": prev_reject_note or None,
            }
        else:
            err_desc = best_err or "；".join((best_build or {}).get("warnings") or []) or "建模结果未通过验收"
            feedback_text = f"【OpenCASCADE 建模失败或存在告警 — 请定点修复特征树】\n- 错误详情：{err_desc}"
            if prev_reject_note:
                feedback_text += f"\n\n{prev_reject_note}"
            if requirements_text:
                feedback_text += f"\n\n【原始设计需求】\n{requirements_text}"
            diag_detail = {
                "stage": "occ_build",
                "round": round_idx,
                "requirements_text": requirements_text,
                "build_error": best_err,
                "warnings": (best_build or {}).get("warnings") or [],
                "previous_rejection": prev_reject_note or None,
            }

        round_rec: dict[str, Any] = {
            "round": round_idx,
            "failure_codes_before": failure_codes_before,
            "feedback_text": feedback_text,
            "adopted": False,
            "improved": False,
        }

        try:
            cand_raw = repair_fn(deepcopy(best_instr), feedback_text, diag_detail, round_idx)
            cand_proto = run_modeling_protocol(cand_raw, max_repair_rounds=0, require_v2=True)
        except Exception as exc:  # noqa: BLE001
            round_rec["status"] = "repair_call_failed"
            round_rec["error"] = f"{type(exc).__name__}: {exc}"
            err_code = getattr(exc, "code", None)
            if err_code:
                round_rec["provider_error"] = err_code
            repair_history.append(round_rec)
            trace.append({"stage": STAGE_POST_BUILD_REPAIR, "round": round_idx, "ok": False, "error": round_rec["error"]})
            if err_code in ("rate_limit", "budget_limit", "auth_error"):
                break
            continue

        if cand_proto.get("status") != "ready_to_build" or not isinstance(cand_proto.get("instruction"), dict):
            round_rec["status"] = cand_proto.get("status") or "protocol_rejected"
            round_rec["error"] = cand_proto.get("error") or "修复输出未通过 Schema/L1/澄清门禁"
            round_rec["clarify_blockers"] = cand_proto.get("clarify_blockers") or []
            round_rec["schema_errors"] = cand_proto.get("schema_errors") or []
            round_rec["l1_issues"] = cand_proto.get("l1_issues") or []
            repair_history.append(round_rec)
            trace.append({"stage": STAGE_POST_BUILD_REPAIR, "round": round_idx, "ok": False, "status": round_rec["status"]})
            continue

        cand_instr = cand_proto["instruction"]
        cand_build, cand_acc, cand_err = _run_build_and_accept(cand_instr)
        cand_snap = _snapshot_build_attempt(round_idx, cand_instr, cand_build, cand_acc, error=cand_err)
        cand_rank = _attempt_rank(
            cand_snap["ok"],
            cand_snap["accepted"],
            cand_acc,
            (cand_build or {}).get("warnings") or [],
        )
        improved = cand_rank > best_rank

        round_rec.update({
            "status": "passed" if cand_snap["accepted"] else ("build_error" if cand_err else "acceptance_failed"),
            "improved": improved,
            "adopted": improved,
            "attempt": cand_snap,
            "failure_codes_after": [f.get("code") for f in ((cand_acc or {}).get("failures") or [])],
        })
        repair_history.append(round_rec)
        trace.append({
            "stage": STAGE_POST_BUILD_REPAIR,
            "round": round_idx,
            "ok": cand_snap["ok"],
            "accepted": cand_snap["accepted"],
            "improved": improved,
            "failure_codes": round_rec["failure_codes_after"],
        })

        if improved:
            best_instr = deepcopy(cand_instr)
            best_build = cand_build
            best_acc = cand_acc
            best_err = cand_err
            best_accepted = cand_snap["accepted"]
            best_rank = cand_rank
            if best_accepted:
                repaired_flag = True
                break

    final_ok = bool(best_build is not None and best_build.get("ok") and best_err is None)
    final_acc_passed = best_acc.get("passed") if isinstance(best_acc, dict) else None
    final_accepted = bool(final_ok and best_build.get("accepted") is True and final_acc_passed is not False)
    if best_build is not None and not final_accepted:
        best_build = dict(best_build, accepted=False)

    return {
        "ok": final_ok,
        "accepted": final_accepted,
        "repaired": bool(repaired_flag and final_accepted),
        "repair_rounds": len(repair_history),
        "max_repair_rounds": max_rounds,
        "error": best_err,
        "original_requirements": {
            "requirements_text": requirements_text,
            "geometry_requirements": (
                (best_acc or init_acc or {}).get("requirements")
                or geometry_requirements
            ),
        },
        "initial_attempt": initial_attempt,
        "repair_history": repair_history,
        "instruction": best_instr,
        "build": best_build,
        "acceptance": best_acc,
        "build_id": (best_build or {}).get("build_id"),
        "name": (best_build or {}).get("name") or best_instr.get("name"),
        "step": (best_build or {}).get("step"),
        "step_sha256": (best_build or {}).get("step_sha256"),
        "stl": (best_build or {}).get("stl"),
        "mesh_json": (best_build or {}).get("mesh_json"),
        "dims_mm": (best_build or {}).get("dims_mm"),
        "built_ops": (best_build or {}).get("built_ops") or [],
        "warnings": list((best_build or {}).get("warnings") or []),
        "urls": (best_build or {}).get("urls"),
        "stage_trace": trace,
    }
