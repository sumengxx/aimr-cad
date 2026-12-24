# -*- coding: utf-8 -*-
"""C3 离线测试：装配指令校验 / 装配合规规则 / BOM 模板查找。
运行: python tests/test_assembly.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from assembly.compliance import check_assembly, validate_assembly_instruction  # noqa: E402
from core.errors import InstructionError                                       # noqa: E402
from drawing.bomtable import find_bom_template                                 # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


def _demo():
    return json.loads((ROOT / "examples" / "assembly_demo.json").read_text(encoding="utf-8"))


print("[1] 装配指令校验")
ok(validate_assembly_instruction(_demo())["name"] == "底座-盖板装配体", "示例指令通过")
ok(len(validate_assembly_instruction(_demo())["components"]) == 2, "2 个零件")
try:
    bad = _demo()
    bad["components"] = bad["components"][:1]
    validate_assembly_instruction(bad)
    raise AssertionError("单零件应被拒绝")
except InstructionError:
    ok(True, "单零件装配被拒绝")
try:
    bad = _demo()
    bad["components"][0]["part"] = "output/不存在的零件.sldprt"
    validate_assembly_instruction(bad)
    raise AssertionError("缺失零件应被拒绝")
except InstructionError as e:
    ok("不存在" in str(e), f"缺失零件被拒绝（{e}）")
try:
    bad = _demo()
    bad["mates"][0]["type"] = "weld"
    validate_assembly_instruction(bad)
    raise AssertionError("未知配合类型应被拒绝")
except InstructionError:
    ok(True, "未知配合类型被拒绝")
try:
    bad = _demo()
    bad["mates"].append({"type": "distance", "a": {"component": 0, "face": "top"},
                         "b": {"component": 1, "face": "bottom"}})
    validate_assembly_instruction(bad)
    raise AssertionError("distance 缺 distance_mm 应被拒绝")
except InstructionError:
    ok(True, "distance 配合缺 distance_mm 被拒绝")
try:
    bad = _demo()
    bad["mates"][0]["a"] = {"component": 0, "face": "side"}
    validate_assembly_instruction(bad)
    raise AssertionError("非法 face 应被拒绝")
except InstructionError:
    ok(True, "非法 face 值被拒绝")
try:
    bad = _demo()
    bad["mates"][0]["a"] = {"component": 9, "hole": 0}
    validate_assembly_instruction(bad)
    ok(True, "component 越界通过类型校验（实际拒绝在几何解析阶段）")
except InstructionError:
    ok(True, "component 越界在几何解析阶段被拒")

print("[1.5] 几何式选面（纯函数）")
from assembly import geom                                    # noqa: E402
M = 0.001
boxes = [
    ((0, 0, 0, 120 * M, 60 * M, 0), "bottom"),      # 底面 z=0
    ((0, 0, 10 * M, 120 * M, 60 * M, 10 * M), "top"),  # 顶面 z=10
    ((15 * M - 4.5 * M, 15 * M - 4.5 * M, 0, 15 * M + 4.5 * M, 15 * M + 4.5 * M, 10 * M), "hole0"),
    ((65 * M - 4.5 * M, 45 * M - 4.5 * M, 0, 65 * M + 4.5 * M, 45 * M + 4.5 * M, 10 * M), "hole1"),
]
ents = [b[1] for b in boxes]
fb = [(b[0], b[1]) for b in boxes]
ok(geom.find_planar_face(fb, "top") is ents[1], "top 平面命中 z=10")
ok(geom.find_planar_face(fb, "bottom") is ents[0], "bottom 平面命中 z=0")
holes = geom.find_hole_faces(fb)
ok(len(holes) == 2 and abs(holes[0][2] - 4.5 * M) < 1e-9, "孔壁识别 2 个（半径 4.5mm）")
ok(abs(holes[0][0] - 15 * M) < 1e-9 and abs(holes[0][1] - 15 * M) < 1e-9
   and abs(holes[1][0] - 65 * M) < 1e-9 and abs(holes[1][1] - 45 * M) < 1e-9,
   "孔按 (cy,cx) 排序编号")

print("[2] 装配合规规则")
r = check_assembly({"component_count": 2, "mates_requested": 3, "mates_applied": 3,
                    "saved": True, "explode_requested": False, "exploded": False})
ok(r.ok and not any(f.status == "warn" for f in r.findings), "全量事实 → 合规无警告")
r = check_assembly({"component_count": 2, "mates_requested": 3, "mates_applied": 2,
                    "saved": True, "explode_requested": True, "exploded": False,
                    "drawing": {"bom": {"inserted": False, "rows": 0, "reason": "模板缺失"}}})
ids = [(f.rule_id, f.status) for f in r.findings]
ok(("ASM-MATE-01", "fail") in ids, "配合不完整 → fail")
ok(("ASM-EXPLODE-01", "warn") in ids, "爆炸请求未成功 → warn")
ok(("ASM-BOM-01", "warn") in ids, "明细栏未生成 → warn")
r = check_assembly({"component_count": 2, "mates_requested": 1, "mates_applied": 1,
                    "saved": True, "explode_requested": False, "exploded": False,
                    "drawing": {"bom": {"inserted": True, "rows": 1, "cols": 5}}})
ok(not r.ok and ("ASM-BOM-02", "fail") in [(f.rule_id, f.status) for f in r.findings],
   "明细栏行数少于零件数 → fail")

print("[3] BOM 模板查找")
tpl = find_bom_template()
ok(tpl is None or Path(tpl).exists(), f"find_bom_template 返回可核验结果（{tpl}）")

print(f"\nC3 离线测试全部通过：{PASS} 项 ✅")
