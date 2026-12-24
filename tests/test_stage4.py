# -*- coding: utf-8 -*-
"""阶段 4 验收：8 类国标违规 + 合法用例 + 自动回喂闭环。
运行: python tests/test_stage4.py
"""

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from validation.engine import validate_compliance       # noqa: E402
from validation.report import FAIL, WARN                 # noqa: E402
from core.retry import build_with_retry                  # noqa: E402

PASS = 0
BASE = json.loads((ROOT / "examples" / "baseplate.json").read_text(encoding="utf-8"))


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


def expect_fail(instr, rule_id, clause_part, label):
    rep = validate_compliance(instr)
    hits = [f for f in rep.findings if f.status == FAIL and f.rule_id == rule_id]
    ok(bool(hits), f"{label}: 命中 {rule_id}")
    ok(any(clause_part in (f.clause or "") for f in hits),
       f"{label}: 条款含 {clause_part!r}")
    return rep


# ---------- 0. 合法指令 ----------
rep = validate_compliance(BASE)
ok(rep.ok and rep.summary["fail"] == 0, "合法底板：0 个不合格")

valid = copy.deepcopy(BASE)
valid["tolerances"] = [
    {"nominal_mm": 10, "band": "H7", "kind": "hole"},
    {"nominal_mm": 10, "band": "h6", "kind": "shaft"},
    {"nominal_mm": 25, "band": "JS7", "kind": "hole"},
]
valid["dimensions"] = [
    {"id": "D1", "from": "A", "to": "B", "value": 120, "kind": "size"},
    {"id": "D2", "from": "B", "to": "C", "value": 60, "kind": "size"},
    {"id": "D3", "from": "A", "to": "C", "value": 180, "kind": "reference"},
]
rep = validate_compliance(valid)
ok(rep.ok, "合法底板 + H7/h6/JS7 + 开放尺寸链（含参考尺寸）：0 个不合格")

# ---------- 1. 单位 ----------
c = copy.deepcopy(BASE)
c["unit"] = "inch"
expect_fail(c, "GB4458.4-3.2", "GB/T 4458.4-2003 3.2", "单位")

# ---------- 2. 未知螺纹规格 ----------
c = copy.deepcopy(BASE)
c["base_feature"]["holes"][0]["spec"] = "M999"
expect_fail(c, "GB5277-01", "GB/T 5277", "未知孔规格")

# ---------- 3. 孔圆越界 ----------
c = copy.deepcopy(BASE)
c["base_feature"]["profile"] = {"type": "rect", "x": 0, "y": 0, "w": 20, "h": 20}
c["base_feature"]["holes"] = [{"spec": "M6", "pos": [3, 10]}]
expect_fail(c, "GB5277-02", "GB/T 5277", "整圆越界")

# ---------- 4. 圆角不在系列 ----------
c = copy.deepcopy(BASE)
c["fillets"] = [{"edges": "vertical_corners", "radius": 5.5}]
expect_fail(c, "GB6403.4-3", "GB/T 6403.4-2008", "圆角 R5.5")

# ---------- 5. 显式孔径与查表不符 ----------
c = copy.deepcopy(BASE)
c["base_feature"]["holes"][0]["declared_diameter_mm"] = 5.5
expect_fail(c, "GB5277-01", "GB/T 5277", "孔径与 M6 不符")

# ---------- 6. 公差极限偏差算错 ----------
c = copy.deepcopy(BASE)
c["tolerances"] = [{"nominal_mm": 10, "band": "H7", "kind": "hole",
                    "limits": {"lower": 0, "upper": 0.021}}]
expect_fail(c, "GB1800.2-DEV", "GB/T 1800.2-2020 表 1", "H7 上限写成 0.021")

# ---------- 7. 公差等级越界 ----------
c = copy.deepcopy(BASE)
c["tolerances"] = [{"nominal_mm": 10, "band": "H99", "kind": "hole"}]
expect_fail(c, "GB1800.2-GRADE", "GB/T 1800.2-2020 表 1", "IT99")

# ---------- 8. 封闭尺寸链 ----------
c = copy.deepcopy(BASE)
c["dimensions"] = [
    {"id": "D1", "from": "A", "to": "B", "value": 120},
    {"id": "D2", "from": "B", "to": "C", "value": 60},
    {"id": "D3", "from": "A", "to": "C", "value": 180},
]
expect_fail(c, "GB4458.4-3.4", "GB/T 4458.4-2003 3.4", "封闭尺寸链")

# ---------- 附加：K7 已入库（Wave1 Δ 法），P7 仍未入库 ----------
c = copy.deepcopy(BASE)
c["tolerances"] = [{"nominal_mm": 10, "band": "K7", "kind": "hole"}]
rep = validate_compliance(c)
ok(rep.ok, "K7：报告合规（Wave1 已可计算，走数值路径）")
ok(not any(f.rule_id == "GB1800.2-DATA" for f in rep.findings),
   "K7：不再标 not_ingested（Δ 法已入库）")
c = copy.deepcopy(BASE)
c["tolerances"] = [{"nominal_mm": 10, "band": "P7", "kind": "hole"}]
rep = validate_compliance(c)
ok(rep.ok, "P7：未入库仍只 warn 不阻断")
kw = [f for f in rep.findings if f.status == WARN and f.rule_id == "GB1800.2-DATA"]
ok(kw and kw[0].data_status == "not_ingested", "P7：warn + data_status=not_ingested")

# ---------- 附加：偏差计算值 ----------
rep = validate_compliance(valid)
texts = [f.message for f in rep.findings if f.rule_id == "GB1800.2-OK"]
ok(any("+0.015" in t for t in texts), "Ø10 H7 报告值 +0.015")
ok(any("-0.009" in t for t in texts), "Ø10 h6 报告值 -0.009")
ok(any("+0.0105" in t for t in texts), "Ø25 JS7 报告值 ±0.0105")

# ---------- 9. 自动回喂闭环 ----------
bad = copy.deepcopy(BASE)
bad["fillets"] = [{"edges": "vertical_corners", "radius": 5.5}]
blocked_comp = validate_compliance(bad).to_dict()
calls = {"n": 0}


def fake_build(norm, **kwargs):
    calls["n"] += 1
    if calls["n"] == 1:
        return {"ok": False, "blocked_by": "compliance", "compliance": blocked_comp,
                "name": norm.get("name"), "saved": None, "dims_mm": (), "dims_ok": False,
                "holes": [], "fillets": [], "features": [], "warnings": [], "elapsed_s": 0}
    return {"ok": True, "name": norm.get("name"), "saved": "x.sldprt",
            "dims_mm": (120, 60, 8), "dims_ok": True, "holes": [], "fillets": ["R5"],
            "features": ["草图1", "凸台-拉伸1"], "warnings": [],
            "compliance": {"ok": True, "summary": {"pass": 3, "warn": 0, "fail": 0},
                           "findings": []}, "elapsed_s": 0.1}


def fake_fixer(instruction, err):
    fixed = copy.deepcopy(instruction)
    fixed["fillets"] = [{"edges": "vertical_corners", "radius": 5}]
    return fixed


report = build_with_retry(bad, max_attempts=3, build_fn=fake_build, fixer=fake_fixer)
ok(report["ok"] and report["attempts"] == 2, "自动回喂：第 2 次修正后成功")
ok(report["fix_history"][0]["stage"] == "check", "回喂记录 stage=check")
ok(report["fix_history"][0]["step"] == "国标校验", "回喂记录 step=国标校验")

print(f"\n阶段 4 验收测试全部通过：{PASS} 项 ✅")
