# -*- coding: utf-8 -*-
"""工具调用 Agent（OpenAI 兼容 function calling）。

借鉴 deepseek-recipe 的 ToolDefinition / ToolChoice 语义：
- tools 是 JSON Schema 描述的函数；
- tool_choice="auto" 让模型在“回答”和“调工具”之间选择；
- 工具结果以 role="tool" + tool_call_id 回灌，再进入下一轮。

本模块只负责**循环与消息编排**；工具执行由 `agent_tools.py` 提供，
CLI（run_agent.py）决定提交后是否真正建模。
"""

from __future__ import annotations

import json

try:
    from ai.agent_tools import TOOL_HANDLERS
    from ai.instruction_schema import parse_json_object
    from core.llm_client import EDIT_SYSTEM_PROMPT, SYSTEM_PROMPT_V2
except ImportError:                     # 从项目根 import src.ai...
    from src.ai.agent_tools import TOOL_HANDLERS
    from src.ai.instruction_schema import parse_json_object
    from src.core.llm_client import EDIT_SYSTEM_PROMPT, SYSTEM_PROMPT_V2

MAX_STEPS_DEFAULT = 8


def _fn(name: str, description: str, parameters: dict) -> dict:
    return {"type": "function",
            "function": {"name": name, "description": description,
                         "parameters": parameters}}


_ASK_GB = _fn(
    "ask_gb",
    "检索国标知识库（GB/T 4458.4、6403.4、5277、1800.2、1182、131 等），"
    "返回最多 3 条条款级切片。设计前不确定某条规则时先查。",
    {"type": "object", "required": ["question"],
     "properties": {
         "question": {"type": "string", "description": "国标问题，例如 M6 通孔直径"},
         "top_k": {"type": "integer", "minimum": 1, "maximum": 3},
     }},
)

_CHECK = _fn(
    "check_instruction",
    "对候选建模指令做离线国标合规校验（Schema v1/v2 + GB/T 5277 通孔、"
    "6403.4 圆角/倒角系列、1800.2 公差、封闭尺寸链、工艺可行性）。"
    "不启动 SolidWorks。提交前至少调用一次，并按 findings 修正。",
    {"type": "object", "required": ["instruction"],
     "properties": {"instruction": {"type": "object"}}},
)

_SUBMIT = _fn(
    "submit_instruction",
    "提交最终建模指令并结束。只有在你确认 check_instruction 通过后调用。",
    {"type": "object", "required": ["instruction"],
     "properties": {"instruction": {"type": "object"}}},
)

_EDIT = _fn(
    "edit_model",
    "对已有零件试运行增量编辑 ops（dry_run=true，不重建），返回国标校验结果。",
    {"type": "object", "required": ["part_path", "ops"],
     "properties": {
         "part_path": {"type": "string"},
         "ops": {"type": "array", "items": {"type": "object"}},
         "dry_run": {"type": "boolean", "default": True},
     }},
)

_SUBMIT_OPS = _fn(
    "submit_edit_ops",
    "提交最终编辑 ops 并结束。只有在你确认 edit_model(dry_run) 通过后调用。",
    {"type": "object", "required": ["ops"],
     "properties": {"ops": {"type": "array", "items": {"type": "object"}}}},
)

_BUILD_TOOLS = [_ASK_GB, _CHECK, _SUBMIT]
_EDIT_TOOLS = [_ASK_GB, _EDIT, _SUBMIT_OPS]

_AGENT_RULES = """

【工具工作流】
- 需要国标依据时调用 ask_gb；
- 生成候选指令后必须调用 check_instruction，按 findings 修正后再校验；
- 通过后调用 submit_instruction 提交最终指令并结束；
- 不要臆造国标数值；未入库的数据保持原样并说明。
"""

_EDIT_RULES = """

【工具工作流】
- 需要国标依据时调用 ask_gb；
- 先把候选 ops 交给 edit_model（dry_run=true）试运行，按结果修正；
- 通过后调用 submit_edit_ops 提交最终 ops 并结束；
- v2 指令用 set_feature/set_hole/set_chamfer/set_pattern/set_revolve/
  set_sphere/add_feature/remove_feature，按特征 id 定位。
"""


def system_prompt(mode: str) -> str:
    if str(mode).lower() == "edit":
        return EDIT_SYSTEM_PROMPT + _EDIT_RULES
    return SYSTEM_PROMPT_V2 + _AGENT_RULES


