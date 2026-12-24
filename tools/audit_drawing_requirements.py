# -*- coding: utf-8 -*-
"""Compare declared build geometry with independent drawings; never a CAD verdict."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from core import compiler, drawing_requirements, schema


def audit_instruction(raw):
    norm = schema.validate_instruction(raw)
    catalog_id = norm.get("requirements_id")
    if not catalog_id:
        raise ValueError("指令未绑定独立图纸需求表")
    if norm["version"] == "2.0":
        plan = compiler.compile_plan(norm)
        declared = (plan.get("expected_holes") or []) + (plan.get("expected_curves") or [])
        dims = plan.get("expected_dims_mm")
    else:
        # Legacy instructions only describe a base envelope. Do not invent
        # complete hole/surface evidence from an incomplete feature language.
        base = norm["base_feature"]
        u0, v0, u1, v1 = schema.profile_bounds(base["profile"])
        dims = [u1-u0, v1-v0, base["depth"]] if base["plane"] == "front" else None
        declared = []
    candidates = [{"origin_mm": c["center_mm"], "axis": c["axis"], "radius_mm": r}
                  for c in declared for r in c["radii_mm"]]
    comparison = drawing_requirements.evaluate(catalog_id, dims_mm=dims,
                                               cylinders=candidates, surfaces_verified=True)
    return {"evidence": "static_instruction_only", "accepted": False,
            "name": norm["name"], "declared_dims_mm": dims,
            "note": "仅对比指令声明，不是SolidWorks测量结果，不构成交付合格证明",
            "drawing_requirements": comparison}


def main(argv=None):
    parser = argparse.ArgumentParser(description="图纸需求与指令的静态差异检查")
    parser.add_argument("instructions", nargs="*", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "output/drawing_requirements_review")
    args = parser.parse_args(argv)
    files = args.instructions or [ROOT / "竞赛图纸/阀体2指令v2分层.json",
                                  ROOT / "竞赛图纸/泵体指令v2约束重建.json"]
    reports = []
    for path in files:
        result = audit_instruction(json.loads(path.read_text(encoding="utf-8-sig")))
        reports.append({**result, "instruction": str(path.resolve())})
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "static_drawing_audit.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    lines = ["# 图纸需求与指令静态核对", "", reports[0]["note"], ""]
    labels = {"passed": "声明匹配，待实测", "failed": "声明不符或缺失", "unverified": "待实现/待实测"}
    for report in reports:
        lines += ["## " + report["name"], "", "| 需求 | 图纸来源 | 核对结果 |", "|---|---|---|"]
        for row in report["drawing_requirements"]["checks"]:
            lines.append(f"| {row['label']} | {row['source_view']} | {labels[row['status']]} |")
        lines.append("")
    (args.out / "图纸需求核对表.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    print("静态核对表已保存:", args.out / "图纸需求核对表.md")
    print("本报告不代表实机模型通过验收")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
