# -*- coding: utf-8 -*-
"""Live SolidWorks 2024 Native Linked Production Drawing Verifier (v3.9.0).

Opens the real v3.7.0 45# steel stepped shaft (`V37_Stepped_Shaft_45_30211.SLDPRT`) in
SolidWorks 2024, creates a linked native GB A3 `.SLDDRW` with real associative diameter
dimensions carrying native GB/T 1800.2 bilateral tolerances (`Ø55 m6 +0.030/+0.011`),
stamps GD&T + 3-2-1 datums + technical notes, and exports Unicode-safe native `.PDF` + `.PNG`.
"""

from __future__ import annotations

import json
import site
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
for _rel in ("output/software_v01_runtime", "output/p1_runtime/pywin32"):
    _rt = PROJECT_ROOT / _rel
    if _rt.is_dir():
        site.addsitedir(str(_rt))

from bridge.sw_session import SWSession
from drawing import gdt_engine, production_drawing as prod_drw


def main() -> int:
    rec_path = PROJECT_ROOT / "output" / "v37_mfg_live" / "V37_LIVE_RECEIPT.json"
    if not rec_path.is_file():
        print(f"[ERROR] Missing v3.7.0 live receipt: {rec_path}")
        return 1
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    sh = rec["parts"]["shaft_45"]
    part_path = Path(sh["saved"])
    inst_path = part_path.with_name("instruction.json")
    inst = json.loads(inst_path.read_text(encoding="utf-8")) if inst_path.is_file() else {}

    spec = gdt_engine.build_shop_floor_drawing_spec(
        part_name=inst.get("name", part_path.stem),
        drawing_no="AIMR-V39-SW-SH01",
        part_type="shaft",
        material="45 钢 (GB/T 699)",
        mass_kg=sh["manufacturing"]["mass_properties"]["mass_kg"],
        bbox_mm=sh["dims_mm"],
        instruction=inst,
    )

    sess = SWSession(visible=True)
    for _ in range(20):
        try:
            if getattr(sess.app, "StartupProcessCompleted", True):
                break
        except Exception:
            pass
        time.sleep(1)

    out_dir = PROJECT_ROOT / "output" / "v39_drawing_demo" / "sw_native_shaft"
    res = prod_drw.generate_sw_production_drawing(
        sess,
        part_path,
        out_dir,
        spec=spec,
        diameter_fits=[
            {"nominal_mm": 55.0, "fit_code": "m6"},
            {"nominal_mm": 68.0, "fit_code": "h9"},
        ],
    )
    out_json = out_dir / "V39_SW_DRAWING_RECEIPT.json"
    out_json.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
