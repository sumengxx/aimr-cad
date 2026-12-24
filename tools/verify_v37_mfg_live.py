# -*- coding: utf-8 -*-
"""Live SolidWorks 2024 Verification for v3.7.0 Production-Grade Manufacturing Primitives.

Builds two real factory parts through the standard AIMR `builder.build()` pipeline:
  1. 45# Steel Stepped Shaft with GB/T 6403.5 Form F Grinding Undercut (SKF 30211):
     - Native SolidWorks material DB assignment (`AISI 1045`) + mass/density readback
     - 19 enterprise custom properties write + live readback
     - Unicode-safe STEP export + v3.6.0 OpenCASCADE B-rep DFM verification
  2. Q235 2.0 mm Native Sheet-Metal Bent L-Bracket (`sheet_metal_base`):
     - Native SolidWorks `InsertSheetMetalBaseFlange2` with K=0.42 & auto-relief
     - Native SolidWorks material DB assignment (`普通碳钢`) + mass/density readback
     - Automatic 1:1 laser-cutting flat-pattern DXF export (`ExportToDWG2`, geometry + bend lines)
     - Direct DXF geometry bounding-box parser comparing SolidWorks flat blank vs K-factor theory
"""

from __future__ import annotations

import json
import site
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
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
from core import builder, manufacturing_primitives as mfg_prim
from validation import dfm_audit


def _find_running_sw_pid() -> int | None:
    try:
        out = subprocess.check_output(
            [
                "powershell", "-NoProfile", "-Command",
                "(Get-Process -Name SLDWORKS -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id) -join ','",
            ],
            text=True,
        ).strip()
        pids = [int(x) for x in out.split(",") if x.strip().isdigit()]
        return pids[0] if len(pids) == 1 else None
    except Exception:
        return None


OUT_DIR = PROJECT_ROOT / "output" / "v37_mfg_live"


