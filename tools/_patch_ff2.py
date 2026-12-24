# -*- coding: utf-8 -*-
"""feature_fillet 错误信息透明化：报出每种尝试的具体结果。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/api_functions.py")
t = p.read_bytes().decode("utf-8")
if "每种尝试的具体结果" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


old = '''    last = None
    for label, fn in attempts:
        try:
            feat = fn()
            if feat is not None:
                return feat, label
            last = (label, "返回空")
        except Exception as exc:
            last = (label, exc)
    raise RuntimeError(f"FeatureFillet 各形式均失败: {last}")'''
new = '''    results = []
    for label, fn in attempts:
        try:
            feat = fn()
            if feat is not None:
                return feat, label
            results.append(f"{label}:返回空")
        except Exception as exc:
            results.append(f"{label}:{type(exc).__name__}:{str(exc)[:90]}")
    # 每种尝试的具体结果都报出来，便于定位生产环境与诊断脚本的差异
    raise RuntimeError(f"FeatureFillet 各形式均失败: {'; '.join(results)}")'''
oc, nc = crlf(old), crlf(new)
if t.count(oc) != 1:
    print("FAIL count", t.count(oc))
    sys.exit(1)
p.write_bytes(t.replace(oc, nc).encode("utf-8"))
print("OK")
