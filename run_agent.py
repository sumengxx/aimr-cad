# -*- coding: utf-8 -*-
"""工具调用 Agent 入口：自然语言 → 查国标 → 自校验 → 提交指令（可选建模）。

用法：
  # 只生成并校验（不启动 SolidWorks，默认）
  python run_agent.py --text "120×60×10 底板，中央 60×40 凸台高 8，2×Ø10 通孔，R2"

  # 生成 + 校验 + 真正建模（重操作）
  python run_agent.py --text "..." --build --no-visible

  # 编辑已有零件（默认 dry-run，--build 才重建）
  python run_agent.py --part output/xxx.sldprt --text "厚度改成 12，倒角改 C2"

可选：--out DIR、--draw、--paper A4|A3、--max-steps N、--instruction JSON。
"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
try:
    from core.console import setup_console
    setup_console()
except Exception:
    pass

from ai.agent import fallback_from_text, run_agent          # noqa: E402
from ai.agent_tools import TOOL_HANDLERS                   # noqa: E402
from core.editor import apply_ops                          # noqa: E402
from core.errors import InstructionError                    # noqa: E402
from core.llm_client import _load_credentials              # noqa: E402
from core.model_reader import load_instruction_for         # noqa: E402
from core.schema import SchemaError, validate_instruction  # noqa: E402
from validation.engine import validate_compliance          # noqa: E402


def _print_trace(trace: list) -> None:
    if not trace:
        print("[agent] 没有调用任何工具")
        return
    for t in trace:
        args = json.dumps(t.get("args") or {}, ensure_ascii=False)
        if len(args) > 160:
            args = args[:157] + "..."
        result = str(t.get("result") or "").replace("\n", " ")
        if len(result) > 240:
            result = result[:237] + "..."
        mark = "✅" if t.get("ok") else "❌"
        print(f"  [{t['step'] + 1}] {mark} {t['tool']}({args}) → {result}")


def _make_client():
    key, base_url, model = _load_credentials()
    if not key:
        print("❌ 未配置 LLM API 密钥（项目根 .env 的 DEEPSEEK_API_KEY 等）")
        return None, None
    from openai import OpenAI
    import os
    os.environ["OPENAI_API_KEY"] = key
    return OpenAI(base_url=base_url), model


# ---------------------------------------------------------------- --demo
_DEMO_V2 = {
    "version": "2.0", "unit": "mm", "name": "Demo-底板与凸台",
    "features": [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
         "depth": 10, "merge": False},
        {"id": "F2", "op": "extrude", "on": "F1.top",
         "profile": {"type": "rect", "x": 30, "y": 10, "w": 60, "h": 40},
         "depth": 8, "merge": True},
        {"id": "H1", "op": "hole", "on": "F1.top", "spec": "M6",
         "positions": [[15, 30], [105, 30]], "through": True},
    ],
}


class _ScriptedClient:
    """--demo 用的脚本化模型：按顺序吐出 tool_calls，不联网。"""

    def __init__(self, script):
        self.script = list(script)
        self.completions = self
        self.chat = type("Chat", (), {"completions": self})()

    def create(self, **kwargs):
        from types import SimpleNamespace as NS
        if not self.script:
            return NS(choices=[NS(message=NS(content="(demo 脚本结束)",
                                             tool_calls=None))])
        content, tool_calls = self.script.pop(0)
        tc = [NS(id=f"demo_{i}", type="function",
                 function=NS(name=n, arguments=a))
              for i, (n, a) in enumerate(tool_calls)]
        return NS(choices=[NS(message=NS(content=content, tool_calls=tc))])


def _demo_client(mode: str, part: str = None):
    if mode == "edit":
        ops = [{"op": "set_feature", "id": "F1", "values": {"depth": 12}},
               {"op": "set_chamfer", "id": "C1", "distance": 2}]
        script = [
            ("", [("ask_gb", {"question": "倒角 C 系列"})]),
            ("", [("edit_model", {"part_path": part, "ops": ops,
                                  "dry_run": True})]),
            ("", [("submit_edit_ops", {"ops": ops})]),
        ]
    else:
        script = [
            ("", [("ask_gb", {"question": "M6 通孔直径"})]),
            ("", [("check_instruction", {"instruction": _DEMO_V2})]),
            ("", [("submit_instruction", {"instruction": _DEMO_V2})]),
        ]
    print("[agent] DEMO 模式：脚本化模型响应，不联网；工具真实执行")
    return _ScriptedClient(script), "demo-scripted"


def _build_and_maybe_draw(instr: dict, args) -> int:
    from core.builder import build
    try:
        report = build(instr, out_dir=args.out, visible=not args.no_visible)
    except Exception as exc:                       # noqa: BLE001
        print(f"❌ 建模失败: {exc}")
        return 1
    print("\n===== 建模结果 =====")
    print(f"  保存: {report.get('saved')}")
    dims = report.get("dims_mm") or ()
    if dims:
        print(f"  尺寸: {' x '.join(f'{d:g}' for d in dims)} mm"
              f"{' ✅' if report.get('dims_ok') else ' ❌'}")
    if report.get("history"):
        print(f"  版本快照: {report['history']}")
    for w in report.get("warnings") or []:
        print(f"  ⚠ {w}")

    if args.draw and report.get("ok") and report.get("saved"):
        from drawing.pipeline import draw_from_build_report
        from run_draw import _print_result
        dres = draw_from_build_report(report, instr, paper=args.paper,
                                      out_dir=args.out,
                                      visible=not args.no_visible)
        _print_result(dres)
        return 0 if dres.get("ok") else 1
    return 0 if report.get("ok") else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="AI Modeling Robot 工具调用 Agent")
    ap.add_argument("--text", required=True, help="自然语言需求/修改要求")
    ap.add_argument("--part", help="编辑模式：已有 .sldprt 路径")
    ap.add_argument("--instruction", help="显式指定当前模型定义 JSON（编辑模式）")
    ap.add_argument("--build", action="store_true",
                    help="提交后真正启动 SolidWorks 建模（重操作）")
    ap.add_argument("--draw", action="store_true", help="建模后自动出工程图")
    ap.add_argument("--paper", default="A4", choices=["A4", "A3"])
    ap.add_argument("--out", default=str(PROJECT_ROOT / "output"))
    ap.add_argument("--no-visible", action="store_true")
    ap.add_argument("--max-steps", type=int, default=8)
    ap.add_argument("--demo", action="store_true",
                    help="用脚本化模型响应演示工具循环（不联网，工具真实执行）")
    args = ap.parse_args()

    mode = "edit" if args.part else "build"
    if args.demo:
        client, model = _demo_client(mode, args.part)
    else:
        client, model = _make_client()
    if client is None:
        return 2

    # ---------------- 编辑模式 ----------------
    if mode == "edit":
        try:
            instr0 = (json.loads(Path(args.instruction).read_text(encoding="utf-8"))
                      if args.instruction else load_instruction_for(args.part))
        except Exception as exc:                    # noqa: BLE001
            print(f"❌ 读取模型定义失败: {exc}")
            return 2
        context = ("当前建模指令：\n"
                   + json.dumps(instr0, ensure_ascii=False, separators=(",", ":"))
                   + "\n\n修改要求：" + args.text)

        def exec_tool(name, tool_args):
            if name == "edit_model":
                a = dict(tool_args)
                a.setdefault("part_path", args.part)
                a["dry_run"] = True
                return TOOL_HANDLERS[name](a)
            return TOOL_HANDLERS[name](tool_args)

        print(f"[agent] 编辑模式 · 模型: {instr0.get('name')} · 模型名: {model}")
        res = run_agent(client, model, args.text, mode="edit",
                        max_steps=args.max_steps, context=context,
                        execute=exec_tool)
        _print_trace(res["trace"])
        ops = res.get("submitted")
        if ops is None:
            ops = fallback_from_text(res.get("final_text") or "", "ops")
        if not ops:
            print(f"❌ Agent 未提交 ops（停止原因: {res.get('stopped')}）")
            if res.get("final_text"):
                print(res["final_text"])
            return 2
        if isinstance(ops, dict) and isinstance(ops.get("ops"), list):
            ops = ops["ops"]

        try:
            instr1, log = apply_ops(instr0, ops)
        except InstructionError as exc:
            print(f"❌ ops 不合法: {exc}")
            return 2
        print("\n===== 应用的编辑 =====")
        for line in log:
            print(f"  · {line}")
        comp = validate_compliance(instr1)
        print(comp.format_text())
        if not comp.ok:
            print("❌ 编辑后违反国标，已取消（原零件未动）")
            return 1
        if not args.build:
            print("\n（未加 --build：只应用 ops 并校验，不重建）")
            return 0
        return _build_and_maybe_draw(instr1, args)

    # ---------------- 生成模式 ----------------
    print(f"[agent] 生成模式 · 模型名: {model}")
    res = run_agent(client, model, args.text, mode="build",
                    max_steps=args.max_steps)
    _print_trace(res["trace"])
    instr = res.get("submitted")
    if instr is None:
        instr = fallback_from_text(res.get("final_text") or "", "instruction")
    if not isinstance(instr, dict):
        print(f"❌ Agent 未提交建模指令（停止原因: {res.get('stopped')}）")
        if res.get("final_text"):
            print(res["final_text"])
        return 2

    try:
        norm = validate_instruction(instr)
    except SchemaError as exc:
        print("❌ 指令未通过 Schema 校验:")
        for msg in exc.errors:
            print("   -", msg)
        return 1
    print("\n===== 最终指令（已规范化）=====")
    print(json.dumps(norm, ensure_ascii=False, indent=2))
    comp = validate_compliance(instr)
    print(comp.format_text())
    if not comp.ok:
        print("❌ 国标校验未通过，取消建模")
        return 1
    if not args.build:
        print("\n（未加 --build：只生成并校验，不启动 SolidWorks）")
        return 0
    return _build_and_maybe_draw(instr, args)


if __name__ == "__main__":
    sys.exit(main())
