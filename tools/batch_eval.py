# -*- coding: utf-8 -*-
"""批量评测（Wave 2 / B3）：cases/ 全部走国标校验引擎（离线，不启动 SolidWorks）。

命名约定：legal_*.json 期望合规通过；illegal_*.json 期望被拦截。
产出 eval/batch_report.md —— 论文可直接引用的批量测试表。
用法：python tools/batch_eval.py
"""

import json
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from validation.engine import validate_compliance  # noqa: E402


def main() -> int:
    cases_dir = PROJECT / "cases"
    files = sorted(cases_dir.rglob("*.json")) if cases_dir.exists() else []
    if not files:
        print("cases/ 下没有用例")
        return 1

    rows = []
    t0 = time.time()
    for f in files:
        rel = f.relative_to(cases_dir).as_posix()
        try:
            instr = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:                       # noqa: BLE001
            rows.append((rel, "?", "?", False, 0, f"JSON 解析失败: {e}"))
            continue
        expect_pass = f.name.startswith("legal")
        comp = validate_compliance(instr)
        ok = comp.ok
        match = (ok == expect_pass)
        msgs = [f"[{x.rule_id}] {x.message}" for x in (comp.failures() + comp.warnings())][:2]
        rows.append((rel, "通过" if expect_pass else "拦截",
                     "通过" if ok else "拦截", match, len(comp.findings),
                     "; ".join(msgs) or "-"))

    legal = [r for r in rows if r[1] == "通过"]
    illegal = [r for r in rows if r[1] == "拦截"]
    legal_ok = sum(1 for r in legal if r[3])
    illegal_ok = sum(1 for r in illegal if r[3])
    elapsed = time.time() - t0

    lines = ["# 批量评测报告（国标校验引擎 · 离线）", "",
             f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"- 用例：{len(rows)}（合法 {len(legal)} / 违规 {len(illegal)}），耗时 {elapsed:.2f}s", "",
             "| 用例 | 预期 | 实际 | 判定 | findings | 关键信息 |",
             "|---|---|---|---|---|---|"]
    for rel, exp, act, match, cnt, msg in rows:
        lines.append(f"| {rel} | {exp} | {act} | {'✅' if match else '❌'} | {cnt} | {msg} |")
    lines += ["", "## 汇总", "",
              f"- 合法用例通过率：**{legal_ok}/{len(legal)}**",
              f"- 违规用例拦截率：**{illegal_ok}/{len(illegal)}**",
              f"- 总体判定准确率：**{legal_ok + illegal_ok}/{len(rows)}**", ""]
    out = PROJECT / "eval" / "batch_report.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[-6:]))
    print(f"报告: {out}")
    return 0 if legal_ok + illegal_ok == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
