# -*- coding: utf-8 -*-
"""hole 分支：侧平面孔 SimpleHole2 点钻路径。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")
if "simple_hole2" in t and "侧平面孔" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


old = '''            if method is None:
                if htype == "counterbore":'''
new = '''            if method is None and f.get("plane", "front") != "front" and info is None:
                # 侧平面孔：SimpleHole2 点钻（基准面切本机返回 None；草图圆跨
                # 面/实体边界会失败 —— 阀体2 3×Φ9 法兰孔的 native 解法收编）
                if f.get("plane") != "right":
                    warnings.append(f"{path}: 侧平面孔暂只支持 plane:right，跳过")
                elif htype in ("counterbore", "countersink"):
                    warnings.append(f"{path}: 侧平面沉孔暂不支持，跳过")
                else:
                    start = float(f.get("start_offset", 0.0))
                    d_eff = depth if depth is not None else 60.0
                    ft = None
                    for k, (u, v) in enumerate(positions, 1):
                        ft = _step(model, f"{path} SimpleHole2",
                                   lambda u=u, v=v: api.simple_hole2(
                                       model, (start, float(u), float(v)),
                                       f["diameter"], d_eff))
                        api.set_feature_name(
                            ft, f"{fid}_{k}" if len(positions) > 1 else fid)
                    method = "simple_hole2"
                    feat = ft
                if htype == "threaded":
                    warnings.append(f"{path}: 侧平面螺纹孔按底孔 "
                                    f"Ø{f['diameter']:g} 钻出，未生成装饰螺纹")

            if method is None:
                if htype == "counterbore":'''

oc, nc = crlf(old), crlf(new)
if t.count(oc) != 1:
    print("FAIL count", t.count(oc))
    sys.exit(1)
p.write_bytes(t.replace(oc, nc).encode("utf-8"))
print("OK")
