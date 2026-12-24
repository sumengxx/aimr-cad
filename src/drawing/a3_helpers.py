# -*- coding: utf-8 -*-
"""Localized A3 drawing, axial section view, native BOM, and reopen verification helpers (Challenges 01, 03–05)."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Sequence

LOCALIZED_STANDARD_VIEWS: dict[str, tuple[str, ...]] = {
    "*Front": ("*Front", "*前视"),
    "*Back": ("*Back", "*后视"),
    "*Right": ("*Right", "*右视"),
    "*Left": ("*Left", "*左视"),
    "*Top": ("*Top", "*上视"),
    "*Bottom": ("*Bottom", "*下视"),
    "*Isometric": ("*Isometric", "*等轴测", "*等轴测视图"),
}


def resolve_localized_view_name(available_names: Iterable[str], canonical_orientation: str) -> str:
    """Resolve a canonical SolidWorks view orientation (e.g. '*Front') against localized view names."""
    avail = tuple(available_names)
    candidates = LOCALIZED_STANDARD_VIEWS.get(canonical_orientation, (canonical_orientation,))
    matches = [name for name in avail if name in candidates]
    if not matches:
        raise RuntimeError(f"Localized view {canonical_orientation!r} unavailable in {avail}")
    if len(matches) > 1:
        raise RuntimeError(f"Ambiguous localized view matches for {canonical_orientation!r}: {matches}")
    return matches[0]


def create_standard_view(drawing_session, model_path: Path | str, canonical_orientation: str, at_m: Sequence[float], scale: float):
    """Insert a scaled standard model view using localized view name resolution."""
    from bridge.sw_session import cast

    avail = tuple(drawing_session.part.GetModelViewNames() or ())
    view_name = resolve_localized_view_name(avail, canonical_orientation)
    v = cast(
        drawing_session.drawing.CreateDrawViewFromModelView3(
            str(Path(model_path).resolve()), view_name, float(at_m[0]), float(at_m[1]), 0.0
        ),
        "IView",
    )
    if v is None:
        raise RuntimeError(f"CreateDrawViewFromModelView3 failed: {view_name}")
    v.UseSheetScale = False
    v.ScaleDecimal = float(scale)
    return v


def create_axial_section_view(
    drawing_session,
    parent_view,
    at_m: Sequence[float],
    half_height_m: float,
    *,
    label: str = "A",
) -> str:
    """Create a vertical centerline section view (e.g. A-A) with auto-hatching and detached placement."""
    import pythoncom
    from win32com.client import VARIANT
    from bridge.sw_session import cast

    drawing_session.model.ClearSelection2(True)
    if not drawing_session.drawing.ActivateView(parent_view.GetName2()):
        raise RuntimeError("Section parent view activation failed")
    sm = cast(drawing_session.model.SketchManager, "ISketchManager")
    line = cast(sm.CreateLine(0.0, -float(half_height_m), 0.0, 0.0, float(half_height_m), 0.0), "ISketchSegment")
    drawing_session.model.ClearSelection2(True)
    if line is None or not line.Select4(False, None):
        raise RuntimeError("Section cut line selection failed")
    v = cast(
        drawing_session.drawing.CreateSectionViewAt5(
            float(at_m[0]), float(at_m[1]), 0.0, label, 0, pythoncom.Empty, 0.0
        ),
        "IView",
    )
    if v is None:
        raise RuntimeError(f"CreateSectionViewAt5 failed for section {label}")
    v.RemoveAlignment()
    v.Position = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(at_m[0]), float(at_m[1])])
    dr = cast(v.GetSection(), "IDrSection")
    if dr is not None:
        dr.SetAutoHatch(True)
    return str(v.GetName2())


def insert_native_bom(
    view_obj,
    *,
    at_m: Sequence[float] = (0.175, 0.268),
    bom_type: int = 2,
    expected_rows: int | None = None,
) -> dict:
    """Insert a native SolidWorks BOM table anchored on `view_obj` (`bom_type`: 1=TopLevel, 2=PartsOnly, 3=Indented)."""
    from bridge.sw_session import cast
    from drawing.bomtable import find_bom_template

    tpl = find_bom_template()
    if tpl is None:
        raise RuntimeError("Native BOM template not found")
    tbl_ann = cast(
        view_obj.InsertBomTable4(
            False, float(at_m[0]), float(at_m[1]), 1, int(bom_type),
            str(view_obj.ReferencedConfiguration), str(tpl), False, 0, False,
        ),
        "IBomTableAnnotation",
    )
    if tbl_ann is None:
        raise RuntimeError("InsertBomTable4 failed")
    tbl = cast(tbl_ann, "ITableAnnotation")
    rows = int(tbl.RowCount)
    if expected_rows is not None and rows != expected_rows:
        raise RuntimeError(f"BOM row count mismatch: got {rows}, expected {expected_rows}")
    feat = cast(cast(tbl_ann.BomFeature, "IBomFeature").GetFeature(), "IFeature")
    return {"rows": rows, "bom_type": int(bom_type), "feature": str(feat.Name) if feat else ""}


def verify_drawing_reopen(base_session, drw_path: Path | str, *, min_views: int = 2) -> dict:
    """Reopen a saved `.SLDDRW` read-only and verify view count."""
    from bridge.sw_session import cast
    from drawing.session import DrawingSession

    target = Path(drw_path).resolve()
    s = DrawingSession(visible=False, base_session=base_session)
    try:
        raw = s.app.OpenDoc6(str(target), 3, 3, "", 0, 0)
        s.model = cast(raw, "IModelDoc2")
        s.drawing = cast(raw, "IDrawingDoc")
        if s.model is None or not s.model.IsOpenedReadOnly():
            raise RuntimeError(f"Drawing read-only reopen failed: {target.name}")
        views = [str(v.GetName2()) for v in s.views()]
        if len(views) < min_views:
            raise RuntimeError(f"Reopened drawing has too few views ({len(views)} < {min_views}): {target.name}")
        return {"ok": True, "file": target.name, "view_count": len(views), "views": views}
    finally:
        for raw_doc in list(base_session.app.GetDocuments() or ()):
            d = cast(raw_doc, "IModelDoc2")
            if d is not None:
                base_session.app.CloseDoc(d.GetTitle())
