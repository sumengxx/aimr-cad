# -*- coding: utf-8 -*-
"""Schema v2 Phase C 离线测试：回转 / 球。

运行: python tests/test_v2c.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.schema import SchemaError, validate_instruction  # noqa: E402
from validation.engine import validate_compliance  # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


def base():
    return {
        "version": "2.0", "unit": "mm", "name": "phaseC",
        "features": [
            {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
             "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40},
             "depth": 10, "merge": False},
        ],
    }


def with_feat(feat):
    instr = base()
    instr["features"].append(feat)
    return instr


def rejects(instr, msg):
    try:
        validate_instruction(instr)
    except SchemaError:
        ok(True, msg)
        return
    ok(False, msg)


# ---------- 1. 球 ----------
n = validate_instruction(with_feat(
    {"id": "S1", "op": "sphere", "plane": "front",
     "center": [30, 20], "diameter": 7, "merge": True}))
s = n["features"][1]
ok(s["op"] == "sphere" and s["diameter"] == 7.0, "球 Ø7 规范化")
ok(s["center"] == [30.0, 20.0], "球心 [30,20]")
n = validate_instruction(with_feat(
    {"id": "S2", "op": "sphere", "diameter": 7}))
ok(n["features"][1]["center"] == [0.0, 0.0], "球心缺省 [0,0]")

rejects(with_feat({"id": "S3", "op": "sphere"}), "球缺直径被拒绝")
rejects(with_feat({"id": "S4", "op": "sphere", "diameter": 0}), "球 Ø0 被拒绝")
rejects(with_feat({"id": "S5", "op": "sphere", "diameter": 7, "start_offset": 5}),
        "球 start_offset 被拒绝（暂不支持）")

# ---------- 2. 回转 ----------
n = validate_instruction(with_feat(
    {"id": "R1", "op": "revolve", "plane": "front",
     "profile": {"type": "rect", "x": 10, "y": 5, "w": 10, "h": 20},
     "axis": "x", "angle": 360}))
r = n["features"][1]
ok(r["axis"] == {"kind": "x"} and r["angle"] == 360.0, "绕 X 轴整周回转规范化")

n = validate_instruction(with_feat(
    {"id": "R2", "op": "revolve", "plane": "front",
     "profile": {"type": "polygon", "points": [[0, 0], [20, 0], [0, 10]]},
     "axis": {"from": [0, 0], "to": [0, 30]}, "angle": 180}))
ok(n["features"][1]["axis"]["to"] == [0.0, 30.0], "自定义回转轴")
ok(n["features"][1]["angle"] == 180.0, "部分回转 180°")

# 跨轴轮廓
rejects(with_feat(
    {"id": "R3", "op": "revolve", "plane": "front",
     "profile": {"type": "rect", "x": 10, "y": -5, "w": 10, "h": 20},
     "axis": "x"}), "跨回转轴的轮廓被拒绝")

# 轮廓落在轴线上
rejects(with_feat(
    {"id": "R4", "op": "revolve", "plane": "front",
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 0.00001},
     "axis": "x"}), "退化轮廓（贴轴线）被拒绝")

# 轴两点重合
rejects(with_feat(
    {"id": "R5", "op": "revolve", "plane": "front",
     "profile": {"type": "rect", "x": 10, "y": 5, "w": 10, "h": 20},
     "axis": {"from": [0, 0], "to": [0, 0]}}), "轴两点重合被拒绝")

rejects(with_feat(
    {"id": "R6", "op": "revolve", "plane": "front",
     "profile": {"type": "rect", "x": 10, "y": 5, "w": 10, "h": 20},
     "axis": "x", "angle": 400}), "回转角 >360° 被拒绝")

rejects(with_feat(
    {"id": "R7", "op": "revolve", "plane": "front",
     "profile": {"type": "rect", "x": 10, "y": 5, "w": 10, "h": 20},
     "axis": "x", "start_offset": 3}), "回转 start_offset 被拒绝")

# ---------- 3. 斜向拉伸 ----------
n = validate_instruction(with_feat(
    {"id": "T1", "op": "extrude", "plane": "front",
     "tilt_axis": "x", "tilt_angle": 30,
     "profile": {"type": "rect", "x": 10, "y": 10, "w": 20, "h": 10},
     "depth": 5, "merge": True}))
t = n["features"][1]
ok(t["tilt_axis"] == "x" and t["tilt_angle"] == 30.0, "斜向拉伸 30° 规范化")

rejects(with_feat(
    {"id": "T2", "op": "extrude", "plane": "top", "tilt_axis": "x",
     "tilt_angle": 30,
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
     "depth": 5}), "非 front 平面的斜向拉伸被拒绝")

rejects(with_feat(
    {"id": "T3", "op": "extrude", "plane": "front", "tilt_axis": "x",
     "tilt_angle": 30, "draft_angle": 2,
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
     "depth": 5}), "斜向拉伸 + 拔模被拒绝")

rejects(with_feat(
    {"id": "T4", "op": "extrude", "plane": "front", "tilt_axis": "z",
     "tilt_angle": 30,
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
     "depth": 5}), "非法 tilt_axis 被拒绝")

rejects(with_feat(
    {"id": "T5", "op": "extrude", "plane": "front", "tilt_angle": 95,
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
     "depth": 5}), "tilt_angle 95° 被拒绝")

# ---------- 4. 合规 ----------
r = validate_compliance(with_feat(
    {"id": "R1", "op": "revolve", "plane": "front",
     "profile": {"type": "rect", "x": 10, "y": 5, "w": 10, "h": 20},
     "axis": "x"}))
ok(r.ok, "合法回转指令：合规")
r = validate_compliance(with_feat(
    {"id": "S1", "op": "sphere", "diameter": 7}))
ok(r.ok, "合法球指令：合规")

print(f"\nSchema v2 Phase C 测试全部通过：{PASS} 项 ✅")
