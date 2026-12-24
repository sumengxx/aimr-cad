# -*- coding: utf-8 -*-
"""探针 v5：隔离实验——草图状态 / 对照拉伸 / 组装标志位变体（临时诊断脚本）。"""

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

# --- 实验0：草图模式状态 + 圆绘制 ---
api.clear_selection(s, m)
api.select_plane(s, m, "front")
api.sketch_begin(s, m)
try:
    act = m.SketchManager.ActiveSketch
    print("实验0: 草图模式中 ActiveSketch =", "None" if act is None else type(act).__name__)
except Exception as exc:
    print("实验0: ActiveSketch 读取异常:", exc)
ret = api.sketch_circle(s, m, 15, 15, 6.6)
try:
    n = len(ret) if ret else 0
except Exception:
    n = "?"
print(f"实验0: CreateCircleByRadius 返回元素数 = {n}")
api.sketch_end(s, m)
name0 = last_sketch_name()
ok0 = ext.SelectByID2(name0, "SKETCH", 0, 0, 0, False, 0, None, 0)
fm = s.cast(m.FeatureManager, "IFeatureManager")

# --- 实验1：对照——用 FeatureExtrusion2 把圆拉伸成凸台（验证选择/几何链路） ---
feat = fm.FeatureExtrusion2(True, False, False, 0, 0, 0.004, 0.0,
                            False, False, False, False, 0.0, 0.0,
                            False, False, False, False, True, True, True, 0, 0.0, False)
api.rebuild(s, m)
v1 = volume_m3()
d1 = None if (v0 is None or v1 is None) else round((v1 - v0) * 1e9, 2)
print(f"实验1: 圆→凸台4mm feat={'OK' if feat else 'None'} 增料={d1}mm³（理论≈137）")

# --- 实验2：FeatureCut3 组装标志位 False ---
api.clear_selection(s, m)
api.select_plane(s, m, "front")
api.sketch_begin(s, m)
api.sketch_circle(s, m, 30, 15, 6.6)
api.sketch_end(s, m)
name2 = last_sketch_name()
ext.SelectByID2(name2, "SKETCH", 0, 0, 0, False, 0, None, 0)
args = [True, False, False, 9, 0, 0.0, 0.0,
        False, False, False, False, 0.0, 0.0,
        False, False, False, False, False,
        True, True, False, False, False,
        0, 0.0, False]
feat2 = fm.FeatureCut3(*args)
api.rebuild(s, m)
v2 = volume_m3()
d2 = None if (v1 is None or v2 is None) else round((v1 - v2) * 1e9, 2)
print(f"实验2: cut3 组装标志F T1=9 feat={'OK' if feat2 else 'None'} 去料={d2}mm³")

# --- 实验3：UseFeatScope=False + 盲切 b20 flip=T ---
api.clear_selection(s, m)
api.select_plane(s, m, "front")
api.sketch_begin(s, m)
api.sketch_circle(s, m, 45, 15, 6.6)
api.sketch_end(s, m)
name3 = last_sketch_name()
ext.SelectByID2(name3, "SKETCH", 0, 0, 0, False, 0, None, 0)
args = [True, True, False, 0, 0, 0.02, 0.0,
        False, False, False, False, 0.0, 0.0,
        False, False, False, False, False,
        False, True, False, False, False,
        0, 0.0, False]
feat3 = fm.FeatureCut3(*args)
api.rebuild(s, m)
v3 = volume_m3()
d3 = None if (v2 is None or v3 is None) else round((v2 - v3) * 1e9, 2)
print(f"实验3: cut3 UseFeatScope=F 盲切20 flip=T feat={'OK' if feat3 else 'None'} 去料={d3}mm³")

# --- 实验4：IModelDoc2.FeatureCut5 flip=F T1=1 ---
api.clear_selection(s, m)
api.select_plane(s, m, "front")
api.sketch_begin(s, m)
api.sketch_circle(s, m, 60, 15, 6.6)
api.sketch_end(s, m)
name4 = last_sketch_name()
ext.SelectByID2(name4, "SKETCH", 0, 0, 0, False, 0, None, 0)
try:
    feat4 = m.FeatureCut5(True, False, False, 1, 0, 0.0, 0.0,
                          False, False, False, False, 0.0, 0.0,
                          False, False, False, False, 0, False)
except Exception as exc:
    feat4 = f"EXC:{exc}"
api.rebuild(s, m)
v4 = volume_m3()
d4 = None if (v3 is None or v4 is None) else round((v3 - v4) * 1e9, 2)
print(f"实验4: doc2.Cut5@19 T1=1 flip=F feat={'OK' if feat4 else 'None'} 去料={d4}mm³")

print("末尾特征:", [n for n, _ in s.feature_list(m)][-12:])
s.close_stray_untitled()
