# -*- coding: utf-8 -*-
"""Phase B 实机几何验收：沉孔 / 螺纹底孔 / 拔模 / 倒角 / 侧面孔。

每个用例新建零件 → 建模 → 读体积 → 与手算比较。
用法: python tools/verify_phase_b.py
"""

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge.sw_session import SWSession            # noqa: E402
from core import builder                            # noqa: E402
from core.schema import validate_instruction        # noqa: E402

RESULTS = []


def rect(x, y, w, h):
    return {"type": "rect", "x": x, "y": y, "w": w, "h": h}


def run(name, features, expected_mm3, tol_mm3=1.0):
    instr = {"version": "2.0", "unit": "mm", "name": name, "features": features}
    norm = validate_instruction(instr)
    session = SWSession(visible=False)
    try:
        report = builder._build_v2(norm, session=session,
                                   out_dir=ROOT / "output" / "_verify")
        vol = report.get("_volume_m3")
    finally:
        session.close()
    actual = vol * 1e9 if vol is not None else None
    if actual is None:
        print(f"❌ {name}: 读不到体积")
        RESULTS.append(False)
        return
    diff = actual - expected_mm3
    ok = abs(diff) <= tol_mm3
    RESULTS.append(ok)
    print(f"{'✅' if ok else '❌'} {name}: 实测 {actual:,.1f} mm³ / "
          f"手算 {expected_mm3:,.1f} mm³（差 {diff:+.1f}）")


def main():
    # 1) 120×60×10 板 + Ø32×3 沉孔 + Ø13 通孔
    removed_cb = (math.pi * 6.5 ** 2 * 10
                  + math.pi * (16 ** 2 - 6.5 ** 2) * 3)
    run("沉孔 Ø32x3 / Ø13", [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": rect(0, 0, 120, 60), "depth": 10, "merge": False},
        {"id": "H1", "op": "hole", "on": "F1.top", "type": "counterbore",
         "diameter": 13, "cb_diameter": 32, "cb_depth": 3,
         "positions": [[60, 30]], "through": True},
    ], 120 * 60 * 10 - removed_cb, tol_mm3=1.0)

    # 2) M6 螺纹孔（底孔 Ø5）
    run("M6 螺纹底孔 Ø5", [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": rect(0, 0, 120, 60), "depth": 10, "merge": False},
        {"id": "H2", "op": "hole", "on": "F1.top", "type": "threaded",
         "spec": "M6", "positions": [[20, 20]], "through": True},
    ], 120 * 60 * 10 - math.pi * 2.5 ** 2 * 10, tol_mm3=1.0)

    # 3) 100×60×20 拔模 2°（圆台体积）
    a0, a1 = 100 * 60, (100 - 2 * 20 * math.tan(math.radians(2))) * \
        (60 - 2 * 20 * math.tan(math.radians(2)))
    run("拔模 2°", [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": rect(0, 0, 100, 60), "depth": 20,
         "draft_angle": 2, "merge": False},
    ], 20 / 3 * (a0 + a1 + math.sqrt(a0 * a1)), tol_mm3=1.0)

    # 4) 120×60×10 板顶面 C1 倒角（周长 360，三角截面 0.5，角部有重叠）
    run("顶面 C1 倒角", [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": rect(0, 0, 120, 60), "depth": 10, "merge": False},
        {"id": "C1", "op": "chamfer", "target": "F1.top_edges",
         "distance": 1, "angle": 45},
    ], 120 * 60 * 10 - 360 * 0.5, tol_mm3=3.0)

    # 5) 60×40×10 板右侧面 Ø5 通孔（u=y=20, v=z=5）
    run("右侧面 Ø5 通孔", [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": rect(0, 0, 60, 40), "depth": 10, "merge": False},
        {"id": "H3", "op": "hole", "on": "F1.right", "diameter": 5,
         "positions": [[20, 5]], "through": True},
    ], 60 * 40 * 10 - math.pi * 2.5 ** 2 * 60, tol_mm3=1.0)

    # 6) 面引用矩形盲切（F1.top 上挖 20×20×3 的槽）
    run("面引用矩形盲切", [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": rect(0, 0, 60, 40), "depth": 10, "merge": False},
        {"id": "C1", "op": "cut", "on": "F1.top",
         "profile": rect(10, 10, 20, 20), "through": False, "depth": 3},
    ], 60 * 40 * 10 - 20 * 20 * 3, tol_mm3=1.0)

    # 7) 盲沉孔：Ø20×3 沉孔 + Ø10 内孔深 4（总深 7，从 z=10 往下）
    removed_blind = math.pi * 10 ** 2 * 3 + math.pi * 5 ** 2 * 4
    run("盲沉孔 Ø20x3 / Ø10深4", [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": rect(0, 0, 120, 60), "depth": 10, "merge": False},
        {"id": "H1", "op": "hole", "on": "F1.top", "type": "counterbore",
         "diameter": 10, "cb_diameter": 20, "cb_depth": 3,
         "positions": [[60, 30]], "through": False, "depth": 7},
    ], 120 * 60 * 10 - removed_blind, tol_mm3=1.0)

    # 8) 圆柱顶面圆弧倒角 C1（半径 10 的凸台）
    run("圆柱顶面 C1 倒角", [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": rect(0, 0, 60, 40), "depth": 10, "merge": False},
        {"id": "F2", "op": "extrude", "on": "F1.top",
         "profile": {"type": "circle", "cx": 30, "cy": 20, "r": 10},
         "depth": 5, "merge": True},
        {"id": "C1", "op": "chamfer", "target": "F2.top_edges",
         "distance": 1, "angle": 45},
    ], 60 * 40 * 10 + math.pi * 10 ** 2 * 5 - math.pi * 1 ** 2 * (10 - 1 / 3),
        tol_mm3=0.5)

    # 9) 59° 斜面（泵体斜壁）：多边形轮廓直接表达，不需要 loft/斜向拉伸
    h = 20 * math.tan(math.radians(59))
    poly = [[0, 0], [100, 0], [100, 20], [80, 20 + h], [0, 20 + h]]
    area = 0.0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        area += x1 * y2 - x2 * y1
    run("59° 斜面轮廓", [
        {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
         "profile": {"type": "polygon", "points": poly},
         "depth": 10, "merge": False},
    ], abs(area) / 2.0 * 10, tol_mm3=1.0)

    print(f"\nPhase B 几何验收：{sum(RESULTS)}/{len(RESULTS)} 通过")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
