# -*- coding: utf-8 -*-
"""结构化输出支持（借鉴 deepseek-recipe 的 JSON Schema / output parsing 思路）。

包含三件事：
1. `V2_INSTRUCTION_SCHEMA`：建模指令 v2 的 JSON Schema（用于 provider 的
   `response_format={"type":"json_schema"}`；不是领域校验的替代品，
   领域校验仍由 `core.schema.validate_instruction` 完成）；
2. `normalize_strict_schema()`：把对象节点规范成 strict 形态
   （所有属性必填 + additionalProperties=false），规则对齐 deepseek-recipe；
3. `parse_json_object()`：从模型输出里提取**第一个配平的 JSON 对象**，
   正确处理字符串/转义里的花括号、代码围栏和前后解释文字
   （比简单的 find("{")/rfind("}") 稳）。

本模块纯 Python、无网络依赖，可离线测试。
"""

from __future__ import annotations

import json
import re

try:
    from core.schema import V2_OPS
    from core.drawing_requirements import CATALOGS
except ImportError:
    from src.core.schema import V2_OPS
    from src.core.drawing_requirements import CATALOGS

# The domain validator owns the supported operations and catalog identities.
FEATURE_OPS = sorted(V2_OPS)
HOLE_TYPES = ["simple", "counterbore", "countersink", "threaded"]
FACE_KINDS = ["top", "bottom", "left", "right", "front", "back"]

_POINT_SCHEMA = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
_ROUNDED_POINT_SCHEMA = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 3}
_SEGMENT_SCHEMA = {"anyOf": [
    {"type": "object", "properties": {"type": {"enum": ["line"], "type": "string"},
     "to": _POINT_SCHEMA}, "required": ["type", "to"], "additionalProperties": False},
    {"type": "object", "properties": {"type": {"enum": ["arc"], "type": "string"},
     "to": _POINT_SCHEMA, "center": _POINT_SCHEMA, "radius": {"type": "number"},
     "clockwise": {"type": "boolean"}, "large_arc": {"type": "boolean"}},
     "required": ["type", "to", "clockwise"], "additionalProperties": False},
]}
PROFILE_SCHEMA = {"anyOf": [
    {"type": "object", "properties": {"type": {"type": "string", "enum": ["rect"]},
     **{k: {"type": "number"} for k in ("x", "y", "w", "h")}},
     "required": ["type", "x", "y", "w", "h"], "additionalProperties": False},
    {"type": "object", "properties": {"type": {"type": "string", "enum": ["circle"]},
     **{k: {"type": "number"} for k in ("cx", "cy", "r")}},
     "required": ["type", "cx", "cy", "r"], "additionalProperties": False},
    {"type": "object", "properties": {"type": {"type": "string", "enum": ["polygon"]},
     "points": {"type": "array", "items": _POINT_SCHEMA, "minItems": 3}},
     "required": ["type", "points"], "additionalProperties": False},
    {"type": "object", "properties": {"type": {"type": "string", "enum": ["rounded_polygon"]},
     "points": {"type": "array", "items": _ROUNDED_POINT_SCHEMA, "minItems": 3, "maxItems": 128},
     "radius": {"type": "number"}},
     "required": ["type", "points"], "additionalProperties": False},
    {"type": "object", "properties": {"type": {"type": "string", "enum": ["tangent_hull"]},
     "circles": {"type": "array", "minItems": 2, "maxItems": 2, "items": {
         "type": "object", "properties": {k: {"type": "number"} for k in ("cx", "cy", "r")},
         "required": ["cx", "cy", "r"], "additionalProperties": False}}},
     "required": ["type", "circles"], "additionalProperties": False},
    {"type": "object", "properties": {"type": {"type": "string", "enum": ["path"]},
     "start": _POINT_SCHEMA, "segments": {"type": "array", "items": _SEGMENT_SCHEMA,
                                           "minItems": 2, "maxItems": 256},
     "tangent_joins": {"type": "array", "items": {"type": "integer", "minimum": 0}}},
     "required": ["type", "start", "segments"], "additionalProperties": False},
]}

_XYZ_SCHEMA = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
SWEEP_PATH_SCHEMA = {
    "type": "object", "properties": {
        "start": _XYZ_SCHEMA,
        "segments": {"type": "array", "minItems": 1, "maxItems": 128, "items": {"anyOf": [
            {"type": "object", "properties": {
                "type": {"type": "string", "enum": ["line"]}, "to": _XYZ_SCHEMA},
             "required": ["type", "to"], "additionalProperties": False},
            {"type": "object", "properties": {
                "type": {"type": "string", "enum": ["arc"]}, "to": _XYZ_SCHEMA, "mid": _XYZ_SCHEMA},
             "required": ["type", "to", "mid"], "additionalProperties": False},
        ]}},
    }, "required": ["start", "segments"], "additionalProperties": False,
}

