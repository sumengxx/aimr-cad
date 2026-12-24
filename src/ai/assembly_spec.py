"""Shared assembly instruction compiler for the workbench and programmatic clients."""

import math
import re

from ai import cnc_feed_axis_template as cnc
from ai import cycloidal_reducer_template as cycloidal
from ai import stirling_crank_template as stirling

_TEMPLATES = {template.TEMPLATE_ID: template for template in (cnc, cycloidal, stirling)}
_CNC_NAME = re.compile(
    r"(?:CNC|数控(?:机床)?)\s*进给轴(?:总成|装配|模板)?|进给轴(?:总成|装配)|"
    r"\bCNC[\s_-]+feed[\s_-]+axis\b",
    re.IGNORECASE,
)
_CNC_CHALLENGE = re.compile(r"(?:挑战\s*0?4(?!\d)|challenge\s*0?4\b)", re.IGNORECASE)
_CYCLOIDAL_NAME = re.compile(
    r"(?:双)?摆线(?:盘)?(?:针轮)?减速(?:器|机)(?:总成|装配|模板)?|"
    r"\bcycloidal[\s_-]+reducer\b",
    re.IGNORECASE,
)
_CYCLOIDAL_CHALLENGE = re.compile(r"(?:挑战\s*0?5(?!\d)|challenge\s*0?5\b)", re.IGNORECASE)
_MM_VALUE = (
    r"\s*(?:(?:设定为|设为|调整为|改为|为|=|:|：|是|取)\s*)?"
    r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(?:毫米|mm(?![a-z]))"
)
_COUNT_VALUE = (
    r"\s*(?:(?:设定为|设为|调整为|改为|为|=|:|：|是|取)\s*)?"
    r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(?:个|根|齿)?"
)


def _field_parts(field):
    if len(field) >= 5:
        return field[0], field[1], field[2], field[3], field[4]
    return field[0], field[1], field[2], field[3], "mm"


def _template_info(template):
    return {
        "id": template.TEMPLATE_ID, "revision": 1, "label": template.LABEL,
        "parameters": [
            {"id": key, "label": label, "default": default, "unit": unit, "affects": affects}
            for key, label, default, affects, unit in (_field_parts(f) for f in template.FIELDS)
        ],
    }


def list_templates():
    return [_template_info(template) for template in _TEMPLATES.values()]


def route_assembly_text(text):
    """Select an explicit assembly template and extract only named, unambiguous inputs."""
    cyc_name = _CYCLOIDAL_NAME.search(text)
    cyc_challenge = _CYCLOIDAL_CHALLENGE.search(text)
    if cyc_name or cyc_challenge:
        if cyc_name and re.match(r"\s*(?:用的?|的)\s*(?:法兰|安装板|轴套|支架)", text[cyc_name.end():]):
            return None
        remaining = _CYCLOIDAL_CHALLENGE.sub(" ", _CYCLOIDAL_NAME.sub(" ", text))
        params = {}
        for key, label, _, _, unit in (_field_parts(f) for f in cycloidal.FIELDS):
            aliases = [label, key]
            if key == "pin_count":
                aliases += ["针齿数", "固定针齿数", "针齿"]
            elif key == "eccentricity_mm":
                aliases += ["偏心距", "eccentricity"]
            elif key == "pin_pcd_mm":
                aliases += ["针齿分布圆", "针齿节圆"]
            elif key == "disc_thickness_mm":
                aliases += ["摆线盘厚度", "盘厚"]
            val_pat = _COUNT_VALUE if unit != "mm" else _MM_VALUE
            pattern = re.compile(r"(?:" + "|".join(map(re.escape, aliases)) + ")" + val_pat, re.IGNORECASE)
            matches = list(pattern.finditer(remaining))
            if len(matches) == 1:
                value = float(matches[0][1])
                if math.isfinite(value):
                    params[key] = value
                    remaining = pattern.sub(" ", remaining)
        remaining = re.sub(
            r"请|帮我|生成|创建|打开|使用|做一个|做一套|预览|规格|总成|装配|模板|"
            r"标称参数|默认参数|按|用|15[:：]1|\s|[，,。；;：:！？!?]",
            "", remaining,
        )
        return {
            "kind": "assembly_template_draft", "template_id": cycloidal.TEMPLATE_ID,
            "parameters": params, "source_text": text, "review_required": bool(remaining),
        }

    name = _CNC_NAME.search(text)
    challenge = _CNC_CHALLENGE.search(text)
    if not name and not challenge:
        return None
    if name and re.match(r"\s*(?:用的?|的)\s*(?:法兰|安装板|轴套|支架)", text[name.end():]):
        return None

    remaining = _CNC_NAME.sub(" ", text)
    remaining = _CNC_CHALLENGE.sub(" ", remaining)
    params = {}
    for key, label, _, _, _ in (_field_parts(f) for f in cnc.FIELDS):
        aliases = [label, key]
        if key == "screw_lead_mm":
            aliases += ["滚珠丝杠导程", "导程", "screw lead"]
        pattern = re.compile(r"(?:" + "|".join(map(re.escape, aliases)) + ")" + _MM_VALUE, re.IGNORECASE)
        matches = list(pattern.finditer(remaining))
        if len(matches) == 1:
            value = float(matches[0][1])
            if math.isfinite(value):
                params[key] = value
                remaining = pattern.sub(" ", remaining)

    remaining = re.sub(
        r"请|帮我|生成|创建|打开|使用|做一个|做一套|预览|规格|总成|装配|模板|"
        r"标称参数|默认参数|按|用|\s|[，,。；;：:！？!?]",
        "", remaining,
    )
    return {
        "kind": "assembly_template_draft", "template_id": cnc.TEMPLATE_ID,
        "parameters": params, "source_text": text, "review_required": bool(remaining),
    }


