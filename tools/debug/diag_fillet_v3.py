# -*- coding: utf-8 -*-
"""圆角几何式选择诊断 v3：遍历实体边筛选竖直边 → Select4 → FeatureFillet。

python tests/diag_fillet_v3.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bridge.sw_session import SWSession, cast
from bridge.legacy import api_functions as api
from core.units import mm2m, box_dims_mm

s = SWSession(visible=True)
model = s.new_part()

api.select_plane(model, "front")
api.begin_sketch(model)
api.sketch_rectangle(model, 0, 0, 120, 60)
api.end_sketch(model)
api.boss_extrude(model, 8)
print("base ok")

part = cast(model, "IPartDoc")
bodies = part.GetBodies2(0, False)
print("bodies:", bodies)
body = cast(bodies[0], "IBody2")
edges = body.GetEdges()
edges = edges if edges else ()
print("edge count:", len(edges))

verticals = []
line_count = 0
for e in edges:
    edge = cast(e, "IEdge")
    curve = cast(edge.GetCurve(), "ICurve")
    if not curve.IsLine():
        continue
    line_count += 1
    p1 = cast(edge.GetStartVertex(), "IVertex").GetPoint()
    p2 = cast(edge.GetEndVertex(), "IVertex").GetPoint()
    dx = abs(p1[0] - p2[0])
    dy = abs(p1[1] - p2[1])
    dz = abs(p1[2] - p2[2])
    if dx < 1e-6 and dy < 1e-6 and dz > 1e-6:
        verticals.append((edge, p1, p2))
print("line edges:", line_count, "vertical edges:", len(verticals))
for e, p1, p2 in verticals:
    print(f"  vertical @ ({p1[0]:.4f},{p1[1]:.4f}) z {p1[2]:.4f}~{p2[2]:.4f}")

if len(verticals) != 4:
    print("❌ 竖直边数量异常，停止")
    sys.exit(1)

model.ClearSelection2(True)
for i, (e, _, _) in enumerate(verticals):
    ok = cast(e, "IEntity").Select4(i > 0, None)
    print(f"Select4 #{i}: {ok}")
    if not ok:
        print("❌ 选择失败")
        sys.exit(1)

rm = mm2m(5.0)
feat = api.feature_manager(model).FeatureFillet(0, rm, 0, 0, (rm,) * 4, (), ())
print("FeatureFillet:", feat)
api.rebuild(model)
print("tree tail:", api.feature_tree(model)[-3:])
print("bbox mm:", api.bbox_mm(model))
print("saved:", s.save_as(model, str(Path("output/diag_fillet_v3.sldprt").resolve())))