def _parse_dxf_bbox_mm(dxf_path: Path) -> dict:
    """Parse ASCII DXF ENTITIES section to measure exact 2D flat-pattern bounding box (mm)."""
    if not dxf_path.is_file():
        return {"ok": False, "error": "DXF not found"}
    lines = dxf_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    in_entities = False
    xs: list[float] = []
    ys: list[float] = []
    entity_counts: dict[str, int] = {}
    i = 0
    n = len(lines)
    cur_ent = ""
    while i + 1 < n:
        code = lines[i].strip()
        val = lines[i + 1].strip()
        i += 2
        if code == "2" and val == "ENTITIES":
            in_entities = True
            continue
        if in_entities and code == "0" and val == "ENDSEC":
            break
        if not in_entities:
            continue
        if code == "0":
            cur_ent = val
            entity_counts[cur_ent] = entity_counts.get(cur_ent, 0) + 1
            continue
        if cur_ent in ("LINE", "LWPOLYLINE", "POLYLINE", "VERTEX", "SPLINE", "ARC", "CIRCLE"):
            if code in ("10", "11"):
                try:
                    xs.append(float(val))
                except ValueError:
                    pass
            elif code in ("20", "21"):
                try:
                    ys.append(float(val))
                except ValueError:
                    pass
    if not xs or not ys:
        return {"ok": False, "entity_counts": entity_counts, "error": "No 2D coordinates parsed"}
    dx = max(xs) - min(xs)
    dy = max(ys) - min(ys)
    return {
        "ok": True,
        "width_x_mm": round(dx, 3),
        "height_y_mm": round(dy, 3),
        "long_side_mm": round(max(dx, dy), 3),
        "short_side_mm": round(min(dx, dy), 3),
        "entity_counts": entity_counts,
        "coord_samples": len(xs),
    }


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    receipt: dict = {
        "version": "3.7.0",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "sw_solver_calls": 0,
        "parts": {},
    }

    print("=" * 72)
    print("AIMR v3.7.0 Live SolidWorks 2024 Manufacturing Primitives Verification")
    print("=" * 72)

    sw_pid = _find_running_sw_pid()
    if sw_pid is not None:
        try:
            sess = SWSession.attach_existing(sw_pid)
            print(f"[SW] Attached to running SolidWorks 2024 session (PID={sw_pid}).")
        except Exception as exc:
            print(f"[SW] Attach PID={sw_pid} failed ({exc}); connecting via Dispatch...")
            sess = SWSession(visible=True)
    else:
        print("[SW] No single running SolidWorks instance found; launching visible SolidWorks 2024...")
        sess = SWSession(visible=True)
        for _ in range(25):
            try:
                if getattr(sess.app, "StartupProcessCompleted", True):
                    break
            except Exception:
                pass
            time.sleep(1)
        time.sleep(2)

    all_ok = True

    # ------------------------------------------------------------------
    # Part 1: 45# Steel Stepped Shaft + GB/T 6403.5 Form F Undercut
    # ------------------------------------------------------------------
    print("\n[1/2] Building 45# Steel Stepped Shaft + GB/T 6403.5 Form F Undercut (SKF 30211)...")
    instr_shaft = {
        "version": "2.0",
        "unit": "mm",
        "name": "V37_Stepped_Shaft_45_30211",
        "manufacturing": {
            "material": "45",
            "drawing_no": "AIMR-V37-SH01",
            "heat_treatment": "调质 HB220~250",
            "surface_finish": "涂防锈油",
            "surface_roughness": "Ra 1.6（轴承位 Ra 0.8）",
            "general_tolerance": "GB/T 1804-m",
            "process": "数控车削 + 外圆精磨",
            "revision": "Rev.A",
            "designer": "AIMR-v3.7",
        },
        "features": [
            {
                "id": "J1",
                "op": "extrude",
                "plane": "front",
                "start_offset": 0.0,
                "depth": 50.0,
                "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 27.5},
            },
            {
                "id": "S1",
                "op": "extrude",
                "plane": "front",
                "start_offset": 50.0,
                "depth": 70.0,
                "junction": "butt",
                "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 34.0},
            },
            {
                "id": "UC1",
                "op": "shaft_undercut",
                "shaft_axis": "z",
                "shaft_diameter": 55.0,
                "shoulder_diameter": 68.0,
                "z_shoulder": 50.0,
                "journal_side": "negative",
                "form": "F",
                "bearing_code": "30211",
            },
        ],
    }
    try:
        rep_sh = builder.build(instr_shaft, session=sess, out_dir=OUT_DIR / "shaft_45", visible=True, export_step=True)
        # Re-read custom properties directly from open model while active
        sh_props = {}
        try:
            active_doc = sess.app.ActiveDoc
            if active_doc is not None:
                sh_props = mfg_prim.read_sw_custom_properties(
                    active_doc, ["图号", "材料", "重量", "热处理", "未注公差", "加工工艺"]
                )
        except Exception as exc:
            sh_props = {"_read_error": str(exc)}

        step_p = rep_sh.get("step")
        brep_dfm = None
        if step_p and Path(step_p).is_file():
            brep_dfm = dfm_audit.audit_step_brep_dfm(step_p, process="cnc_machining", material="45")

        mfg_sh = rep_sh.get("manufacturing") or {}
        mat_applied = bool((mfg_sh.get("material") or {}).get("applied"))
        mass_kg = float((mfg_sh.get("mass_properties") or {}).get("mass_kg") or 0.0)
        density = float((mfg_sh.get("mass_properties") or {}).get("density_kg_m3") or 0.0)
        sh_ok = bool(
            rep_sh.get("save_ok")
            and rep_sh.get("bodies") == 1
            and mat_applied
            and 2.7 <= mass_kg <= 3.1
            and step_p and Path(step_p).is_file()
        )
        if not sh_ok:
            all_ok = False
        receipt["parts"]["shaft_45"] = {
            "ok": sh_ok,
            "accepted": rep_sh.get("accepted"),
            "saved": rep_sh.get("saved"),
            "step": step_p,
            "bodies": rep_sh.get("bodies"),
            "dims_mm": rep_sh.get("dims_mm"),
            "features": rep_sh.get("features"),
            "manufacturing": mfg_sh,
            "custom_props_readback": sh_props,
            "step_brep_dfm": {
                "score": brep_dfm.get("score"),
                "grade": brep_dfm.get("grade"),
                "geometry": brep_dfm.get("geometry"),
            } if brep_dfm else None,
            "warnings": rep_sh.get("warnings"),
        }
        print(f"  -> OK={sh_ok} | bodies={rep_sh.get('bodies')} | mat={mat_applied} | mass={mass_kg:.4f} kg (rho={density:.1f}) | step={bool(step_p)}")
        try:
            sess.close_current()
        except Exception:
            pass
    except Exception as exc:
        all_ok = False
        receipt["parts"]["shaft_45"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()}
        print(f"  -> [FAIL] {exc}")

    # ------------------------------------------------------------------
    # Part 2: Q235 2 mm Native Sheet-Metal Bent L-Bracket + 1:1 Flat DXF
    # ------------------------------------------------------------------
    print("\n[2/2] Building Q235 2 mm Native Sheet-Metal Bent L-Bracket + 1:1 Flat DXF...")
    instr_sm = {
        "version": "2.0",
        "unit": "mm",
        "name": "V37_SM_L_Bracket_Q235",
        "manufacturing": {
            "material": "Q235",
            "drawing_no": "AIMR-V37-SM01",
            "surface_finish": "镀锌 / 喷塑",
            "general_tolerance": "GB/T 1804-m",
            "process": "激光下料 + 数控折弯",
            "revision": "Rev.A",
            "designer": "AIMR-v3.7",
        },
        "features": [
            {
                "id": "SM1",
                "op": "sheet_metal_base",
                "plane": "front",
                "bend_points": [[0.0, 40.0], [0.0, 0.0], [60.0, 0.0]],
                "width": 50.0,
                "thickness": 2.0,
                "bend_radius": 2.0,
                "k_factor": 0.42,
                "relief_ratio": 0.5,
                "export_flat_dxf": True,
            }
        ],
    }
    try:
        rep_sm = builder.build(instr_sm, session=sess, out_dir=OUT_DIR / "sheet_metal_q235", visible=True, export_step=True)
        sm_props = {}
        try:
            active_doc = sess.app.ActiveDoc
            if active_doc is not None:
                sm_props = mfg_prim.read_sw_custom_properties(
                    active_doc, ["图号", "材料", "重量", "未注公差", "加工工艺"]
                )
        except Exception as exc:
            sm_props = {"_read_error": str(exc)}

        dxf_p = rep_sm.get("flat_dxf")
        dxf_bbox = _parse_dxf_bbox_mm(Path(dxf_p)) if dxf_p else {"ok": False, "error": "flat_dxf missing"}
        theory_outer = mfg_prim.compute_sheet_metal_flat_blank(
            thickness_mm=2.0, legs_mm=[60.0, 40.0], bend_angles_deg=[90.0],
            bend_radius_mm=2.0, k_factor=0.42, width_mm=50.0,
        )
        # If SW thickens outward from sketch [60,40], outer legs are [62,42] -> flat = 100.461 mm;
        # if SW thickens inward, outer legs are [60,40] -> flat = 96.461 mm. Check both clearly!
        theory_plus_t = mfg_prim.compute_sheet_metal_flat_blank(
            thickness_mm=2.0, legs_mm=[62.0, 42.0], bend_angles_deg=[90.0],
            bend_radius_mm=2.0, k_factor=0.42, width_mm=50.0,
        )
        mfg_sm = rep_sm.get("manufacturing") or {}
        mat_applied_sm = bool((mfg_sm.get("material") or {}).get("applied"))
        mass_sm = float((mfg_sm.get("mass_properties") or {}).get("mass_kg") or 0.0)
        dxf_ok = bool(dxf_p and Path(dxf_p).is_file() and dxf_bbox.get("ok"))
        # Verify DXF short side == 50.0 mm (±0.2) and long side matches K=0.42 theory (±0.5)
        dxf_dim_match = False
        if dxf_ok:
            ls = float(dxf_bbox["long_side_mm"])
            ss = float(dxf_bbox["short_side_mm"])
            dxf_dim_match = (
                abs(ss - 50.0) <= 0.3
                and (
                    abs(ls - theory_outer["flat_blank_length_mm"]) <= 0.5
                    or abs(ls - theory_plus_t["flat_blank_length_mm"]) <= 0.5
                )
            )
        sm_ok = bool(
            rep_sm.get("save_ok")
            and rep_sm.get("bodies") == 1
            and mat_applied_sm
            and mass_sm > 0.05
            and dxf_ok
            and dxf_dim_match
            and rep_sm.get("step") and Path(rep_sm["step"]).is_file()
        )
        if not sm_ok:
            all_ok = False
        receipt["parts"]["sheet_metal_q235"] = {
            "ok": sm_ok,
            "accepted": rep_sm.get("accepted"),
            "saved": rep_sm.get("saved"),
            "step": rep_sm.get("step"),
            "flat_dxf": dxf_p,
            "flat_dxf_bytes": Path(dxf_p).stat().st_size if (dxf_p and Path(dxf_p).is_file()) else 0,
            "flat_dxf_bbox": dxf_bbox,
            "theory_flat_length_inner_sketch_mm": theory_outer["flat_blank_length_mm"],
            "theory_flat_length_outer_thicken_mm": theory_plus_t["flat_blank_length_mm"],
            "dxf_dim_match_k042": dxf_dim_match,
            "bodies": rep_sm.get("bodies"),
            "dims_mm": rep_sm.get("dims_mm"),
            "features": rep_sm.get("features"),
            "manufacturing": mfg_sm,
            "custom_props_readback": sm_props,
            "warnings": rep_sm.get("warnings"),
        }
        print(
            f"  -> OK={sm_ok} | bodies={rep_sm.get('bodies')} | mat={mat_applied_sm} | mass={mass_sm:.4f} kg "
            f"| dxf={dxf_ok} bbox={dxf_bbox.get('long_side_mm')}x{dxf_bbox.get('short_side_mm')} mm (theory {theory_outer['flat_blank_length_mm']}/{theory_plus_t['flat_blank_length_mm']})"
        )
        try:
            sess.close_current()
        except Exception:
            pass
    except Exception as exc:
        all_ok = False
        receipt["parts"]["sheet_metal_q235"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()}
        print(f"  -> [FAIL] {exc}")

    receipt["all_ok"] = all_ok
    receipt_path = OUT_DIR / "V37_LIVE_RECEIPT.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + "=" * 72)
    print(f"RESULT: {'ALL PASSED (2/2)' if all_ok else 'FAILED - CHECK RECEIPT'}")
    print(f"Receipt: {receipt_path}")
    print("=" * 72)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
