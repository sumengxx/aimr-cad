# -*- coding: utf-8 -*-
"""Phase C 实机几何验收：球 / 整周回转 / 部分回转 / 锥体。

每个用例新建零件 → 建模 → 读体积 → 与手算比较。
用法: python tools/verify_phase_c.py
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


def run(name, features, expected_mm3, tol_mm3=1.0):
    instr = {"version": "2.0", "unit": "mm", "name": name, "features": features}
    norm = validate_instruction(instr)
    session = SWSession(visible=False)
    try:
        report = builder._build_v2(norm, session=session,
                                   out_dir=ROOT / "output" / "_verify_c")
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
    # 1) 球 SØ7
    r = 3.5
    run("球 Ø7", [
        {"id": "S1", "op": "sphere", "plane": "front",
         "center": [0, 0], "diameter": 7, "merge": False},
    ], 4 / 3 * math.pi * r ** 3, tol_mm3=0.5)

    # 2) 轴套：rect 0..20 × 10..30 绕 X 轴整周
    tube = {"id": "R1", "op": "revolve", "plane": "front",
            "profile": {"type": "rect", "x": 0, "y": 10, "w": 20, "h": 20},
            "axis": "x", "angle": 360, "merge": False}
    run("轴套 360°", [tube], math.pi * (30 ** 2 - 10 ** 2) * 20, tol_mm3=1.0)

    # 3) 同轴套 180°
    run("轴套 180°", [dict(tube, id="R2", angle=180)],
        math.pi * (30 ** 2 - 10 ** 2) * 20 / 2, tol_mm3=1.0)

    # 4) 锥体：三角形 (0,0)(20,0)(0,10) 绕 X 轴
    run("锥体 360°", [
        {"id": "R3", "op": "revolve", "plane": "front",
         "profile": {"type": "polygon", "points": [[0, 0], [20, 0], [0, 10]]},
         "axis": "x", "angle": 360, "merge": False},
    ], math.pi * 10 ** 2 * 20 / 3, tol_mm3=1.0)

    # 5) 斜向拉伸 30°：20×10 矩形、深 5 → 体积与倾角无关
    run("斜向拉伸 30°", [
        {"id": "T1", "op": "extrude", "plane": "front",
         "tilt_axis": "x", "tilt_angle": 30,
         "profile": {"type": "rect", "x": 10, "y": 5, "w": 20, "h": 10},
         "depth": 5, "merge": False},
    ], 20 * 10 * 5, tol_mm3=0.5)

    print(f"\nPhase C 几何验收：{sum(RESULTS)}/{len(RESULTS)} 通过")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
