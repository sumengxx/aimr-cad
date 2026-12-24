# -*- coding: utf-8 -*-
"""TOP → ISO（TOP 视角下 InsertSketch 在该面上静默失败，ISO 实测可靠）。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


old = '''                        # TOP 视角选面（SelectByID2 点选依赖相机射线）
                        model.ShowNamedView2("*Top", 5)
                        model.ViewZoomtofit2()'''
new = '''                        # ISO 视角选面（SelectByID2 点选依赖相机射线；TOP 视角下
                        # 该面 InsertSketch 会静默失败，ISO 实测可靠）
                        model.ShowNamedView2("*Isometric", 7)
                        model.ViewZoomtofit2()'''
old2 = '''                # TOP 视角选面（SelectByID2 点选依赖相机射线）
                model.ShowNamedView2("*Top", 5)
                model.ViewZoomtofit2()'''
new2 = '''                # ISO 视角选面（SelectByID2 点选依赖相机射线；TOP 视角下
                # InsertSketch 会静默失败，ISO 实测可靠）
                model.ShowNamedView2("*Isometric", 7)
                model.ViewZoomtofit2()'''

r1 = t.count(crlf(old)) == 1
r2 = t.count(crlf(old2)) == 1
if not (r1 and r2):
    print("FAIL", r1, r2)
    sys.exit(1)
t = t.replace(crlf(old), crlf(new)).replace(crlf(old2), crlf(new2))
p.write_bytes(t.encode("utf-8"))
print("OK 2")
