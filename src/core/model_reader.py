# -*- coding: utf-8 -*-
"""读取已有零件的可编辑模型定义（Wave 3 / C2）。

设计决策：**不逆向解析 COM 特征树，而是读取模型定义（规范化建模指令 JSON）**。
参数化定义本来就持久化在会话日志 / 历史快照里，它比 COM 特征树更完整
（含全部尺寸语义与国标约束），编辑 = 改定义 + 整树重建，
天然复用国标校验与尺寸核验 —— 与「手工改草图再重建」同构，但可自动化、可审计。

查找顺序（load_instruction_for）：
1. 零件同目录 <stem>.json（run_draw 约定的指令文件）
2. output/history/<stem>/latest.json（Wave 2 / B2 版本快照）
3. logs/session_*/instruction.json 中零件名匹配的最新一份
"""

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _is_definition(d) -> bool:
    """v1 看 base_feature；v2 看 version 2.0 + features。"""
    if not isinstance(d, dict):
        return False
    if "base_feature" in d:
        return True
    return str(d.get("version")) == "2.0" and isinstance(d.get("features"), list)


def load_instruction_for(part_path) -> dict:
    """返回该零件对应的建模指令 dict；找不到抛 FileNotFoundError。"""
    part = Path(part_path)
    if not part.exists():
        raise FileNotFoundError(f"零件不存在: {part}")
    stem = part.stem

    candidates = [
        part.parent / f"{stem}.json",
        PROJECT_ROOT / "output" / "history" / stem / "latest.json",
    ]
    for c in candidates:
        if c.exists():
            try:
                d = json.loads(c.read_text(encoding="utf-8"))
            except Exception:
                continue
            if _is_definition(d):
                return d

    logs = PROJECT_ROOT / "logs"
    if logs.exists():
        for d in sorted(logs.glob("session_*"), reverse=True):
            f = d / "instruction.json"
            if not f.exists():
                continue
            try:
                t = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if _is_definition(t) and t.get("name") == stem:
                return t

    raise FileNotFoundError(
        f"未找到 {stem} 的模型定义（已尝试 同目录.json / history/latest.json / 会话日志）。"
        "可先把指令 JSON 放到零件同目录，或用 --instruction 指定。")
