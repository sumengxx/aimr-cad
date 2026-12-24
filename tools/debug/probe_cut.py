# -*- coding: utf-8 -*-
"""FeatureCut3 参数矩阵探针（临时诊断脚本，定位后可删）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.bridge.sw_session import SWSession  # noqa: E402
from src.core import api_functions as api  # noqa: E402

s = SWSession(visible=True)
s.close_stray_untitled()
m = s.new_part()

# 底板 120×60×8
api.clear_selection(s, m)
api.select_plane(s, m, "front")
api.sketch_begin(s, m)
api.sketch_rect(s, m, 0, 0, 120, 60)
api.sketch_end(s, m)
api.boss_extrude(s, m, 8)


def volume_m3():
    try:
        ext = s.cast(m.Extension, "IModelDocExtension")
        mp = s.cast(ext.CreateMassProperty(), "IMassProperty")
        try:
            mp.UseSystemUnits = True
        except Exception:
            pass
        return float(mp.Volume)
    except Exception as exc:
        print("    体积读取失败:", exc)
        return None


v0 = volume_m3()
print(f"初始体积: {v0} m³（期望 120×60×8mm³ = 5.76e-5）")

selmgr = s.cast(m.SelectionManager, "ISelectionMgr")
variants = [
    ("T1=9 both flip=F", 9, False, 0.0),
    ("T1=9 both flip=T", 9, True, 0.0),
    ("T1=1 all  flip=F", 1, False, 0.0),
    ("T1=1 all  flip=T", 1, True, 0.0),
    ("T1=0 b20  flip=T", 0, True, 20.0),
    ("T1=0 b20  flip=F", 0, False, 20.0),
]
positions = [(15, 15), (30, 15), (45, 15), (60, 15), (75, 15), (90, 15)]
for i, (label, t1, flip, depth_mm) in enumerate(variants):
    x, y = positions[i]
    api.clear_selection(s, m)
    api.select_plane(s, m, "front")
    api.sketch_begin(s, m)
    api.sketch_circle(s, m, x, y, 6.6)
    api.sketch_end(s, m)
    try:
        cnt = selmgr.GetSelectedObjectCount2(-1)
    except Exception:
        cnt = "?"
    fm = s.cast(m.FeatureManager, "IFeatureManager")
    args = [True, flip, False, t1, 0, depth_mm / 1000.0, 0.0,
            False, False, False, False, 0.0, 0.0,
            False, False, False, False, False,
            True, True, True, True, False,
            0, 0.0, False]
    try:
        feat = fm.FeatureCut3(*args)
    except Exception as exc:
        feat = f"EXC:{exc}"
    api.rebuild(s, m)
    v1 = volume_m3()
    delta_mm3 = None if (v0 is None or v1 is None) else round((v0 - v1) * 1e9, 2)
    print(f"{label} | 调用时选中对象={cnt} | feat={feat} | 去料={delta_mm3}mm³（单孔理论≈274）")

print("末尾特征:", [n for n, _ in s.feature_list(m)][-10:])
s.close_stray_untitled()
