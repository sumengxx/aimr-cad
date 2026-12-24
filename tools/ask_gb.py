# -*- coding: utf-8 -*-
"""问国标知识库：默认只打印最多 3 条检索切片（每片 300~500 字）。

用法：
    python tools/ask_gb.py "M6 通孔直径应取多少"
    python tools/ask_gb.py "R5 是否符合推荐值" --llm     # 让 LLM 只依据检索结果作答

说明：
    上下文里永远不超过 3 片；--k 只能取 1~3。
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

ANSWER_PROMPT = """你是机械制图国标助手。只依据给出的国标条文回答，不要编造。
如果条文不足以回答，直接说“检索到的条文中没有明确答案”。
回答控制在 120 字以内，并注明标准号与章节号。"""


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    query = args[0]
    k = 3
    if "--k" in sys.argv:
        k = max(1, min(int(sys.argv[sys.argv.index("--k") + 1]), 3))

    from src.rag.retriever import Retriever

    hits = Retriever().search(query, top_k=k)
    for i, c in enumerate(hits, 1):
        print(f"\n--- 切片 {i}/{len(hits)} | {c['standard']} | 章节 {c['clause']} | 第 {c['page']} 页")
        print(c["text"])

    if "--llm" in sys.argv:
        from src.core.llm_client import _load_credentials
        key, base_url, model = _load_credentials()
        if not key:
            print("\n[--llm] 未配置密钥，跳过生成")
            return 0
        from openai import OpenAI

        ctx = "\n\n".join(c["text"] for c in hits)
        resp = OpenAI(api_key=key, base_url=base_url).chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": ANSWER_PROMPT},
                      {"role": "user", "content": f"国标条文：\n{ctx}\n\n问题：{query}"}],
            temperature=0.0,
        )
        print("\n=== 回答 ===")
        print(resp.choices[0].message.content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
