# -*- coding: utf-8 -*-
"""零件体检：只读打开 .sldprt，报告实体/曲面/薄片面/圆柱碎面/特征树。

用法:
    python tools/inspect_part.py output/valve_native/阀体2-原生.sldprt
    python tools/inspect_part.py <零件> --json
    python tools/inspect_part.py <零件> --keep-open

默认只读打开并在检查后关闭，不修改零件。SolidWorks 必须已启动（或能被
COM 自动拉起）。退出码：0 正常；1 打开/检查失败。
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
try:
    from core.console import setup_console
    setup_console()
except Exception:
    pass

from bridge.sw_session import SWSession, cast          # noqa: E402
from core import api_functions as api                 # noqa: E402
from core import validator                            # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="SolidWorks 零件只读体检")
    ap.add_argument("part", help=".sldprt 路径")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--keep-open", action="store_true", help="检查后不关闭文档")
    ap.add_argument("--no-visible", action="store_true", help="不显示 SolidWorks 窗口")
    ap.add_argument("--sliver-mm2", type=float,
                    default=validator.DEFAULT_SLIVER_AREA_MM2,
                    help="薄片面面积阈值 mm²（默认 0.01）")
    args = ap.parse_args()

    path = Path(args.part).resolve()
    if not path.is_file():
        print(f"❌ 文件不存在: {path}")
        return 1

    session = SWSession(visible=not args.no_visible)
    doc = None
    try:
        doc = session.app.OpenDoc6(str(path), 1, 1, "", 0, 0)
        doc = cast(doc, "IModelDoc2") if doc is not None else None
        if doc is None:
            print(f"❌ 无法打开: {path}")
            return 1

        state = {"volume_mm3": None, "bodies": None, "dims_mm": None}
        try:
            v = api.volume_m3(doc)
            state["volume_mm3"] = round(v * 1e9, 1) if v is not None else None
        except Exception:
            pass
        try:
            state["bodies"] = api.body_count(doc)
        except Exception:
            pass
        try:
            dims, _ = api.read_part_box_m(doc)
            state["dims_mm"] = [round(float(d) * 1000, 3) for d in dims]
        except Exception:
            pass
        tree = []
        try:
            tree = api.feature_tree(doc)
        except Exception:
            pass
        scan = validator.scan_surfaces(doc, sliver_area_mm2=args.sliver_mm2)

        if args.json:
            print(json.dumps({
                "file": str(path),
                "state": state,
                "tree": tree,
                "surface": scan,
            }, ensure_ascii=False, indent=2, default=str))
            return 0

        print(f"\n零件: {path.name}")
        print(f"  体积: {state['volume_mm3']} mm³   实体数: {state['bodies']}"
              f"   包围盒: {'×'.join(f'{d:g}' for d in state['dims_mm'] or [])} mm")
        if tree:
            print(f"  特征树: {' → '.join(str(t) for t in tree)}")
        if not scan.get("available"):
            print(f"  ⚠ 曲面扫描不可用: {scan.get('reason')}")
            return 1

        print(f"  面: {scan['faces']} 个（平面 {scan['planar']} / 圆柱 "
              f"{scan['cylindrical']} / 圆锥 {scan['conical']} / 球 "
              f"{scan['spherical']} / 圆环 {scan['toroidal']} / 其它 {scan['other']}）")
        print(f"  最小面积: {scan['min_face_area_mm2']:.6g} mm²")

        slivers = scan.get("sliver_details") or []
        if scan.get("sliver_faces"):
            print(f"  ⚠ 薄片面: {scan['sliver_faces']} 个"
                  f"（阈值 {scan['threshold_mm2']:g} mm²）")
            for d in slivers:
                pos = d.get("center_mm")
                pos_txt = "(%.3f, %.3f, %.3f)" % tuple(pos) if pos else "?"
                size = d.get("size_mm")
                size_txt = ("  尺寸 %.3f×%.3f×%.3f" % tuple(size)) if size else ""
                print(f"      {d['area_mm2']:.6g} mm² @ {pos_txt}{size_txt}")
        else:
            print("  薄片面: 0")

        frag = [g for g in scan.get("cylinders") or [] if g.get("faces", 0) > 1]
        if frag:
            print(f"  圆柱碎面: {len(frag)} 组")
            for g in frag:
                areas = ", ".join(f"{a:g}" for a in g["face_areas_mm2"])
                print(f"      R{g['radius_mm']:g} 轴 {g['axis']} "
                      f"{g['faces']} 面（面积 {areas} mm²）")
        else:
            print("  圆柱碎面: 0")

        print()
        return 0
    finally:
        if doc is not None and not args.keep_open:
            try:
                session.app.CloseDoc(str(path))
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
