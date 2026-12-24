# -*- coding: utf-8 -*-
"""InsertSketch 失效诊断：视角因素 / toggle 因素。临时脚本。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge.sw_session import SWSession, cast  # noqa: E402
from core import api_functions as api          # noqa: E402

s = SWSession(visible=True)
s.close_documents_matching("valve2_diag")
model = s.new_part()

api.revolve_profile_at(model, "front",
                       {"type": "polygon", "points": [[14, 0], [65, 0], [65, 14], [50, 14],
                                                      [50, 16.5], [48, 16.5], [14, 25]]},
                       (4, 0), (58, 0), 360, False)
api.revolve_profile_at(model, "front",
                       {"type": "polygon", "points": [[0, 0], [10, 0], [10, 19], [0, 19]]},
                       (-10, 0), (20, 0), 360, True)
api.extrude_profile_at(model, "front",
                       {"type": "circle", "cx": 28, "cy": 0, "r": 18.5}, 9, 10, True)
api.extrude_profile_at(model, "front",
                       {"type": "circle", "cx": 28, "cy": 0, "r": 18.5}, 6, 19, True,
                       36.87)
api.extrude_profile_at(model, "front",
                       {"type": "circle", "cx": 28, "cy": 0, "r": 14}, 16, 25, True)
api.rebuild(model)

sk = cast(model.SketchManager, "ISketchManager")


def try_sketch(tag):
    ok_sel = api.select_face_by_point(model, 0.028, 0.0, 0.041)
    sk.InsertSketch(True)
    sketch = cast(model.GetActiveSketch2(), "ISketch")
    print(f"[{tag}] select={ok_sel} sketch={sketch is not None}")
    if sketch is not None:
        sk.InsertSketch(True)          # 关闭，恢复现场
    return sketch is not None


print("iso 视角下:")
model.ShowNamedView2("*Isometric", 7)
model.ViewZoomtofit2()
print("  第一次:", try_sketch("iso-1"))
print("  第二次:", try_sketch("iso-2"))

print("top 视角下:")
model.ShowNamedView2("*Top", 5)
model.ViewZoomtofit2()
print("  第一次:", try_sketch("top-1"))
print("  第二次:", try_sketch("top-2"))

print("top 视角下双 InsertSketch:")
ok_sel = api.select_face_by_point(model, 0.028, 0.0, 0.041)
sk.InsertSketch(True)
sketch = cast(model.GetActiveSketch2(), "ISketch")
print("  第一次后 sketch:", sketch is not None)
if sketch is None:
    sk.InsertSketch(True)
    sketch = cast(model.GetActiveSketch2(), "ISketch")
    print("  第二次后 sketch:", sketch is not None)
if sketch is not None:
    sk.InsertSketch(True)
s.close_documents_matching("valve2_diag")