# 注意：特征字段随 op 变化，这里用 permissive（additionalProperties=true）
# 的 schema，避免 strict 模式逼迫模型输出全部字段。真正校验交给 schema.py。
_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "version": {"type": "string"},
        "unit": {"type": "string"},
        "name": {"type": "string"},
        "review_reasons": {"type": "array", "items": {"type": "string", "minLength": 1}},
        # Syntax guidance only. normalize_id still resolves the path, requires
        # an existing workspace-local JSON, and enforces the filesystem boundary.
        "requirements_id": {"anyOf": [
            {"type": "string", "enum": sorted(CATALOGS)},
            {"type": "string", "pattern": r"^file:(?:[^/\\:.\x00-\x1f][^/\\:\x00-\x1f]*/)*[^/\\:.\x00-\x1f][^/\\:\x00-\x1f]*\.json$"},
            {"type": "null"},
        ]},
        "features": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "op": {"type": "string", "enum": FEATURE_OPS},
                    "after": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "plane": {"type": "string", "enum": ["front", "top", "right"]},
                    "on": {"type": "string"},
                    "start_offset": {"type": "number"},
                    "depth": {"type": "number"},
                    "merge": {"type": "boolean"},
                    "draft_angle": {"type": "number"},
                    "tilt_axis": {"type": "string", "enum": ["x", "y"]},
                    "tilt_angle": {"type": "number"},
                    "through": {"type": "boolean"},
                    "type": {"type": "string",
                             "enum": HOLE_TYPES + ["linear", "circular"]},
                    "diameter": {"type": "number"},
                    "spec": {"type": "string"},
                    "fit": {"type": "string", "enum": ["fine", "medium", "coarse"]},
                    "cb_diameter": {"type": "number"},
                    "cb_depth": {"type": "number"},
                    "cs_diameter": {"type": "number"},
                    "cs_angle": {"type": "number"},
                    "cosmetic_thread": {"type": "boolean"},
                    "thread_diameter": {"type": "number"},
                    "thread_depth": {"type": "number"},
                    "tap_drill": {"type": "number"},
                    "positions": {
                        "type": "array",
                        "items": {
                            "type": "array",
                            "items": {"type": "number"},
                        },
                    },
                    "profile": PROFILE_SCHEMA,
                    "path": SWEEP_PATH_SCHEMA,
                    "verification_checks": {"type": "array", "minItems": 1, "uniqueItems": True,
                                            "items": {"type": "string", "minLength": 1}},
                    "radius": {"type": "number"},
                    "edge_kind": {"type":"string","enum":["all","line","circle"]},
                    "expected_edges": {"type":"integer","minimum":1},
                    "distance": {"type": "number"},
                    "angle": {"type": "number"},
                    "target": {"type": "string"},
                    "source": {},
                    "count": {"type": "integer"},
                    "spacing": {"type": "number"},
                    "direction": {},
                    "center": {
                        "type": "array",
                        "items": {"type": "number"},
                    },
                    "axis": {},
                    "reverse": {"type": "boolean"},
                    "thickness": {"type": "number"},
                    "open_faces": {"type": "array", "items": {"type": "string"}},
                    "outward": {"type": "boolean"},
                    "mirror_plane": {"type": "string"},
                    "plane_offset": {"type": "number"},
                    "mirror_body": {"type": "boolean"},
                    "geometry_pattern": {"type": "boolean"},
                    "wall_thickness": {"anyOf": [{"type": "number"}, {"type": "null"}]},
                    "closed": {"type": "boolean"},
                    "points": {"type": "array", "items": _POINT_SCHEMA},
                    "side": {"type": "string", "enum": ["both", "left", "right"]},
                    "flip_material": {"anyOf": [{"type": "boolean"}, {"type": "null"}]},
                    "mode": {"type": "string", "enum": ["add", "cut", "extrude"]},
                    "cx": {"type": "number"},
                    "cy": {"type": "number"},
                    "pitch": {"type": "number"},
                    "revolutions": {"type": "number"},
                    "clockwise": {"type": "boolean"},
                    "start_angle": {"type": "number"},
                    "taper_angle": {"type": "number"},
                    "section": {"type": "object"},
                    "base_plane": {"type": "string", "enum": ["front", "top", "right"]},
                    "tilt_axis": {"type": "string", "enum": ["x", "y", "z"]},
                    "tilt_angle": {"type": "number"},
                    "sections": {
                        "type": "array",
                        "minItems": 2,
                        "maxItems": 64,
                        "items": {
                            "type": "object",
                            "properties": {
                                "offset": {"type": "number"},
                                "origin": _XYZ_SCHEMA,
                                "normal": _XYZ_SCHEMA,
                                "u_axis": _XYZ_SCHEMA,
                                "profile": PROFILE_SCHEMA,
                            },
                            "required": ["profile"],
                        },
                    },
                },
                "required": ["id", "op"],
                "anyOf": [
                    {"properties": {"op": {"enum": [op for op in FEATURE_OPS
                                                          if op not in ("cut_sweep", "cut_revolve")]}}},
                    {"properties": {"op": {"enum": ["cut_sweep"]}},
                     "required": ["profile", "path", "verification_checks"]},
                    {"properties": {"op": {"enum": ["cut_revolve"]}},
                     "required": ["profile", "verification_checks"]},
                ],
                "additionalProperties": True,
            },
        },
        "drawing": {"type": "object"},
        "tolerances": {"type": "array"},
        "dimensions": {"type": "array"},
    },
    "required": ["version", "unit", "name", "features"],
    "additionalProperties": True,
}

