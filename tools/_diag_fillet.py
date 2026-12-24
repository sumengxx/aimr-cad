# -*- coding: utf-8 -*-
"""FeatureFillet 参数组合格式诊断 v2。临时脚本。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge.sw_session import SWSession, cast  # noqa: E402
from core import api_functions as api          # noqa: E402
from core.builder import _edges_on_profile_at_z  # noqa: E402
from core.units import mm_to_m                 # noqa: E402

s = SWSession(visible=True)
s.close_documents_matching("valve2_diag")
model = s.new_part()

api.revolve_profile_at(model, "front",
                       {"type": "polygon", "points": [[14, 0], [65, 0], [65, 14], [50, 14],
                                                      [50, 16.5], [48, 16.5], [14, 25]]},
                       (4, 0), (58, 0), 360, False)
api.extrude_profile_at(model, "front",
                       {"type": "circle", "cx": 28, "cy": 0, "r": 18.5}, 9, 10, True)
api.extrude_profile_at(model, "front",
                       {"type": "circle", "cx": 28, "cy": 0, "r": 14}, 16, 25, True)
api.rebuild(model)

edges = _edges_on_profile_at_z(api.find_edges_at_z(model, 25.0),
                               {"type": "circle", "cx": 28, "cy": 0, "r": 14})
print("候选边数:", len(edges))


def reselect():
    api.clear_selection(model)
    for i, e in enumerate(edges):
        if not cast(e, "IEntity").Select4(i > 0, None):
            print("Select4 失败")
            return False
    return True


fm_typed = cast(model.FeatureManager, "IFeatureManager")
fm_dyn = model.FeatureManager          # 动态分发

from win32com.client import VARIANT    # noqa: E402
import pythoncom                       # noqa: E402


def var_array(vals):
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, list(vals))


attempts = [
    ("动态 F-7 元组", lambda: fm_dyn.FeatureFillet(
        0, 0.0025, 0, 0, (0.0025,) * len(edges), (), ())),
    ("动态 F3-14 元组", lambda: fm_dyn.FeatureFillet3(
        0, 0.0025, 0.0025, 0, 0, 0, 0, (), (), (), (), (), (), ())),
    ("typed VARIANT", lambda: fm_typed.FeatureFillet(
        0, var_array([0.0025]), 0, 0, var_array([0.0025] * len(edges)),
        var_array([]), var_array([]))),
    ("typed F3 VARIANT", lambda: fm_typed.FeatureFillet3(
        0, 0.0025, 0.0025, 0, 0, 0, 0,
        var_array([0.0025] * len(edges)), var_array([]), var_array([]),
        var_array([]), var_array([]), var_array([]), var_array([]))),
]
for tag, fn in attempts:
    if not reselect():
        break
    try:
        feat = fn()
        print(tag, "->", feat)
        if feat is not None:
            api.rebuild(model)
            print("体积 mm³:", round(api.volume_m3(model) * 1e9, 1))
            break
    except Exception as e:
        print(tag, "异常:", type(e).__name__, str(e)[:120])
s.close_documents_matching("valve2_diag")
