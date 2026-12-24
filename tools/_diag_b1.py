# -*- coding: utf-8 -*-
"""B1 侧平面切除诊断：逐步检查选面/草图/变换/切除。临时脚本。"""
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
api.rebuild(model)

print("== 1) 选面 (65,0,11) ==")
ok_sel = api.select_face_by_point(model, 0.065, 0.0, 0.011)
print("select_face_by_point:", ok_sel)
selmgr = cast(model.SelectionManager, "ISelectionMgr")
obj = selmgr.GetSelectedObject6(1, -1)
if obj is not None:
    try:
        face = cast(obj, "IFace2")
        print("选中面面积 mm²:", round(face.GetArea() * 1e6, 1))
        srf = cast(face.GetSurface(), "ISurface")
        print("面类型:", [n for n, c in (("plane", srf.IsPlane()), ("cyl", srf.IsCylinder()),
                                         ("cone", srf.IsCone())) if c])
    except Exception as e:
        print("面信息读取失败:", e)

print("== 2) 草图 ==")
sk = cast(model.SketchManager, "ISketchManager")
sk.InsertSketch(True)
sketch = cast(model.GetActiveSketch2(), "ISketch")
print("active sketch:", sketch is not None)
xform = None
if sketch is not None:
    try:
        xform = sketch.ModelToSketchXform
        print("xform:", [round(float(v), 4) for v in (xform or [])] if xform else None)
    except Exception as e:
        print("xform 读取失败:", e)

print("== 3) 圆 (65,0,0) Ø21 ==")
sx, sy, _sz = api._sketch_pt(xform, (0.065, 0.0, 0.0))
print("sketch 坐标 mm:", round(sx * 1000, 3), round(sy * 1000, 3))
sk.CreateCircleByRadius(sx, sy, 0.0, mm_to_m(10.5))
try:
    segs = sketch.GetSketchSegments()
    print("segments:", len(list(segs or [])))
except Exception as e:
    print("segments 读取失败:", e)
sk.InsertSketch(True)

print("== 4) FeatureCut3 ==")
fm = cast(model.FeatureManager, "IFeatureManager")
for flip in (False, True):
    feat = fm.FeatureCut3(True, False, flip, 0, 0, mm_to_m(57), 0.002,
                          False, False, False, False, 0.0, 0.0,
                          False, False, False, False,
                          False, False, False,
                          False, True, False, 0, 0.0, False)
    print("flip", flip, "->", feat)
    if feat is not None:
        api.rebuild(model)
        print("体积 mm³:", round(api.volume_m3(model) * 1e9, 1))
        break
print("== 5) 贯穿切对照 ==")
if feat is None:
    # 选中面重选再试贯穿
    api.select_face_by_point(model, 0.065, 0.0, 0.011)
    sk.InsertSketch(True)
    sk.CreateCircleByRadius(sx, sy, 0.0, mm_to_m(10.5))
    sk.InsertSketch(True)
    for flip in (False, True):
        feat = fm.FeatureCut3(True, False, flip, 1, 0, 0.0, 0.002,
                              False, False, False, False, 0.0, 0.0,
                              False, False, False, False,
                              False, False, False,
                              False, True, False, 0, 0.0, False)
        print("贯穿 flip", flip, "->", feat)
        if feat is not None:
            api.rebuild(model)
            print("体积 mm³:", round(api.volume_m3(model) * 1e9, 1))
            break
s.close_documents_matching("valve2_diag")
