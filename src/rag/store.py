# -*- coding: utf-8 -*-
"""Chroma 持久化向量库（BGE 中文向量）。"""

from __future__ import annotations

import hashlib
from pathlib import Path

from .embedder import BGEEmbedder

PROJECT = Path(__file__).resolve().parents[2]
DB_PATH = PROJECT / "knowledge_base" / "chroma"
COLLECTION = "gb_standards_v1"
RECORD_COLLECTION = "engineering_records_v1"


def _make_ef(embedder: BGEEmbedder):
    """Chroma 1.x 的 EmbeddingFunction 协议。"""
    from chromadb.api.types import EmbeddingFunction, Embeddings

    class BgeEF(EmbeddingFunction):
        def __call__(self, input):  # noqa: A002 - Chroma 协议参数名
            return embedder.encode(list(input)).tolist()

        @staticmethod
        def name() -> str:
            return "bge-small-zh-v1.5-onnx"

        def get_config(self):
            return {}

        @staticmethod
        def build_from_config(config):
            return BgeEF()

        def default_space(self) -> str:
            return "cosine"

        def supported_spaces(self):
            return ["cosine", "l2", "ip"]

    return BgeEF()


def get_client(path: Path | str = DB_PATH):
    import chromadb

    Path(path).mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(path))


def build(chunks: list[dict], reset: bool = True, embedder: BGEEmbedder | None = None,
          path: Path | str = DB_PATH):
    """重建集合。chunks: [{text, standard, name, clause, page}]"""
    if not chunks:
        raise ValueError("没有可入库的切片")
    embedder = embedder or BGEEmbedder()
    client = get_client(path)
    if reset:
        try:
            client.delete_collection(COLLECTION)
        except Exception:
            pass
    col = client.get_or_create_collection(
        COLLECTION, embedding_function=_make_ef(embedder),
        metadata={"hnsw:space": "cosine"})

    ids, docs, metas = [], [], []
    for idx, c in enumerate(chunks):
        digest = hashlib.md5((c["standard"] + c["clause"] + str(idx)).encode()).hexdigest()[:12]
        ids.append(f"{c['standard']}-{digest}")
        docs.append(c["text"])
        metas.append({
            "standard": c["standard"], "name": c["name"],
            "clause": c["clause"], "page": int(c.get("page", 0)),
        })
    # 分批写入，避免一次性请求过大
    step = 128
    for i in range(0, len(ids), step):
        col.add(ids=ids[i:i + step], documents=docs[i:i + step],
                metadatas=metas[i:i + step])
    return col


def load(path: Path | str = DB_PATH, embedder: BGEEmbedder | None = None):
    embedder = embedder or BGEEmbedder()
    client = get_client(path)
    return client.get_collection(COLLECTION, embedding_function=_make_ef(embedder))


def all_chunks(col) -> list[dict]:
    data = col.get(include=["documents", "metadatas"])
    return [{"id": i, "text": d, **m} for i, d, m in
            zip(data["ids"], data["documents"], data["metadatas"])]


def add_records(records, *, path=DB_PATH, embedder=None):
    """Append four logical types in one collection; never reset the GB collection."""
    from .knowledge_records import prepare
    prepared = [prepare(record) for record in records]
    if not prepared or len({row['id'] for row in prepared}) != len(prepared):
        raise ValueError('NONEMPTY_UNIQUE_KNOWLEDGE_RECORDS_REQUIRED')
    embedder = embedder or BGEEmbedder()
    client = get_client(path)
    col = client.get_or_create_collection(RECORD_COLLECTION, embedding_function=_make_ef(embedder),
                                           metadata={'hnsw:space': 'cosine'})
    existing = col.get(ids=[row['id'] for row in prepared], include=['metadatas'])
    previous = dict(zip(existing['ids'], existing['metadatas']))
    for row in prepared:
        if row['id'] in previous and previous[row['id']].get('record_sha256') != row['metadata']['record_sha256']:
            raise ValueError('KNOWLEDGE_REVISION_ALREADY_BOUND: ' + row['id'])
    fresh = [row for row in prepared if row['id'] not in previous]
    for start in range(0, len(fresh), 128):
        rows = fresh[start:start+128]
        col.add(ids=[row['id'] for row in rows], documents=[row['text'] for row in rows],
                metadatas=[row['metadata'] for row in rows])
    return col


def load_records(path=DB_PATH, embedder=None):
    embedder = embedder or BGEEmbedder()
    return get_client(path).get_collection(RECORD_COLLECTION, embedding_function=_make_ef(embedder))
