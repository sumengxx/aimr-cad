# -*- coding: utf-8 -*-
"""验证 HoleWizard5（ht=5, std=0）在 SW2024 上到底切了什么。

用法: python tools/probe_hole_wizard2.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge.sw_session import SWSession, cast          # noqa: E402
from core import api_functions as api                 # noqa: E402
from core.units import mm_to_m                        # noqa: E402


def run(size, hole_type=5, std=0, fastener=0, end_type=1, dia=6.6):
    session = SWSession(visible=False)
    try:
        model = session.new_part()
        api.extrude_profile_at(model, "front",
                               {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
                               10, 0, False)
        api.rebuild(model)
        v0 = api.volume_m3(model)
        api.select_face_by_point(model, mm_to_m(60), mm_to_m(30), mm_to_m(10))
        fm = cast(model.FeatureManager, "IFeatureManager")
        feat = fm.HoleWizard5(
            hole_type, std, fastener, size, end_type,
            mm_to_m(dia), 0.0, 0.0,
            0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
            0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
            "", False, True, True, False, False, False)
        api.rebuild(model)
        v1 = api.volume_m3(model)
        removed = (v0 - v1) * 1e9 if (v0 and v1) else None
        print(f"size={size} ht={hole_type} std={std} fast={fastener} "
              f"end={end_type} dia={dia}: feat={'OK' if feat else 'None'} "
              f"removed={removed:.1f}mm³" if removed is not None else "removed=None")
        print("   tree:", api.feature_tree(model)[-3:])
        return feat
    finally:
        session.close()


def main():
    # 120*60*10 板上一个 Ø6.6 通孔应去掉 π*3.3²*10 ≈ 342 mm³
    for size in ("M6", "M8", "Ø6.6", "6.6"):
        run(size)
    for ht in (0, 1, 2, 3, 4, 5, 6):
        run("M6", hole_type=ht)


if __name__ == "__main__":
    main()
