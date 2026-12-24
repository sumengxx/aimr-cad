# -*- coding: utf-8 -*-
"""JSON 建模指令执行器：校验 → 建模 → 回读 → 报告。"""

import re
import time
from pathlib import Path

from core import api_functions as api
from core.errors import SWError
from core.schema import validate_instruction as validate


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "AI零件"


def execute(session, instr: dict, save_dir=None, keep_open: bool = False) -> dict:
    """执行一条建模指令，返回结构化报告（不抛异常，错误进 report.errors）。"""
    t0 = time.time()
    report = {"success": False, "part": None, "saved": None, "features": [],
              "box_mm": None, "errors": [], "warnings": []}
    ok, norm, warns, err = validate(instr)
    if not ok:
        report["errors"].append(f"指令校验失败: {err}")
        return report
    report["warnings"].extend(warns)
    report["part"] = norm["part_name"]

    try:
        model = session.new_part()
        bf = norm["base_feature"]
        api.clear_selection(session, model)
        api.select_plane(session, model, bf["plane"])
        api.sketch_begin(session, model)
        sk = bf["sketch"]
        if sk["type"] == "rect":
            api.sketch_rect(session, model, *sk["params"])
        else:
            api.sketch_circle(session, model, *sk["params"])
        api.sketch_end(session, model)
        api.boss_extrude(session, model, bf["depth"])
        report["features"].append(f"基础:{sk['type']}→拉伸{bf['depth']}mm")

        for f in norm["features"]:
            try:
                if f["type"] in ("hole_pattern", "hole"):
                    pts = f["positions"] if f["type"] == "hole_pattern" else [f["position"]]
                    for (x, y) in pts:
                        api.clear_selection(session, model)
                        api.select_plane(session, model, f["plane"])
                        api.sketch_begin(session, model)
                        api.sketch_circle(session, model, x, y, f["diameter"])
                        api.sketch_end(session, model)
                        api.cut_extrude(session, model, through_all=f["through"])
                    note = f.get("gb_note", f"Ø{f['diameter']}mm")
                    report["features"].append(f"打孔×{len(pts)}:{note}@{pts if len(pts) <= 4 else f'{len(pts)}处'}")
                elif f["type"] == "cut_extrude":
                    api.clear_selection(session, model)
                    api.select_plane(session, model, f["plane"])
                    api.sketch_begin(session, model)
                    skc = f["sketch"]
                    if skc["type"] == "rect":
                        api.sketch_rect(session, model, *skc["params"])
                    else:
                        api.sketch_circle(session, model, *skc["params"])
                    api.sketch_end(session, model)
                    api.cut_extrude(session, model, depth_mm=None if f["through"] else f["depth"],
                                    through_all=f["through"])
                    report["features"].append("切除")
                elif f["type"] == "fillet":
                    api.clear_selection(session, model)
                    res = api.fillet_edges(session, model, f["radius"], f["edges"])
                    sel_info = f"，选中 {res[1]}/{res[2]} 条棱" if isinstance(res, tuple) else ""
                    report["features"].append(f"圆角R{f['radius']}mm(GB/T 6403.4){sel_info}")
            except SWError as exc:
                report["errors"].append(str(exc))
            except Exception as exc:  # noqa: BLE001 单个特征失败不拖垮整体
                report["errors"].append(f"特征 {f['type']} 异常: {exc}")

        api.rebuild(session, model)
        report["box_mm"] = api.read_box_mm(session, model)
        report["features_full"] = [n for n, _ in session.feature_list(model)][-8:]

        if save_dir:
            out_dir = Path(save_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"{_safe_name(norm['part_name'])}.sldprt"
            try:
                session.save_active_as(str(path))
                report["saved"] = str(path)
            except Exception as exc:
                report["errors"].append(f"保存失败: {exc}")
        if not keep_open:
            session.close_active()
        report["success"] = len(report["errors"]) == 0
    except Exception as exc:  # noqa: BLE001 顶层兜底
        report["errors"].append(f"建模失败: {exc}")
    report["duration_s"] = round(time.time() - t0, 1)
    return report


def print_report(report: dict) -> None:
    print("\n" + "=" * 56)
    print(f"建模报告 —— {report['part']}")
    print("=" * 56)
    print(f"  结果: {'✅ 成功' if report['success'] else '❌ 存在错误'}"
          f"（耗时 {report.get('duration_s', '?')}s）")
    for f in report["features"]:
        print(f"  · {f}")
    if report.get("box_mm"):
        b = report["box_mm"]
        print(f"  · 包围盒: {b[0]:.2f} × {b[1]:.2f} × {b[2]:.2f} mm")
    if report.get("saved"):
        print(f"  · 已保存: {report['saved']}")
    for w in report["warnings"]:
        print(f"  ⚠ {w}")
    for e in report["errors"]:
        print(f"  ✗ {e}")
    print("=" * 56)
