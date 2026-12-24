# -*- coding: utf-8 -*-
"""阶段 5 探针：打开 GB 图纸模板，打印纸张/标题栏/注释/视图信息。

只读探针：新建一张未命名的工程图，读取信息后关闭，不保存任何文件。

运行（需要 pywin32 的 PYTHONPATH，见 docs/阶段1-2-验收.md）：
    python tools/probe_drawing.py
"""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge.sw_session import SWSession, cast, sw_module  # noqa: E402

GEN = ROOT / "gen_py"
CONST_MARKER = "4687F359-55D0-4CD3-B6CF-2EB42C11F989x0x32x0.py"
TEMPLATE = r"C:\ProgramData\SolidWorks\SOLIDWORKS 2024\templates\gb_a4.drwdot"


def constants():
    if "sw_typelib_constants" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "sw_typelib_constants", GEN / CONST_MARKER)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["sw_typelib_constants"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["sw_typelib_constants"].constants()


def dump_annotation(ann, depth=0):
    pad = "  " * depth
    try:
        typ = ann.GetType()
    except Exception:
        typ = "?"
    try:
        name = ann.GetName()
    except Exception:
        name = ""
    text = ""
    try:
        note = cast(ann, "INote")
        text = note.GetText() or ""
    except Exception:
        pass
    print(f"{pad}annotation type={typ} name={name!r} text={text!r}")


def main() -> int:
    c = constants()
    print("constants ok: swDocDRAWING =", c.swDocDRAWING,
          " A4 =", c.swDwgPaperA4size, " A3 =", c.swDwgPaperA3size)
    print("template exists:", Path(TEMPLATE).is_file(), TEMPLATE)

    sess = SWSession(visible=False)
    try:
        sess.app.NewDocument(TEMPLATE, 0, 0, 0)
        doc = cast(sess.app.ActiveDoc, "IDrawingDoc")
        model = cast(sess.app.ActiveDoc, "IModelDoc2")
        sess.model = model
        print("title:", model.GetTitle(), " type:", model.GetType())

        sheet = cast(doc.GetCurrentSheet(), "ISheet")
        print("sheet name:", sheet.GetName())
        print("sheet format:", sheet.GetSheetFormatName())
        print("sheet template:", sheet.GetTemplateName())
        try:
            props = sheet.GetProperties2()
            print("GetProperties2:", props)
        except Exception as exc:
            print("GetProperties2 failed:", exc)
        try:
            print("SheetFormatVisible:", sheet.SheetFormatVisible)
        except Exception as exc:
            print("SheetFormatVisible failed:", exc)

        tb = None
        try:
            tb = sheet.TitleBlock
        except Exception as exc:
            print("TitleBlock failed:", exc)
        print("TitleBlock:", tb)
        if tb is not None:
            for meth in ("GetNoteCount", "GetNotes", "GetExtent", "GetName"):
                try:
                    print(f"  TitleBlock.{meth}():", getattr(tb, meth)())
                except Exception as exc:
                    print(f"  TitleBlock.{meth} failed:", exc)

        print("views:", doc.GetViewCount())
        def flatten(x):
            if isinstance(x, (tuple, list)):
                for y in x:
                    yield from flatten(y)
            elif x is not None:
                yield x

        raw_views = doc.GetViews()
        print("raw GetViews type:", type(raw_views), "repr:", repr(raw_views)[:300])
        for idx, v in enumerate(flatten(raw_views)):
            print("  raw view", idx, type(v), repr(v)[:120])
            try:
                vv = cast(v, "IView")
                print("    view:", vv.GetName2(), vv.GetOrientationName(), vv.Type,
                      vv.GetOutline())
            except Exception as exc:
                print("    view failed:", exc)
        try:
            sheet_view = cast(list(flatten(doc.GetViews()))[0], "IView")
            print("sheet view GetNotes:", repr(sheet_view.GetNotes())[:800])
            note = sheet_view.GetFirstNote()
            print("sheet view first note:", note)
            notes_data = []
            while note is not None:
                try:
                    note = cast(note, "INote")
                    pos = None
                    try:
                        pos = note.GetExtent()
                    except Exception:
                        try:
                            pos = note.GetAttachPos()
                        except Exception:
                            pass
                    nm = None
                    try:
                        nm = note.GetName()
                    except Exception:
                        pass
                    notes_data.append({"text": note.GetText(), "name": nm,
                                       "extent": pos})
                    print("  note:", repr(note.GetText()), "name:", nm, "extent:", pos)
                except Exception as exc:
                    print("  note failed:", exc)
                try:
                    note = note.GetNext()
                except Exception:
                    break
        except Exception as exc:
            print("sheet view notes failed:", exc)

        if "notes_data" in locals():
            out = ROOT / ".zwork" / "title_notes.json"
            out.write_text(json.dumps(notes_data, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            print("title notes json:", out)

        print("--- export empty drawing to PDF ---")
        try:
            pdf = str(ROOT / ".zwork" / "probe_a4.pdf")
            res = model.SaveAs4(pdf, 0, 1, 0, 0)
            print("SaveAs4(pdf) ->", res, "exists:", Path(pdf).is_file())
        except Exception as exc:
            print("SaveAs4(pdf) failed:", type(exc).__name__, exc)

        print("--- block definitions ---")
        try:
            print("block def count:", doc.GetBlockDefinitionCount())
            for bd in flatten(doc.GetBlockDefinitions() or []):
                bd = cast(bd, "IBlockDefinition")
                try:
                    print("  def:", bd.GetExternalFileName(), "notes:", bd.GetNoteCount())
                except Exception as exc:
                    print("  def meta failed:", exc)
                try:
                    for n in flatten(bd.GetNotes() or []):
                        n = cast(n, "INote")
                        print("    def note:", repr(n.GetText()))
                except Exception as exc:
                    print("    def notes failed:", exc)
                try:
                    sk = bd.GetSketch()
                    if sk is not None:
                        sk = cast(sk, "ISketch")
                        print("    sketch notes:", repr(sk.GetNotes())[:200])
                except Exception as exc:
                    print("    sketch failed:", exc)
        except Exception as exc:
            print("block defs failed:", exc)

        print("--- block instances ---")
        try:
            for bi in flatten(doc.GetBlockInstances() or []):
                bi = cast(bi, "IBlockInstance")
                try:
                    cnt = bi.GetAttributeCount()
                    print("  instance attrs:", cnt)
                    for a in flatten(bi.GetAttributes() or []):
                        print("    attr:", type(a), repr(a)[:200])
                except Exception as exc:
                    print("  instance failed:", exc)
        except Exception as exc:
            print("block instances failed:", exc)

        print("--- annotations in normal mode ---")
        ann = model.GetFirstAnnotation2()
        while ann is not None:
            dump_annotation(ann)
            try:
                ann = ann.GetNext3()
            except Exception:
                break

        print("--- annotations in EditTemplate mode ---")
        try:
            doc.EditTemplate()
            sk = model.GetActiveSketch2()
            print("active sketch in template:", sk)
            if sk is not None:
                sk = cast(sk, "ISketch")
                try:
                    texts = sk.GetSketchTextSegments()
                    print("  text segments:", type(texts), "count:",
                          len(list(flatten(texts or []))))
                    for t in flatten(texts or []):
                        try:
                            t = cast(t, "ISketchText")
                            print("    text:", repr(t.Text), "coords:", t.GetCoordinates())
                        except Exception as exc:
                            print("    text failed:", type(t), exc)
                except Exception as exc:
                    print("  text segments failed:", exc)
                try:
                    segs = list(flatten(sk.GetSketchSegments() or []))
                    print("  segment count:", len(segs))
                except Exception as exc:
                    print("  segments failed:", exc)
            ann = model.GetFirstAnnotation2()
            while ann is not None:
                dump_annotation(ann)
                try:
                    ann = ann.GetNext3()
                except Exception:
                    break
            doc.EditSheet()
        except Exception as exc:
            print("EditTemplate failed:", exc)

        print("--- SetupSheet3 trial ---")
        try:
            ok = doc.SetupSheet3(sheet.GetName(), c.swDwgPaperA4size,
                                 c.swDwgTemplateA4size, 1, 1, True,
                                 TEMPLATE, 0.297, 0.210)
            print("SetupSheet3 ->", ok)
            print("  after:", cast(doc.GetCurrentSheet(), "ISheet").GetProperties2())
        except Exception as exc:
            print("SetupSheet3 failed:", type(exc).__name__, exc)

        print("--- export data ---")
        try:
            print("GetExportFileData(1):", sess.app.GetExportFileData(1))
        except Exception as exc:
            print("GetExportFileData failed:", exc)
    finally:
        try:
            sess.close_current()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
