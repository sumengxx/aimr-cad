# -*- coding: utf-8 -*-
"""边拾取探针：验证原点角 (0,0) 在不同 z 高度的可选择性（SW 依赖，手动运行）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bridge.sw_session import SWSession, cast
from bridge.legacy import api_functions as api
from core.units import mm2m

s = SWSession(visible=True)
model = s.new_part()

api.select_plane(model, "front")
api.begin_sketch(model)
api.sketch_rectangle(model, 0, 0, 120, 60)
api.end_sketch(model)
api.boss_extrude(model, 8)
print("base ok")


def sel_count():
    try:
        mgr = cast(model.SelectionManager, "ISelectionMgr")
        return mgr.GetSelectedObjectCount2(-1)
    except Exception as exc:
        return f"n/a({exc})"


ext = api.extension(model)
print("--- 原点角 (0,0) 不同 z 高度（Append=False，单选） ---")
for z in (4.0, 6.0, 2.0, 1.0, 7.0, 5.0):
    ok = ext.SelectByID2("", "EDGE", mm2m(0), mm2m(0), mm2m(z), False, 0, None, 0)
    print(f"z={z}: ok={ok} count={sel_count()}")

print("--- 对照：其他三角（z=4） ---")
for (x, y) in ((120, 0), (120, 60), (0, 60)):
    ok = ext.SelectByID2("", "EDGE", mm2m(x), mm2m(y), mm2m(4), False, 0, None, 0)
    print(f"({x},{y},4): ok={ok} count={sel_count()}")

print("--- 原点角先垫选平面再选边 ---")
names = api.list_plane_names(model)
ext.SelectByID2(names[0], "PLANE", 0, 0, 0, False, 0, None, 0)
print("垫选平面 count:", sel_count())
ok = ext.SelectByID2("", "EDGE", mm2m(0), mm2m(0), mm2m(4), True, 0, None, 0)
print("垫选后选边 ok=", ok, "count=", sel_count())
