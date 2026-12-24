# -*- coding: utf-8 -*-
"""GB/T 1800.1 K/M/N（Δ 法）锚点核对 + OCR 文本交叉核对（Wave 1 / A2）。

两件事：
1. 锚点核对：gb_data.limit_deviations_um 的运行时输出 vs 教材常见值逐条比对
   （锚点本身仍是"教材值"，终审以 GB/T 1800.1-2020 原文照片为准）；
2. OCR 交叉核对：在 knowledge_base/extracted/（含 ocr/）里搜 K/M/N 相关行，
   列出候选行供人工比对 —— **不做自动判定**（OCR 表格列对齐不可信）。
产出：eval/tolerance_crosscheck.md
"""

import re
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from validation.gb_data import limit_deviations_um  # noqa: E402

# (公称尺寸 mm, 公差带, 期望 ES μm, 期望 EI μm, 出处说明)
ANCHORS = [
    (25, "K7", 6, -15, "教材常见值（18-30 段：Δ7=IT7-IT6=21-13=8，ES=-2+8）"),
    (50, "K7", 7, -18, "教材常见值（30-50 段：Δ7=25-16=9）"),
    (10, "K7", 4, -11, "教材常见值（6-10 段：Δ7=15-9=6）"),
    (25, "N7", 0, -21, "教材常见值（ES=-8+8=0）"),
    (25, "M7", 4, -17, "教材常见值（ES=-4+8=4）"),
    (25, "K6", 2, -11, "教材常见值（Δ6=13-9=4，ES=-2+4=2）"),
]


def main() -> int:
    lines = ["# GB/T 1800.1 K/M/N（Δ 法）核对记录", "",
             f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}", "",
             "## 1. 锚点核对（gb_data 运行时 vs 教材常见值）", "",
             "| 公称尺寸 | 公差带 | 运行时 (EI,ES) μm | 期望 (ES,EI) μm | 判定 | 说明 |",
             "|---|---|---|---|---|---|"]
    all_ok = True
    for nom, band, e_es, e_ei, note in ANCHORS:
        try:
            r = limit_deviations_um(nom, band)
        except Exception as exc:                     # noqa: BLE001
            r = f"异常 {exc}"
        if isinstance(r, tuple):
            ok = abs(r[1] - e_es) < 1e-6 and abs(r[0] - e_ei) < 1e-6
        else:
            ok = False
        all_ok = all_ok and ok
        lines.append(f"| {nom} | {band} | {r} | (+{e_es}, {e_ei}) | "
                     f"{'✅' if ok else '❌'} | {note} |")

    lines += ["", "## 2. OCR 文本交叉核对（仅列候选行，供人工比对）", ""]
    ext = PROJECT / "knowledge_base" / "extracted"
    pat = re.compile(r"(?i)[^A-Za-z]([KMN])([3-8])[^0-9]")
    hits = 0
    if ext.exists():
        for f in sorted(ext.rglob("*.txt")):
            try:
                txt = f.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            for ln in txt.splitlines():
                if pat.search(ln) and re.search(r"[+−-]?\d", ln):
                    lines.append(f"- `{f.name}`：{ln.strip()[:120]}")
                    hits += 1
            if hits >= 40:
                break
    if hits == 0:
        lines.append("- （未找到可读的 K/M/N 偏差行 —— OCR 表格列对齐不可信，维持人工录入路线）")

    lines += ["", "## 结论", "",
              f"- 锚点核对：{'全部通过 ✅' if all_ok else '存在不一致 ❌（未通过的公差带应回退 not_ingested）'}",
              "- 数据终审以 GB/T 1800.1-2020 原文为准（获取途径见 knowledge_base/手动下载清单.md）", ""]
    out = PROJECT / "eval" / "tolerance_crosscheck.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:16]))
    print(f"报告: {out}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