V2_INSTRUCTION_SCHEMA = _JSON_SCHEMA


def normalize_strict_schema(node, *, top: bool = True):
    """把 schema 里的每个对象节点规范成 strict 形态。

    规则（对齐 deepseek-recipe）：对象的 required = 全部属性，
    additionalProperties = false；空对象（非顶层）拒绝。
    返回新对象，不修改入参。
    """
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in ("required", "additionalProperties"):
                continue          # 下面统一重写
            if k == "properties" and isinstance(v, dict):
                # 每个属性值是一份子 schema，必须逐个递归
                out[k] = {pk: normalize_strict_schema(pv, top=False)
                          for pk, pv in v.items()}
            elif k in ("items", "anyOf", "oneOf", "allOf"):
                out[k] = normalize_strict_schema(v, top=False)
            else:
                out[k] = v
        if node.get("type") == "object" or "properties" in node:
            props = out.get("properties") or {}
            if not props and not top:
                raise ValueError("strict JSON Schema 不允许空对象（非顶层）")
            out["required"] = list(props.keys())
            out["additionalProperties"] = False
        return out
    if isinstance(node, list):
        return [normalize_strict_schema(v, top=False) for v in node]
    return node


def response_format(mode: str = "object", schema: dict = None,
                    name: str = "modeling_instruction"):
    """构造 OpenAI 兼容的 `response_format`；mode=off 返回 None。

    mode:
      - "schema"：json_schema（strict=false，允许可变特征字段）
      - "object"：json_object（DeepSeek 等广泛支持）
      - "off"   ：None
    """
    mode = str(mode or "object").lower()
    if mode == "off":
        return None
    if mode == "schema":
        if schema is None:
            raise ValueError("response_format(mode='schema') 需要 schema")
        return {
            "type": "json_schema",
            "json_schema": {
                "name": str(name),
                "schema": schema,
                "strict": False,
            },
        }
    if mode != "object":
        raise ValueError(f"未知 response_format 模式: {mode!r}")
    return {"type": "json_object"}


