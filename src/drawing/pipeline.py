# -*- coding: utf-8 -*-
"""阶段 5 出图流水线：零件 sldprt → GB 工程图 slddrw + PDF + 合规报告。"""

from __future__ import annotations

from pathlib import Path

from .annotations import build_callouts
from .compliance import DrawingFacts, ViewFact, validate_drawing
from .dimensions import (add_callout_notes, add_dimension_notes,
                         add_view_dimensions, choose_dim_strategy,
                         count_dimensions, import_model_annotations)
from .session import DrawingSession
from .template import scale_text, template_for
from .titleblock import build_fields, fill_title_block, safe_name
from .manufacturing_annotations import observe_display_values, evaluate_display_values

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# swUserPreferenceToggle_e.swDisplayCosmeticThreads = 41
_SW_DISPLAY_COSMETIC_THREADS = 41


def _set_cosmetic_threads(session, on: bool):
    """临时打开/恢复“显示装饰螺纹线”，返回原值（失败返回 None）。"""
    try:
        old = bool(session.app.GetUserPreferenceToggle(_SW_DISPLAY_COSMETIC_THREADS))
        session.app.SetUserPreferenceToggle(_SW_DISPLAY_COSMETIC_THREADS, bool(on))
        return old
    except Exception:
        return None


def _restore_cosmetic_threads(session, old) -> None:
    if old is None:
        return
    try:
        session.app.SetUserPreferenceToggle(_SW_DISPLAY_COSMETIC_THREADS, bool(old))
    except Exception:
        pass


def _view_facts(session):
    out = []
    for v in session.solid_views():
        try:
            name = v.GetName2()
        except Exception:
            name = ""
        try:
            orient = v.GetOrientationName()
        except Exception:
            orient = ""
        try:
            pos = tuple(v.Position)
        except Exception:
            pos = ()
        try:
            outline = tuple(v.GetOutline())
        except Exception:
            outline = ()
        try:
            cnt = int(v.GetDisplayDimensionCount())
        except Exception:
            cnt = 0
        out.append(ViewFact(name=name, view_type=int(v.Type), orientation=orient,
                            position=pos, outline=outline, dimension_count=cnt))
    return out


def save_drawing_outputs(session, drawing_path, pdf_path, *, display_contract=None, presentation_contract=None):
    """Shared pilot export boundary. Caller owns the native session and guard."""
    integrity = None
    presentation_integrity = None
    if presentation_contract is not None:
        from . import presentation
        presentation_integrity = presentation.evaluate(presentation_contract, presentation.observe(session))
        if not presentation_integrity['ok']:
            return dict(blocked=True, saved_ok=False, saved=None, pdf_ok=False, pdf=None,
                        display_integrity=None, presentation_integrity=presentation_integrity)
    if display_contract is not None:
        integrity = evaluate_display_values(display_contract, observe_display_values(session))
        if not integrity['ok']:
            return dict(blocked=True, saved_ok=False, saved=None, pdf_ok=False, pdf=None,
                        display_integrity=integrity)
    saved_ok, saved = session.save(drawing_path)
    # Strict pilot calls propagate PDF mutation exceptions to the native owner.
    pdf_ok, pdf = (session.save(pdf_path) if display_contract is not None or presentation_contract is not None
                   else session.export_pdf(pdf_path))
    return dict(blocked=False, saved_ok=saved_ok, saved=saved, pdf_ok=pdf_ok, pdf=pdf,
                display_integrity=integrity, presentation_integrity=presentation_integrity)


