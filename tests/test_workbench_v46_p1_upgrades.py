# -*- coding: utf-8 -*-
"""v4.6.1 P1 Engineering Upgrades Verification Suite (Zero COM / Zero Cloud Quota).

Covers:
  1. OpenCASCADE native `cut_sweep` (curved tangent line + 3-point arc swept groove cut) +
     `cosmetic_thread` & threaded-hole annotation dataflow (zero false unsupported-feature
     warnings, exact volume removal).
  2. Real OpenCASCADE B-rep fillet (`R`) & chamfer (`C×45°`) measurement, strict acceptance
     (structured `expected_fillets`/`expected_chamfers` + natural-language value mismatch detection
     while keeping backward compatibility on unchamfered plates), failure provenance mapping,
     and automatic A3 PDF + layered CAD DXF manufacturing dimension callouts (fillets/chamfers/threads).
  3. Multi-part 3D assembly clash intersection volume mesh extraction (`clash_overlays`) for
     both static clashes and prismatic motion-stroke clashes (and zero overhead on clean assemblies).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from core import nl_constraint_parser, occ_acceptance, occ_assembly, occ_builder
from drawing import dxf_drawing, gdt_engine, production_drawing


def _make_box_instruction(name: str, w: float = 40.0, h: float = 40.0, d: float = 20.0) -> dict:
    return {
        "version": "2.0",
        "name": name,
        "unit": "mm",
        "manufacturing": {"material": "45钢"},
        "features": [
            {
                "id": "B1",
                "op": "extrude",
                "plane": "front",
                "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": w, "h": h},
                "depth": d,
            }
        ],
    }


class TestV46P1Upgrades(unittest.TestCase):
    def test_1_occ_cut_sweep_and_cosmetic_thread_dataflow(self):
        with tempfile.TemporaryDirectory(prefix="aimr_p1_sweep_") as td:
            work_root = Path(td)
            # 80x50x20 mm solid block (80,000 mm³) with:
            # - Curved cut_sweep channel (6 mm wide x 4 mm deep) starting on right datum plane (x=0),
            #   running straight 40 mm along +X then a tangent 90° arc (R=15 mm) toward +Y!
            # - 2× M6 threaded holes (core drill Ø5.0, depth 12) at (20, 12) & (60, 12)
            # - Standalone cosmetic_thread M8×1.25-6H callout
            arc_r = 15.0
            arc_mid_x = round(40.0 + arc_r * math.sin(math.pi / 4.0), 6)
            arc_mid_y = round(40.0 - arc_r * math.cos(math.pi / 4.0), 6)
            instr = {
                "version": "2.0",
                "name": "P1_CutSweep_Thread_Block",
                "unit": "mm",
                "manufacturing": {"material": "45钢"},
                "features": [
                    {
                        "id": "BASE",
                        "op": "extrude",
                        "plane": "front",
                        "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": 80.0, "h": 50.0},
                        "depth": 20.0,
                    },
                    {
                        "id": "SW1",
                        "op": "cut_sweep",
                        "plane": "right",
                        "profile": {"type": "rect", "x": -20.0, "y": 22.0, "w": 4.0, "h": 6.0},
                        "path": {
                            "start": [0.0, 25.0, 18.0],
                            "segments": [
                                {"type": "line", "to": [40.0, 25.0, 18.0]},
                                {"type": "arc", "mid": [arc_mid_x, arc_mid_y, 18.0], "to": [55.0, 40.0, 18.0]},
                            ],
                        },
                        "verification_checks": ["swept_groove_volume"],
                    },
                    {
                        "id": "TH1",
                        "op": "hole",
                        "on": "BASE.top",
                        "type": "threaded",
                        "spec": "M6",
                        "diameter": 5.0,
                        "depth": 12.0,
                        "through": False,
                        "thread_callout": "M6-6H 深12",
                        "positions": [[20.0, 12.0], [60.0, 12.0]],
                    },
                    {
                        "id": "CT1",
                        "op": "cosmetic_thread",
                        "center_mm": [40.0, 12.0, 20.0],
                        "axis": [0.0, 0.0, -1.0],
                        "edge_diameter": 8.0,
                        "thread_diameter": 6.8,
                        "depth": 15.0,
                        "spec": "M8",
                        "thread_callout": "M8×1.25-6H",
                    },
                ],
            }
            res = occ_builder.build_part_occ(instr, out_dir=work_root / "part", project_root=work_root)
            self.assertEqual(res["bodies"], 1)
            self.assertTrue(any("cut_sweep" in op for op in res["built_ops"]), f"built_ops={res['built_ops']}")
            self.assertTrue(any("cosmetic_thread" in op for op in res["built_ops"]), f"built_ops={res['built_ops']}")
            self.assertEqual(res["warnings"], [], f"Unexpected warnings: {res['warnings']}")

            # Verify exact swept curved-channel volume removal:
            # block 80000 - groove (6*4*(40 + pi*15/2)) - 2*pi*2.5^2*12 ≈ 78003.28 mm³
            groove_len = 40.0 + (math.pi * arc_r * 0.5)
            expected_vol = 80.0 * 50.0 * 20.0 - (6.0 * 4.0 * groove_len) - (2.0 * math.pi * (2.5 ** 2) * 12.0)
            actual_vol = res["manufacturing"]["mass_properties"]["volume_mm3"]
            self.assertAlmostEqual(actual_vol, expected_vol, delta=45.0)

            # Verify thread annotations propagated cleanly into report & manufacturing dict
            t_anns = res.get("thread_annotations") or []
            self.assertGreaterEqual(len(t_anns), 2)
            callouts = [str(a.get("thread_callout") or a.get("spec") or "") for a in t_anns]
            self.assertTrue(any("M6" in s for s in callouts), f"Missing M6 thread annotation: {t_anns}")
            self.assertTrue(any("M8×1.25-6H" in s for s in callouts), f"Missing M8 cosmetic_thread annotation: {t_anns}")
            self.assertEqual(res["manufacturing"]["thread_annotations"], t_anns)

    def test_2_real_brep_fillet_chamfer_measurement_acceptance_and_drawing(self):
        with tempfile.TemporaryDirectory(prefix="aimr_p1_edge_") as td:
            work_root = Path(td)
            # 80x50x20 mm block with Ø14 through hole, R5 vertical corner fillets, C2 top chamfers, M10 cosmetic thread
            instr = {
                "version": "2.0",
                "name": "P1_EdgeFinish_Block",
                "unit": "mm",
                "manufacturing": {"material": "6061-T6"},
                "features": [
                    {
                        "id": "BASE",
                        "op": "extrude",
                        "plane": "front",
                        "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": 80.0, "h": 50.0},
                        "depth": 20.0,
                    },
                    {
                        "id": "H1",
                        "op": "hole",
                        "on": "BASE.top",
                        "type": "simple",
                        "diameter": 14.0,
                        "through": True,
                        "positions": [[40.0, 25.0]],
                    },
                    {
                        "id": "FIL1",
                        "op": "fillet",
                        "radius": 5.0,
                        "target": "BASE.vertical_corners",
                    },
                    {
                        "id": "CH1",
                        "op": "chamfer",
                        "distance": 2.0,
                        "target": "BASE.top_edges",
                    },
                    {
                        "id": "CT1",
                        "op": "cosmetic_thread",
                        "center_mm": [40.0, 25.0, 20.0],
                        "axis": [0.0, 0.0, -1.0],
                        "edge_diameter": 14.0,
                        "thread_diameter": 12.0,
                        "depth": 18.0,
                        "spec": "M10",
                        "thread_callout": "M10×1.5-6H",
                    },
                ],
            }
            res = occ_builder.build_part_occ(instr, out_dir=work_root / "edge_part", project_root=work_root)
            step_path = Path(res["step"])

            # 1. Measure real B-rep fillets and chamfers directly from STEP
            meas = occ_acceptance.measure_step_geometry(step_path)
            fillets = meas.get("fillets") or []
            chamfers = meas.get("chamfers") or []
            self.assertTrue(any(abs(f["radius_mm"] - 5.0) <= 0.15 and f["count"] == 4 for f in fillets), f"fillets={fillets}")
            self.assertTrue(any(abs(c["size_mm"] - 2.0) <= 0.2 and c["count"] >= 4 for c in chamfers), f"chamfers={chamfers}")

            # 2. Structured acceptance PASS for matching R5 & C2
            acc_ok = occ_acceptance.evaluate_step_acceptance(
                step_path,
                requirements={
                    "expected_dims_mm": [80.0, 50.0, 20.0],
                    "expected_fillets": [{"radius_mm": 5.0, "count": 4}],
                    "expected_chamfers": [{"size_mm": 2.0, "count": 4}],
                },
            )
            self.assertTrue(acc_ok["passed"], f"Expected PASS, got: {acc_ok}")
            self.assertEqual(acc_ok["status"], "PASS")

            # 3. Structured acceptance FAIL for wrong fillet radius R3 and wrong chamfer C1
            acc_bad_r = occ_acceptance.evaluate_step_acceptance(
                step_path,
                requirements={
                    "expected_dims_mm": [80.0, 50.0, 20.0],
                    "expected_fillets": [{"radius_mm": 3.0}],
                },
            )
            self.assertFalse(acc_bad_r["passed"])
            self.assertEqual(acc_bad_r["status"], "FAIL")
            self.assertIn("FILLET_RADIUS_MISMATCH", [f["code"] for f in acc_bad_r["failures"]])

            acc_bad_c = occ_acceptance.evaluate_step_acceptance(
                step_path,
                requirements={
                    "expected_dims_mm": [80.0, 50.0, 20.0],
                    "expected_chamfers": [{"size_mm": 1.0}],
                },
            )
            self.assertFalse(acc_bad_c["passed"])
            self.assertEqual(acc_bad_c["status"], "FAIL")
            self.assertIn("CHAMFER_SIZE_MISMATCH", [f["code"] for f in acc_bad_c["failures"]])

            # 4. Natural-language mismatch detection when STEP actually has fillets/chamfers
            acc_nl_mismatch = occ_acceptance.evaluate_step_acceptance(
                step_path,
                requirements_text="80x50x20铝块，中心Ø14通孔，四周外角圆角R3，顶面倒角C1",
            )
            self.assertFalse(acc_nl_mismatch["passed"])
            self.assertEqual(acc_nl_mismatch["status"], "FAIL")
            nl_codes = {f["code"] for f in acc_nl_mismatch["failures"]}
            self.assertIn("FILLET_RADIUS_MISMATCH", nl_codes)
            self.assertIn("CHAMFER_SIZE_MISMATCH", nl_codes)

            # 5. Structured MISSING failures on plain unchamfered block + provenance mapping
            plain = occ_builder.build_part_occ(_make_box_instruction("Plain_Block"), out_dir=work_root / "plain", project_root=work_root)
            acc_miss = occ_acceptance.evaluate_step_acceptance(
                plain["step"],
                requirements={
                    "expected_fillets": [{"radius_mm": 4.0}],
                    "expected_chamfers": [{"size_mm": 1.5}],
                },
            )
            self.assertFalse(acc_miss["passed"])
            self.assertEqual(acc_miss["status"], "FAIL")
            miss_codes = {f["code"] for f in acc_miss["failures"]}
            self.assertIn("FILLET_MISSING", miss_codes)
            self.assertIn("CHAMFER_MISSING", miss_codes)
            self.assertIn("FILLET_RADIUS_MISMATCH", nl_constraint_parser._FAILURE_CODE_TO_KINDS)
            self.assertIn("CHAMFER_SIZE_MISMATCH", nl_constraint_parser._FAILURE_CODE_TO_KINDS)

            # 6. Auto-annotation in manufacturing dimensions, A3 PDF, and layered CAD DXF
            mfg_dims = gdt_engine.extract_manufacturing_dimensions(
                meas,
                instruction=instr,
            )
            self.assertTrue(mfg_dims["fillets"], f"Missing fillets in mfg_dims: {mfg_dims}")
            self.assertTrue(mfg_dims["chamfers"], f"Missing chamfers in mfg_dims: {mfg_dims}")
            self.assertTrue(mfg_dims["threads"], f"Missing threads in mfg_dims: {mfg_dims}")
            joined_callouts = " | ".join(mfg_dims["dimension_callouts"])
            self.assertIn("R5", joined_callouts)
            self.assertIn("C2", joined_callouts)
            self.assertIn("M10×1.5-6H", joined_callouts)

            drw = production_drawing.render_production_drawing_pdf(
                part_name="P1_EdgeFinish_Block",
                drawing_no="P1-EF-01",
                step_path=step_path,
                material="6061-T6",
                material_source="user_explicit",
                instruction=instr,
                export_dxf=True,
                render_png_preview=False,
                project_root=work_root,
            )
            self.assertTrue(Path(drw["pdf_path"]).is_file())
            self.assertTrue(Path(drw["dxf_path"]).is_file())
            self.assertEqual(drw["layout"]["overlap_count"], 0)
            dxf_check = dxf_drawing.verify_dxf_drawing(drw["dxf_path"])
            self.assertTrue(dxf_check["ok"], f"DXF verify failed: {dxf_check}")
            dxf_text = Path(drw["dxf_path"]).read_text(encoding="utf-8", errors="ignore")
            self.assertIn("R5", dxf_text)
            self.assertIn("C2", dxf_text)
            self.assertIn("M10", dxf_text)

    def test_3_assembly_clash_3d_highlight_mesh_static_and_motion(self):
        with tempfile.TemporaryDirectory(prefix="aimr_p1_clash_") as td:
            work_root = Path(td)

            # A. Static clash: two 20x20x20 cubes overlapping in a 10x10x10 = 1000 mm³ region
            cube_a = _make_box_instruction("Cube_A", 20.0, 20.0, 20.0)
            cube_b = _make_box_instruction("Cube_B", 20.0, 20.0, 20.0)
            static_rep = occ_assembly.build_occ_assembly(
                "P1_Static_Clash_Asm",
                [
                    {"id": "part_a", "name": "底座块 A", "instruction": cube_a, "pos_mm": [0.0, 0.0, 0.0]},
                    {"id": "part_b", "name": "压块 B", "instruction": cube_b, "pos_mm": [10.0, 10.0, 10.0]},
                ],
                check_interference=True,
                out_dir=work_root / "static_clash",
                project_root=work_root,
            )
            self.assertEqual(static_rep["interference_status"], "INTERFERENCE_DETECTED")
            self.assertGreaterEqual(static_rep["clash_overlay_count"], 1)
            self.assertIn("clash_3d_highlight", static_rep["engine_capabilities"])

            static_mesh = json.loads(Path(static_rep["mesh_json"]).read_text(encoding="utf-8"))
            overlays = static_mesh.get("clash_overlays") or []
            self.assertEqual(len(overlays), 1)
            ov = overlays[0]
            self.assertEqual(ov["kind"], "static_clash")
            self.assertGreater(ov["triangle_count"], 0)
            self.assertGreater(ov["edge_segment_count"], 0)
            self.assertAlmostEqual(ov["volume_mm3"], 1000.0, delta=5.0)
            self.assertEqual(ov["color"], [0.96, 0.12, 0.14])

            # B. Motion-stroke clash: initially clear (5 mm gap along X), slides +15 mm into stop_block
            motion_rep = occ_assembly.build_occ_assembly(
                "P1_Motion_Clash_Asm",
                [
                    {"id": "stop_block", "name": "限位块", "instruction": cube_a, "pos_mm": [25.0, 0.0, 0.0]},
                    {"id": "slider", "name": "滑块", "instruction": cube_b, "pos_mm": [0.0, 0.0, 0.0]},
                ],
                check_interference=True,
                motion_joints=[
                    {
                        "id": "J1",
                        "label": "X向滑移行程",
                        "type": "prismatic",
                        "parts": ["slider"],
                        "axis": "x",
                        "min_val": 0.0,
                        "max_val": 15.0,
                        "steps": 4,
                    }
                ],
                out_dir=work_root / "motion_clash",
                project_root=work_root,
            )
            self.assertEqual(motion_rep["interference_status"], "CLEARANCE_OK")
            self.assertEqual(motion_rep["motion_status"], "INTERFERENCE_DETECTED")
            self.assertGreaterEqual(motion_rep["clash_overlay_count"], 1)

            motion_mesh = json.loads(Path(motion_rep["mesh_json"]).read_text(encoding="utf-8"))
            m_overlays = motion_mesh.get("clash_overlays") or []
            self.assertTrue(any(c["kind"] == "motion_clash" and c["triangle_count"] > 0 for c in m_overlays), f"m_overlays={m_overlays}")
            # At 100% stroke (15 mm), overlap is (20+15 - 25) * 20 * 20 = 10 * 20 * 20 = 4000 mm³
            worst = max(m_overlays, key=lambda c: c["volume_mm3"])
            self.assertAlmostEqual(worst["station_fraction"], 1.0, delta=0.01)
            self.assertAlmostEqual(worst["volume_mm3"], 4000.0, delta=15.0)

            # C. Clean assembly produces zero clash overlays (zero overhead)
            clean_rep = occ_assembly.build_occ_assembly(
                "P1_Clean_Asm",
                [
                    {"id": "p1", "name": "块1", "instruction": cube_a, "pos_mm": [0.0, 0.0, 0.0]},
                    {"id": "p2", "name": "块2", "instruction": cube_b, "pos_mm": [30.0, 0.0, 0.0]},
                ],
                check_interference=True,
                out_dir=work_root / "clean",
                project_root=work_root,
            )
            self.assertEqual(clean_rep["interference_status"], "CLEARANCE_OK")
            self.assertEqual(clean_rep["clash_overlay_count"], 0)
            clean_mesh = json.loads(Path(clean_rep["mesh_json"]).read_text(encoding="utf-8"))
            self.assertEqual(clean_mesh.get("clash_overlays"), [])

    def test_4_open_concave_exterior_arc_not_misclassified_as_hole(self):
        """Open (<175 deg) exterior concave profile arcs & corner blends must not be misclassified as holes."""
        from src.core import occ_step_measurement

        # Unit check on angular interval union mod 2*pi:
        # - Two circumferentially split 180° faces of a real hole -> 360° (kept)
        self.assertAlmostEqual(
            occ_step_measurement._merged_angular_sweep_deg([(0.0, math.pi), (math.pi, 2.0 * math.pi)]),
            360.0,
            delta=0.1,
        )
        # - Two axially split faces of the SAME 90° concave corner fillet -> 90° (NOT 180°, excluded!)
        self.assertAlmostEqual(
            occ_step_measurement._merged_angular_sweep_deg([(-0.5, -0.5 + math.pi / 2), (-0.5, -0.5 + math.pi / 2)]),
            90.0,
            delta=0.1,
        )
        # - Live OpenCASCADE curved concave-arc arm with 1 real Ø12 through-bore
        with tempfile.TemporaryDirectory(prefix="aimr_concave_arc_") as td:
            work_root = Path(td)
            # Rectangular 60x30 plate with a large R50 concave scallop on top (center=(30, 75), ~60° sweep) + 1 Ø12 hole
            cx, cy, rad = 30.0, 75.0, 50.0
            dy = math.sqrt(rad ** 2 - 20.0 ** 2)  # at x=10 and x=50, y = 75 - sqrt(2100) ≈ 29.174
            y_arc = cy - dy
            instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Concave_Scallop_Arm",
                "features": [
                    {
                        "id": "BODY",
                        "op": "extrude",
                        "plane": "front",
                        "depth": 10.0,
                        "profile": {
                            "type": "path",
                            "start": [0.0, 0.0],
                            "segments": [
                                {"type": "line", "to": [60.0, 0.0]},
                                {"type": "line", "to": [60.0, y_arc]},
                                {"type": "line", "to": [50.0, y_arc]},
                                {"type": "arc", "to": [10.0, y_arc], "center": [cx, cy], "clockwise": True},
                                {"type": "line", "to": [0.0, y_arc]},
                                {"type": "line", "to": [0.0, 0.0]},
                            ],
                        },
                    },
                    {
                        "id": "BORE",
                        "op": "cut",
                        "plane": "front",
                        "from_plane": True,
                        "start_offset": 10.0,
                        "through": True,
                        "profile": {"type": "circle", "cx": 30.0, "cy": 12.0, "r": 6.0},
                    },
                ],
            }
            built = occ_builder.build_part_occ(instr, out_dir=work_root / "part", project_root=work_root)
            meas = occ_step_measurement.measure_step_geometry(built["step"])
            self.assertEqual(len(meas["holes"]), 1, f"Open R50 exterior arc leaked into holes: {meas['holes']}")
            self.assertAlmostEqual(meas["holes"][0]["diameter_mm"], 12.0, delta=0.05)
            acc = occ_acceptance.evaluate_step_acceptance(built["step"], instruction=instr)
            self.assertTrue(acc["passed"], f"Curved concave-arc part should pass acceptance: {acc['failures']}")


if __name__ == "__main__":
    unittest.main()
