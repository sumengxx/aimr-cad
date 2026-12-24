# -*- coding: utf-8 -*-
"""hole front 路径：传递 reverse + 翻转重试。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")
if "reverse 传递修复" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


old = '''                    else:
                        # TOP 视角选面（SelectByID2 点选依赖相机射线）
                        model.ShowNamedView2("*Top", 5)
                        model.ViewZoomtofit2()
                        feat = _step(model, f"{path} 孔",
                                     lambda: api.cut_circles_at(
                                         model, f["plane"], positions, f["diameter"], depth,
                                         f.get("start_offset", 0.0)))
                    method = "tap_drill" if htype == "threaded" else "plain_cut"'''
new = '''                    else:
                        # TOP 视角选面（SelectByID2 点选依赖相机射线）
                        model.ShowNamedView2("*Top", 5)
                        model.ViewZoomtofit2()
                        _rev = f.get("reverse", False)

                        def _circle_cut(_rev=_rev):
                            # reverse 传递修复（此前反向孔被忽略）+ 切向翻转重试
                            try:
                                return api.cut_circles_at(
                                    model, f["plane"], positions, f["diameter"],
                                    depth, f.get("start_offset", 0.0), _rev)
                            except RuntimeError:
                                return api.cut_circles_at(
                                    model, f["plane"], positions, f["diameter"],
                                    depth, f.get("start_offset", 0.0), not _rev)
                        feat = _step(model, f"{path} 孔", _circle_cut)
                    method = "tap_drill" if htype == "threaded" else "plain_cut"'''

oc, nc = crlf(old), crlf(new)
if t.count(oc) != 1:
    print("FAIL count", t.count(oc))
    sys.exit(1)
p.write_bytes(t.replace(oc, nc).encode("utf-8"))
print("OK")
