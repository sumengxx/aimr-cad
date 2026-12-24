# -*- coding: utf-8 -*-
"""工程图 COM 会话：打开零件、新建图纸、收集视图/注释、保存/导出。"""

from __future__ import annotations

import time
from pathlib import Path


def _flatten(x):
    if isinstance(x, (tuple, list)):
        for y in x:
            yield from _flatten(y)
    elif x is not None:
        yield x


class DrawingSession:
    """一次出图任务；复用 SWSession 的 app/cast，但不继承（避免零件语义）。"""

    def __init__(self, visible: bool = False, *, base_session=None):
        from bridge.sw_session import SWSession
        self._base = base_session if base_session is not None else SWSession(visible=visible)
        self.app = self._base.app
        self.model = None
        self.drawing = None
        self.part = None
        from bridge.sw_session import cast
        active=cast(self.app.ActiveDoc, 'IModelDoc2')
        self._original_title=active.GetTitle() if active is not None else None
        self._owned=[]

    # ---------- 文档 ----------
    def new_drawing(self, template):
        from bridge.sw_session import cast
        self.app.NewDocument(str(template), 0, 0, 0)
        self.model = cast(self.app.ActiveDoc, "IModelDoc2")
        self.drawing = cast(self.app.ActiveDoc, "IDrawingDoc")
        self.model.GetTitle()          # 自检
        self._owned.append(self.model)
        return self.drawing

    def open_part(self, part_path, doc_type: int | None = None):
        p = str(Path(part_path).resolve())
        dt = doc_type if doc_type is not None else (2 if p.lower().endswith(".sldasm") else 1)
        existing=self.app.GetOpenDocumentByName(p)
        self.part = existing or self.app.OpenDoc6(p, dt, 0, "", 0, 0)
        if self.part is None:
            raise RuntimeError(f"打开文档失败: {p}")
        if existing is None:
            from bridge.sw_session import cast
            self._owned.append(cast(self.part,'IModelDoc2'))
        return self.part

    def activate_drawing(self):
        title = self.model.GetTitle()
        self.app.ActivateDoc2(title, False, 0)
        time.sleep(0.5)

    def set_part_props(self, props: dict) -> bool:
        """给被引用的零件写自定义属性（标题栏里 $PRPSHEET 链接会读取）。"""
        from bridge.sw_session import cast
        if self.part is None:
            return False
        try:
            pm = cast(self.part, "IModelDoc2")
            for k, v in (props or {}).items():
                if v not in (None, ""):
                    pm.AddCustomInfo3("", str(k), 30, str(v))
            pm.EditRebuild3()
            return True
        except Exception:
            return False

    def sheet(self):
        from bridge.sw_session import cast
        return cast(self.drawing.GetCurrentSheet(), "ISheet")

    # ---------- 视图 / 注释 ----------
    def create_1st_angle_views(self, part_path):
        p = str(Path(part_path).resolve())
        return bool(self.drawing.Create1stAngleViews2(p))

    def views(self):
        from bridge.sw_session import cast
        return [cast(v, "IView") for v in _flatten(self.drawing.GetViews() or [])]

    def solid_views(self):
        out = []
        for v in self.views():
            try:
                if v.Type in (4, 6, 7):       # projected / standard / named
                    out.append(v)
            except Exception:
                continue
        return out

    def sheet_view(self):
        for v in self.views():
            try:
                if v.Type == 1:               # swDrawingSheet
                    return v
            except Exception:
                continue
        return None

    def notes(self):
        from bridge.sw_session import cast
        sv = self.sheet_view()
        if sv is None:
            return []
        out = []
        try:
            raw = _flatten(sv.GetNotes() or [])
        except Exception:
            raw = []
        for note in raw:
            try:
                out.append(cast(note, "INote"))
            except Exception:
                pass
        return out

    def sheet_props(self):
        try:
            return tuple(self.sheet().GetProperties2())
        except Exception:
            return ()

    def scale(self):
        """返回 (num, den)；优先图纸比例。"""
        props = self.sheet_props()
        if len(props) >= 4:
            try:
                return float(props[2]), float(props[3])
            except Exception:
                pass
        return 1.0, 1.0

    # ---------- 保存 ----------
    def save(self, path):
        p = str(Path(path).resolve())
        res = self.model.SaveAs4(p, 0, 1, 0, 0)
        ok = bool(res[0]) if isinstance(res, (tuple,list)) else bool(res)
        ok = ok and Path(p).is_file() and Path(p).stat().st_size>0
        return ok, p

    def export_pdf(self, path):
        import shutil
        import tempfile
        from uuid import uuid4

        target = Path(path).resolve()
        p = str(target)
        diag = []
        was_visible = None
        if self.app is not None:
            try:
                was_visible = bool(self.app.Visible)
                if not was_visible:
                    self.app.Visible = True
                    self.activate_drawing()
                    try:
                        self.model.ViewZoomtofit2()
                    except Exception:
                        pass
                    time.sleep(0.4)
            except Exception:
                was_visible = None

        def _done(candidate: Path) -> bool:
            if candidate.is_file() and candidate.stat().st_size > 0:
                if candidate != target:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(candidate), str(target))
                return target.is_file() and target.stat().st_size > 0
            return False

        try:
            try:
                res = self.model.SaveAs4(p, 0, 1, 0, 0)
                ok = bool(res[0]) if isinstance(res, (tuple, list)) else bool(res)
                if ok and _done(target):
                    return True, p
                diag.append(f"SaveAs4(direct)={res!r}")
            except Exception as exc:
                diag.append(f"SaveAs4(direct)_exc={exc!r}")

            # Fallback: clean non-dot temp path (SolidWorks PDF exporter rejects .aimr_tasks or long paths)
            tmp_pdf = Path(tempfile.gettempdir()) / f"aimr_pdf_{uuid4().hex}.pdf"
            try:
                for label, fn in (
                    ("SaveAs4(tmp)", lambda: self.model.SaveAs4(str(tmp_pdf), 0, 1, 0, 0)),
                    ("SaveAs3(tmp)", lambda: self.model.SaveAs3(str(tmp_pdf), 0, 1)),
                    ("Ext.SaveAs(tmp)", lambda: self.model.Extension.SaveAs(str(tmp_pdf), 0, 1, None, 0, 0)),
                    ("Ext.SaveAs3(tmp)", lambda: self.model.Extension.SaveAs3(str(tmp_pdf), 0, 1, None, None, 0, 0)),
                ):
                    try:
                        r = fn()
                        if _done(tmp_pdf):
                            return True, p
                        diag.append(f"{label}={r!r}")
                    except Exception as exc:
                        diag.append(f"{label}_exc={type(exc).__name__}:{exc}")
                return False, "; ".join(diag)
            finally:
                if tmp_pdf.exists():
                    try:
                        tmp_pdf.unlink()
                    except OSError:
                        pass
        finally:
            if was_visible is False and self.app is not None:
                try:
                    self.app.Visible = False
                except Exception:
                    pass

    def add_text(self, text: str, x: float, y: float, height: float = 0.0035) -> bool:
        try:
            self.drawing.CreateText2(str(text), float(x), float(y), 0.0,
                                     float(height), 0.0)
            return True
        except Exception:
            return False

    def overlay_note(self, text: str, x: float = 0.115, y: float = 0.070) -> bool:
        """在图纸上叠加一段文字（标题栏字段映射失败时的兜底）。"""
        return self.add_text(text, x, y)

    def close(self):
        for document in reversed(self._owned):
            try:self.app.CloseDoc(document.GetTitle())
            except Exception:pass
        self._owned=[]
        if self._original_title:
            try:self.app.ActivateDoc2(self._original_title,False,0)
            except Exception:pass
