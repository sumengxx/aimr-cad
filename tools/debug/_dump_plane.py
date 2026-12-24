# -*- coding: utf-8 -*-
"""临时诊断：_build_v2 平面拉伸分支 + start_offset 消费点。"""
import re
from pathlib import Path

t = Path("src/core/builder.py").read_text(encoding="utf-8")
m = re.search(r"def _build_v2.*?(?=\ndef |\Z)", t, re.S)
body = m.group(0)
i = body.find("else:")
# extrude 分支里的 else（非 tilt、非 on）
mm = re.search(r'(        else:\n            info = None.*?)((?=        elif op == ))', body, re.S)
if mm:
    print("=== extrude else 分支 ===")
    print("\n".join(mm.group(1).splitlines()[:20]))
hits = [(i2 + 1, l.strip()[:110]) for i2, l in enumerate(body.splitlines())
        if "start_offset" in l]
print("=== _build_v2 中 start_offset 出现行 ===")
for h in hits:
    print(h)

a = Path("src/core/api_functions.py").read_text(encoding="utf-8")
print("=== api 中 on_plane/start_offset 函数 ===")
print(re.findall(r"def (\w*plane\w*|\w*offset\w*)", a))
k = a.find("def sketch_on_plane")
if k < 0:
    k = a.find("def extrude_by_plane")
if k < 0:
    for name in ("extrude_at", "extrude_plane"):
        k = a.find("def " + name)
        if k >= 0:
            break
if k >= 0:
    print("\n".join(a[k:k + 800].splitlines()[:24]))
