# -*- coding: utf-8 -*-
"""feature_fillet：加 FeatureFillet3 + VARIANT 数组形式（实测圆边可用）。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/api_functions.py")
t = p.read_bytes().decode("utf-8")
if "VARIANT 数组形式" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


old = '''    attempts = (
        ("F-7", lambda: fm.FeatureFillet(0, radius_m, 0, 0,
                                         (radius_m,) * max(1, n_edges), (), ())),
        ("F3-14", lambda: fm.FeatureFillet3(0, radius_m, radius_m, 0, 0, 0, 0,
                                            (), (), (), (), (), (), ())),
        ("F2-11", lambda: fm.FeatureFillet2(0, radius_m, 0, 0, 0, 0,
                                            (), (), (), (), ())),
    )'''
new = '''    # VARIANT 数组形式（实测圆边交接可用；普通元组在此会报"内存已锁定"/返回空）
    from win32com.client import VARIANT
    import pythoncom

    def _vars(n):
        radii = [radius_m] * max(1, n)
        return [VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, radii)] + \\
            [VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, []) for _ in range(6)]

    attempts = (
        ("F3-14 VARIANT", lambda: fm.FeatureFillet3(
            0, radius_m, radius_m, 0, 0, 0, 0, *_vars(n_edges))),
        ("F-7", lambda: fm.FeatureFillet(0, radius_m, 0, 0,
                                         (radius_m,) * max(1, n_edges), (), ())),
        ("F3-14", lambda: fm.FeatureFillet3(0, radius_m, radius_m, 0, 0, 0, 0,
                                            (), (), (), (), (), (), ())),
        ("F2-11", lambda: fm.FeatureFillet2(0, radius_m, 0, 0, 0, 0,
                                            (), (), (), (), ())),
    )'''
oc, nc = crlf(old), crlf(new)
if t.count(oc) != 1:
    print("FAIL count", t.count(oc))
    sys.exit(1)
p.write_bytes(t.replace(oc, nc).encode("utf-8"))
print("OK")
