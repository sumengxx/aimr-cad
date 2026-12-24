# -*- coding: utf-8 -*-
"""圆角 API 诊断：找出本机能用的调用组合（SW 依赖，手动运行）。

python tests/diag_fillet.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bridge.sw_session import SWSession, cast
from bridge.legacy import api_functions as api
from core.units import mm2m

s = SWSession(visible=True)
model = s.new_part()

# ---- 基础底板 120×60×8 ----
api.select_plane(model, "front")
api.begin_sketch(model)
api.sketch_rectangle(model, 0, 0, 120, 60)
api.end_sketch(model)
api.boss_extrude(model, 8)
print("base ok, tree:", len(api.feature_tree(model)))


def sel_count():
    try:
        mgr = cast(model.SelectionManager, "ISelectionMgr")
        return mgr.GetSelectedObjectCount2(-1)
    except Exception as exc:
        return f"n/a({exc})"


def select_corners():
    z = 4.0  # 板厚一半，竖直边中点
    pts = [(0, 0, z), (120, 0, z), (120, 60, z), (0, 60, z)]
    ext = api.extension(model)
    oks = []
    for i, (x, y, zz) in enumerate(pts):
        oks.append(ext.SelectByID2("", "EDGE", mm2m(x), mm2m(y), mm2m(zz), i > 0, 0, None, 0))
    return oks


r = 5.0
rm = mm2m(r)
variants = [
    ("fm.FeatureFillet Radii=(rm,)",       lambda: api.feature_manager(model).FeatureFillet(0, rm, 0, 0, (rm,), (), ())),
    ("fm.FeatureFillet Radii=(rm,)*4",     lambda: api.feature_manager(model).FeatureFillet(0, rm, 0, 0, (rm,) * 4, (), ())),
    ("fm.FeatureFillet Options=1 Radii*4", lambda: api.feature_manager(model).FeatureFillet(1, rm, 0, 0, (rm,) * 4, (), ())),
    ("model.FeatureFillet4 13p",           lambda: model.FeatureFillet4(rm, False, True, 0, 0, 0, 0, (), False, False, 0, 0, ())),
    ("model.FeatureFillet5 7p",            lambda: model.FeatureFillet5(0, rm, 0, 0, (rm,) * 4, (), ())),
    ("model.FeatureFillet legacy F",       lambda: model.FeatureFillet(rm, False, 0, 0, 0)),
    ("model.FeatureFillet legacy T",       lambda: model.FeatureFillet(rm, True, 0, 0, 0)),
]

oks = select_corners()
print("edge select results:", oks, "selection count:", sel_count())

for name, fn in variants:
    select_corners()  # 每次重建选择
    n0 = len(api.feature_tree(model))
    try:
        res = fn()
    except Exception as exc:
        print(f"[{name}] EXC: {exc}")
        continue
    api.rebuild(model)
    n1 = len(api.feature_tree(model))
    print(f"[{name}] res={res!r} tree {n0}->{n1}")
    if n1 > n0:
        print("✅ SUCCESS:", name)
        print("tail:", api.feature_tree(model)[-2:])
        break
else:
    print("❌ ALL VARIANTS FAILED")
