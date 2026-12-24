# -*- coding: utf-8 -*-
"""临时诊断：schema circle 支持 + hole 规范化段。"""
from pathlib import Path

s = Path("src/core/schema.py").read_text(encoding="utf-8")
print("circle 关键字出现:", s.count('"circle"'))
i = s.find('"hole"')
if i < 0:
    i = s.find("'hole'")
print("=== hole 规范化段（55 行）===")
print("\n".join(s[i:i + 2400].splitlines()[:55]))
