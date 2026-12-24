# -*- coding: utf-8 -*-
"""PDF -> 文字：优先用文字层，文字层不可用时渲染 + OCR。

为什么需要 OCR：
    国家标准全文公开系统下发的 PDF 大多没有 ToUnicode 映射（字体经过加密子集化），
    PyMuPDF 提取出来是 ``!"#$`` 这类乱码；个别标准的文字层又是正常的。
    所以这里先做质量探测，只对「不可用」的页面走 OCR，避免无谓的开销。

产物缓存：
    knowledge_base/extracted/<PDF 文件名>.txt
    页与页之间用 ``\\f`` 分隔，页首带 ``[第 N 页]`` 标记，便于切片时回填页码。
"""

from __future__ import annotations

import re
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
EXTRACTED = PROJECT / "knowledge_base" / "extracted"

_CJK = re.compile(r"[一-鿿]")
_CLAUSE_LINE = re.compile(r"^\s*(\d+(?:\.\d+){0,4})\s*[、.．]?\s+\S")


def _text_quality(text: str) -> float:
    """中文占比。低于 0.15 视为「不可用文字层」。"""
    visible = [c for c in text if not c.isspace()]
    if len(visible) < 20:
        return 0.0
    return sum(1 for c in visible if _CJK.match(c)) / len(visible)


def _ocr_page(page, dpi: int = 300):
    """渲染页面并 OCR，按阅读顺序返回行。"""
    import numpy as np
    from rapidocr_onnxruntime import RapidOCR

    pix = page.get_pixmap(dpi=dpi)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    if pix.n == 4:
        img = img[:, :, :3]
    result, _ = _engine()(img)
    if not result:
        return []
    boxes = []
    for box, text, _score in result:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        boxes.append((min(ys), min(xs), max(ys) - min(ys), text))
    if not boxes:
        return []
    # 按行聚类：同一行内 y 中心差 < 行高的一半
    boxes.sort(key=lambda b: (b[0], b[1]))
    lines, current = [], []
    for b in boxes:
        if not current:
            current = [b]
            continue
        cy = b[0] + b[2] / 2
        ref = current[0][0] + current[0][2] / 2
        if abs(cy - ref) <= max(8.0, current[0][2] * 0.6):
            current.append(b)
        else:
            lines.append(current)
            current = [b]
    if current:
        lines.append(current)
    out = []
    for line in lines:
        line.sort(key=lambda b: b[1])
        out.append(" ".join(b[3] for b in line).strip())
    return [x for x in out if x]


_ENGINE = None


def _engine():
    global _ENGINE
    if _ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _ENGINE = RapidOCR()
    return _ENGINE


def _clean_lines(lines: list[str], std_no: str) -> list[str]:
    """去掉页眉页脚：标准号行、纯页码行、只有符号的行。"""
    out = []
    page_no = re.compile(r"^(?:[-—–\s]*\d{1,3}[-—–\s]*|第\s*\d+\s*页)$")
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if page_no.match(s):
            continue
        if std_no and s.replace(" ", "").startswith(std_no.replace(" ", "")) and len(s) < 40:
            continue
        if len(s) <= 2 and not _CJK.search(s):
            continue
        out.append(s)
    return out


def extract_pdf(pdf_path: Path, std_no: str = "", force_ocr: bool = False) -> str:
    """返回带页标记的全文。结果缓存到 knowledge_base/extracted。"""
    import pymupdf

    pdf_path = Path(pdf_path)
    EXTRACTED.mkdir(parents=True, exist_ok=True)
    cache = EXTRACTED / (pdf_path.stem + ".txt")
    if cache.exists() and not force_ocr:
        return cache.read_text(encoding="utf-8")

    doc = pymupdf.open(pdf_path)
    pages = []
    for i, page in enumerate(doc, 1):
        native = page.get_text("text")
        if not force_ocr and _text_quality(native) >= 0.15:
            lines = _clean_lines(native.splitlines(), std_no)
        else:
            lines = _clean_lines(_ocr_page(page), std_no)
        pages.append(f"[第 {i} 页]\n" + "\n".join(lines))
    text = "\n\n".join(pages)
    cache.write_text(text, encoding="utf-8")
    return text


def has_clause_structure(text: str) -> bool:
    return sum(1 for line in text.splitlines() if _CLAUSE_LINE.match(line)) >= 3
