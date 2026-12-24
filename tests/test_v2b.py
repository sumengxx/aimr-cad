# -*- coding: utf-8 -*-
"""Schema v2 Phase B 离线测试：面引用 / 沉孔 / 螺纹孔 / 倒角 / 阵列。

运行: python tests/test_v2b.py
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
        "version": "2.0", "unit": "mm", "name": "phaseB",
        "features": [
            {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
             "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
             "depth": 10, "merge": False},
            {"id": "F2", "op": "extrude", "on": "F1.top",
             "profile": {"type": "circle", "cx": 60, "cy": 30, "r": 26},
             "depth": 15, "merge": True},
        ],
    }


def rejects(mutate, msg):
    instr = base()
    mutate(instr)
    try:
        validate_instruction(instr)
    except SchemaError:
        ok(True, msg)
        return
    ok(False, msg)


# ---------- 1. 面引用 ----------
n = validate_instruction(base())
ok(n["features"][1]["on"] == {"target": "F1", "kind": "top"}, "F1.top 面引用规范化")
ok(n["features"][1]["start_offset"] == 0.0, "面引用特征 start_offset=0")


def _bad_face(instr):
    instr["features"][1]["on"] = "F1.middle"


rejects(_bad_face, "非法面 F1.middle 被拒绝")


def _forward_ref(instr):
    instr["features"][0]["on"] = "F2.top"


rejects(_forward_ref, "前向面引用被拒绝（F1 引用 F2）")


def _on_plus_offset(instr):
    instr["features"][1]["start_offset"] = 5


rejects(_on_plus_offset, "on 与 start_offset 同时出现被拒绝")


def _ref_non_extrude(instr):
    instr["features"].append({"id": "H0", "op": "hole", "plane": "front",
                              "start_offset": 0, "diameter": 5,
                              "positions": [[10, 10]], "through": True})
    instr["features"].append({"id": "X", "op": "extrude", "on": "H0.top",
                              "profile": {"type": "circle", "cx": 10, "cy": 10, "r": 2},
                              "depth": 3})


rejects(_ref_non_extrude, "面引用只能指向 extrude")

# ---------- 2. 沉孔 ----------
def with_hole(h):
    instr = base()
    instr["features"].append(h)
    return instr


h = {"id": "H1", "op": "hole", "on": "F1.top", "type": "counterbore",
     "diameter": 13, "cb_diameter": 32, "cb_depth": 3,
     "positions": [[43, 30], [77, 30]], "through": True}
n = validate_instruction(with_hole(h))
hh = n["features"][2]
ok(hh["type"] == "counterbore" and hh["cb_diameter"] == 32 and hh["cb_depth"] == 3,
   "沉孔参数规范化")

h_bad = dict(h, cb_diameter=10)
rejects(lambda instr: instr["features"].append(h_bad), "沉孔直径小于孔直径被拒绝")
h_nodepth = {k: v for k, v in h.items() if k != "cb_depth"}
rejects(lambda instr: instr["features"].append(h_nodepth), "沉孔缺 cb_depth 被拒绝")

# ---------- 3. 螺纹孔 ----------
h_thr = {"id": "H2", "op": "hole", "on": "F1.top", "type": "threaded",
         "spec": "M6", "positions": [[10, 10]], "through": True}
n = validate_instruction(with_hole(h_thr))
thr = n["features"][2]
ok(thr["diameter"] == 5.0 and thr["pitch"] == 1.0, "M6 螺纹底孔 5.0（d−P）")
ok(thr["nominal_diameter"] == 6.0, "M6 公称直径记录")
ok(thr["thread_diameter"] == 6.0 and thr["cosmetic_thread"] is True,
   "M6 装饰螺纹公称直径 6.0（默认生成）")

h_g_td = {"id": "H6", "op": "hole", "on": "F1.top", "type": "threaded",
          "spec": "G1/4", "tap_drill": 11.8, "thread_diameter": 13.157,
          "positions": [[10, 10]], "through": True}
n = validate_instruction(with_hole(h_g_td))
ok(n["features"][2]["thread_diameter"] == 13.157, "G1/4 显式螺纹公称直径")

h_g = {"id": "H3", "op": "hole", "on": "F1.top", "type": "threaded",
       "spec": "G1/4", "positions": [[10, 10]], "through": True}
rejects(lambda instr: instr["features"].append(h_g), "未入库螺纹 G1/4 被拒绝（不编数值）")

h_tap = {"id": "H4", "op": "hole", "on": "F1.top", "type": "threaded",
         "spec": "G1/4", "tap_drill": 11.8, "positions": [[10, 10]], "through": True}
n = validate_instruction(with_hole(h_tap))
ok(n["features"][2]["diameter"] == 11.8, "显式 tap_drill 允许未入库螺纹")

# ---------- 4. 锥沉孔 ----------
h_cs = {"id": "H5", "op": "hole", "on": "F1.top", "type": "countersink",
        "diameter": 6.6, "cs_diameter": 12, "cs_angle": 90,
        "positions": [[20, 20]], "through": True}
n = validate_instruction(with_hole(h_cs))
ok(n["features"][2]["cs_diameter"] == 12 and n["features"][2]["cs_angle"] == 90,
   "锥沉孔参数规范化")

# ---------- 5. 倒角 ----------
ch = {"id": "C1", "op": "chamfer", "target": "F1.top_edges",
      "distance": 1, "angle": 45}
n = validate_instruction(with_hole(ch))
ok(n["features"][2]["distance"] == 1.0, "倒角 C1 规范化")

ch_bad = dict(ch, distance=1.5)
rejects(lambda instr: instr["features"].append(ch_bad), "C1.5 不在 GB/T 6403.4 表 1，被拒绝")
ch_notarget = {k: v for k, v in ch.items() if k != "target"}
rejects(lambda instr: instr["features"].append(ch_notarget), "倒角缺 target 被拒绝")
ch_unknown = dict(ch, target="F9.top_edges")
rejects(lambda instr: instr["features"].append(ch_unknown), "倒角目标不存在被拒绝")

# ---------- 6. 阵列 ----------
lin = {"id": "P1", "op": "pattern", "type": "linear", "source": "H1",
       "direction": "x", "count": 3, "spacing": 20}
instr = with_hole(h)
instr["features"].append(lin)
n = validate_instruction(instr)
p = n["features"][3]
ok(p["type"] == "linear" and p["count"] == 3 and p["spacing"] == 20,
   "线性阵列规范化")
ok(p["source"] == ["H1"], "阵列 source 统一成列表")

cir = {"id": "P2", "op": "pattern", "type": "circular", "source": ["H1"],
       "count": 4, "angle": 360}
instr = with_hole(h)
instr["features"].append(cir)
n = validate_instruction(instr)
ok(n["features"][3]["center"] is None and n["features"][3]["angle"] == 360,
   "圆周阵列默认圆心（builder 推导）")

rejects(lambda i: i["features"].append(dict(lin, count=1)), "阵列 count<2 被拒绝")
rejects(lambda i: i["features"].append(dict(lin, source="H9")), "阵列种子不存在被拒绝")


def _forward_pattern(instr):
    instr["features"].insert(1, dict(lin, source="F2", id="P0"))


rejects(_forward_pattern, "阵列前向引用被拒绝")

# ---------- 7. 合规引擎 ----------
r = validate_compliance(with_hole(h))
ok(r.ok, "合法沉孔指令：合规")
r = validate_compliance(with_hole(dict(ch, distance=1.5)))
ok(not r.ok, "C1.5 不合规")
r = validate_compliance(with_hole(h_thr))
ok(r.ok, "M6 螺纹孔合规")

print(f"\nSchema v2 Phase B 测试全部通过：{PASS} 项 ✅")
