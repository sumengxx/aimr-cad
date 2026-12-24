# -*- coding: utf-8 -*-
"""生成阀体1 的 8 字腔并集轮廓并写出 Schema v2 指令。"""
import json
import math
from pathlib import Path

R = 17.0
L = (16.0, 50.0)          # 左齿轮腔
Rc = (44.0, 50.0)         # 右齿轮腔
# 两圆交点
dx = Rc[0] - L[0]
a = dx / 2                 # 14
h = math.sqrt(R * R - a * a)   # 9.6437
A = (L[0] + a, L[1] + h)   # 上交点 (30, 59.644)
B = (L[0] + a, L[1] - h)   # 下交点 (30, 40.356)
thA_L = math.atan2(A[1] - L[1], A[0] - L[0])        # 34.55°
thB_L = math.atan2(B[1] - L[1], B[0] - L[0])        # -34.55°
phB_R = math.atan2(B[1] - Rc[1], B[0] - Rc[0])      # -145.45°
phA_R = math.atan2(A[1] - Rc[1], A[0] - Rc[0])      # +145.45°

pts = []
# 左圆弧（远离右圆一侧）：θ 从 thA_L 逆时针到 thB_L(+2π)，13 点
n1 = 12
for k in range(n1 + 1):
    th = thA_L + (2 * math.pi - 2 * thA_L) * k / n1 if thB_L < thA_L else 0
    # 直接用 span = 2π - 2*34.55°
    span = 2 * math.pi - (thA_L - thB_L)
    th = thA_L + span * k / n1
    pts.append((L[0] + R * math.cos(th), L[1] + R * math.sin(th)))
# 右圆弧（远离左圆一侧）：φ 从 phB_R 逆时针到 phA_R，13 点（首点与上段末点重合，跳过）
n2 = 12
span2 = phA_R - phB_R           # 290.9°
for k in range(1, n2 + 1):
    ph = phB_R + span2 * k / n2
    pts.append((Rc[0] + R * math.cos(ph), Rc[1] + R * math.sin(ph)))

pts = [(round(x, 3), round(y, 3)) for x, y in pts]
xs = [p[0] for p in pts]
ys = [p[1] for p in pts]
print("8字轮廓点数:", len(pts), "x:", round(min(xs), 2), round(max(xs), 2),
      "y:", round(min(ys), 2), round(max(ys), 2))

instr = {
    "version": "2.0",
    "unit": "mm",
    "name": "阀体1-竞赛三视图简化",
    "features": [
        {"id": "F1", "op": "extrude", "plane": "front",
         "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 100},
         "depth": 10, "start_offset": 0},
        {"id": "FL1", "op": "fillet", "target": "F1.vertical_corners", "radius": 6},
        {"id": "H1", "op": "hole", "plane": "front", "start_offset": 0,
         "positions": [[14, 86], [46, 86], [14, 14], [46, 14]],
         "diameter": 9, "through": True},
        {"id": "F2", "op": "extrude", "plane": "front",
         "profile": {"type": "rect", "x": -10, "y": 20, "w": 80, "h": 60},
         "depth": 50, "start_offset": 10},
        {"id": "FL2", "op": "fillet", "target": "F2.vertical_corners", "radius": 8},
        {"id": "C8", "op": "cut", "plane": "front",
         "profile": {"type": "polygon", "points": pts},
         "depth": 50, "start_offset": 60},
        {"id": "H2", "op": "hole", "plane": "front", "start_offset": 10,
         "positions": [[-2, 28], [62, 28], [-2, 72], [62, 72]],
         "diameter": 10, "through": True},
    ],
    "drawing": {"paper": "A3", "material": "HT200", "designer": "AI"},
}
out = Path(__file__).resolve().parents[1] / "竞赛图纸" / "阀体1指令v2.json"
out.write_text(json.dumps(instr, ensure_ascii=False, indent=2), encoding="utf-8")
print("指令写出:", out)
