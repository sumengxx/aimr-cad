# -*- coding: utf-8 -*-
"""工程图合规检查（纯函数，不 import COM）。"""

from __future__ import annotations

from dataclasses import dataclass, field

try:
    from validation.report import FAIL, PASS, WARN, ComplianceReport, Finding
except ImportError:
    from src.validation.report import FAIL, PASS, WARN, ComplianceReport, Finding

CLAUSE_PAPER = "GB/T 14689-2008"
CLAUSE_VIEW = "GB/T 4458.1-2002"
CLAUSE_TB = "GB/T 10609.1-2008"
CLAUSE_DIM = "GB/T 4458.4-2003"

PAPER_SIZES = {"A4": (297.0, 210.0), "A3": (420.0, 297.0)}
REQUIRED_FIELDS = ("part_name", "drawing_no", "scale", "date")


@dataclass(frozen=True)
class ViewFact:
    name: str
    view_type: int
    orientation: str = ""
    position: tuple = ()
    outline: tuple = ()
    dimension_count: int = 0


@dataclass(frozen=True)
class DrawingFacts:
    template_path: str = ""
    paper: str = "A4"
    sheet_w_mm: float = 0.0
    sheet_h_mm: float = 0.0
    first_angle: bool = False
    views: tuple = ()
    title_fields: dict = field(default_factory=dict)
    dimension_count: int = 0
    dimension_note_count: int = 0
    scale: tuple = (1.0, 1.0)
    saved: bool = False
    pdf_saved: bool = False
    overlay_fallback: bool = False


def _solid_views(facts):
    return [v for v in facts.views if v.view_type in (4, 6, 7)]


def validate_drawing(facts: DrawingFacts) -> ComplianceReport:
    out: list[Finding] = []
    tpl = str(facts.template_path or "")
    if not tpl.lower().endswith(".drwdot"):
        out.append(Finding("DWG-TPL-01", FAIL, CLAUSE_PAPER,
                           "未使用 .drwdot 图纸模板", path="template",
                           actual=tpl or None))
    elif "gb" not in tpl.lower():
        out.append(Finding("DWG-TPL-02", WARN, CLAUSE_PAPER,
                           "模板不是 GB 模板", path="template", actual=tpl))

    size = PAPER_SIZES.get(str(facts.paper).upper())
    if size is None:
        out.append(Finding("DWG-PAPER-01", FAIL, CLAUSE_PAPER,
                           f"不支持的图幅 {facts.paper!r}", path="paper"))
    else:
        dw = abs(float(facts.sheet_w_mm) - size[0])
        dh = abs(float(facts.sheet_h_mm) - size[1])
        if dw > 1.0 or dh > 1.0:
            out.append(Finding("DWG-PAPER-01", FAIL, CLAUSE_PAPER,
                               f"纸面 {facts.sheet_w_mm:.0f}×{facts.sheet_h_mm:.0f} mm "
                               f"与 {facts.paper} 不符", path="paper",
                               expected=f"{size[0]:.0f}×{size[1]:.0f}"))

    if not facts.first_angle:
        out.append(Finding("DWG-PROJ-01", FAIL, CLAUSE_VIEW,
                           "图纸未采用第一角投影", path="sheet"))

    views = _solid_views(facts)
    if len(views) < 3:
        out.append(Finding("DWG-VIEW-01", FAIL, CLAUSE_VIEW,
                           f"只有 {len(views)} 个视图，三视图至少 3 个",
                           path="views", expected=">=3", actual=len(views)))

    missing = [f for f in REQUIRED_FIELDS
               if not str(facts.title_fields.get(f, "")).strip()]
    if missing:
        out.append(Finding("DWG-TB-02", FAIL, CLAUSE_TB,
                           f"标题栏缺少字段: {', '.join(missing)}", path="title_block",
                           actual=missing))
    if facts.overlay_fallback:
        out.append(Finding("DWG-TB-03", WARN, CLAUSE_TB,
                           "标题栏字段未能全部映射，已用叠加文字兜底",
                           path="title_block"))

    if facts.dimension_count == 0 and facts.dimension_note_count == 0:
        out.append(Finding("DWG-DIM-01", FAIL, CLAUSE_DIM,
                           "图纸没有任何尺寸标注", path="dimensions"))
    elif facts.dimension_count == 0:
        out.append(Finding("DWG-DIM-NOTE", WARN, CLAUSE_DIM,
                           f"没有关联尺寸，已用 {facts.dimension_note_count} 条文字尺寸"
                           "（需人工转为关联尺寸）", path="dimensions",
                           actual=f"notes={facts.dimension_note_count}"))

    if not facts.saved:
        out.append(Finding("DWG-FILE-01", FAIL, "", "工程图未保存", path="saved"))
    if not facts.pdf_saved:
        out.append(Finding("DWG-PDF-01", WARN, "", "PDF 未导出", path="pdf"))

    if not any(f.status == FAIL for f in out):
        out.append(Finding("DWG-OK", PASS, "", "工程图检查通过"))
    return ComplianceReport(out)
