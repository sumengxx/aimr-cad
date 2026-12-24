# -*- coding: utf-8 -*-
"""Schema v2（特征树 Phase A）离线测试。
运行: python tests/test_v2.py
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


def base_v2():
    return {
        "version": "2.0", "unit": "mm", "name": "v2测试",
        "features": [
            {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
             "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
             "depth": 10, "merge": False},
            {"id": "F2", "op": "extrude", "plane": "front", "start_offset": 10,
             "profile": {"type": "rect", "x": 26, "y": 5, "w": 68, "h": 50},
             "depth": 15, "merge": True},
            {"id": "H1", "op": "hole", "plane": "front", "start_offset": 25,
             "diameter": 20, "positions": [[20, 30], [100, 30]], "through": True},
            {"id": "C1", "op": "cut", "plane": "front", "start_offset": 25,
             "profile": {"type": "circle", "cx": 60, "cy": 30, "r": 13},
             "through": False, "depth": 10},
            {"id": "R1", "op": "fillet", "target": "F1.vertical_corners",
             "radius": 2},
        ],
    }


# ---------- 1. Schema v2 ----------
n = validate_instruction(base_v2())
ok(n["version"] == "2.0", "version 2.0 规范化")
ok(len(n["features"]) == 5, "5 个特征全部保留")
ok(n["features"][1]["start_offset"] == 10, "extrude start_offset")
ok(n["features"][2]["diameter"] == 20 and n["features"][2]["through"] is True,
   "hole 直径/贯穿")
ok(n["features"][3]["depth"] == 10 and n["features"][3]["through"] is False,
   "cut 盲切深度")
ok(n["features"][4]["radius"] == 2, "fillet 半径")

# 缺 features
bad = base_v2(); bad["features"] = []
try:
    validate_instruction(bad); ok(False, "空 features 应拒绝")
except SchemaError:
    ok(True, "空 features 被拒绝")

# 非法 op
bad = base_v2(); bad["features"][0]["op"] = "loft"
try:
    validate_instruction(bad); ok(False, "非法 op 应拒绝")
except SchemaError:
    ok(True, "非法 op 被拒绝")

# 无倾斜拉伸已支持负偏置；面引用/倾斜等限制仍由领域校验器检查。
bad = base_v2(); bad["features"][0]["start_offset"] = -1
ok(validate_instruction(bad)["features"][0]["start_offset"] == -1,
   "普通拉伸保留负 start_offset")
bad["features"][0]["tilt_angle"] = 10
try:
    validate_instruction(bad); ok(False, "倾斜拉伸负 start_offset 应拒绝")
except SchemaError:
    ok(True, "倾斜拉伸负 start_offset 被拒绝")

# 没有任何 extrude
bad = base_v2(); bad["features"] = [bad["features"][2]]
try:
    validate_instruction(bad); ok(False, "没有 extrude 应拒绝")
except SchemaError:
    ok(True, "没有 extrude 被拒绝")

# 非法圆角
bad = base_v2(); bad["features"][4]["radius"] = 5.5
try:
    validate_instruction(bad); ok(False, "R5.5 应拒绝")
except SchemaError:
    ok(True, "R5.5 被拒绝（GB/T 6403.4）")

# ---------- 2. 合规 v2 ----------
r = validate_compliance(base_v2())
ok(r.ok, "合法 v2 指令：合规")
bad = base_v2(); bad["features"][2]["diameter"] = 0
r = validate_compliance(bad)
ok(not r.ok, "Ø0 光孔：不合规")

# ---------- 3. 官方例子 ----------
import json
for f in ("v2_two_level.json", "v2_two_level_holes.json", "pump_body_stage_a.json"):
    p = ROOT / "examples" / f
    instr = json.loads(p.read_text(encoding="utf-8"))
    n = validate_instruction(instr)
    ok(n["version"] == "2.0" and n["features"], f"{f} 通过 Schema v2")

print(f"\nSchema v2 测试全部通过：{PASS} 项 ✅")
