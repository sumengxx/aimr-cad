# -*- coding: utf-8 -*-
"""探针：枚举本机 HoleWizard 标准表，并尝试 HoleWizard5 建一个沉孔。

只读枚举 + 新建临时零件，不改项目产物。
用法: python tools/probe_hole_wizard.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge.sw_session import SWSession, cast          # noqa: E402
from core import api_functions as api                 # noqa: E402
from core.units import mm_to_m                        # noqa: E402


def main():
    session = SWSession(visible=False)
    app = session.app
    try:
        print("== GetHoleStandardsData ==")
        for ht in range(0, 10):
            try:
                data = app.GetHoleStandardsData(ht)
            except Exception as exc:
                print(f"hole_type={ht}: EXC {type(exc).__name__}: {exc}")
                continue
            if data is None:
                print(f"hole_type={ht}: None")
                continue
            for label, call in (
                ("()", lambda d=data: d.GetHoleStandards()),
                ("([],[])", lambda d=data: d.GetHoleStandards([], [])),
                ("fastenerTypes", lambda d=data: d.GetFastenerTypes()),
                ("fastenerTableTypes", lambda d=data: d.GetFastenerTableTypes()),
            ):
                try:
                    print(f"hole_type={ht} {label}: {call()}")
                except Exception as exc:
                    print(f"hole_type={ht} {label}: EXC {exc}")

        model = session.new_part()
        api.extrude_profile_at(model, "front",
                               {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
                               10, 0, False)
        api.rebuild(model)

        print("\n== HoleWizard5 attempts (counterbore) ==")
        info = api.refmod.resolve_face(
            {"target": "base", "kind": "top"},
            {"base": api.refmod.feature_state(
                {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60}, 0, 10)})
        hit = False
        for ht in range(0, 7):
            for std in range(0, 14):
                if hit:
                    break
                model.ClearSelection2(True)
                p = info["point"]
                api.select_face_by_point(model, mm_to_m(p[0]), mm_to_m(p[1]),
                                         mm_to_m(p[2]))
                fm = cast(model.FeatureManager, "IFeatureManager")
                try:
                    feat = fm.HoleWizard5(
                        ht, std, 0, "M6", 1,
                        mm_to_m(6.6), 0.0, 0.0,
                        0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
                        0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
                        "", False, True, True, False, False, False)
                    if feat is not None:
                        print(f"ht={ht} std={std}: OK tree={api.feature_tree(model)[-2:]}")
                        hit = True
                except Exception as exc:
                    print(f"ht={ht} std={std}: EXC {type(exc).__name__}: {exc}")
        if not hit:
            print("没有找到可用的 HoleWizard5 组合")
    finally:
        session.close()


if __name__ == "__main__":
    main()
