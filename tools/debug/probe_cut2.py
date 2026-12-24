# -*- coding: utf-8 -*-
"""FeatureCut3/4 探针 v2：检查选中对象类型 + 显式重选草图（临时诊断脚本）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.bridge.sw_session import SWSession  # noqa: E402
from src.core import api_functions as api  # noqa: E402

s = SWSession(visible=True)
s.close_stray_untitled()
m = s.new_part()

api.clear_selection(s, m)
api.select_plane(s, m, "front")
api.sketch_begin(s, m)
api.sketch_rect(s, m, 0, 0, 120, 60)
api.sketch_end(s, m)
api.boss_extrude(s, m, 8)

ext = s.cast(m.Extension, "IModelDocExtension")
selmgr = s.cast(m.SelectionManager, "ISelectionMgr")


def volume_m3():
    try:
        mp = s.cast(ext.CreateMassProperty(), "IMassProperty")
        try:
            mp.UseSystemUnits = True
        except Exception:
            pass
        return float(mp.Volume)
    except Exception as exc:
        print("    体积读取失败:", exc)
        return None


def make_circle_sketch(x, y):
    api.clear_selection(s, m)
    api.select_plane(s, m, "front")
    api.sketch_begin(s, m)
    api.sketch_circle(s, m, x, y, 6.6)
    name = None
    try:
        act = s.cast(m.SketchManager.ActiveSketch, "ISketch")
        if act is not None:
            name = act.Name
    except Exception:
        pass
    api.sketch_end(s, m)
    return name


def sel_info():
    try:
        cnt = selmgr.GetSelectedObjectCount2(-1)
        types = []
        for i in range(1, cnt + 1):
            try:
                types.append(selmgr.GetSelectedObjectType3(i, -1))
            except Exception:
                types.append("?")
        return cnt, types
    except Exception as exc:
        return "ERR", [str(exc)]


def cut3(t1, flip, depth_mm=0.0, extra=0):
    fm = s.cast(m.FeatureManager, "IFeatureManager")
    args = [True, flip, False, t1, 0, depth_mm / 1000.0, 0.0,
            False, False, False, False, 0.0, 0.0,
            False, False, False, False, False,
            True, True, True, True, False,
            0, 0.0, False]
    args = args + [False] * extra
    try:
        return fm.FeatureCut3(*args)
    except Exception as exc:
        return f"EXC:{exc}"


def cut4(t1, flip, depth_mm=0.0, extra=0):
    fm = s.cast(m.FeatureManager, "IFeatureManager")
    args = [True, flip, False, t1, 0, depth_mm / 1000.0, 0.0,
            False, False, False, False, 0.0, 0.0,
            False, False, False, False, False,
            True, True, True, True, False,
            0, 0.0, False]
    args = args + [False] * extra
    try:
        return fm.FeatureCut4(*args)
    except Exception as exc:
        return f"EXC:{exc}"


v0 = volume_m3()
positions = [(15, 15), (30, 15), (45, 15), (60, 15), (75, 15), (90, 15)]
cases = [
    ("cut3 T1=9 显式选草图", lambda n: cut3(9, False)),
    ("cut3 T1=1 显式选草图", lambda n: cut3(1, False)),
    ("cut3 T1=1 flip=T 显式选", lambda n: cut3(1, True)),
    ("cut4@26 T1=9 显式选", lambda n: cut4(9, False)),
    ("cut4@27 T1=9 显式选", lambda n: cut4(9, False, extra=1)),
    ("cut3 T1=0 b20 flip=T 显式选", lambda n: cut3(0, True, 20.0)),
]
for i, (label, fn) in enumerate(cases):
    x, y = positions[i]
    name = make_circle_sketch(x, y)
    ok = ext.SelectByID2(name, "SKETCH", 0, 0, 0, False, 0, None, 0)
    cnt, types = sel_info()
    feat = fn(name)
    api.rebuild(s, m)
    v1 = volume_m3()
    delta = None if (v0 is None or v1 is None) else round((v0 - v1) * 1e9, 2)
    print(f"{label} | 草图名={name} 重选={ok} | 选中={cnt}{types} | feat={feat} | 去料={delta}mm³")

print("末尾特征:", [n for n, _ in s.feature_list(m)][-12:])
s.close_stray_untitled()
