# -*- coding: utf-8 -*-
"""阶段 5 离线测试：drawing Schema、比例、标题栏映射、图纸合规。
运行: python tests/test_stage5.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.schema import SchemaError, validate_instruction  # noqa: E402
from drawing.compliance import DrawingFacts, ViewFact, validate_drawing  # noqa: E402
from drawing.template import choose_scale, scale_text  # noqa: E402
from drawing.titleblock import (TITLE_FIELD_NOTES, build_fields,  # noqa: E402
                                fill_title_block)

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


BASE = {
    "version": "1.0", "unit": "mm", "name": "测试底板",
    "base_feature": {
        "plane": "front",
        "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
        "holes": [{"spec": "M6", "pos": [15, 15], "fit": "medium"}],
        "feature": "boss_extrude", "depth": 8,
    },
}


# ---------- 1. Schema drawing ----------
n = validate_instruction(BASE)
ok(n["drawing"]["paper"] == "A4", "缺省图幅 A4")
ok(n["drawing"]["designer"] == "AI", "缺省设计 AI")
ok(n["drawing"]["scale"] is None, "缺省比例 auto")

b = dict(BASE)
b["drawing"] = {"paper": "A3", "scale": "1:2", "material": "Q235",
                "drawing_no": "DWG-9", "date": "2026-10-20"}
n = validate_instruction(b)
ok(n["drawing"]["paper"] == "A3" and n["drawing"]["scale"] == "1:2",
   "A3 + 1:2 通过")
ok(n["drawing"]["material"] == "Q235", "材料字段保留")

for bad in ({"paper": "A0"}, {"scale": "1/2"}, {"date": "2026/10/20"}):
    b = dict(BASE); b["drawing"] = bad
    try:
        validate_instruction(b)
        ok(False, f"非法 drawing 应被拒绝: {bad}")
    except SchemaError:
        ok(True, f"非法 drawing 被拒绝: {bad}")

# ---------- 2. 比例 ----------
ok(scale_text(1, 2) == "1:2", "scale_text(1,2)")
num, den = choose_scale((120, 60, 8), "A4")
ok(isinstance(num, (int, float)) and isinstance(den, (int, float)),
   f"底板选到标准比例 {num}:{den}")
num, den = choose_scale((1000, 500, 50), "A4")
ok(den / num >= 2, f"大零件自动缩小 → {num}:{den}")

# ---------- 3. 标题栏映射 ----------
class FakeAnn:
    def __init__(self): self.Visible = True


class FakeNote:
    def __init__(self, name, text=""):
        self.name, self.text = name, text
        self.ann = FakeAnn()

    def GetName(self): return self.name
    def GetText(self): return self.text
    def SetText(self, t): self.text = t
    def GetAnnotation(self): return self.ann


class FakeSession:
    def __init__(self, notes):
        self._notes = notes
        self.overlaid = False

    def notes(self): return self._notes
    def views(self): return []
    def overlay_note(self, text): self.overlaid = True; return True


fields = build_fields({"part_name": "底板A", "drawing_no": "DWG-A",
                       "material": "Q235", "designer": "张三",
                       "date": "2026-10-20"}, "1:2")
ok(fields["part_name"] == "底板A" and fields["drawing_no"] == "DWG-A",
   "build_fields 名称/图号")
ok(fields["scale"] == "1:2" and fields["date"] == "2026-10-20", "build_fields 比例/日期")

notes = [FakeNote(nm) for nm in TITLE_FIELD_NOTES.values()]
notes += [FakeNote("细节项目4", "“图样名称”"), FakeNote("细节项目5", "“图样代号”")]
sess = FakeSession(notes)
tb = fill_title_block(sess, fields)
ok(not tb["overlay"], "A4 标题栏字段全部映射，不触发叠加兜底")
ok(any(n.text == "底板A" for n in notes), "图样名称写入")
ok(any(n.text == "DWG-A" for n in notes), "图样代号写入")
ok(any(n.text == "Q235" for n in notes), "材料写入")
ok(fields["scale"] == "1:2", "比例值供合规检查（模板比例是链接 note，不直接改文字）")

sess2 = FakeSession([FakeNote("无关", "")])
tb2 = fill_title_block(sess2, fields)
ok(tb2["overlay"] and sess2.overlaid, "无法映射时触发叠加兜底")

# ---------- 4. 图纸合规 ----------
def facts(**kw):
    base = dict(template_path=r"C:\...\gb_a4.drwdot", paper="A4",
                sheet_w_mm=297, sheet_h_mm=210, first_angle=True,
                views=(ViewFact("f", 7), ViewFact("t", 4), ViewFact("l", 4)),
                title_fields={"part_name": "P", "drawing_no": "D",
                              "scale": "1:2", "date": "2026-10-20"},
                dimension_count=4, dimension_note_count=0,
                scale=(1, 2), saved=True, pdf_saved=True)
    base.update(kw)
    return DrawingFacts(**base)


r = validate_drawing(facts())
ok(r.ok, "合法图纸 facts → 合规")
ok(validate_drawing(facts(first_angle=False)).failures(), "非第一角 → fail")
ok(validate_drawing(facts(views=(ViewFact("f", 7),))).failures(), "少于 3 视图 → fail")
ok(validate_drawing(facts(title_fields={"part_name": "P"})).failures(),
   "标题栏缺字段 → fail")
ok(validate_drawing(facts(dimension_count=0, dimension_note_count=0)).failures(),
   "无尺寸 → fail")
ok(validate_drawing(facts(dimension_count=0, dimension_note_count=5)).ok,
   "只有文字尺寸 → 不 fail（警告）")
ok(any(f.rule_id == "DWG-DIM-NOTE" for f in
       validate_drawing(facts(dimension_count=0, dimension_note_count=5)).findings),
   "文字尺寸给 DWG-DIM-NOTE 警告")
ok(validate_drawing(facts(saved=False)).failures(), "未保存 → fail")

print(f"\n阶段 5 离线测试全部通过：{PASS} 项 ✅")
