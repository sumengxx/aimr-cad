# -*- coding: utf-8 -*-
"""LLM 工具调用的本地执行层（与 tools/mcp_server.py 的能力一一对应）。

每个函数接收 tool arguments dict，返回 (文本结果, 是否错误)。
不启动网络；build_part / edit_model 是否真正建模由调用方（run_agent.py）
通过参数控制——agent 默认只做离线校验。
"""

from __future__ import annotations

import json


def check_instruction(args: dict) -> tuple[str, bool]:
    """国标合规校验（离线）。"""
    try:
        from validation.engine import validate_compliance
    except ImportError:
        from src.validation.engine import validate_compliance
    instr = args.get("instruction")
    if not isinstance(instr, dict):
        return "参数 instruction 必须是建模指令对象", True
    comp = validate_compliance(instr)
    return comp.format_text(), not comp.ok


def ask_gb(args: dict) -> tuple[str, bool]:
    """国标知识库检索（RAG，最多 top-3）。"""
    try:
        from core.llm_client import retrieve_context
    except ImportError:
        from src.core.llm_client import retrieve_context
    q = str(args.get("question", "")).strip()
    if not q:
        return "参数 question 不能为空", True
    try:
        top_k = int(args.get("top_k", 3))
    except Exception:
        top_k = 3
    ctx = retrieve_context(q, top_k=max(1, min(top_k, 3)))
    return (ctx or "（知识库无命中）"), False


def edit_model(args: dict) -> tuple[str, bool]:
    """对已有零件应用编辑 ops 并做国标校验。

    agent 场景默认 dry_run=true；只有显式传 dry_run=false 才会重建。
    """
    try:
        from core.editor import apply_ops
        from core.model_reader import load_instruction_for
        from validation.engine import validate_compliance
    except ImportError:
        from src.core.editor import apply_ops
        from src.core.model_reader import load_instruction_for
        from src.validation.engine import validate_compliance

    part = str(args.get("part_path") or "").strip()
    if not part:
        return "参数 part_path 不能为空", True
    instr0 = load_instruction_for(part)
    instr1, log = apply_ops(instr0, args.get("ops") or [])
    comp = validate_compliance(instr1)
    head = [f"模型: {instr0.get('name')} → 编辑 {len(log)} 处："] + [f"· {x}" for x in log]
    if not comp.ok:
        return ("\n".join(head) + "\n\n❌ 编辑后违反国标，已取消：\n"
                + comp.format_text()), True
    if args.get("dry_run", True):
        return "\n".join(head) + "\n\n✅ dry_run 通过国标校验（未重建）", False

    try:
        from core.builder import build
    except ImportError:
        from src.core.builder import build
    report = build(instr1, out_dir=args.get("out_dir") or None,
                   visible=bool(args.get("visible", False)))
    lines = head + ["", f"重建{'成功' if report.get('ok') else '失败'}：{report.get('saved')}",
                    "尺寸: " + " x ".join(
                        f"{d:g}" for d in (report.get("dims_mm") or ())) + " mm"]
    if report.get("history"):
        lines.append(f"版本快照: {report['history']}")
    return "\n".join(lines), not report.get("ok")


def instruction_summary(instr: dict) -> str:
    """给 edit 模式的用户消息用的紧凑指令摘要。"""
    return json.dumps(instr, ensure_ascii=False, separators=(",", ":"))


TOOL_HANDLERS = {
    "check_instruction": check_instruction,
    "ask_gb": ask_gb,
    "edit_model": edit_model,
}
