# -*- coding: utf-8 -*-
"""阀体2原生建模入口：与JSON共用图纸约束、执行器和验收门禁。

保留法兰辅助函数供独立诊断使用；主流程不再维护第二套几何尺寸。
"""

import math
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge.sw_session import SWSession, cast        # noqa: E402
from core import api_functions as api               # noqa: E402
from core.units import mm_to_m                       # noqa: E402
from core.delivery import finish_native_model        # noqa: E402
from validation.gb_data import tap_drill_diameter    # noqa: E402
from parts.valve2 import (flange_profile, flange_feature, flange_hole_positions,
                         review_reasons, AXIAL_LENGTH, PORT_START, COLLAR_START,
                         RIGHT_TAP_START)  # noqa: E402
from parts.valve2 import diagnostic_instruction
from core.builder import build as build_shared_model
from core.compiler import expected_profile_curves    # noqa: E402

M20_TAP_DIAMETER, M20_PITCH = tap_drill_diameter("M20")
VERTICAL_BORE_DIAMETER = 10.0


def flange_outline():
    """共享法兰的(Y,Z)估算点；实际CAD仍直接使用原生线弧。"""
    from core.profile_geometry import sample_path
    return [(v, -u) for u, v in sample_path(flange_profile())]


def right_plane_points(outline):
    """(Y,Z) → SW 右视基准面局部坐标 (u=-Z, v=Y)（2026-10-21 实测）。"""
    return [[-z, y] for (y, z) in outline]


def simple_hole_on_face(model, point_mm, diameter_mm, depth_mm):
    """在实体面上通过坐标变换绘制精确圆草图并切除。"""
    # 先切到左视图：法兰左端面正对相机，SelectByID2 选面最稳
    try:
        model.ShowNamedView2("*Left", 3)
        model.ViewZoomtofit2()
    except Exception:
        pass
    if not api.select_face_by_point(model, mm_to_m(point_mm[0]),
                                    mm_to_m(point_mm[1]), mm_to_m(point_mm[2])):
        raise RuntimeError(f"选面失败: {point_mm}")
    return api.cut_right_hole_at(model, point_mm, diameter_mm, depth_mm)


def find_circle_edge(model, center_mm, radius_mm, axis, tol=0.15):
    """按圆心/半径/轴向找圆边（用于端面 C2 倒角）。"""
    part = cast(model, "IPartDoc")
    ax = [float(v) for v in axis]
    for body in (part.GetBodies2(0, False) or ()):
        for e in (cast(body, "IBody2").GetEdges() or ()):
            try:
                edge = cast(e, "IEdge")
                curve = cast(edge.GetCurve(), "ICurve")
                if not curve.IsCircle():
                    continue
                cp = [float(v) for v in curve.CircleParams]
                if abs(cp[0] * 1000 - center_mm[0]) > tol:
                    continue
                if abs(cp[1] * 1000 - center_mm[1]) > tol:
                    continue
                if abs(cp[2] * 1000 - center_mm[2]) > tol:
                    continue
                if abs(cp[6] * 1000 - radius_mm) > tol:
                    continue
                if abs(abs(cp[3]) - abs(ax[0])) > 1e-3 \
                        or abs(abs(cp[4]) - abs(ax[1])) > 1e-3 \
                        or abs(abs(cp[5]) - abs(ax[2])) > 1e-3:
                    continue
                return edge
            except Exception:
                continue
    return None


def flange_arc_sketch(model, start_mm, depth_mm):
    """右视基准面：用**真圆弧**画法兰轮廓（R10/R5），不再折线采样。

    右视基准面局部坐标实测：u=-Z, v=Y。圆弧方向参数 -1 = 从起点顺时针。
    """
    return api.extrude_profile_at(model, "right", flange_profile(), depth_mm, start_mm, True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="阀体2共享原生建模与验收")
    parser.add_argument("--out", type=Path, default=ROOT / "output" / "valve_native")
    parser.add_argument("--no-visible", action="store_true")
    args = parser.parse_args(argv)
    report = build_shared_model(diagnostic_instruction(), out_dir=args.out,
                                visible=not args.no_visible)
    print("[阀体2] 验收状态:", report.get("delivery_status"))
    print("[阀体2] 保存:", report.get("saved") or "失败")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
