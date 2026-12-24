# -*- coding: utf-8 -*-
"""工具调用 Agent 离线测试（mock client，不联网、不建模）。

运行: python tests/test_agent.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai.agent import fallback_from_text, run_agent, tools_for  # noqa: E402
from ai.agent_tools import check_instruction, edit_model        # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


VALID_V2 = {
    "version": "2.0", "unit": "mm", "name": "agent-test",
    "features": [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40},
         "depth": 10, "merge": False},
    ],
}


class _Fn:
    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments


class _Call:
    def __init__(self, cid, name, arguments):
        self.id = cid
        self.type = "function"
        self.function = _Fn(name, arguments)


class _Msg:
    def __init__(self, content="", tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls


class _Choice:
    def __init__(self, msg):
        self.message = msg


class _Resp:
    def __init__(self, msg):
        self.choices = [_Choice(msg)]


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


def calls(*items):
    return [_Call(f"c{i}", name, args) for i, (name, args) in enumerate(items)]


# ---------- 1. ask_gb → check_instruction → submit ----------
script = [
    _Msg(tool_calls=calls(("ask_gb", '{"question":"M6 通孔直径"}'))),
    _Msg(tool_calls=calls(("check_instruction",
                           '{"instruction": %s}' % __import__("json").dumps(VALID_V2)))),
    _Msg(tool_calls=calls(("submit_instruction",
                           '{"instruction": %s}' % __import__("json").dumps(VALID_V2)))),
]
fc = _Client(script)
seen = []


def exec_tool(name, args):
    seen.append((name, args))
    return (f"{name}-ok", False)


res = run_agent(fc, "m", "做一个 60x40x10 的板", mode="build",
                max_steps=8, execute=exec_tool)
ok(res["stopped"] == "submitted", "三步后提交并停止")
ok(res["kind"] == "instruction" and res["submitted"] == VALID_V2, "提交的是建模指令")
ok([t["tool"] for t in res["trace"]] ==
   ["ask_gb", "check_instruction", "submit_instruction"], "工具调用顺序正确")
ok([n for n, _ in seen] == ["ask_gb", "check_instruction"], "submit 不经过执行层")
ok(any(m.get("role") == "tool" for m in res["messages"]), "工具结果以 role=tool 回灌")
ok(all(c["tool_choice"] == "auto" for c in fc.completions.calls),
   "tool_choice=auto")
ok(fc.completions.calls[0]["tools"] == tools_for("build"), "发送的是 build 工具集")

# ---------- 2. 无工具调用 → 自然语言结束 ----------
res = run_agent(_Client([_Msg("我建议先确认尺寸。")]), "m", "x", mode="build",
                max_steps=3, execute=exec_tool)
ok(res["stopped"] == "no_tool_calls" and res["submitted"] is None
   and res["final_text"] == "我建议先确认尺寸。", "无工具调用时直接返回文本")

# ---------- 3. max_steps ----------
script = [_Msg(tool_calls=calls(("ask_gb", '{"question":"Q%d"}' % i)))
          for i in range(2)]
res = run_agent(_Client(script), "m", "x", mode="build", max_steps=2,
                execute=exec_tool)
ok(res["stopped"] == "max_steps" and res["submitted"] is None
   and len(res["trace"]) == 2, "达到 max_steps 停止")

# ---------- 4. 编辑模式 ----------
ops = [{"op": "set_feature", "id": "F1", "values": {"depth": 12}}]
script = [_Msg(tool_calls=calls(
    ("submit_edit_ops", '{"ops": %s}' % __import__("json").dumps(ops))))]
res = run_agent(_Client(script), "m", "厚度改 12", mode="edit",
                max_steps=4, execute=exec_tool)
ok(res["kind"] == "ops" and res["submitted"] == ops, "编辑模式提交 ops")
ok(tools_for("edit")[-1]["function"]["name"] == "submit_edit_ops",
   "编辑模式工具集包含 submit_edit_ops")

# ---------- 5. 参数是 dict 也能处理 ----------
script = [_Msg(tool_calls=[_Call("c1", "ask_gb", {"question": "M6"})]),
          _Msg(tool_calls=calls(("submit_instruction",
                                 '{"instruction": %s}' % __import__("json").dumps(VALID_V2))))]
res = run_agent(_Client(script), "m", "x", mode="build", max_steps=3,
                execute=exec_tool)
ok(res["trace"][0]["args"] == {"question": "M6"}, "tool arguments 为 dict 时兼容")

# ---------- 6. fallback_from_text ----------
ok(fallback_from_text('结果如下：%s 完毕' % __import__("json").dumps(VALID_V2))
   == VALID_V2, "无 submit 时从文本兜底提取指令")
ok(fallback_from_text('{"ops":[{"op":"set"}]}', "ops") == [{"op": "set"}],
   "无 submit 时从文本兜底提取 ops")
ok(fallback_from_text("没有 JSON") is None, "无 JSON 兜底返回 None")

# ---------- 7. 工具执行层 ----------
text, err = check_instruction({"instruction": VALID_V2})
ok(not err and "合规" in text, "check_instruction 对合法 v2 返回合规")
bad = __import__("copy").deepcopy(VALID_V2)
bad["features"][0]["depth"] = 0
text, err = check_instruction({"instruction": bad})
ok(err and "必须大于 0" in text, "check_instruction 对 depth=0 返回失败")
text, err = check_instruction({"instruction": "不是对象"})
ok(err, "check_instruction 拒绝非对象参数")
text, err = edit_model({})
ok(err and "part_path" in text, "edit_model 缺少参数时报错")

print(f"\n工具调用 Agent 测试全部通过：{PASS} 项 ✅")
