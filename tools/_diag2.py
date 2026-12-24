# -*- coding: utf-8 -*-
from pathlib import Path

t = Path("src/core/builder.py").read_bytes().decode("utf-8")
i = t.find('fillet_vertical_edges(')
print(repr(t[i:i + 260]))
