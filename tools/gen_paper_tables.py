# -*- coding: utf-8 -*-
"""论文测试记录表生成器（Wave 1 / A3）。

汇总 logs/session_*/report.json（每轮建模的完整链路记录）→ eval/paper_tables.md：
  表 1 会话测试记录（时间/零件/结果/错误分类/尝试次数/耗时）
  表 2 汇总指标（成功/拦截/失败、自愈次数、平均耗时）
用法：python tools/gen_paper_tables.py
"""

import json
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
LOGS = PROJECT / "logs"
OUT = PROJECT / "eval" / "paper_tables.md"


def main() -> int:
    sessions = sorted(LOGS.glob("session_*")) if LOGS.exists() else []
    rows = []
    for d in sessions:
        rp = d / "report.json"
        if not rp.exists():
            rows.append((d.name, "-", "失败（无报告）", "-", "-", "-"))
            continue
        try:
            r = json.loads(rp.read_text(encoding="utf-8"))
        except Exception as e:                       # noqa: BLE001
            rows.append((d.name, "-", f"报告解析失败 {e}", "-", "-", "-"))
            continue
        if r.get("ok") is False and r.get("error"):
            rows.append((d.name, "-", "失败", "-", "-", "-"))
            continue
        hist = r.get("fix_history") or []
        kind = (hist[-1].get("error_kind") if hist and isinstance(hist[-1], dict) else "") or "-"
        if r.get("ok"):
            res = "成功"
        elif r.get("blocked_by") == "compliance":
            res = "国标拦截"
        else:
            res = "未通过"
        rows.append((d.name, r.get("name") or "-", res, kind,
                     r.get("attempts", 1) or 1, f"{r.get('elapsed_s', 0)}s"))

    ok = sum(1 for r in rows if r[2] == "成功")
    blocked = sum(1 for r in rows if r[2] == "国标拦截")
    fail = sum(1 for r in rows if r[2] not in ("成功", "国标拦截"))
    healed = sum(1 for r in rows if r[2] == "成功" and isinstance(r[4], int) and r[4] > 1)
    elapseds = []
    for r in rows:
        if r[2] == "成功" and str(r[5]).endswith("s"):
            try:
                elapseds.append(float(str(r[5])[:-1]))
            except ValueError:
                pass
    avg = sum(elapseds) / len(elapseds) if elapseds else 0.0

    md = ["# 系统测试记录（tools/gen_paper_tables.py 自动生成）", "",
          f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
          f"- 数据源：logs/session_*/report.json（会话 {len(rows)} 个）", "",
          "## 表 1　建模会话测试记录", "",
          "| 会话 | 零件 | 结果 | 错误分类 | 尝试次数 | 耗时 |",
          "|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} |")
    md += ["", "## 表 2　汇总指标", "",
           f"- 成功 {ok} / 国标拦截 {blocked} / 失败 {fail}（共 {len(rows)} 会话）",
           f"- 自愈成功（尝试次数>1 最终成功）：{healed}",
           f"- 成功会话平均耗时：{avg:.1f}s", ""]
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md[-6:]))
    print(f"报告: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
