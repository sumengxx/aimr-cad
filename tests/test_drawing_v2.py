# -*- coding: utf-8 -*-
"""工程图 v2 工艺标注（build_callouts）离线测试。

运行: python tests/test_drawing_v2.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from drawing.annotations import build_callouts, count_holes, hole_text  # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


def texts(instr):
    return [c["text"] for c in build_callouts(instr)]


def v2(features):
    return {"version": "2.0", "unit": "mm", "name": "draw", "features": features}


# ---------- 1. 沉孔 ----------
instr = v2([
    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
     "depth": 10, "merge": False},
    {"id": "H1", "op": "hole", "on": "F1.top", "type": "counterbore",
     "diameter": 13, "cb_diameter": 32, "cb_depth": 3,
     "positions": [[43, 30], [77, 30]], "through": True},
])
t = texts(instr)
ok("2×Ø13 沉孔Ø32×3" in t, "沉孔标注 2×Ø13 沉孔Ø32×3")

# ---------- 2. 螺纹 + 线性阵列 ----------
instr = v2([
    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
     "depth": 10, "merge": False},
    {"id": "H2", "op": "hole", "on": "F1.top", "type": "threaded",
     "spec": "M6", "positions": [[15, 45]], "through": True},
    {"id": "P1", "op": "pattern", "type": "linear", "source": "H2",
     "direction": "x", "count": 3, "spacing": 30},
])
t = texts(instr)
ok("3×M6" in t, "螺纹+线性阵列 → 3×M6")

# ---------- 3. 简单孔计数 ----------
instr = v2([
    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40},
     "depth": 10, "merge": False},
    {"id": "H3", "op": "hole", "on": "F1.top", "diameter": 10,
     "positions": [[30, 20]], "through": True},
    {"id": "P2", "op": "pattern", "type": "circular", "source": "H3",
     "center": [30, 20], "count": 4, "angle": 360},
])
t = texts(instr)
ok("4×Ø10" in t, "简单孔+圆周阵列 → 4×Ø10")
ok(all("1×" not in x for x in t), "单个特征不写 1×")

# ---------- 4. 倒角 / 锥沉孔 ----------
instr = v2([
    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40},
     "depth": 10, "merge": False},
    {"id": "H4", "op": "hole", "on": "F1.top", "type": "countersink",
     "diameter": 6.6, "cs_diameter": 12, "cs_angle": 90,
     "positions": [[20, 20]], "through": True},
    {"id": "C1", "op": "chamfer", "target": "F1.top_edges",
     "distance": 1, "angle": 45},
    {"id": "C2", "op": "chamfer", "target": "F1.bottom_edges",
     "distance": 1, "angle": 45},
    {"id": "C3", "op": "chamfer", "target": "F1.vertical_corners",
     "distance": 2, "angle": 30},
])
t = texts(instr)
ok(t.count("C1") == 1, "同尺寸倒角只写一次 C1")
ok("C2×30°" in t, "非 45° 倒角写 C2×30°")
ok("Ø6.6 锥沉孔Ø12×90°" in t, "锥沉孔标注")

# ---------- 5. 回转 / 球 / 拔模 / 斜面 ----------
instr = v2([
    {"id": "R1", "op": "revolve", "plane": "front",
     "profile": {"type": "rect", "x": 0, "y": 10, "w": 20, "h": 20},
     "axis": "x", "angle": 360},
    {"id": "S1", "op": "sphere", "diameter": 7},
    {"id": "T1", "op": "extrude", "plane": "front", "tilt_axis": "x",
     "tilt_angle": 30,
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
     "depth": 5},
    {"id": "D1", "op": "extrude", "plane": "front", "draft_angle": 2,
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
     "depth": 5},
])
t = texts(instr)
ok("Ø60×20" in t, "回转体 Ø60×20")
ok("SØ7" in t, "球 SØ7")
ok("斜面 30°" in t, "斜向拉伸标注")
ok("拔模 2°" in t, "拔模标注")

# ---------- 6. 去重 / v1 ----------
instr = v2([
    {"id": "S1", "op": "sphere", "diameter": 7},
    {"id": "S2", "op": "sphere", "diameter": 7},
])
ok(texts(instr).count("SØ7") == 1, "同规格球去重")
ok(build_callouts({"version": "1.0", "name": "x"}) == [], "v1 指令无 v2 标注")

# count_holes / hole_text 单元
feats = [{"id": "H1", "op": "hole", "type": "counterbore", "diameter": 13,
          "cb_diameter": 32, "cb_depth": 3, "positions": [[0, 0], [10, 0]]}]
counts = count_holes(feats)
sig, n = next(iter(counts.items()))
ok(n == 2 and "沉孔" in hole_text(sig, n), "count_holes/hole_text 直接调用")

print(f"\n工程图 v2 标注测试全部通过：{PASS} 项 ✅")
