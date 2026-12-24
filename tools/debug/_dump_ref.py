# -*- coding: utf-8 -*-
"""临时诊断：extrude_on_ref / refs 解析中对「轮廓超出面边界」的处理。"""
import re
from pathlib import Path

t = Path("src/core/api_functions.py").read_text(encoding="utf-8")
i = t.find("def extrude_on_ref")
print("=== api.extrude_on_ref（60 行）===")
print("\n".join(t[i:i + 3200].splitlines()[:60]))
r = Path("src/core/references.py").read_text(encoding="utf-8")
j = r.find("def ")
print("=== references.py 函数清单 ===")
print([m for m in re.findall(r"def (\w+)", r)])
k = r.find("def resolve")
print("\n".join(r[k:k + 1800].splitlines()[:48]))
