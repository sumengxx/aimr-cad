# -*- coding: utf-8 -*-
"""装配体工程图 BOM / 明细栏（GB/T 10609.2）。

模板：SolidWorks 自带 .sldbomtbt（优先 bom-standard）；
插入：IView.InsertBomTable4（工程图视图关联的原生 BOM）；
BomType=1（PartsOnly，自装配演示足够）；位置锚定标题栏上方（按幅面）。
"""

from __future__ import annotations

import os
from pathlib import Path

from bridge.sw_session import cast, SW_TLB_SLDWORKS

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 明细栏锚点（图纸坐标，米）：GB/T 10609.2 要求紧邻标题栏上方/左侧
_ANCHOR = {"A3": (0.245, 0.062), "A4": (0.118, 0.062)}
BOM_TYPE_PARTS_ONLY = 1      # swBomType_PartsOnly（swconst 实测）


def find_bom_template(roots=None) -> str | None:
    if roots is not None:
        candidates = [p for root in roots for p in Path(root).rglob('*.sldbomtbt')]
        ordered = sorted(candidates, key=lambda p: (p.stem != 'bom-standard', str(p).casefold()))
        return str(ordered[0]) if ordered else None
    roots = [Path(os.environ.get("ProgramData", r"C:\ProgramData"))]
    appdata = os.environ.get("APPDATA")
    if appdata:
        roots.append(Path(appdata))
    search = [Path(SW_TLB_SLDWORKS).parent / 'lang']
    for root in roots:
        for base in (root / "SolidWorks", root / "SOLIDWORKS"):
            if not base.is_dir():
                continue
            search.append(base)
    return find_bom_template(search)


def _text_bom(session, components, paper: str) -> dict:
    """文字明细栏降级：按 GB/T 10609.2 列序（序号/代号/名称/数量/材料）绘制文本。"""
    cols = [("序号", 0.012), ("代号", 0.032), ("名称", 0.042), ("数量", 0.012), ("材料", 0.018)]
    x0, y0 = _ANCHOR.get(paper.upper(), _ANCHOR["A4"])
    rh = 0.007
    n = 0
    try:
        rows = [(f"{i + 1}", Path(c.get("path", "")).stem[:18], c.get("role", "")[:10], "1",
                 str(c.get("material", "") or "")[:8])
                for i, c in enumerate(components or [])]
        for ri, row in enumerate([tuple(h for h, _ in cols)] + rows):
            cx = x0
            for ci, val in enumerate(row):
                if session.add_text(str(val), cx + 0.001, y0 - ri * rh - rh + 0.0015):
                    n += 1
                cx += cols[ci][1] if ci < len(cols) else 0.02
    except Exception as exc:                     # noqa: BLE001
        return {"inserted": False, "rows": 0, "mode": "text",
                "reason": f"文字明细栏失败: {type(exc).__name__}: {exc}"[:120]}
    return {"inserted": n > 0, "rows": len(rows) + 1 if rows else 1, "cols": len(cols),
            "mode": "text", "text_items": n,
            "reason": "未找到 .sldbomtbt 模板，已按 GB/T 10609.2 列序文字降级（无表格线）"}


def insert_bom(session, paper: str = "A3", components: list | None = None, *, balloons=False) -> dict:
    """在装配图上插入明细栏；模板缺失时文字降级。返回事实 dict（纯数据）。"""
    tpl = find_bom_template()
    if not tpl:
        return _text_bom(session, components, paper)
    x, y = _ANCHOR.get(paper.upper(), _ANCHOR["A4"])
    views = [v for v in session.views() if v.Type != 1 and str(v.GetReferencedModelName()).lower().endswith('.sldasm')]
    if not views:
        raise RuntimeError('ASSEMBLY_DRAWING_VIEW_REQUIRED_FOR_BOM')
    view = views[0]
    try:
        table = cast(view.InsertBomTable4(False, x, y, 1, BOM_TYPE_PARTS_ONLY,
                    str(view.ReferencedConfiguration), str(tpl), False, 0, False), 'IBomTableAnnotation')
    except Exception:
        # The mutation state is unknown after a COM exception; no further writes.
        raise
    if table is None:
        out = _text_bom(session, components, paper)
        out['reason'] = 'InsertBomTable4返回空；文字降级没有原生BOM关联'
        return out

    generic = cast(table, 'ITableAnnotation')
    rows = cols = -1
    for attr in ("RowCount", "GetRowCount"):
        try:
            rows = int(getattr(generic, attr))
            break
        except Exception:
            continue
    for attr in ("ColumnCount", "GetColumnCount"):
        try:
            cols = int(getattr(generic, attr))
            break
        except Exception:
            continue
    headers = []
    for c in range(max(cols, 0)):
        try:
            headers.append(str(generic.GetColumnTitle(c))[:40])
        except Exception:
            headers.append("?")
    feature = cast(cast(table.BomFeature, 'IBomFeature').GetFeature(), 'IFeature')
    balloon_count = 0
    if balloons:
        view.SetKeepLinkedToBOM(True, str(feature.Name))
        if not view.GetKeepLinkedToBOM() or str(view.GetKeepLinkedToBOMName()) != str(feature.Name):
            raise RuntimeError('BALLOON_TABLE_LINK_NOT_RETAINED')
        session.model.ClearSelection2(True)
        if not session.model.Extension.SelectByID2(str(view.GetName2()), 'DRAWINGVIEW', 0., 0., 0., False, 0, None, 0):
            raise RuntimeError('BALLOON_DRAWING_VIEW_SELECTION_FAILED')
        options = cast(session.drawing.CreateAutoBalloonOptions(), 'IAutoBalloonOptions')
        options.Style = 1  # swBS_Circular; values bound to local SW2024 constants.
        options.Size = 5   # swBF_5Chars
        options.UpperTextContent = 1  # swBalloonTextItemNumber
        options.IgnoreMultiple = True
        options.LeaderAttachmentToFaces = True
        notes = session.drawing.AutoBalloon5(options)
        balloon_count = len(list(notes or ()))
        session.model.ClearSelection2(True)
    return {"inserted": True, "mode": "native", "rows": rows, "cols": cols, "headers": headers,
            "template": str(tpl), "view": str(view.GetName2()), "feature": str(feature.Name),
            "balloons_inserted": balloon_count}
