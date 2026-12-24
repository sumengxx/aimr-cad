# -*- coding: utf-8 -*-
"""国标 RAG：PDF 提取 -> 切片 -> Chroma 向量库 -> 最多 3 条上下文。"""

from .retriever import Retriever

__all__ = ["Retriever"]
