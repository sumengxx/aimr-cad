# -*- coding: utf-8 -*-
"""离线单元测试（不启动 SolidWorks）：units / gb_data / schema。
运行: python tests/test_offline.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.schema import SchemaError, validate_instruction  # noqa: E402
from core.units import dims_m_from_box, m_to_mm, mm_to_m   # noqa: E402
from validation.gb_data import (                            # noqa: E402
    check_fillet_radius,
    check_hole_spec,
    clearance_hole_diameter,
    is_valid_fillet_radius,
)

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


def reject(instr, needle):
    try:
        validate_instruction(instr)
    except SchemaError as e:
        assert any(needle in m for m in e.errors), f"应拒绝含 {needle!r} 的错误，实际: {e.errors}"
        return
    raise AssertionError(f"应拒绝含 {needle!r} 的指令，但通过了")


print("[1] units 换算")
ok(mm_to_m(100) == 0.1, "mm_to_m(100)=0.1")
ok(m_to_mm(0.008) == 8.0, "m_to_mm(0.008)=8")
ok(dims_m_from_box([0, 0, 0, 0.12, 0.06, 0.008]) == (0.12, 0.06, 0.008), "dims_m_from_box")

print("[2] GB/T 5277 通孔查表")
ok(clearance_hole_diameter("M6") == 6.6, "M6 → Ø6.6（中等装配）")
ok(clearance_hole_diameter("m8") == 9.0, "M8 → Ø9.0（大小写自适应）")
ok(clearance_hole_diameter("M6", "fine") == 6.4, "M6 精装配 → Ø6.4")
ok(clearance_hole_diameter("M6", "coarse") == 7.0, "M6 粗装配 → Ø7.0")
s, msg, d = check_hole_spec("M6")
ok(s and d == 6.6, f"check_hole_spec(M6) → {msg}")
s, msg, d = check_hole_spec("M99")
ok(not s, f"check_hole_spec(M99) 拒绝 → {msg}")

print("[3] GB/T 6403.4 圆角系列")
ok(is_valid_fillet_radius(5.0), "R5 在推荐系列")
ok(is_valid_fillet_radius(3.0), "R3 在推荐系列")
ok(not is_valid_fillet_radius(5.5), "R5.5 不在推荐系列")
s, msg = check_fillet_radius(5.5)
ok(not s, f"check_fillet_radius(5.5) 拒绝 → {msg}")

print("[4] Schema v1 校验（合法指令）")
baseplate = {
    "version": "1.0", "unit": "mm", "name": "底板-120x60x8-M6x4-R5",
    "base_feature": {
        "plane": "front",
        "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
        "holes": [
            {"spec": "M6", "pos": [15, 15]}, {"spec": "M6", "pos": [105, 15]},
            {"spec": "M6", "pos": [15, 45]}, {"spec": "M6", "pos": [105, 45]},
        ],
        "feature": "boss_extrude", "depth": 8,
    },
    "fillets": [{"edges": "vertical_corners", "radius": 5}],
}
n = validate_instruction(baseplate)
ok(n["base_feature"]["holes"][0]["diameter_mm"] == 6.6, "孔径已解析注入")
ok(n["base_feature"]["profile"]["w"] == 120.0, "尺寸已转 float")
ok(n["fillets"][0]["radius"] == 5.0, "圆角半径通过")
lbracket = {
    "version": "1.0", "unit": "mm", "name": "L型支架",
    "base_feature": {
        "plane": "front",
        "profile": {"type": "polygon",
                    "points": [[0, 0], [120, 0], [120, 20], [20, 20], [20, 60], [0, 60]]},
        "holes": [{"spec": "M8", "pos": [10, 50]}],
        "feature": "boss_extrude", "depth": 8,
    },
    "fillets": [{"edges": "vertical_corners", "radius": 3}],
}
n2 = validate_instruction(lbracket)
ok(len(n2["base_feature"]["profile"]["points"]) == 6, "L 型多边形 6 点")

print("[5] Schema v1 校验（非法指令必须拒绝）")
bad = dict(baseplate, unit="inch")
reject(bad, "unit")
bad = dict(baseplate, version="2.0")
reject(bad, "version")
bad = {"version": "1.0", "unit": "mm", "name": "x",
       "base_feature": {"plane": "back", "profile": baseplate["base_feature"]["profile"],
                        "feature": "boss_extrude", "depth": 8}}
reject(bad, "plane")
bad = {"version": "1.0", "unit": "mm", "name": "x",
       "base_feature": {"plane": "front",
                        "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
                        "holes": [{"spec": "M99", "pos": [10, 10]}],
                        "feature": "boss_extrude", "depth": 8}}
reject(bad, "M99")
bad = {"version": "1.0", "unit": "mm", "name": "x",
       "base_feature": {"plane": "front",
                        "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
                        "holes": [{"spec": "M6", "pos": [200, 10]}],
                        "feature": "boss_extrude", "depth": 8}}
reject(bad, "轮廓之外")
bad = {"version": "1.0", "unit": "mm", "name": "x",
       "base_feature": {"plane": "front",
                        "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
                        "feature": "boss_extrude", "depth": 8},
       "fillets": [{"edges": "vertical_corners", "radius": 5.5}]}
reject(bad, "6403.4")
bad = {"version": "1.0", "unit": "mm", "name": "x",
       "base_feature": {"plane": "front",
                        "profile": {"type": "polygon", "points": [[0, 0], [10, 0]]},
                        "feature": "boss_extrude", "depth": 8}}
reject(bad, "至少需要 3 个点")
# 孔贴近边 → 警告但不拒绝
warn_case = {"version": "1.0", "unit": "mm", "name": "warn",
             "base_feature": {"plane": "front",
                              "profile": {"type": "rect", "x": 0, "y": 0, "w": 20, "h": 20},
                              "holes": [{"spec": "M6", "pos": [4, 10]}],
                              "feature": "boss_extrude", "depth": 4}}
n3 = validate_instruction(warn_case)
ok(bool(n3["base_feature"]["holes"][0]["warn"]), "贴边孔给壁厚警告但不拒绝")

print("[6] 圆角调用形式（2026-10-19 回归：F-7 必须排第一，F2 参数个数）")
import inspect  # noqa: E402

from core import api_functions as _api  # noqa: E402


class _FakeFM:
    """只记录调用；F2/F3 一旦被先调用就报错（它们在本机不适用）。"""

    def __init__(self):
        self.calls = []

    def FeatureFillet(self, *a):
        self.calls.append(("F-7", a))
        return object()

    def FeatureFillet2(self, *a):
        self.calls.append(("F2", a))
        raise AssertionError("不该先试 FeatureFillet2")

    def FeatureFillet3(self, *a):
        self.calls.append(("F3", a))
        raise AssertionError("不该先试 FeatureFillet3")


fm = _FakeFM()
feat, via = _api.feature_fillet(fm, 0.005, n_edges=4)
ok(via == "F-7", f"优先用 FeatureFillet（实测唯一可用形式），实际 {via}")
ok(len(fm.calls[0][1]) == 7, f"FeatureFillet 必须 7 个参数，实际 {len(fm.calls[0][1])}")
ok(fm.calls[0][1][4] == (0.005,) * 4, "Radii 数组长度必须等于选中棱数")

# 选边必须是几何筛选：SelectByID2 在本机原点角 (0,0) 任何高度都选不中（diag_fillet_v3 定案）
_src = inspect.getsource(_api.fillet_vertical_edges)
ok("find_vertical_edges" in _src, "圆角选边走 find_vertical_edges（几何筛选）")
ok("SelectByID2" not in _src, "圆角选边不得退回 SelectByID2（原点角会选不中）")

print(f"\n离线测试全部通过：{PASS} 项 ✅")
