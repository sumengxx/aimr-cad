# -*- coding: utf-8 -*-
"""临时诊断：dump _build_v2 的 extrude/cut/hole 分支与 schema v2 校验段。"""
import re
from pathlib import Path

t = Path("src/core/builder.py").read_text(encoding="utf-8")
m = re.search(r"def _build_v2.*?(?=\ndef |\Z)", t, re.S)
body = m.group(0)
print("builder._build_v2 总行数:", len(body.splitlines()))
for op in ("extrude", "cut", "hole", "fillet", "pattern"):
    mm = re.search(r'if op == "' + op + r'":(.*?)(?=        (?:elif op == |else:))', body, re.S)
    if mm:
        lines = mm.group(0).splitlines()
        print("=" * 14, op, f"({len(lines)} 行)", "=" * 14)
        print("\n".join(lines[:34]))

s = Path("src/core/schema.py").read_text(encoding="utf-8")
mm = re.search(r"def _validate_v2[^_].*?(?=\ndef |\Z)", s, re.S)
if mm:
    lines = mm.group(0).splitlines()
    print("=" * 14, "schema._validate_v2", f"({len(lines)} 行)", "=" * 14)
    print("\n".join(lines[:70]))
