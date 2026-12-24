# -*- coding: utf-8 -*-
"""H2 顶面孔诊断：TOP 视角下选面/草图坐标系/切除逐步检查。临时脚本。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge.sw_session import SWSession, cast  # noqa: E402
from core import api_functions as api          # noqa: E402
from core.units import mm_to_m                 # noqa: E402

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
print("基体完成，体积 mm³:", round(api.volume_m3(model) * 1e9, 1))

model.ShowNamedView2("*Top", 5)
model.ViewZoomtofit2()

print("== 选面 (28,0,41) ==")
ok = api.select_face_by_point(model, 0.028, 0.0, 0.041)
print("select:", ok)
selmgr = cast(model.SelectionManager, "ISelectionMgr")
obj = selmgr.GetSelectedObject6(1, -1)
if obj is not None:
    try:
        face = cast(obj, "IFace2")
        print("面积 mm²:", round(face.GetArea() * 1e6, 1))
        fb = [round(v * 1000, 2) for v in face.GetBox()]
        print("face box:", fb)
    except Exception as e:
        print("face info err:", e)

sk = cast(model.SketchManager, "ISketchManager")
sk.InsertSketch(True)
sketch = cast(model.GetActiveSketch2(), "ISketch")
print("sketch:", sketch is not None)
if sketch is not None:
    xf = sketch.ModelToSketchXform
    print("xform:", [round(float(v), 4) for v in (xf or [])])
sk.CreateCircleByRadius(mm_to_m(28), mm_to_m(0), 0.0, mm_to_m(8.75))
try:
    print("segments:", len(list(sketch.GetSketchSegments() or [])))
    # 草图圆的实际模型坐标
    seg = list(sketch.GetSketchSegments() or [])[0]
    curve = cast(seg.GetCurve(), "ICurve")
    cp = [round(float(v) * 1000, 2) for v in curve.CircleParams]
    print("圆参数（模型系）: center=({},{},{}) r={}".format(*cp[:3], cp[6]))
except Exception as e:
    print("圆检查失败:", e)
sk.InsertSketch(True)

fm = cast(model.FeatureManager, "IFeatureManager")
for flip in (False, True):
    feat = fm.FeatureCut3(True, False, flip, 0, 0, mm_to_m(14), 0.002,
                          False, False, False, False, 0.0, 0.0,
                          False, False, False, False,
                          False, False, False,
                          False, True, False, 0, 0.0, False)
    print("flip", flip, "->", feat)
    if feat is not None:
        api.rebuild(model)
        print("体积 mm³:", round(api.volume_m3(model) * 1e9, 1))
        break
s.close_documents_matching("valve2_diag")
