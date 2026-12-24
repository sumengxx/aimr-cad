# -*- coding: utf-8 -*-
"""GB 标题栏字段填写。

SolidWorks 自带 gb_a4.drwdot 的标题栏由普通 note 组成（不是 TitleBlock 对象），
每个 note 有稳定的名称 `细节项目NNN`。探针已确认 A4 模板的字段对应关系；
A3 模板如名称不同，会退化为“叠加说明”并只给 WARN。
"""

from __future__ import annotations

import datetime
import re
from pathlib import Path

# 字段 -> gb_a4.drwdot 里的 note 名称（2026-10-20 探针确认）
TITLE_FIELD_NOTES = {
    "part_name": "细节项目221",
    "drawing_no": "细节项目222",
    "material": "细节项目230",
    "designer": "细节项目229",
    "supervisor": "细节项目238",
    "checker": "细节项目236",
    "standardizer": "细节项目232",
    "process": "细节项目233",
    "auditor": "细节项目234",
    "approver": "细节项目235",
    "date": "细节项目251",
    "version": "细节项目223",
    "sheet_no": "细节项目253",
}

REQUIRED_FIELDS = ("part_name", "drawing_no", "scale", "date")


def safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", str(name or "model")) or "model"


def build_fields(meta: dict, scale: str, today: str | None = None) -> dict:
    """meta 来自 Schema 的 drawing 对象 + 零件名。"""
    meta = dict(meta or {})
    date = meta.get("date") or today or datetime.date.today().isoformat()
    name = meta.get("part_name") or meta.get("name") or "AI模型"
    fields = {
        "part_name": name,
        "drawing_no": meta.get("drawing_no") or f"DWG-{safe_name(name)}",
        "material": meta.get("material") or "",
        "scale": scale,
        "date": date,
        "designer": meta.get("designer") or "AI",
        "checker": meta.get("checker") or "",
        "approver": meta.get("approver") or "",
        "standardizer": meta.get("standardizer") or "",
        "process": meta.get("process") or "",
        "supervisor": meta.get("supervisor") or "",
        "version": meta.get("version") or "A",
        "sheet_no": meta.get("sheet_no") or "1/1",
    }
    return fields


def fill_title_block(session, fields: dict) -> dict:
    """按 note 名称填字段。返回 filled/missing/overlay。"""
    name_to_field = {v: k for k, v in TITLE_FIELD_NOTES.items()}
    filled, missing = [], []
    notes = session.notes()
    for note in notes:
        try:
            nm = note.GetName()
        except Exception:
            continue
        field = name_to_field.get(nm)
        if not field:
            continue
        value = fields.get(field, "")
        # 可选字段留空时保持模板原样（例如“材质 <未指定>”）
        if value == "" and field not in ("part_name", "drawing_no", "date"):
            continue
        try:
            note.SetText(str(value))
            filled.append(field)
        except Exception:
            missing.append(field)
    for field in TITLE_FIELD_NOTES:
        if field not in filled and field not in missing:
            missing.append(field)

    # 模板左上角还有两处 "图样名称"/"图样代号" 占位 note（名称不在映射表里），
    # 按文本兜底填掉，避免图上留下引号占位符。
    for note in notes:
        try:
            text = str(note.GetText() or "")
        except Exception:
            continue
        if "图样名称" in text or "图样代号" in text:
            # 这是模板里的占位 note（链接未解析，显示为 “图样名称”）。隐藏它，
            # 右侧真正的名称/代号单元格已由第一轮填好。
            try:
                note.GetAnnotation().Visible = False
            except Exception:
                pass

    overlay = False
    # 少于 2 个关键字段映射成功 → 用一段叠加说明兜底
    if sum(1 for f in ("part_name", "drawing_no", "material") if f in filled) < 2:
        overlay = session.overlay_note(
            f"图样名称: {fields.get('part_name', '')}\n"
            f"图样代号: {fields.get('drawing_no', '')}\n"
            f"材料: {fields.get('material', '')}　比例: {fields.get('scale', '')}\n"
            f"设计: {fields.get('designer', '')}　日期: {fields.get('date', '')}")
    return {"filled": filled, "missing": missing, "overlay": overlay}
