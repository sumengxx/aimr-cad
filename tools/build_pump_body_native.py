# -*- coding: utf-8 -*-
"""齿轮泵泵体（第八届黑龙江省大赛 图号2）—— 原生 SolidWorks 重建。

依据：
- `第八届黑龙江省大赛(4).pdf` 第4页 泵体零件图（主尺寸）
- `第八届黑龙江省大赛(3).pdf` 第3页 齿轮泵装配图（A-A / B-B 内部结构）

坐标（mm）：
  X：左耳中心 0，右耳中心 120（120 为耳中心距，不是外轮廓宽）
  Y：两侧耳/齿轮轴线 0，上方 +Y；顶耳中心 (60,60)
  Z：后端面 0，前端盖面 41

主要尺寸：
- 体厚 41，前盖面到齿腔底 25（腔底 z=16），法兰/耳厚 8~10
- 两齿轮腔：2×Ø45.5，中心 (40.75,0)/(79.25,0)，中心距 38.5
- A-A：2×Ø32为外部凸台；2×Ø16轴孔从腔底贯穿
- 3×Ø20 耳凸台 + 3×Ø10 耳孔
- 4×M6 螺纹孔（68×50 矩形），深 19
- 出口外部凸台 Ø20，轴线 z=30；进口 Ø10，从底部进入齿腔
- 未注圆角 R2、R7.5、R38、R13/R3.5 暂未全部建出（见报告）

用法: python tools/build_pump_body_native.py
"""

import math
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
try:
    from core.console import setup_console
    setup_console()
except Exception:
    pass

from bridge.sw_session import SWSession              # noqa: E402
from core import api_functions as api                 # noqa: E402
from core.finishing import (fillet_all_vertical,      # noqa: E402
                            fillet_horizontal_lines,
                            fillet_vertical_at_corners)
from parts.pump_body import structural_features, assumptions
from core.compiler import expected_profile_curves
from core.delivery import finish_native_model        # noqa: E402
from core.builder import build as build_shared_model
from parts.pump_body import diagnostic_instruction

GEAR_X = (40.75, 79.25)       # 38.5 / 2
GEAR_R = 45.5 / 2.0           # 齿腔半径（A-A 外腔）
SHAFT_R = 16.0 / 2.0
EAR = [(0.0, 0.0), (120.0, 0.0), (60.0, 60.0)]
M6 = [(26.0, 25.0), (94.0, 25.0), (26.0, -25.0), (94.0, -25.0)]
Z_TOP = 41.0
CAVITY_DEPTH = 25.0
CAVITY_FLOOR = Z_TOP - CAVITY_DEPTH   # 16


def rounded_rect(x0, y0, x1, y1, r, n=8):
    """圆角矩形多边形（逆时针，圆弧采样）。"""
    pts = []
    corners = [
        (x1 - r, y0 + r, -90, 0),
        (x1 - r, y1 - r, 0, 90),
        (x0 + r, y1 - r, 90, 180),
        (x0 + r, y0 + r, 180, 270),
    ]
    for cx, cy, a0, a1 in corners:
        for i in range(n + 1):
            a = math.radians(a0 + (a1 - a0) * i / n)
            p = (round(cx + r * math.cos(a), 6),
                 round(cy + r * math.sin(a), 6))
            if not pts or p != pts[-1]:
                pts.append(p)
    return pts


