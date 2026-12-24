# -*- coding: utf-8 -*-
"""装配体出图（C3）：第一角视图 + GB 标题栏 + 明细栏（GB/T 10609.2）。

复用 drawing 模块（DrawingSession 已支持 .sldasm 自动按装配体文档打开）。
"""

from __future__ import annotations

from pathlib import Path

from drawing.bomtable import insert_bom
from drawing import assembly_coverage
from bridge.sw_session import cast
from drawing.session import DrawingSession
from drawing.template import scale_text, template_for
from drawing.titleblock import build_fields, fill_title_block, safe_name


def make_drawing(asm_path: str, instr: dict, paper: str = "A3",
                 out_dir=None, visible: bool = False, *, base_session=None,
                 coverage_contract=None) -> dict:
    if base_session is None:
        raise ValueError('GUARDED_ASSEMBLY_BASE_SESSION_REQUIRED')
    name = str(instr.get("name") or Path(asm_path).stem)
    safe = safe_name(name)
    out = Path(out_dir or Path(asm_path).parent).resolve()
    out.mkdir(parents=True, exist_ok=True)

    template, _pc, _pw, _ph = template_for(paper)
    session = DrawingSession(visible=visible, base_session=base_session)
    try:
        session.new_drawing(template)
        session.open_part(str(Path(asm_path).resolve()))     # .sldasm → doc_type=2
        session.activate_drawing()

        meta = dict(instr.get("drawing") or {})
        meta.setdefault("part_name", name)
        props_written = session.set_part_props({
            "材料": meta.get("material"), "图样代号": meta.get("drawing_no"),
            "图样名称": name, "设计": meta.get("designer"),
            "日期": meta.get("date"), "版本": meta.get("version"),
        })

        session.create_1st_angle_views(str(Path(asm_path).resolve()))
        for v in session.solid_views():
            try:
                v.SetDisplayMode(2)          # 隐藏线可见
            except Exception:
                pass

        num, den = session.scale()
        fields = build_fields(meta, scale_text(num, den))
        tb = fill_title_block(session, fields)

        bom = (insert_bom(session, paper, components=instr.get("components") or [], balloons=True)
               if meta.get("bom", True)
               else {"inserted": False, "rows": 0, "reason": "未请求明细栏"})

        coverage_result = None
        if coverage_contract is not None:
            observed = assembly_coverage.observe(session, cast(session.part, 'IModelDoc2'))
            coverage_result = assembly_coverage.evaluate(coverage_contract, observed)
            if not coverage_result['ok']:
                session.close()
                return {"ok": False, "drawing": None, "pdf": None, "bom": bom,
                        "coverage": coverage_result, "reason": "ASSEMBLY_DRAWING_COVERAGE_FAILED",
                        "manufacturing_accepted": False}

        try:
            session.drawing.ActivateView("")
        except Exception:
            pass
        try:
            session.drawing.EditSheet()
        except Exception:
            pass
        session.model.ClearSelection2(True)
        session.activate_drawing()
        session.model.ForceRebuild3(False)

        saved_ok, saved_path = session.save(out / f"{safe}.slddrw")
        pdf_ok, pdf_path = session.export_pdf(out / f"{safe}.pdf")

        session.close()
        return {"ok": bool(saved_ok),
                "slddrw_ok": bool(saved_ok),
                "pdf_ok": bool(pdf_ok),
                "drawing": saved_path if saved_ok else None,
                "pdf": pdf_path if pdf_ok else None,
                "pdf_error": None if pdf_ok else str(pdf_path),
                "paper": paper.upper(), "bom": bom,
                "coverage": coverage_result, "manufacturing_accepted": False,
                "title_fields": fields, "title_block_overlay": bool(tb.get("overlay")),
                "part_props_written": bool(props_written)}
    except Exception:
        # The outer native guard retains the uncertain session. Do not issue
        # further COM calls after an unclassified drawing failure.
        raise
