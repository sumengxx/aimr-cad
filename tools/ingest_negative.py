# -*- coding: utf-8 -*-
"""把负样本（历史踩坑案例）入库（Wave 1 / A2）。

knowledge_base/negative_cases.jsonl → 追加到 chunks.jsonl → Chroma 整库重建。
负样本让 RAG 检索能命中「以前怎么错的、怎么解的」，同类坑不再踩；LLM 侧则通过
提示词把常见坑前置。用法：python tools/ingest_negative.py
"""

import json
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "src"))

NEG = PROJECT / "knowledge_base" / "negative_cases.jsonl"
CHUNKS = PROJECT / "knowledge_base" / "chunks.jsonl"


def main() -> int:
    if not NEG.exists():
        print(f"缺少负样本文件: {NEG}")
        return 1
    cases = [json.loads(l) for l in NEG.read_text(encoding="utf-8").splitlines() if l.strip()]
    chunks = []
    if CHUNKS.exists():
        chunks = [json.loads(l) for l in CHUNKS.read_text(encoding="utf-8").splitlines() if l.strip()]
    have = {c.get("clause") for c in chunks if c.get("standard") == "NEGATIVE-CASES"}

    added = 0
    for c in cases:
        title = c.get("title") or ""
        if not title or title in have:
            continue
        text = (f"【类型：SolidWorks/API 踩坑案例】【坑：{title}】\n"
                f"现象：{c.get('symptom', '')}\n"
                f"原因：{c.get('root_cause', '')}\n"
                f"解法：{c.get('solution', '')}\n"
                f"阶段：{c.get('stage', '')}（来源：{c.get('source', '项目实测')}）")
        chunks.append({"text": text, "standard": "NEGATIVE-CASES",
                       "name": "SolidWorks/API 踩坑库", "clause": title, "page": 0})
        added += 1

    CHUNKS.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks),
                      encoding="utf-8")
    print(f"负样本：新增 {added} 条，总切片 {len(chunks)} 条")

    from src.rag import store
    col = store.build(chunks)
    print(f"Chroma 重建完成：集合 {store.COLLECTION} 共 {col.count()} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