def draw_from_build_report(report: dict, instr: dict, paper: str = "A4",
                           out_dir=None, visible: bool = True,
                           keep_open: bool | None = None, *, base_session=None,
                           display_contract=None) -> dict:
    if display_contract is not None and base_session is None:
        raise ValueError('GUARDED_BASE_SESSION_REQUIRED_FOR_DISPLAY_GATE')
    if report.get("delivery_status") and not report.get("accepted"):
        raise RuntimeError("零件尚未通過驗收，診斷件不能作為正式工程圖來源")
    part = report.get("saved")
    if not part or not Path(part).is_file():
        raise RuntimeError("零件尚未保存，无法出图")
    part = str(Path(part).resolve())
    name = str(report.get("name") or "AI模型")
    safe = safe_name(name)
    out = Path(out_dir or PROJECT_ROOT / "output").resolve()
    out.mkdir(parents=True, exist_ok=True)
    drw_path = out / f"{safe}.slddrw"
    pdf_path = out / f"{safe}.pdf"

    template, paper_const, pw, ph = template_for(paper)
    session = DrawingSession(visible=visible, base_session=base_session)
    old_cosmetic = None
    try:
        session.new_drawing(template)
        session.open_part(part)
        session.activate_drawing()
        # 装饰螺纹线是全局显示开关；出图期间打开，结束后恢复用户原设置
        old_cosmetic = _set_cosmetic_threads(session, True)
        cosmetic_enabled = old_cosmetic is not None

        # 标题栏 note 在“创建视图前”可枚举；先填字段，再建视图。
        meta = dict(instr.get("drawing") or {})
        meta.setdefault("part_name", name)

        # Wave 2 / B4：标题栏字段同步写入零件自定义属性（BOM/$PRPSHEET 数据源）
        props_written = session.set_part_props({
            "材料": meta.get("material"), "图样代号": meta.get("drawing_no"),
            "图样名称": name, "设计": meta.get("designer"),
            "日期": meta.get("date"), "版本": meta.get("version"),
        })
        num, den = session.scale()
        fields = build_fields(meta, scale_text(num, den))
        tb = fill_title_block(session, fields)

        if not session.create_1st_angle_views(part):
            raise RuntimeError("Create1stAngleViews2 失败（未生成三视图）")

        for v in session.solid_views():
            try:
                v.SetDisplayMode(2)          # 隐藏线可见（swHIDDEN）
            except Exception:
                pass

        profile = (instr.get("base_feature") or {}).get("profile") or {}
        holes = (instr.get("base_feature") or {}).get("holes") or []
        depth = (instr.get("base_feature") or {}).get("depth")
        d_fillets = instr.get("fillets") or []
        d_cuts = instr.get("cuts") or []
        if str(instr.get("version")) == "2.0":
            feats = instr.get("features") or []
            extrudes = [f for f in feats if f.get("op") == "extrude"]
            if extrudes:
                profile = extrudes[0].get("profile") or {}
                depth = max(float(f.get("start_offset", 0)) + float(f.get("depth", 0))
                            for f in extrudes)
            holes = []
            for f in feats:
                if f.get("op") == "hole":
                    htype = f.get("type", "simple")
                    for p in f.get("positions") or []:
                        holes.append({
                            "pos": p,
                            # 螺纹孔标 M6（文字回调），不标底孔 Ø5
                            "diameter_mm": None if htype == "threaded"
                            else f.get("diameter"),
                            "spec": f.get("spec"),
                            "type": htype,
                        })
            d_fillets = [{"radius": f["radius"]} for f in feats if f.get("op") == "fillet"]
            d_cuts = [{"profile": f["profile"]} for f in feats if f.get("op") == "cut"]

        # v1 的孔只写了 spec，补上查表直径，图纸尺寸才能标 Ø
        try:
            from validation.gb_data import clearance_hole_diameter
        except ImportError:
            from src.validation.gb_data import clearance_hole_diameter
        for h in holes:
            if (h.get("diameter_mm") is None and h.get("spec")
                    and h.get("type") != "threaded"):
                h["diameter_mm"] = clearance_hole_diameter(
                    h["spec"], h.get("fit", "medium"))

        dmode = str((instr.get("drawing") or {}).get("mode", "auto")).lower()
        if dmode != "notes":
            import_model_annotations(session)
        dim_count = count_dimensions(session)
        assoc_warns = []
        # 模型没有尺寸可导入时，直接在图纸上点选几何加关联尺寸
        # （思路移植自 SolidworksMCP 的 add_drawing_dimension）
        if dim_count == 0 and dmode != "notes" and profile:
            assoc = add_view_dimensions(session, profile, holes, d_cuts)
            assoc_warns = list(assoc.get("warnings") or [])
            if assoc.get("count"):
                dim_count = count_dimensions(session)

        strategy = choose_dim_strategy(dmode, dim_count)
        dim_notes = {"count": 0, "mode": strategy["mode"], "requested": dmode,
                     "warnings": list(strategy["warnings"]) + assoc_warns}
        if strategy["mode"] == "notes" and profile:
            added = add_dimension_notes(session, profile, holes, depth,
                                        d_fillets, d_cuts)
            dim_notes["count"] = added["count"]
            dim_notes["warnings"] = dim_notes["warnings"] + added["warnings"]

        # Schema v2 工艺标注：沉孔/锥沉孔/螺纹/阵列/倒角/回转/球/拔模/斜面
        callouts = build_callouts(instr)
        callout_res = add_callout_notes(session, callouts)

        num, den = session.scale()
        scale = scale_text(num, den)
        fields["scale"] = scale          # 供合规检查（标题栏比例是链接 note）

        exported = save_drawing_outputs(session, drw_path, pdf_path, display_contract=display_contract)
        display_integrity = exported['display_integrity']
        if exported['blocked']:
            _restore_cosmetic_threads(session, old_cosmetic)
            old_cosmetic = None
            session.close()
            return {"ok": False, "saved": None, "pdf": None,
                    "reason": "DRAWING_DISPLAY_INTEGRITY_FAILED", "display_integrity": display_integrity,
                    "engineering_accepted": False, "manufacturing_accepted": False}
        saved_ok, saved_path = exported['saved_ok'], exported['saved']
        pdf_ok, pdf_path = exported['pdf_ok'], exported['pdf']
        _restore_cosmetic_threads(session, old_cosmetic)
        old_cosmetic = None

        props = session.sheet_props()
        first_angle = bool(props[4]) if len(props) >= 5 else False
        views = _view_facts(session)
        facts = DrawingFacts(
            template_path=str(template), paper=paper.upper(),
            sheet_w_mm=(props[5] * 1000.0) if len(props) >= 6 else 0.0,
            sheet_h_mm=(props[6] * 1000.0) if len(props) >= 7 else 0.0,
            first_angle=first_angle, views=tuple(views), title_fields=fields,
            dimension_count=dim_count, dimension_note_count=dim_notes["count"],
            scale=(num, den), saved=bool(saved_ok), pdf_saved=bool(pdf_ok),
            overlay_fallback=bool(tb.get("overlay")))
        comp = validate_drawing(facts)

        result = {
            "ok": bool(saved_ok and comp.ok),
            "name": name,
            "part": part,
            "saved": saved_path if saved_ok else None,
            "pdf": pdf_path if pdf_ok else None,
            "paper": paper.upper(),
            "scale": scale,
            "views": [{"name": v.name, "type": v.view_type, "orientation": v.orientation}
                      for v in views],
            "dimensions": {"associative": dim_count,
                           "notes": dim_notes["count"],
                           "mode": dim_notes["mode"],
                           "requested": dmode,
                           "warnings": dim_notes["warnings"]},
            "callouts": {"count": callout_res["count"],
                         "items": [c["text"] for c in callouts],
                         "warnings": callout_res["warnings"]},
            "cosmetic_threads_enabled": cosmetic_enabled,
            "step": report.get("step"),
            "title_block": tb,
            "part_props_written": bool(props_written),
            "title_fields": fields,
            "compliance": comp.to_dict(),
            "compliance_ok": comp.ok,
            "display_integrity": display_integrity,
        }
        leave_open = visible if keep_open is None else keep_open
        if not leave_open:
            session.close()
        return result
    except Exception:
        if base_session is not None:
            # The outer native owner retains the guard after an unknown failure.
            raise
        try:
            _restore_cosmetic_threads(session, old_cosmetic)
        except Exception:
            pass
        try:
            if not visible:
                session.close()
        except Exception:
            pass
        raise


def draw_from_part(part_path, instr: dict | None = None, paper: str = "A4",
                   out_dir=None, visible: bool = True) -> dict:
    instr = instr or {}
    report = {"saved": str(part_path), "name": Path(part_path).stem}
    return draw_from_build_report(report, instr, paper=paper, out_dir=out_dir,
                                  visible=visible)
