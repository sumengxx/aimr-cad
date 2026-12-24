# -*- coding: utf-8 -*-
"""分层建模改造（feature_layering / junction / 近相切拦截）离线测试。
运行: python tests/test_layering.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core import feature_layering as fl                    # noqa: E402
from core import quality_scan                              # noqa: E402
from core.schema import SchemaError, validate_instruction  # noqa: E402
from validation.engine import validate_compliance          # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


PLATE = {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60}
BOSS = {"type": "rect", "x": 30, "y": 10, "w": 60, "h": 40}
CIRCLE_CUT = {"type": "circle", "cx": 60, "cy": 30, "r": 8}

# ---------- 1. 分层重排 ----------
print("[1] plan_execution_order")
disorder = [
    {"id": "R1", "op": "fillet", "target": "F1.vertical_corners", "radius": 2},
    {"id": "H1", "op": "hole", "on": "F2.top", "diameter": 6,
     "positions": [[20, 30]], "through": True},
    {"id": "F2", "op": "extrude", "plane": "front", "start_offset": 10,
     "profile": BOSS, "depth": 15, "merge": True},
    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
     "profile": PLATE, "depth": 10, "merge": False},
    {"id": "C1", "op": "cut", "on": "F1.top", "profile": CIRCLE_CUT,
     "through": False, "depth": 5},
    {"id": "P1", "op": "pattern", "type": "linear", "source": "H1",
     "direction": "x", "count": 3, "spacing": 20},
]
ordered, meta = fl.plan_execution_order(disorder)
ids = [f["id"] for f in ordered]
ok(ids == ["F1", "F2", "C1", "H1", "P1", "R1"],
   f"乱序树重排为主体(自下而上)→切除→孔(含阵列)→圆角：{ids}")
ok([m["orig_index"] for m in meta] == [3, 2, 4, 1, 5, 0], "meta 记录原索引可追溯")
ok(meta[0]["layer"] == 1 and meta[-1]["layer"] == 4, "层号标注 L1..L4")

# 依赖不被层序破坏：孔 on F2.top，F2 必须先于孔（即使孔写在前面）
ok(ids.index("F2") < ids.index("H1"), "依赖优先：F2 先于 H1")
ok(ids.index("H1") < ids.index("P1"), "pattern 依赖 source（H1）")
ok(ids.index("F1") < ids.index("C1"), "cut 的 on 依赖（F1 先于 C1）")

# 已有序树 → 原样
already = [
    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
     "profile": PLATE, "depth": 10, "merge": False},
    {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 6,
     "positions": [[20, 30]], "through": True},
    {"id": "R1", "op": "fillet", "target": "F1.vertical_corners", "radius": 2},
]
ordered2, _ = fl.plan_execution_order(already)
ok([f["id"] for f in ordered2] == ["F1", "H1", "R1"], "有序树不重排")

# 依赖环 → 不崩，按原顺序收尾
cycle = [
    {"id": "A", "op": "extrude", "on": "B.top", "profile": PLATE, "depth": 5},
    {"id": "B", "op": "extrude", "on": "A.top", "profile": PLATE, "depth": 5},
]
ordered3, meta3 = fl.plan_execution_order(cycle)
ok([f["id"] for f in ordered3] == ["A", "B"], "依赖环保底不崩")

# ---------- 2. 截面包含与交接方案 ----------
print("[2] section_contains / plan_junction")
plate_state = {"op": "extrude", "bounds": (0.0, 0.0, 120.0, 60.0),
               "z0": 0.0, "z1": 10.0, "circle": None}
cyl_prof = {"type": "circle", "cx": 60, "cy": 30, "r": 20}
plate_state_c = {"op": "extrude", "bounds": (40.0, 10.0, 80.0, 50.0),
                 "z0": 0.0, "z1": 10.0, "circle": (60.0, 30.0, 20.0)}

ok(fl.section_contains(plate_state, 5.0, PLATE), "矩形截面包含矩形轮廓")
ok(fl.section_contains(plate_state_c, 5.0, cyl_prof), "圆截面包含圆轮廓（圆心距0）")
ok(not fl.section_contains(plate_state, 11.0, PLATE), "z 超出范围不包含")
ok(not fl.section_contains(plate_state_c, 5.0,
                           {"type": "circle", "cx": 60, "cy": 30, "r": 25}),
   "轮廓大于截面不包含")

sph = {"op": "sphere", "center_x": 0.0, "center_y": 0.0, "center_z": 0.0,
       "radius": 10.0, "bounds": (-10.0, -10.0, 10.0, 10.0), "z0": -10.0, "z1": 10.0}
ok(fl.section_contains(sph, 3.0, {"type": "circle", "cx": 0, "cy": 0, "r": 5}),
   "球截面（圆盘）包含小圆")
ok(not fl.section_contains(sph, 9.0, {"type": "circle", "cx": 0, "cy": 0, "r": 5}),
   "球高位截面变小后不包含")

# 多体联合包含：profile 横跨两个相邻特征
left = {"op": "extrude", "bounds": (0.0, 0.0, 10.0, 60.0),
        "z0": 0.0, "z1": 20.0, "circle": None}
rightx = {"op": "extrude", "bounds": (10.0, 0.0, 48.0, 60.0),
          "z0": 0.0, "z1": 20.0, "circle": None}
span = {"type": "rect", "x": 5, "y": 20, "w": 38, "h": 20}
ok(fl.union_contains({"A": left, "B": rightx}, 10.0, span), "联合包含：跨两特征")
ok(not fl.section_contains(left, 10.0, span), "单特征不包含跨接轮廓")
ok(not fl.union_contains({"A": left}, 10.0, span), "缺一块则联合也不包含")

# 阀体2 场景通用化：整周回转锥体/柱体 + 圆环起步截面部分接触 → 两段式拆分
cyl_state = {"op": "revolve",
             "profile": {"type": "polygon", "points": [[0, 0], [0, 18.5],
                                                       [40, 18.5], [40, 0]]},
             "profile_points": [[0, 0], [0, 18.5], [40, 18.5], [40, 0]],
             "revolve_axis": {"kind": "x"}, "revolve_angle": 360.0,
             "bounds": (0.0, -18.5, 40.0, 18.5), "z0": -18.5, "z1": 18.5}
ring = {"id": "F9", "op": "extrude", "plane": "front", "start_offset": 15.0,
        "profile": {"type": "circle", "cx": 17.5, "cy": 0, "r": 13},
        "depth": 6, "merge": True}
jun = fl.plan_junction(ring, {"CYL": cyl_state})
ok(jun["kind"] == "split" and jun["burial_z"] == 13.0 and jun["embed_depth"] == 2.0,
   f"回转柱体上的部分接触 → 先埋后接（burial_z=13.0, embed=2.0）：{jun}")

# 完全包含（叠在既有特征正上方）→ 直接建
stack = {"id": "F10", "op": "extrude", "plane": "front", "start_offset": 10.0,
         "profile": {"type": "rect", "x": 20, "y": 20, "w": 30, "h": 20},
         "depth": 8, "merge": True}
jun2 = fl.plan_junction(stack, {"PL": plate_state})
ok(jun2["kind"] == "butt", "起步截面被既有特征完全包含 → 平面贴合直接建")

# 显式 embed 是工艺指令：扫不到包含高度也强制拆段（阀体2 根环场景）
gap_l = {"op": "extrude", "bounds": (0.0, -25.0, 10.0, 25.0),
         "z0": 0.0, "z1": 20.0, "circle": None}
gap_r = {"op": "extrude", "bounds": (14.0, -25.0, 48.0, 25.0),
         "z0": 0.0, "z1": 20.0, "circle": None}
ring_gap = {"id": "F21", "op": "extrude", "plane": "front", "start_offset": 15,
            "profile": {"type": "circle", "cx": 17.5, "cy": 0, "r": 13},
            "depth": 6, "merge": True, "embed": 9.0}
jun_f = fl.plan_junction(ring_gap, {"L": gap_l, "R": gap_r})
ok(jun_f["kind"] == "split" and jun_f["burial_z"] == 6.0 and jun_f["embed_depth"] == 9.0
   and jun_f.get("forced") is True,
   f"显式 embed=9 跨间隙强制拆段（burial_z=6）：{jun_f}")

# 侧平面（top/right）拉伸跳过埋入判定
side = {"id": "F20", "op": "extrude", "plane": "right", "start_offset": 8,
        "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 5}, "depth": 6, "merge": True}
ok(fl.plan_junction(side, {"PL": plate_state})["kind"] == "none",
   "侧平面拉伸不触发埋入判定")

# side_plane 标记的状态不参与水平截面判定（截面在 YZ 平面）
side_state = {"op": "extrude", "side_plane": "right",
              "bounds": (8.0, -36.0, 14.1, 29.0), "z0": -40.0, "z1": 35.0,
              "circle": None}
ok(not fl.section_contains(side_state, 12.0, PLATE), "side_plane 状态不参与 section_contains")
ok(not fl.point_in_section(side_state, 12.0, 10.0, 10.0), "side_plane 状态不参与 point_in_section")
ok(not fl.section_overlaps(side_state, 12.0, PLATE), "side_plane 状态不参与 section_overlaps")
ok(not fl.union_contains({"F": side_state}, 12.0, PLATE), "side_plane 状态不参与联合包含")

# 完全无接触 → 交给实体数检查
free = {"id": "F11", "op": "extrude", "plane": "front", "start_offset": 50.0,
        "profile": {"type": "circle", "cx": 200, "cy": 200, "r": 5},
        "depth": 8, "merge": True}
ok(fl.plan_junction(free, {"PL": plate_state})["kind"] == "none", "无接触不触发埋入")

# 显式 junction=butt 关闭；显式 embed 预算不足 → partial
butt = dict(ring, junction="butt")
ok(fl.plan_junction(butt, {"CYL": cyl_state})["kind"] == "butt",
   "junction=butt 显式关闭自动埋入")
poor = dict(ring, embed=1.0)
r3 = fl.plan_junction(poor, {"CYL": cyl_state})
ok(r3["kind"] == "split" and r3.get("forced") is True
   and r3["burial_z"] == 14.0,
   f"显式 embed=1 不足也在预算内强制拆段（burial_z=14）：{r3}")

# ---------- 3. schema v2.1：embed / junction ----------
print("[3] schema embed/junction")
instr = {
    "version": "2.0", "unit": "mm", "name": "embed测试",
    "features": [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": PLATE, "depth": 10, "merge": False},
        {"id": "F2", "op": "extrude", "plane": "front", "start_offset": 10,
         "profile": {"type": "circle", "cx": 60, "cy": 30, "r": 13},
         "depth": 6, "merge": True, "embed": 9.0, "junction": "embed"},
    ],
}
n = validate_instruction(instr)
ok(n["features"][1]["embed"] == 9.0, "embed 数值规范化")
ok(n["features"][1]["junction"] == "embed", "junction 枚举接受")

bad = dict(instr, features=[dict(instr["features"][1], embed=-1)])
try:
    validate_instruction(bad)
    ok(False, "负 embed 应拒绝")
except SchemaError:
    ok(True, "负 embed 被拒绝")

bad = dict(instr, features=[dict(instr["features"][1], junction="weld")])
try:
    validate_instruction(bad)
    ok(False, "非法 junction 应拒绝")
except SchemaError:
    ok(True, "非法 junction 被拒绝")

# ---------- 4. 近相切拦截（GEO-TANGENT，WARN 不阻断） ----------
print("[4] 近相切拦截")


def tangent_instr(dist):
    return {
        "version": "2.0", "unit": "mm", "name": "相切测试",
        "features": [
            {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
             "profile": PLATE, "depth": 20, "merge": False},
            {"id": "F2", "op": "extrude", "plane": "front", "start_offset": 0,
             "profile": {"type": "circle", "cx": 30, "cy": 30, "r": 20},
             "depth": 20, "merge": True},
            {"id": "F3", "op": "extrude", "plane": "front", "start_offset": 5,
             "profile": {"type": "circle", "cx": 30 + dist, "cy": 30, "r": 10},
             "depth": 20, "merge": True},
        ],
    }


rep = validate_compliance(tangent_instr(30.0))       # d = r1+r2 外切
tangents = [f for f in rep.findings if f.rule_id == "GEO-TANGENT"]
ok(len(tangents) == 1 and tangents[0].status == "warn", "外切布置 → GEO-TANGENT 警告")
ok(rep.ok, "WARN 级不阻断合规")

rep2 = validate_compliance(tangent_instr(40.0))      # 错开布置
ok(not [f for f in rep2.findings if f.rule_id == "GEO-TANGENT"], "错开布置无警告")

# 内切（同心不同径不算；d=|r1-r2| 才算）
conc = tangent_instr(0.0)
conc["features"][2]["profile"]["r"] = 10.0
rep3 = validate_compliance(conc)
ok(not [f for f in rep3.findings if f.rule_id == "GEO-TANGENT"],
   "同心不同径不误报")

# ---------- 5. quality_scan 离线兜底 ----------
print("[5] quality_scan 离线行为")
q = quality_scan.scan_part(None)
ok(q["available"] is False and "reason" in q, "离线/无 SW 时静默降级不抛异常")

print(f"\n全部通过：{PASS} 项")
