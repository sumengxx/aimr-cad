# -*- coding: utf-8 -*-
"""LLM 结构化输出离线测试（解析器 / response_format / 降级重试）。

运行: python tests/test_llm_structured.py
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai.instruction_schema import (V2_INSTRUCTION_SCHEMA,  # noqa: E402
                                   normalize_strict_schema,
                                   parse_json_object, response_format)
from core.llm_client import (_chat_json, _response_modes,  # noqa: E402
                             SYSTEM_PROMPT, SYSTEM_PROMPT_V2)

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


def raises(fn, msg):
    try:
        fn()
    except Exception:
        ok(True, msg)
        return
    ok(False, msg)


# ---------- 1. JSON 提取 ----------
ok(parse_json_object('{"a":1}') == {"a": 1}, "普通 JSON")
ok(parse_json_object('```json\n{"a":1}\n```') == {"a": 1}, "代码围栏")
ok(parse_json_object('好的，结果如下：\n{"a":{"b":2}}\n以上。') == {"a": {"b": 2}},
   "前后解释文字 + 嵌套对象")
ok(parse_json_object('{"s":"含 } 和 { 的字符串","n":1}') ==
   {"s": "含 } 和 { 的字符串", "n": 1}, "字符串里的花括号不误判")
ok(parse_json_object('前面 {"a":1} 后面 {"b":2}') == {"a": 1},
   "多个对象取第一个可解析的")
ok(parse_json_object('{"a":1,}') == {"a": 1}, "尾随逗号兜底修复")
ok(parse_json_object('[1,2,3] {"a":1}') == {"a": 1}, "忽略非对象数组")
raises(lambda: parse_json_object("没有 JSON"), "没有 JSON 抛 ValueError")

# ---------- 2. response_format ----------
ok(response_format("object") == {"type": "json_object"}, "json_object 格式")
rf = response_format("schema", schema=V2_INSTRUCTION_SCHEMA, name="instr")
ok(rf["type"] == "json_schema" and rf["json_schema"]["name"] == "instr"
   and rf["json_schema"]["strict"] is False, "json_schema 格式（strict=false）")
ok(response_format("off") is None, "off 返回 None")
raises(lambda: response_format("schema"), "schema 模式缺 schema 报错")
raises(lambda: response_format("nope"), "未知模式报错")

# ---------- 3. strict schema 规范化 ----------
s = {"type": "object", "properties": {
    "a": {"type": "object", "properties": {
        "b": {"type": "string"}}},
    "c": {"type": "number"}}, "required": ["a"]}
n = normalize_strict_schema(s)
ok(n["required"] == ["a", "c"] and n["additionalProperties"] is False,
   "顶层对象全部属性必填 + 禁止额外属性")
ok(n["properties"]["a"]["required"] == ["b"]
   and n["properties"]["a"]["additionalProperties"] is False,
   "嵌套对象同样 strict")
raises(lambda: normalize_strict_schema(
    {"type": "object", "properties": {"x": {"type": "object", "properties": {}}}}),
    "空对象（非顶层）被拒绝")

# ---------- 4. 提示词 ----------
ok("json" in SYSTEM_PROMPT.lower(), "v1 提示词包含 json 字样（json_object 要求）")
ok("json" in SYSTEM_PROMPT_V2.lower() and "features" in SYSTEM_PROMPT_V2
   and '"version":"2.0"' in SYSTEM_PROMPT_V2, "v2 提示词包含 json + features + version")

# ---------- 5. response_format 降级 ----------
class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Msg(content)


class _Resp:
    def __init__(self, content):
        self.choices = [_Choice(content)]


class _Completions:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return _Resp(item)


class _Client:
    def __init__(self, script):
        self.completions = _Completions(script)
        self.chat = type("Chat", (), {"completions": self.completions})()


old_env = os.environ.get("AIMR_JSON_SCHEMA")
os.environ.pop("AIMR_JSON_SCHEMA", None)
ok(_response_modes() == ("object",), "默认只用 json_object（再回退 None）")

fc = _Client([RuntimeError("response_format not supported"), '{"ok":true}'])
d = _chat_json(fc, "m", [{"role": "user", "content": "json"}])
ok(d == {"ok": True}, "provider 拒绝 response_format 时自动降级")
ok(len(fc.completions.calls) == 2
   and "response_format" not in fc.completions.calls[1],
   "第二次调用去掉了 response_format")

fc = _Client(["不是 JSON", '{"ok":2}'])
d = _chat_json(fc, "m", [{"role": "user", "content": "json"}], retries=2)
ok(d == {"ok": 2} and len(fc.completions.calls) == 2,
   "解析失败追加提醒后重试成功")

fc = _Client(["不是 JSON", "也不是 JSON", "还不是"])
raises(lambda: _chat_json(fc, "m", [{"role": "user", "content": "json"}], retries=1),
       "全部失败抛 RuntimeError")

os.environ["AIMR_JSON_SCHEMA"] = "1"
ok(_response_modes() == ("schema", "object"), "AIMR_JSON_SCHEMA=1 时先试 schema")
if old_env is None:
    os.environ.pop("AIMR_JSON_SCHEMA", None)
else:
    os.environ["AIMR_JSON_SCHEMA"] = old_env

print(f"\nLLM 结构化输出测试全部通过：{PASS} 项 ✅")
