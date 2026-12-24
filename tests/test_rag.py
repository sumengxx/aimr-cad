# -*- coding: utf-8 -*-
"""阶段 3 离线测试：切片规则 + 检索条数限制 + 20 题命中率。

运行: python tests/test_rag.py
需要本地已建好 Chroma 库（python -m src.rag.ingest）。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.rag.chunker import CHUNK_MAX, chunk_document, normalize_text  # noqa: E402
from src.rag.retriever import MAX_TOP_K, Retriever                      # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


# ---------- 1. 文本归一化 ----------
t = normalize_text("ＧＢ／Ｔ　１０６０９．１ 犌犅／犜 犆１＞犚")
ok("GB/T 10609.1" in t, "全角字母/数字、全角空格归一化为半角")
ok("GB/T" in t and "C1>R" in t, "字体子集乱码（犌犅／犜、犆）还原为拉丁字母")

# ---------- 2. 切片规则 ----------
doc = """[第 1 页]
1 范围
本标准规定了倒圆与倒角。
2 规范性引用文件
下列文件中的条款通过引用成为本部分的条款。
3. 1 机件的真实大小应以图样上所注的尺寸数值为依据。
3. 2 图样中以毫米为单位时，不需标注单位符号。
4.1.1 尺寸界线用细实线绘制。
"""
chunks = chunk_document(doc, "GB/T 0000-2020", "测试标准")
ok(chunks, "能切出切片")
ok(all(len(c["text"]) <= CHUNK_MAX for c in chunks), f"每片 ≤ {CHUNK_MAX} 字")
ok(all(c["text"].startswith("【标准：GB/T 0000-2020") for c in chunks), "每片段首带元信息头")
ok(all("【章节：" in c["text"] for c in chunks), "每片段首都带章节号")
ok(any("4.1.1" in c["text"] for c in chunks), "OCR 的 “4.1.1” 条款号保留在正文中")
ok(all(c["clause"] for c in chunks), "每片都有章节号元数据")

# ---------- 3. 检索条数上限 ----------
r = Retriever()
res = r.search("M6 通孔直径应取多少", top_k=99)
ok(len(res) <= MAX_TOP_K, f"即使请求 99 条，也只返回 {MAX_TOP_K} 条（实际 {len(res)}）")
ok(len(r.search("标题栏", top_k=2)) <= 2, "top_k=2 时最多 2 条")
ok(all(len(c["text"]) <= CHUNK_MAX for c in res), "返回的切片长度同样受 500 字约束")

# ---------- 4. 20 题验收 ----------
qs = json.loads((ROOT / "eval" / "questions.json").read_text(encoding="utf-8"))
hits = 0
for q in qs:
    got = r.search(q["q"], top_k=3)
    if any(c["standard"] == q["standard"] and any(kw in c["text"] for kw in q["keywords"])
           for c in got):
        hits += 1
rate = hits / len(qs)
ok(rate >= 0.9, f"20 题 top-3 命中率 {hits}/{len(qs)} = {rate:.0%}，≥90%")

print(f"\n阶段 3 测试全部通过：{PASS} 项 ✅")
