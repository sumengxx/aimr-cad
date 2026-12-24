# -*- coding: utf-8 -*-
"""国标知识入库：PDF -> 文字 -> 300~500 字切片 -> Chroma。

用法：
    python -m src.rag.ingest            # 全量重建
    python -m src.rag.ingest --dry-run  # 只切片，不写向量库

PDF 放在 knowledge_base/raw_pdfs/，文件名按
``GB_T_标准号_简称.pdf`` 命名；不在 SOURCES 里的 PDF 会被跳过并提示。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .chunker import chunk_document
from .pdf_text import extract_pdf

PROJECT = Path(__file__).resolve().parents[2]
RAW = PROJECT / "knowledge_base" / "raw_pdfs"
CHUNKS_FILE = PROJECT / "knowledge_base" / "chunks.jsonl"

SOURCES = {
    "GB_T_4458.4-2003_机械制图_尺寸注法.pdf": ("GB/T 4458.4-2003", "机械制图 尺寸注法"),
    "GB_T_6403.4-2008_零件倒圆与倒角.pdf": ("GB/T 6403.4-2008", "零件倒圆与倒角"),
    "GB_T_10609.1-2008_技术制图_标题栏.pdf": ("GB/T 10609.1-2008", "技术制图 标题栏"),
}


def _curated_chunks() -> list[dict]:
    """把项目里已固化的国标数据表也做成切片（5277 未取得官方 PDF）。"""
    from src.core.gb_data import CLEARANCE_HOLE, FIT_CN, RECOMMENDED_RADII

    rows = []
    for spec, vals in CLEARANCE_HOLE.items():
        rows.append(f"{spec}：精装配 {vals[0]:g}，中等装配 {vals[1]:g}，粗装配 {vals[2]:g}")
    body = ("紧固件 螺栓和螺钉通孔（GB/T 5277-1985）\n"
            "螺纹规格对应的通孔直径（mm）：\n" + "\n".join(rows))
    # 拆成两片，避免超长
    half = len(rows) // 2
    parts = ["\n".join(rows[:half]), "\n".join(rows[half:])]
    out = []
    for i, part in enumerate(parts):
        head = f"【标准：GB/T 5277-1985 紧固件 螺栓和螺钉通孔】【章节：通孔直径表（{i + 1}/2）】【页码：0】"
        out.append({"text": head + "\n" + body.split("\n")[0] + "\n" + part,
                    "standard": "GB/T 5277-1985", "name": "紧固件 螺栓和螺钉通孔",
                    "clause": f"通孔直径表（{i + 1}/2）", "page": 0})
    radii = "、".join(f"{r:g}" for r in RECOMMENDED_RADII)
    out.append({
        "text": ("【标准：GB/T 6403.4-2008 零件倒圆与倒角】【章节：推荐倒圆角半径系列】【页码：0】\n"
                 f"推荐的倒圆角半径系列（mm）：{radii}。\n"
                 "R5 属于推荐系列；R5.5 不在推荐系列内，应改用 R5 或 R6。"),
        "standard": "GB/T 6403.4-2008", "name": "零件倒圆与倒角",
        "clause": "推荐倒圆角半径系列", "page": 0})
    return out


def build_chunks(verbose: bool = True) -> list[dict]:
    chunks = []
    for fname, (std_no, std_name) in SOURCES.items():
        pdf = RAW / fname
        if not pdf.exists():
            if verbose:
                print(f"  跳过（缺失）: {fname}")
            continue
        text = extract_pdf(pdf, std_no)
        part = chunk_document(text, std_no, std_name)
        if verbose:
            print(f"  {std_no}: {pdf.stat().st_size} B -> {len(part)} 片")
        chunks.extend(part)
    curated = _curated_chunks()
    if verbose:
        print(f"  国标数据表: {len(curated)} 片")
    chunks.extend(curated)
    return chunks


def main() -> int:
    dry = "--dry-run" in sys.argv
    print("切片中 ...")
    chunks = build_chunks()
    if not chunks:
        print("没有可入库的内容")
        return 1
    lengths = [len(c["text"]) for c in chunks]
    print(f"共 {len(chunks)} 片；长度 min={min(lengths)} max={max(lengths)} "
          f"avg={sum(lengths) // len(lengths)}（上限 500）")

    CHUNKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with CHUNKS_FILE.open("w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"切片清单: {CHUNKS_FILE}")
    if dry:
        return 0

    from . import store

    print("写入 Chroma ...")
    col = store.build(chunks)
    print(f"完成：集合 {store.COLLECTION} 共 {col.count()} 条向量，库在 {store.DB_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
