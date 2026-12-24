# -*- coding: utf-8 -*-
"""探针 v4：IModelDoc2 旧式 FeatureCut3(16参)/FeatureCut5(19参)（临时诊断脚本）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.bridge.sw_session import SWSession  # noqa: E402
from src.core import api_functions as api  # noqa: E402

s = SWSession(visible=True)
s.close_stray_untitled()
m = s.new_part()
ext = s.cast(m.Extension, "IModelDocExtension")


def volume_m3():
    try:
        mp = s.cast(ext.CreateMassProperty(), "IMassProperty")
        try:
            mp.UseSystemUnits = True
        except Exception:
            pass
        return float(mp.Volume)
    except Exception:
        return None


def last_sketch_name():
    name = None
    feat = s.cast(m.FirstFeature(), "IFeature")
    while feat is not None:
        try:
            if feat.GetTypeName2() == "ProfileFeature":
                name = feat.Name
        except Exception:
            pass
        feat = s.cast(feat.GetNextFeature(), "IFeature")
    return name


api.clear_selection(s, m)
api.select_plane(s, m, "front")
api.sketch_begin(s, m)
api.sketch_rect(s, m, 0, 0, 120, 60)
api.sketch_end(s, m)
api.boss_extrude(s, m, 8)

v0 = volume_m3()
print(f"初始体积: {v0} m³")

positions = [(15, 15), (30, 15), (45, 15), (60, 15), (75, 15), (90, 15)]
cases = [
    ("doc2.Cut3@16 T1=1 flip=F", "cut3", 1, False, 0.0),
    ("doc2.Cut3@16 T1=1 flip=T", "cut3", 1, True, 0.0),
    ("doc2.Cut5@19 T1=9 flip=F", "cut5", 9, False, 0.0),
    ("doc2.Cut5@19 T1=1 flip=F", "cut5", 1, False, 0.0),
    ("doc2.Cut5@19 T1=1 flip=T", "cut5", 1, True, 0.0),
    ("doc2.Cut3@16 T1=0 b20 flip=T", "cut3", 0, True, 20.0),
]
for i, (label, kind, t1, flip, depth_mm) in enumerate(cases):
    x, y = positions[i]
    api.clear_selection(s, m)
    api.select_plane(s, m, "front")
    api.sketch_begin(s, m)
    api.sketch_circle(s, m, x, y, 6.6)
    api.sketch_end(s, m)
    name = last_sketch_name()
    ok = ext.SelectByID2(name, "SKETCH", 0, 0, 0, False, 0, None, 0)
    d1 = depth_mm / 1000.0
    try:
        if kind == "cut3":
            args = [True, flip, False, t1, 0, d1, 0.0,
                    False, False, False, False, 0.0, 0.0,
                    False, False, 0]
            feat = m.FeatureCut3(*args)
        else:
            args = [True, flip, False, t1, 0, d1, 0.0,
                    False, False, False, False, 0.0, 0.0,
                    False, False, False, False, 0, False]
            feat = m.FeatureCut5(*args)
    except Exception as exc:
        feat = f"EXC:{exc}"
    api.rebuild(s, m)
    v1 = volume_m3()
    delta = None if (v0 is None or v1 is None) else round((v0 - v1) * 1e9, 2)
    print(f"{label} | 草图={name} 重选={ok} | 结果={feat} | 累计去料={delta}mm³")

print("末尾特征:", [n for n, _ in s.feature_list(m)][-12:])
s.close_stray_untitled()
