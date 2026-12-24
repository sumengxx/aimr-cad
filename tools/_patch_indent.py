# -*- coding: utf-8 -*-
"""修正 cut 分支 else 块缩进。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


old = '''                else:
                feat = _step(model, f"{path} 切除",
                             lambda f=f, d=depth, info=info: api.cut_on_ref(
                                 model, info, f["profile"], d,
                                 f.get("draft_angle", 0.0), f.get("reverse", False)))'''
new = '''                else:
                    feat = _step(model, f"{path} 切除",
                                 lambda f=f, d=depth, info=info: api.cut_on_ref(
                                     model, info, f["profile"], d,
                                     f.get("draft_angle", 0.0), f.get("reverse", False)))'''
oc, nc = crlf(old), crlf(new)
if t.count(oc) != 1:
    print("FAIL count", t.count(oc))
    sys.exit(1)
p.write_bytes(t.replace(oc, nc).encode("utf-8"))
print("OK")
