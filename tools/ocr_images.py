# -*- coding: utf-8 -*-
"""把一组长截图（标准扫描件/手机截图）OCR 成一个文本文件。

用法：
    python tools/ocr_images.py <图片目录> <输出.txt> [--pages 54]

- 每张图按 1600px 高度切块（150px 重叠），逐块 OCR 后拼接；
- 自动跳过截图顶部状态栏（前 180px）；
- 若给 --pages，会从每张图顶部识别 “n/总页数” 并据此排序，
  否则按文件名排序。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

TILE_H = 1600
OVERLAP = 150
SKIP_TOP = 180


def ocr_tile(engine, img: np.ndarray) -> list[str]:
    result, _ = engine(img)
    if not result:
        return []
    boxes = []
    for box, text, _score in result:
        ys = [p[1] for p in box]
        xs = [p[0] for p in box]
        boxes.append((min(ys), min(xs), max(ys) - min(ys), text))
    boxes.sort(key=lambda b: (b[0], b[1]))
    lines, cur = [], []
    for b in boxes:
        if not cur:
            cur = [b]
            continue
        cy = b[0] + b[2] / 2
        ref = cur[0][0] + cur[0][2] / 2
        if abs(cy - ref) <= max(10.0, cur[0][2] * 0.6):
            cur.append(b)
        else:
            lines.append(cur)
            cur = [b]
    if cur:
        lines.append(cur)
    out = []
    for line in lines:
        line.sort(key=lambda b: b[1])
        out.append(" ".join(b[3] for b in line).strip())
    return [x for x in out if x]


def ocr_image(engine, path: Path) -> tuple[list[str], int | None]:
    im = Image.open(path).convert("RGB")
    w, h = im.size
    top = im.crop((0, 0, w, min(420, h)))
    top_lines = ocr_tile(engine, np.array(top))
    page = None
    for line in top_lines:
        m = re.search(r"(\d{1,3})\s*/\s*(\d{1,3})", line)
        if m:
            page = int(m.group(1))
            break
    lines: list[str] = []
    y = SKIP_TOP
    while y < h:
        tile = im.crop((0, y, w, min(y + TILE_H, h)))
        for line in ocr_tile(engine, np.array(tile)):
            if not lines or line != lines[-1]:
                lines.append(line)
        if y + TILE_H >= h:
            break
        y += TILE_H - OVERLAP
    return lines, page


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    total_pages = None
    if "--pages" in sys.argv:
        total_pages = int(sys.argv[sys.argv.index("--pages") + 1])
    imgs = sorted(src.glob("*.jpg"))
    if not imgs:
        print("目录里没有 jpg")
        return 1

    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR()
    parsed = []
    for i, p in enumerate(imgs, 1):
        lines, page = ocr_image(engine, p)
        print(f"[{i}/{len(imgs)}] {p.name}: {len(lines)} 行, 页码={page}", flush=True)
        parsed.append((page if page is not None else 9999 + i, p.name, lines))
    parsed.sort(key=lambda x: x[0])

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for page, name, lines in parsed:
            f.write(f"\n===== 图片 {name}（页码 {page}） =====\n")
            f.write("\n".join(lines) + "\n")
    print(f"已写入 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