def _balanced_objects(text: str):
    """扫描所有配平的 {...} 子串（跳过字符串内的花括号）。"""
    s = str(text or "")
    n = len(s)
    i = 0
    while i < n:
        if s[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        esc = False
        start = i
        j = i
        closed = False
        while j < n:
            c = s[j]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            else:
                if c == '"':
                    in_str = True
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        yield s[start:j + 1]
                        closed = True
                        break
            j += 1
        i = (j + 1) if closed else (start + 1)


_THINK_BLOCK_RE = re.compile(
    r"<(?:think|thinking|reasoning|thought)>.*?</(?:think|thinking|reasoning|thought)>",
    re.IGNORECASE | re.DOTALL,
)
_FENCED_JSON_RE = re.compile(r"```(?:json|JSON)?\s*\r?\n(.*?)```", re.DOTALL)


def _strip_reasoning_tags(text: str) -> str:
    """Remove DeepSeek/QwQ/reasoning model `<think>...</think>` blocks before JSON extraction."""
    s = str(text or "")
    cleaned = _THINK_BLOCK_RE.sub("\n", s)
    # Handle an unclosed trailing/leading `<think>` only if valid JSON still follows `</think>`
    if "</think>" in cleaned.lower():
        idx = cleaned.lower().rfind("</think>")
        tail = cleaned[idx + len("</think>"):].strip()
        if "{" in tail:
            cleaned = tail
    return cleaned


def _strip_json_comments(text: str) -> str:
    """Strip `//` and `/* ... */` comments outside quoted JSON strings."""
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    esc = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in ("\n", "\r"):
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            i = (end + 2) if end != -1 else n
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _repair_python_literals_outside_strings(text: str) -> str:
    """Replace bare Python `True`/`False`/`None` literals outside JSON strings as last-resort repair."""
    parts: list[str] = []
    i, n = 0, len(text)
    in_str = False
    esc = False
    buf_start = 0
    _lit_re = re.compile(r"(?<![A-Za-z0-9_])(True|False|None)(?![A-Za-z0-9_])")
    _lit_map = {"True": "true", "False": "false", "None": "null"}

    def _flush_code(chunk: str) -> str:
        return _lit_re.sub(lambda m: _lit_map[m.group(1)], chunk)

    while i < n:
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
                parts.append(text[buf_start:i + 1])
                buf_start = i + 1
        elif c == '"':
            if i > buf_start:
                parts.append(_flush_code(text[buf_start:i]))
            in_str = True
            buf_start = i
        i += 1
    if buf_start < n:
        tail = text[buf_start:]
        parts.append(tail if in_str else _flush_code(tail))
    return "".join(parts)


def _repair_loose(text: str) -> str:
    """Clean markdown fences, JSON comments, smart quotes, trailing commas, and bare Python literals."""
    s = _strip_reasoning_tags(text)
    s = re.sub(r"```(?:json|JSON)?|```", "", s).strip()
    s = _strip_json_comments(s)
    s = re.sub(r",\s*([}\]])", r"\1", s)
    s = _repair_python_literals_outside_strings(s)
    return s


def _try_parse_dict(candidate: str) -> dict | None:
    try:
        obj = json.loads(candidate)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    repaired = _repair_loose(candidate)
    try:
        obj = json.loads(repaired)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    # Last resort: normalize curly double quotes outside/around keys if still invalid
    if "“" in repaired or "”" in repaired:
        curly = repaired.replace("“", '"').replace("”", '"')
        try:
            obj = json.loads(curly)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def parse_json_object(text: str) -> dict:
    """从模型输出里提取并解析最可靠的 JSON 对象。

    处理：`<think>/<reasoning>` 推理块、代码围栏、前后解释文字、`//` 与 `/* */` 注释、
    嵌套对象、字符串里的 `{`/`}`、尾随逗号、弯引号与 Python 布尔/None 字面量。
    截断或不含合法 dict 时抛 ValueError（调用方决定是否重试）。
    """
    cleaned = _strip_reasoning_tags(text)

    # 1. 优先提取显式 ```json ... ``` 围栏块（避免正文示例抢先命中）
    for m in _FENCED_JSON_RE.finditer(cleaned):
        fenced = m.group(1).strip()
        obj = _try_parse_dict(fenced)
        if obj is not None:
            return obj
        for cand in _balanced_objects(fenced):
            obj = _try_parse_dict(cand)
            if obj is not None:
                return obj

    # 2. 扫描正文中配平的 JSON 对象
    for cand in _balanced_objects(cleaned):
        obj = _try_parse_dict(cand)
        if obj is not None:
            return obj

    # 3. 整体清洗后再扫描（处理注释内含不配平花括号或智能引号）
    loose = _repair_loose(cleaned)
    obj = _try_parse_dict(loose)
    if obj is not None:
        return obj
    if "“" in loose or "”" in loose:
        loose = loose.replace("“", '"').replace("”", '"')
    for cand in _balanced_objects(loose):
        obj = _try_parse_dict(cand)
        if obj is not None:
            return obj
    raise ValueError("模型输出中没有可解析的 JSON 对象")


def looks_like_instruction(d: dict) -> bool:
    """粗判是否像建模指令（v1 base_feature / v2 features）。"""
    if not isinstance(d, dict):
        return False
    if isinstance(d.get("features"), list) and d.get("features"):
        return True
    return isinstance(d.get("base_feature"), dict)
