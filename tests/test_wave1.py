# -*- coding: utf-8 -*-
"""Wave 1/2 离线测试：工艺规则 / 错误路由 / 会话日志 / 尺寸策略 / K-M-N 公差 / 负样本 / stl2glb。
运行: python tests/test_wave1.py
"""

import json
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from core.error_router import (                              # noqa: E402
    ACTION_CONFIRM, ACTION_ENV, ACTION_FIX, classify_and_route)
from core.schema import validate_instruction                 # noqa: E402
from core.session_log import SessionLog                      # noqa: E402
from drawing.dimensions import choose_dim_strategy           # noqa: E402
from stl2glb import build_glb, parse_binary_stl              # noqa: E402
from validation import process_rules                         # noqa: E402
from validation.engine import validate_compliance            # noqa: E402
from validation.gb_data import limit_deviations_um           # noqa: E402
from validation.rules import check_tolerances                # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


def _norm(name):
    return validate_instruction(json.loads(
        (ROOT / "cases" / name).read_text(encoding="utf-8")))


print("[1] 工艺可行性规则（PROC-*）")
base = _norm("legal_baseplate.json")
ok(process_rules.check_process(base) == [], "合规底板无工艺预警（不误报）")
thin = validate_instruction({"version": "1.0", "unit": "mm", "name": "薄",
                             "base_feature": {"plane": "front",
                                              "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60},
                                              "feature": "boss_extrude", "depth": 0.5}})
ids = [f.rule_id for f in process_rules.check_process(thin)]
ok("PROC-THIN" in ids, f"板厚 0.5mm → PROC-THIN（{ids}）")
bulk = validate_instruction({"version": "1.0", "unit": "mm", "name": "方柱",
                             "base_feature": {"plane": "front",
                                              "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 60},
                                              "feature": "boss_extrude", "depth": 70}})
ok("PROC-BULK" in [f.rule_id for f in process_rules.check_process(bulk)], "厚度≥短边 → PROC-BULK")
wall = validate_instruction({"version": "1.0", "unit": "mm", "name": "薄壁",
                             "base_feature": {"plane": "front",
                                              "profile": {"type": "rect", "x": 0, "y": 0, "w": 20, "h": 20},
                                              "holes": [{"spec": "M6", "pos": [4, 10]}],
                                              "feature": "boss_extrude", "depth": 4}})
ok("PROC-WALL" in [f.rule_id for f in process_rules.check_process(wall)], "孔边净距 0.7mm → PROC-WALL")
holew = validate_instruction({"version": "1.0", "unit": "mm", "name": "大孔",
                              "base_feature": {"plane": "front",
                                               "profile": {"type": "rect", "x": 0, "y": 0, "w": 20, "h": 20},
                                               "holes": [{"spec": "M10", "pos": [10, 10]}],
                                               "feature": "boss_extrude", "depth": 4}})
ok("PROC-HOLEW" in [f.rule_id for f in process_rules.check_process(holew)], "孔径占短边 55% → PROC-HOLEW")
dratio = validate_instruction({"version": "1.0", "unit": "mm", "name": "深盲孔",
                               "base_feature": {"plane": "front",
                                                "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 60},
                                                "feature": "boss_extrude", "depth": 10},
                               "cuts": [{"profile": {"type": "rect", "x": 10, "y": 10, "w": 5, "h": 5},
                                         "through_all": False, "depth": 30}]})
ok("PROC-DRATIO" in [f.rule_id for f in process_rules.check_process(dratio)], "盲孔 6D → PROC-DRATIO")
rad = validate_instruction({"version": "1.0", "unit": "mm", "name": "大圆角",
                            "base_feature": {"plane": "front",
                                             "profile": {"type": "rect", "x": 0, "y": 0, "w": 12, "h": 12},
                                             "feature": "boss_extrude", "depth": 4},
                            "fillets": [{"edges": "vertical_corners", "radius": 8}]})
ok("PROC-RAD" in [f.rule_id for f in process_rules.check_process(rad)], "R8 ≥ 短边一半 → PROC-RAD（R8 仍是 6403.4 合法系列值）")

print("[2] 工程图三模式开关（choose_dim_strategy）")
ok(choose_dim_strategy("notes", 0)["mode"] == "notes", "notes → 直接文字标注")
s = choose_dim_strategy("native", 3)
ok(s["mode"] == "associative" and not s["downgraded"], "native + 有关联尺寸 → associative")
s = choose_dim_strategy("native", 0)
ok(s["mode"] == "notes" and s["downgraded"] and s["warnings"], "native + 无关联尺寸 → 降级 notes 并告警")
s = choose_dim_strategy("auto", 0)
ok(s["mode"] == "notes" and not s["downgraded"], "auto + 无关联尺寸 → 文字（预期行为不算降级）")
s = choose_dim_strategy("step", 2)
ok(s["mode"] == "associative", "step 的尺寸策略同 auto（关联尺寸优先）")

