# -*- coding: utf-8 -*-
"""阶段12 实机验证执行器：跑 V1/V2 并输出关键字段。临时脚本。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.builder import build  # noqa: E402

OUT = ROOT / "output" / "verify_stage12"
EXPECT = {"V1": 60867.8, "V2": 63191.9}

cases = [
    ("V1", OUT / "V1_根环埋入.json", True),    # 期望拆埋入段 z16..19
    ("V2", OUT / "V2_阀体2根环37.json", False),  # 期望 partial 警告、不拆段
]

summary = []
for tag, path, expect_split in cases:
    print("\n" + "#" * 60)
    print(f"# 实机验证 {tag}: {path.name}")
    print("#" * 60)
    instr = json.loads(path.read_text(encoding="utf-8"))
    rep = build(instr, out_dir=OUT, visible=False)
    vol_mm3 = round((rep.get("_volume_m3") or 0.0) * 1e9, 1)
    order = [m["id"] for m in rep.get("execution_order") or []]
    res = {
        "tag": tag,
        "ok": rep.get("ok"),
        "saved": rep.get("saved"),
        "bodies": rep.get("bodies"),
        "dims_mm": rep.get("dims_mm"),
        "dims_ok": rep.get("dims_ok"),
        "volume_mm3": vol_mm3,
        "expect_volume": EXPECT[tag],
        "vol_dev_pct": round(abs(vol_mm3 - EXPECT[tag]) / EXPECT[tag] * 100, 3),
        "execution_order": order,
        "junctions": rep.get("junctions"),
        "quality": rep.get("quality"),
        "warnings": rep.get("warnings"),
        "expect_split": expect_split,
    }
    summary.append(res)
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))

(OUT / "verify_summary.json").write_text(
    json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print("\n汇总已写入:", OUT / "verify_summary.json")
