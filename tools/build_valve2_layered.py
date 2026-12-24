# -*- coding: utf-8 -*-
"""阀体2 分层重建实机执行（临时脚本）：build + 关键字段输出 + 3D 预览。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.builder import build  # noqa: E402

INSTR = ROOT / "竞赛图纸" / "阀体2指令v2分层.json"
OUT = ROOT / "output" / "valve2_layered"
EXPECT = 77790.6

instr = json.loads(INSTR.read_text(encoding="utf-8"))
rep = build(instr, out_dir=OUT, visible=True, preview=True)

vol_mm3 = round((rep.get("_volume_m3") or 0.0) * 1e9, 1)
res = {
    "ok": rep.get("ok"),
    "saved": rep.get("saved"),
    "bodies": rep.get("bodies"),
    "dims_mm": rep.get("dims_mm"),
    "dims_ok": rep.get("dims_ok"),
    "volume_mm3": vol_mm3,
    "expect_volume_mc": EXPECT,
    "vol_dev_pct": round(abs(vol_mm3 - EXPECT) / EXPECT * 100, 3),
    "execution_order": [m["id"] for m in rep.get("execution_order") or []],
    "junctions": rep.get("junctions"),
    "quality": rep.get("quality"),
    "stl": rep.get("stl"),
    "warnings": rep.get("warnings"),
}
(OUT / "build_summary.json").write_text(
    json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(res, ensure_ascii=False, indent=1, default=str))

if rep.get("stl"):
    try:
        sys.path.insert(0, str(ROOT))
        from tools.make_preview import make_preview
        print("3D 预览:", make_preview(rep["stl"]))
    except Exception as exc:
        print("预览生成失败:", type(exc).__name__, exc)
