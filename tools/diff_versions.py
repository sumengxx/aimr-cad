# -*- coding: utf-8 -*-
"""两个模型定义（建模指令 JSON）的差异对比（Wave 2 / B2 配套）。

用法：
  python tools/diff_versions.py output/history/底板/v1/instruction.json output/history/底板/v2/instruction.json
产出人类可读的差异表（stdout + eval/version_diff.md 追加）。
"""

import json
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def _load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _holes_sig(instr):
    return [f"{h.get('spec')}@({h['pos'][0]:g},{h['pos'][1]:g})"
            for h in (instr.get("base_feature") or {}).get("holes") or []]


def _prof_sig(instr):
    p = (instr.get("base_feature") or {}).get("profile") or {}
    if p.get("type") == "rect":
        return f"rect {p.get('w'):g}x{p.get('h'):g} @({p.get('x'):g},{p.get('y'):g})"
    pts = p.get("points") or []
    return f"polygon {len(pts)}点"


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    a, b = _load(sys.argv[1]), _load(sys.argv[2])
    rows = []

    def row(label, va, vb):
        mark = "✅ 同" if va == vb else "🔄 异"
        rows.append((label, str(va), str(vb), mark))

    bf_a = a.get("base_feature") or {}
    bf_b = b.get("base_feature") or {}
    row("零件名", a.get("name"), b.get("name"))
    row("轮廓", _prof_sig(a), _prof_sig(b))
    row("厚度 mm", f"{bf_a.get('depth', 0):g}", f"{bf_b.get('depth', 0):g}")
    ha, hb = _holes_sig(a), _holes_sig(b)
    row(f"孔（{len(ha)}→{len(hb)}）", " ; ".join(ha) or "-", " ; ".join(hb) or "-")
    fa = [f"R{f.get('radius'):g}" for f in a.get("fillets") or []]
    fb = [f"R{f.get('radius'):g}" for f in b.get("fillets") or []]
    row("圆角", " ; ".join(fa) or "-", " ; ".join(fb) or "-")
    ca = len(a.get("cuts") or [])
    cb = len(b.get("cuts") or [])
    row("切除数", ca, cb)
    ta = a.get("tolerances") or []
    tb = b.get("tolerances") or []
    row("公差数", len(ta), len(tb))

    lines = ["# 版本差异（tools/diff_versions.py）", "",
             f"- A: {sys.argv[1]}", f"- B: {sys.argv[2]}", "",
             "| 项目 | A | B | 判定 |", "|---|---|---|---|"]
    changed = 0
    for label, va, vb, mark in rows:
        if mark == "🔄 异":
            changed += 1
        lines.append(f"| {label} | {va} | {vb} | {mark} |")
    lines += ["", f"共 {changed} 处差异。", ""]

    out = PROJECT / "eval" / "version_diff.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
