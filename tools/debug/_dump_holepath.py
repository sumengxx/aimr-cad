# -*- coding: utf-8 -*-
"""临时诊断：builder 的 cut/hole 平面分支调用点。"""
import re
from pathlib import Path

t = Path("src/core/builder.py").read_text(encoding="utf-8")
m = re.search(r"def _build_v2.*?(?=\ndef |\Z)", t, re.S)
body = m.group(0)
i = body.find('elif op == "cut":')
print("=== cut 分支全文 ===")
print("\n".join(body[i:i + 700].splitlines()))
i = body.find('elif op == "hole":')
seg = body[i:i + 2600]
j = seg.find("plain_cut")
print("=== hole 分支 plain_cut 前后 ===")
print("\n".join(seg[max(0, j - 500):j + 500].splitlines()))
