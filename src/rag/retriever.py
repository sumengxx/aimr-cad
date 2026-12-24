# -*- coding: utf-8 -*-
"""检索：向量召回 + BM25 召回，归一化分数融合后**只返回 2~3 条**切片。

按使用方要求，单次检索最多 3 条（默认 3，可调小），绝不把十几条国标段落
一次性塞进上下文。每条切片本身也只有 300~500 字。
"""

from __future__ import annotations

import math
import re
from collections import Counter

from . import store, knowledge_records

MAX_TOP_K = 3
DEFAULT_TOP_K = 3

_CJK = re.compile(r"[一-鿿]")


_JIEBA_READY = False


def _jieba():
    global _JIEBA_READY
    import logging

    import jieba

    if not _JIEBA_READY:
        jieba.setLogLevel(logging.WARNING)  # 别在建模输出里刷“Building prefix dict”
        _JIEBA_READY = True
    return jieba


def tokenize(text: str) -> list[str]:
    """jieba 分词 + 中文二元组，兼顾专有词与短查询。"""
    jieba = _jieba()
    text = text.lower()
    words = [w for w in jieba.lcut(text) if w.strip() and not w.isspace()]
    grams = []
    for run in re.findall(r"[一-鿿]{2,}", text):
        grams.extend(run[i:i + 2] for i in range(len(run) - 1))
    tokens = [w for w in words if _CJK.search(w) or w.isalnum()]
    return tokens + grams


class BM25:
    def __init__(self, docs: list[dict], k1: float = 1.5, b: float = 0.75):
        self.docs = docs
        self.tfs = [Counter(tokenize(d["text"])) for d in docs]
        self.lens = [sum(tf.values()) for tf in self.tfs]
        self.avg = sum(self.lens) / max(len(self.lens), 1)
        self.k1, self.b = k1, b
        df = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        n = len(docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}

    def scores(self, query: str) -> list[float]:
        q = tokenize(query)
        out = []
        for tf, dl in zip(self.tfs, self.lens):
            score = 0.0
            for w in q:
                if w not in tf:
                    continue
                f = tf[w]
                score += self.idf.get(w, 0.0) * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * dl / max(self.avg, 1)))
            out.append(score)
        return out


class Retriever:
    def __init__(self, embedder=None, path=store.DB_PATH, *, knowledge=False):
        from .embedder import BGEEmbedder

        self.embedder = embedder or BGEEmbedder()
        self.col = (store.load_records if knowledge else store.load)(path, self.embedder)
        self.chunks = store.all_chunks(self.col)
        self.by_id = {c["id"]: c for c in self.chunks}
        self.bm25 = BM25(self.chunks)

    def search(self, query: str, top_k: int = DEFAULT_TOP_K,
               standard: str | None = None, *, knowledge_type: str | None = None) -> list[dict]:
        """返回 ≤3 条最相关切片（含 text/standard/clause/page/score）。

        融合方式：归一化 BM25 分数 + 余弦相似度。标准问答里“原词命中”很关键，
        纯 RRF 会被若干条中等相关的向量结果淹没，所以这里保留 BM25 的强信号；
        当 BM25 最高分很低（纯语义查询）时自动降低它的权重。
        """
        top_k = max(1, min(int(top_k), MAX_TOP_K))
        if knowledge_type is not None and knowledge_type not in knowledge_records.KINDS:
            raise ValueError('UNKNOWN_ENGINEERING_KNOWLEDGE_TYPE')
        filters = ([{"standard": standard}] if standard else []) + ([{"knowledge_type": knowledge_type}] if knowledge_type else [])
        where = filters[0] if len(filters)==1 else ({'$and': filters} if filters else None)
        if not self.chunks:
            return []

        vres = self.col.query(
            query_texts=[query], n_results=min(10, len(self.chunks)),
            where=where, include=["distances"])
        vids = vres["ids"][0]
        vdist = vres["distances"][0]
        vsim = {cid: max(0.0, 1.0 - float(d)) for cid, d in zip(vids, vdist)}

        bm = self.bm25.scores(query)
        bm_by_id = {c["id"]: s for c, s in zip(self.chunks, bm)}
        max_bm = max(bm) if bm else 0.0
        bm_w = 0.55 if max_bm >= 5.0 else 0.25

        order = sorted(range(len(self.chunks)), key=lambda i: bm[i], reverse=True)
        candidates = set(vids)
        for i in order[:10]:
            if ((standard is None or self.chunks[i]["standard"] == standard)
                    and (knowledge_type is None or self.chunks[i].get('knowledge_type') == knowledge_type)):
                candidates.add(self.chunks[i]["id"])

        ranked = []
        for cid in candidates:
            bm_norm = bm_by_id.get(cid, 0.0) / max_bm if max_bm > 0 else 0.0
            score = bm_w * bm_norm + (1.0 - bm_w) * vsim.get(cid, 0.0)
            ranked.append((cid, score))
        ranked.sort(key=lambda kv: kv[1], reverse=True)

        out = []
        for cid, score in ranked:
            c = dict(self.by_id[cid])
            if c.get('knowledge_type') and not knowledge_records.bindings_current(c):
                continue
            c["score"] = round(score, 4)
            out.append(c)
            if len(out) == top_k:
                break
        return out

    def context(self, query: str, top_k: int = DEFAULT_TOP_K) -> str:
        """拼给 LLM 的上下文块（≤3 条，每条自带标准号/章节号）。"""
        blocks = []
        for chunk in self.search(query, top_k):
            text = chunk['text']
            if chunk.get('knowledge_type'):
                text += (f"\n单位:{chunk['units']}\n适用条件:{chunk['conditions']}"
                         f"\n文件证据（仅绑定，非自动工程验收）:{chunk['bindings']}")
            blocks.append(text)
        return '\n\n'.join(blocks)
