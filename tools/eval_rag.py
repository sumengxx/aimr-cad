# -*- coding: utf-8 -*-
"""阶段 3 验收：20 道标准问答的检索命中率（目标 ≥90%）。

判定规则（保守）：
    在**最多 3 条**返回切片中，存在一条同时满足
    ① 来自期望标准；② 正文含该题任一关键词 —— 记命中。

用法：
    python tools/eval_rag.py              # 默认 k=3
    python tools/eval_rag.py --k 2 --verbose
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
QUESTIONS = PROJECT / "eval" / "questions.json"
REPORT = PROJECT / "eval" / "report.json"


def main() -> int:
    k = 3
    verbose = "--verbose" in sys.argv
    if "--k" in sys.argv:
        k = int(sys.argv[sys.argv.index("--k") + 1])

    sys.path.insert(0, str(PROJECT))
    from src.rag.retriever import Retriever

    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    r = Retriever()
    rows, hits = [], 0
    for q in questions:
        got = r.search(q["q"], top_k=k)
        matched = None
        for c in got:
            if c["standard"] != q["standard"]:
                continue
            if any(kw in c["text"] for kw in q["keywords"]):
                matched = c
                break
        ok = matched is not None
        hits += ok
        rows.append({
            "id": q["id"], "q": q["q"], "expected": q["standard"], "hit": ok,
            "matched_clause": matched["clause"] if matched else None,
            "retrieved": [{"standard": c["standard"], "clause": c["clause"],
                           "score": c["score"]} for c in got],
        })
        if verbose or not ok:
            mark = "✅" if ok else "❌"
            print(f"{mark} {q['id']:>2}. {q['q']}")
            for c in got:
                print(f"      - {c['standard']} [{c['clause']}] {c['score']}")
            if not ok:
                print(f"      期望关键词: {q['keywords']}")

    rate = hits / len(questions)
    print(f"\n命中 {hits}/{len(questions)} = {rate:.1%}（top-{k}，目标 ≥90%）"
          f"{' ✅ 通过' if rate >= 0.9 else ' ❌ 未通过'}")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps({"k": k, "hits": hits, "total": len(questions),
                                  "rate": rate, "rows": rows}, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    print(f"报告: {REPORT}")
    return 0 if rate >= 0.9 else 1


if __name__ == "__main__":
    sys.exit(main())