def _parameters(template, overrides):
    allowed = {field[0] for field in template.FIELDS}
    unknown = overrides.keys() - allowed
    if unknown:
        raise ValueError("未知装配参数 " + "、".join(sorted(unknown)))
    values = {}
    errors = []
    for key, label, default, _, unit in (_field_parts(f) for f in template.FIELDS):
        raw = overrides.get(key, default)
        if default is None and raw is None:
            continue
        try:
            value = float(raw) if type(raw) in (float, int) else math.nan
        except OverflowError:
            value = math.inf
        if math.isfinite(value):
            values[key] = value
        else:
            errors.append({"name": key, "type": "parameter", "label": label, "passed": False,
                           "detail": f"请输入有限数值，单位为 {unit}。"})
    return values, errors


def _inventory(template):
    groups = {group_id: {"id": group_id, "label": label, "mobility": mobility,
                         "reference_file": file, "instances": []}
              for group_id, label, mobility, file in template.GROUPS}
    bom = []
    for item, (part, label, placement) in enumerate(template.PARTS, 1):
        by_group = {group_id: len(ids) for group_id, ids in placement.items()}
        bom.append({"item": item, "part_id": part, "label": label, "quantity": sum(by_group.values()),
                    "quantities_by_group": by_group, "reference_file": part + ".SLDPRT"})
        for group_id, ids in placement.items():
            groups[group_id]["instances"].extend({"id": instance, "part_id": part} for instance in ids)
    return bom, list(groups.values())


def preview_assembly_spec(template_id, overrides):
    """Evaluate preflight and emit a versioned spec only when all checks pass."""
    if template_id not in _TEMPLATES:
        raise ValueError("找不到装配模板 " + template_id)
    template = _TEMPLATES[template_id]
    info = _template_info(template)
    parameters, checks = _parameters(template, overrides)
    bom, groups = _inventory(template)
    result = {
        "template": info, "bom": bom, "groups": groups, "valid": False,
        "checks": checks, "derived": None, "spec": None,
    }
    if hasattr(template, "MATES"):
        result["mates_plan"] = list(template.MATES)
    if hasattr(template, "VERIFICATION_PLAN"):
        result["verification_plan"] = list(template.VERIFICATION_PLAN)
    if checks:
        return result
    checks, derived, stackup = template.preflight(parameters)
    result.update(checks=checks, derived=derived)
    if any(not check["passed"] for check in checks):
        return result
    baseline = all(parameters[field["id"]] == field["default"] for field in info["parameters"])
    if hasattr(template, "instance_offsets"):
        offsets = template.instance_offsets(parameters, derived)
        for group in groups:
            for instance in group["instances"]:
                instance["translation_in_group_mm"] = offsets.get(instance["id"], [0, 0, 0])
    result["valid"] = True
    result["spec"] = {
        "kind": "assembly_spec", "schema_version": 1, "length_unit": "mm",
        "template": {"id": template_id, "revision": info["revision"], "label": info["label"]},
        "parameters": parameters, "derived": derived,
        "geometry_source": {
            "reference": template.REFERENCE,
            "top_assembly_reference_file": template.TOP_ASSEMBLY,
            "binding": "nominal_reference" if baseline else "variant_requires_geometry_binding",
        },
        "bom": bom, "groups": groups,
        "stackup_checks": stackup, "preflight_results": checks,
        **template.instructions(parameters, derived),
        "native_execution": "not_run",
    }
    return result