print("[3] 错误分级路由")
r = classify_and_route({"stage": "schema", "step": "指令校验", "message": "unit 必须为 mm"})
ok(r["error_kind"] == "SCHEMA" and r["route"] == ACTION_FIX, "schema → SCHEMA/LLM_FIX")
r = classify_and_route({"stage": "check", "step": "国标校验", "message": "R5.5 不在系列"})
ok(r["error_kind"] == "GB_RULE" and r["route"] == ACTION_FIX, "国标校验 → GB_RULE/LLM_FIX")
r = classify_and_route({"stage": "check", "step": "尺寸核验", "message": "包围盒不符"})
ok(r["error_kind"] == "GB_RULE" and r["route"] == ACTION_FIX, "尺寸核验 → GB_RULE/LLM_FIX")
r = classify_and_route({"stage": "build", "step": "拉伸凸台", "message": "COM 成员调用失败 MemberNotFound"})
ok(r["error_kind"] == "ENV_SW" and r["route"] == ACTION_ENV, "COM/MemberNotFound → ENV_SW/ENV_GUIDE（不重试）")
r = classify_and_route({"stage": "build", "step": "贯穿切除[0]", "message": "轮廓不闭合，无法创建特征"})
ok(r["error_kind"] == "GEOMETRY" and r["route"] == ACTION_CONFIRM, "几何冲突 → GEOMETRY/USER_CONFIRM（不烧钱重试）")
r = classify_and_route({"stage": "build", "step": "圆角 R5", "message": "竖直棱匹配不完整: 期望 4 条，实际 2 条"})
ok(r["error_kind"] == "API_ARG" and r["route"] == ACTION_FIX, "圆角棱匹配失败 → API_ARG/LLM_FIX")
r = classify_and_route({"stage": "build", "step": "未知", "message": "特征顺序错误：孔在实体之前"})
ok(r["error_kind"] == "FEATURE_ORDER" and r["route"] == ACTION_FIX, "特征顺序 → FEATURE_ORDER/LLM_FIX")

print("[4] 结构化会话日志（SessionLog）")
tmp = Path(tempfile.mkdtemp())
log = SessionLog(root=tmp)
log.event("test_event", a=1)
log.save_json("instruction.json", {"k": 1})
log.finish(report={"ok": True, "name": "t"})
assert log.dir is not None
ok((log.dir / "report.json").exists(), "report.json 已落盘")
ok((log.dir / "instruction.json").exists(), "instruction.json 已落盘")
lines = (log.dir / "session.jsonl").read_text(encoding="utf-8").strip().splitlines()
ok(any(json.loads(l)["event"] == "test_event" for l in lines), "事件流可回放（JSONL）")
log2 = SessionLog(enabled=False)
ok(log2.path is None, "enabled=False 时完全静默")

print("[5] GB/T 1800.1 K/M/N 孔公差（Δ 法）")
ok(limit_deviations_um(25, "K7") == (-15.0, 6.0), "Ø25 K7 = +0.006/-0.015")
ok(limit_deviations_um(50, "K7") == (-18.0, 7.0), "Ø50 K7 = +0.007/-0.018")
ok(limit_deviations_um(10, "K7") == (-11.0, 4.0), "Ø10 K7 = +0.004/-0.011")
ok(limit_deviations_um(25, "N7") == (-21.0, 0.0), "Ø25 N7 = 0/-0.021")
ok(limit_deviations_um(25, "M7") == (-17.0, 4.0), "Ø25 M7 = +0.004/-0.017")
ok(limit_deviations_um(25, "K9") is None, "K9（>IT8）→ None（诚实标未入库）")
ok(limit_deviations_um(25, "k6") is None, "k6 轴 → None（未入库）")
ok(limit_deviations_um(25, "P7") is None, "P7 → None（未入库）")
fs = check_tolerances({"tolerances": [{"nominal_mm": 25, "band": "K7", "kind": "hole"}]})
ok(not any(f.data_status == "not_ingested" for f in fs), "K7 不再标 not_ingested（已可计算）")
ok(not any(f.status == "fail" for f in fs), "K7 数值路径无 fail")

print("[6] 校验引擎集成（PROC 组 + K7 指令）")
comp = validate_compliance(json.loads((ROOT / "cases" / "legal_baseplate.json").read_text(encoding="utf-8")))
ok(any(f.rule_id == "PROC" and f.status == "pass" for f in comp.findings), "引擎输出 PROC PASS 行")
comp2 = validate_compliance(json.loads((ROOT / "cases" / "legal_plate_h7.json").read_text(encoding="utf-8")))
ok(comp2.ok, "H7/h6/K7 + 开放尺寸链指令合规通过")
ok(not any(f.data_status == "not_ingested" and f.status == "warn"
           and "K7" in (f.actual or "") for f in comp2.findings), "K7 在引擎里未被标未入库")

print("[7] 负样本库（negative_cases.jsonl）")
neg = [json.loads(l) for l in
       (ROOT / "knowledge_base" / "negative_cases.jsonl").read_text(encoding="utf-8").splitlines()
       if l.strip()]
ok(len(neg) >= 8, f"负样本 {len(neg)} 条")
ok(all(all(k in c for k in ("id", "type", "title", "symptom", "root_cause", "solution"))
       for c in neg), "每条含 id/type/title/symptom/root_cause/solution")

print("[8] stl2glb（纯标准库 GLB 写出）")


def _tri(verts):
    return struct.pack("<12fH", 0, 0, 1, *[c for v in verts for c in v], 0)


buf = b"\x00" * 80 + struct.pack("<I", 2)
buf += _tri(((0, 0, 0), (1, 0, 0), (0, 1, 0))) + _tri(((0, 0, 0), (1, 0, 0), (0, 0, 1)))
p = Path(tempfile.mkdtemp()) / "t.stl"
p.write_bytes(buf)
tris = parse_binary_stl(str(p))
ok(len(tris) == 2, "二进制 STL 解析 2 面")
glb = build_glb(tris)
ok(glb[:4] == b"glTF" and struct.unpack_from("<I", glb, 4)[0] == 2, "GLB 魔数与版本")
ok(struct.unpack_from("<I", glb, 8)[0] == len(glb), "GLB 总长度自洽")

print(f"\nWave 1/2 离线测试全部通过：{PASS} 项 ✅")