def tools_for(mode: str) -> list:
    return _EDIT_TOOLS if str(mode).lower() == "edit" else _BUILD_TOOLS


def _call_parts(call) -> tuple:
    """兼容 SDK 对象与测试里的 dict/SimpleNamespace。"""
    if isinstance(call, dict):
        fn = call.get("function") or {}
        return call.get("id"), fn.get("name"), fn.get("arguments")
    fn = getattr(call, "function", None)
    return (getattr(call, "id", None), getattr(fn, "name", None),
            getattr(fn, "arguments", None))


def _parse_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _assistant_tool_message(content: str, calls: list) -> dict:
    return {
        "role": "assistant",
        "content": content or None,
        "tool_calls": [
            {"id": cid, "type": "function",
             "function": {"name": name, "arguments":
                          raw if isinstance(raw, str) else json.dumps(raw,
                                                                      ensure_ascii=False)}}
            for cid, name, raw in calls
        ],
    }


def run_agent(client, model: str, text: str, *, mode: str = "build",
              max_steps: int = MAX_STEPS_DEFAULT, temperature: float = 0.1,
              execute=None, context: str = None, tool_choice: str = "auto") -> dict:
    """运行工具调用循环。

    返回：
      {"submitted": 指令或 ops 列表 | None,
       "kind": "instruction" | "ops" | None,
       "trace": [{"step","tool","args","ok","result"}],
       "messages": 完整消息（便于审计）,
       "final_text": 模型最后一次自然语言输出,
       "stopped": "submitted" | "no_tool_calls" | "max_steps"}
    """
    execute = execute or (lambda name, args: TOOL_HANDLERS[name](args))
    messages = [{"role": "system", "content": system_prompt(mode)},
                {"role": "user", "content": context or text}]
    trace: list[dict] = []
    submitted = None
    kind = None
    final_text = ""

    for step in range(max(1, int(max_steps))):
        resp = client.chat.completions.create(
            model=model, messages=messages,
            tools=tools_for(mode), tool_choice=tool_choice,
            temperature=float(temperature),
        )
        msg = resp.choices[0].message
        content = getattr(msg, "content", "") or ""
        final_text = content or final_text
        raw_calls = getattr(msg, "tool_calls", None) or []
        calls = [_call_parts(c) for c in raw_calls]
        calls = [c for c in calls if c[1]]

        if not calls:
            messages.append({"role": "assistant", "content": content})
            return {"submitted": None, "kind": None, "trace": trace,
                    "messages": messages, "final_text": final_text,
                    "stopped": "no_tool_calls"}

        messages.append(_assistant_tool_message(content, calls))

        for cid, name, raw in calls:
            args = _parse_args(raw)
            if name == "submit_instruction":
                submitted = args.get("instruction", args)
                kind = "instruction"
                result, is_err = "已提交最终建模指令。", False
            elif name == "submit_edit_ops":
                submitted = args.get("ops", args)
                kind = "ops"
                result, is_err = "已提交最终编辑 ops。", False
            else:
                fn = TOOL_HANDLERS.get(name)
                if fn is None:
                    result, is_err = f"未知工具: {name}", True
                else:
                    try:
                        result, is_err = execute(name, args)
                    except Exception as exc:      # noqa: BLE001
                        result, is_err = f"{type(exc).__name__}: {exc}", True
            trace.append({"step": step, "tool": name, "args": args,
                          "ok": not is_err, "result": str(result)})
            messages.append({"role": "tool", "tool_call_id": cid or f"call_{step}",
                             "content": str(result)})

        if submitted is not None:
            return {"submitted": submitted, "kind": kind, "trace": trace,
                    "messages": messages, "final_text": final_text,
                    "stopped": "submitted"}

    return {"submitted": None, "kind": None, "trace": trace,
            "messages": messages, "final_text": final_text,
            "stopped": "max_steps"}


def fallback_from_text(final_text: str, kind: str = "instruction"):
    """模型没调 submit 时，从最后的自然语言里兜底提取 JSON。"""
    try:
        obj = parse_json_object(final_text or "")
    except Exception:
        return None
    if kind == "ops":
        if isinstance(obj.get("ops"), list):
            return obj["ops"]
        if "op" in obj:
            return [obj]
        return None
    return obj