def extrude_rect(model, x0, y0, x1, y1, depth, start=0.0, merge=True):
    return api.extrude_profile_at(
        model, "front",
        {"type": "rect", "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0},
        depth, start, merge)


def cut_circles_try(model, positions, dia, depth, start, plane="front"):
    """正反两个方向各试一次（面法向朝向随特征生成方式变化）。"""
    last = None
    for rev in (False, True):
        try:
            return api.cut_circles_at(model, plane, positions, dia, depth,
                                      start, rev)
        except Exception as exc:                  # noqa: BLE001
            last = exc
    raise last


def cut_on_face_try(model, info, positions_uv, dia, depth):
    """在指定面上切圆；正反方向各试一次。"""
    last = None
    for rev in (False, True):
        try:
            return api.cut_circles_on_ref(model, info, positions_uv, dia,
                                          depth, reverse=rev)
        except Exception as exc:                  # noqa: BLE001
            last = exc
    raise last


def face_info(kind, point, bounds, z0, z1):
    return {"target": f"{kind}_face", "kind": kind, "point": tuple(point),
            "normal": {"top": (0, 0, 1), "bottom": (0, 0, -1),
                       "right": (1, 0, 0), "left": (-1, 0, 0),
                       "back": (0, 1, 0), "front": (0, -1, 0)}[kind],
            "bounds": tuple(bounds), "z0": float(z0), "z1": float(z1),
            "is_z_normal": kind in ("top", "bottom")}


def legacy_main(argv=None):
    """Retained diagnostic implementation; default CLI uses the shared instruction."""
    parser = argparse.ArgumentParser(description="泵體原生建模與驗收")
    parser.add_argument("--out", type=Path, default=ROOT / "output" / "pump_body_native")
    parser.add_argument("--no-visible", action="store_true")
    args = parser.parse_args(argv)
    failures = []
    session = SWSession(visible=not args.no_visible)
    session.close_blank_documents()
    session.close_documents_matching("pump_body_native")
    model = session.new_part()

    # 图示相切/对称约束推导的前后轮廓和斜筋；不再以R12矩形与等高直筋替代。
    structure = structural_features()
    for feature in structure:
        made = api.extrude_profile_at(model, feature["plane"], feature["profile"],
                                     feature["depth"], feature["start_offset"], feature["merge"])
        api.set_feature_name(made, feature["id"])
        api.rebuild(model)
        print(f"[pump] {feature['id']}: {feature['plane']}，起点{feature['start_offset']}，厚度{feature['depth']}")
    print("[pump] 原生R38/R7.5前轮廓、A-A R13/R3.5/Φ32后轮廓和59°筋已建立，推导项保留待确认")

    # 3) 两个齿腔：分别切，避免重叠圆草图的轮廓歧义
    for cx in GEAR_X:
        cut_circles_try(model, [[cx, 0.0]], GEAR_R * 2.0,
                        CAVITY_DEPTH, Z_TOP)
    print("[pump] 齿腔 2×Ø45.5 深 25（腔底 z=16）")

    # 4) A-A的2×Ø32指向外部凸台，装配图中轴配合孔为Ø16。
    # 原脚本额外切Ø32×10没有图纸依据；先取消这一步过切。
    # 外部Ø32/R13/R3.5截面另由独立需求验收，不能把取消过切当作截面已完成。
    floor = face_info("top", (GEAR_X[0], 0, CAVITY_FLOOR),
                      (18, -30, 102, 38), CAVITY_FLOOR, CAVITY_FLOOR)
    cut_on_face_try(model, floor, [[GEAR_X[0], 0], [GEAR_X[1], 0]],
                    SHAFT_R * 2.0, CAVITY_FLOOR)
    print("[pump] 2×Ø16 轴孔贯穿；Ø32外部凸台仍待按A-A完整重建")

    # 5) 4×M6 螺纹底孔（深 19），加装饰螺纹
    cut_circles_try(model, M6, 5.0, 19.0, Z_TOP)
    for (x, y) in M6:
        try:
            made = api.insert_cosmetic_thread(model, (x, y), 6.0, "M6", 4,
                                              through=False, depth_mm=19.0)
            if not made:
                raise RuntimeError("M6 裝飾螺紋未生成")
        except Exception as exc:                  # noqa: BLE001
            failures.append({"feature": f"M6_{x}_{y}", "message": str(exc)})
            print(f"[pump] M6 装饰螺纹失败 @({x},{y}): {exc}")
    print("[pump] 4×M6 深 19")

    # 6) 3×Ø10 耳孔：在**后端面**上切 10 深（法兰/耳厚）
    ear_face = face_info("bottom", (0.0, 0.0, 0.0), (-10, -10, 130, 70), 0, 0)
    cut_on_face_try(model, ear_face, [[x, y] for (x, y) in EAR], 10.0, 10.0)
    print("[pump] 3×Ø10 耳孔")

    # 6b) 顶部中心 Ø10 通孔（A-A 顶部小圆，定位/回油孔）
    cut_circles_try(model, [[60.0, 16.0]], 10.0, Z_TOP, Z_TOP)
    print("[pump] 顶部 Ø10 通孔 @ (60,16)，依据A-A定位16")

    # B-B出口轴向和G1/4阶梯还没有完整定位。取消旧脚本沿X的Ø20贯穿
    # 和无尺寸依据的Y=-38凸台；不以外径等于通孔直径的零壁厚结构代替接口。
    print("[pump] B-B出口与G1/4保留待确认，不创建无尺寸依据的孔段")

    # 8b) 法兰顶面/底面未注 R2：同样只倒直线边
    for z_edge in (10.0, 0.0):
        try:
            n = fillet_horizontal_lines(model, z_edge, 2.0, required=True)
            if n:
                print(f"[pump] z={z_edge:g} 面 R2 圆角（{n} 条直线边）")
        except Exception as exc:                  # noqa: BLE001
            failures.append({"feature": f"flange_z{z_edge}_R2", "message": str(exc)})
            print(f"[pump] z={z_edge:g} 面 R2 圆角跳过: {exc}")

    # 9) 顶面未注 R2：只倒 z=41 上的直线边（凸台/筋顶面）
    try:
        n = fillet_horizontal_lines(model, Z_TOP, 2.0, required=True)
        if n:
            print(f"[pump] 顶面 R2 圆角（{n} 条直线边）")
        else:
            print("[pump] 顶面 R2：没有匹配的直线边")
    except Exception as exc:                      # noqa: BLE001
        failures.append({"feature": "top_R2", "message": str(exc)})
        print(f"[pump] 顶面 R2 圆角跳过: {exc}")

    api.rebuild(model)
    vol = api.volume_m3(model)
    dims, box = api.read_part_box_m(model)
    print("[pump] 体积: %s mm³" % (round(vol * 1e9, 1) if vol else "读取失败"))
    print("[pump] 包围盒: %s mm" % (tuple(round(v * 1000, 1) for v in box),))
    print("[pump] 实体数: %s" % api.body_count(model))

    expected_holes = []
    for feature, centers, radius, axis in (
            ("gear", [[x, 0, Z_TOP] for x in GEAR_X], GEAR_R, [0, 0, 1]),
            ("shaft", [[x, 0, CAVITY_FLOOR] for x in GEAR_X], SHAFT_R, [0, 0, 1]),
            ("M6", [[x, y, Z_TOP] for x, y in M6], 2.5, [0, 0, 1]),
            ("ear", [[x, y, 0] for x, y in EAR], 5.0, [0, 0, 1]),
            ("top", [[60, 16, Z_TOP]], 5.0, [0, 0, 1])):
        expected_holes.extend(
            {"feature": feature, "index": i, "center_mm": center,
             "axis": axis, "radii_mm": [radius]} for i, center in enumerate(centers))
    report = finish_native_model(
        session, model, "齿轮泵泵体-原生", args.out,
        {"expected_bodies": 1, "expected_dims_mm": [140, 100, 41],
         "requirements_id": "pump_body_drawing2",
         "expected_holes": expected_holes,
         "expected_curves": expected_profile_curves(structure, {})[0]}, failures=failures,
        review_reasons=assumptions())
    try:
        model.ShowNamedView2("*Isometric", 7)
        model.ViewZoomtofit2()
    except Exception:
        pass
    return 0 if report["ok"] else 1


def main(argv=None):
    parser=argparse.ArgumentParser(description='图号2泵体，共享建模与验收入口')
    parser.add_argument('--out',type=Path,default=ROOT/'output/pump_body_native')
    parser.add_argument('--no-visible',action='store_true')
    args=parser.parse_args(argv)
    report=build_shared_model(diagnostic_instruction(),out_dir=args.out,visible=not args.no_visible)
    print('[泵体] 验收状态:',report.get('delivery_status'))
    print('[泵体] 保存:',report.get('saved') or '失败')
    return 0 if report.get('ok') else 1


if __name__ == "__main__":
    sys.exit(main())
