# -*- coding: utf-8 -*-
"""Regression suite for aimr-cad v1.7.1 — 6 real-world kernel upgrades harvested from the
125-instance Industrial Mechanical Systems Trilogy (zero COM / cross-platform Ubuntu + Windows)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core import (  # noqa: E402
    cnc_cost_planner,
    compiler,
    factory_release_pack,
    manufacturing_primitives as mfg_prim,
    occ_acceptance,
    occ_assembly,
    occ_builder,
    schema,
)


class TestV171TrilogyKernelUpgrades(unittest.TestCase):
    # ------------------------------------------------------------------
    # Upgrade #1: op: "hole" supports negative start_offset cleanly
    # ------------------------------------------------------------------
    def test_1_hole_negative_start_offset_schema_compiler_and_occ_build(self):
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "V171_NegStartOffsetHole",
            "manufacturing": {"material": "6061_T6"},
            "features": [
                {
                    "id": "BLOCK",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": -40.0,
                    "profile": {"type": "rect", "x": -30.0, "y": -25.0, "w": 60.0, "h": 50.0},
                    "depth": 40.0,
                },
                # Negative start_offset on plane="right" drilling inward along +X (reverse=True)
                {
                    "id": "SIDE_HOLE_NEG_X",
                    "op": "hole",
                    "plane": "right",
                    "start_offset": -30.0,
                    "reverse": True,
                    "diameter": 12.0,
                    "depth": 20.0,
                    "positions": [[0.0, -20.0]],
                },
                # Negative start_offset on plane="front" drilling upward along +Z (reverse=True)
                {
                    "id": "BOTTOM_HOLE_NEG_Z",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": -40.0,
                    "reverse": True,
                    "diameter": 10.0,
                    "depth": 15.0,
                    "positions": [[15.0, 0.0]],
                },
            ],
        }
        norm = schema.validate_instruction(instr)
        plan = compiler.compile_plan(norm)
        l1_errs = [i for i in plan["issues"] if i["severity"] == "error"]
        self.assertEqual(l1_errs, [], f"L1 should pass: {l1_errs}")

        with tempfile.TemporaryDirectory(prefix="aimr_v171_neghole_") as td:
            built = occ_builder.build_part_occ(norm, out_dir=Path(td))
            self.assertTrue(built["ok"], built)
            meas = occ_acceptance.measure_step_geometry(built["step"])
            self.assertEqual(meas["body_count"], 1)
            hole_ds = sorted(round(h["diameter_mm"], 1) for h in (meas.get("holes") or []))
            self.assertIn(10.0, hole_ds)
            self.assertIn(12.0, hole_ds)

    # ------------------------------------------------------------------
    # Upgrade #2: Connected-component graph check for DISJOINT_MERGED_BODY
    # ------------------------------------------------------------------
    def test_2_connected_component_disjoint_merged_body_check(self):
        # Connecting rod declared BIG_END -> SMALL_END -> SHANK_BEAM (bridge declared LAST!)
        conrod_bridged = {
            "version": "2.0",
            "unit": "mm",
            "name": "V171_ConRod_BridgeDeclaredLast",
            "features": [
                {"id": "BIG_END", "op": "extrude", "plane": "front", "start_offset": 0.0, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 24.0}, "depth": 20.0, "merge": False},
                {"id": "SMALL_END", "op": "extrude", "plane": "front", "start_offset": 0.0, "profile": {"type": "circle", "cx": 0.0, "cy": 100.0, "r": 14.0}, "depth": 20.0, "merge": True},
                {"id": "SHANK_BEAM", "op": "extrude", "plane": "front", "start_offset": 2.0, "profile": {"type": "rect", "x": -8.0, "y": 15.0, "w": 16.0, "h": 76.0}, "depth": 16.0, "merge": True},
            ],
        }
        norm_ok = schema.validate_instruction(conrod_bridged)
        plan_ok = compiler.compile_plan(norm_ok)
        disjoint_ok = [i for i in plan_ok["issues"] if i["code"] == "DISJOINT_MERGED_BODY"]
        self.assertEqual(disjoint_ok, [], f"Bridged connecting rod must NOT false-trigger DISJOINT_MERGED_BODY: {disjoint_ok}")

        # Genuinely floating body MUST still be caught!
        floating_bad = {
            "version": "2.0",
            "unit": "mm",
            "name": "V171_TrulyFloating",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "start_offset": 0.0, "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": 40.0, "h": 40.0}, "depth": 10.0, "merge": False},
                {"id": "FLOATER", "op": "extrude", "plane": "front", "start_offset": 25.0, "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": 20.0, "h": 20.0}, "depth": 10.0, "merge": True},
            ],
        }
        norm_bad = schema.validate_instruction(floating_bad)
        plan_bad = compiler.compile_plan(norm_bad)
        self.assertTrue(
            any(i["severity"] == "error" and i["code"] == "DISJOINT_MERGED_BODY" for i in plan_bad["issues"]),
            f"Floating body must still trigger DISJOINT_MERGED_BODY: {plan_bad['issues']}",
        )

    # ------------------------------------------------------------------
    # Upgrade #3: S10 single-seam rotated analytical cylinder for op="helix" mode="add"
    # ------------------------------------------------------------------
    def test_3_helix_add_mode_uses_single_seam_cylinder_cleanly(self):
        helix_add_shaft = {
            "version": "2.0",
            "unit": "mm",
            "name": "V171_HelixAddShaft",
            "manufacturing": {"material": "40Cr_QT"},
            "features": [
                {"id": "CORE", "op": "extrude", "plane": "right", "start_offset": 0.0, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 6.5}, "depth": 50.0},
                {
                    "id": "THREAD_RIDGE",
                    "op": "helix",
                    "mode": "add",
                    "plane": "right",
                    "start_offset": 5.0,
                    "cx": 0.0,
                    "cy": 0.0,
                    "diameter": 13.6,
                    "pitch": 8.0,
                    "revolutions": 4.0,
                    "section": {"type": "polygon", "points": [[-0.8, -1.4], [1.2, -0.8], [1.2, 0.8], [-0.8, 1.4]]},
                },
            ],
        }
        with tempfile.TemporaryDirectory(prefix="aimr_v171_helix_") as td:
            built = occ_builder.build_part_occ(helix_add_shaft, out_dir=Path(td))
            self.assertTrue(built["ok"], built)
            meas = occ_acceptance.measure_step_geometry(built["step"])
            self.assertEqual(meas["body_count"], 1)
            # Exact OD = 13.6/2 + 1.2 = 8.0 mm radius -> 16.0 mm diameter
            self.assertAlmostEqual(meas["dims_mm"][1], 16.0, delta=0.15)
            self.assertAlmostEqual(meas["dims_mm"][2], 16.0, delta=0.15)

    # ------------------------------------------------------------------
    # Upgrade #4: Non-billet process detection & BSpline surface fix in CNC planner
    # ------------------------------------------------------------------
    def test_4_cnc_non_billet_detection_ball_spring_tube_vs_milled(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v171_cnc_") as td:
            tdp = Path(td)
            # 4A: Precision steel ball -> COTS_BEARING_BALL
            b_ball = occ_builder.build_part_occ({
                "version": "2.0", "unit": "mm", "name": "Test_Ball",
                "features": [{"id": "S", "op": "sphere", "plane": "front", "center": [0, 0], "diameter": 10.0}],
            }, out_dir=tdp / "ball")
            r_ball = cnc_cost_planner.estimate_cnc_manufacturing(b_ball["step"], material="40Cr_QT")
            adv_ball = r_ball["process_plan"]["alternative_process_advisory"]
            self.assertIsNotNone(adv_ball)
            self.assertEqual(adv_ball["category"], "COTS_BEARING_BALL")
            self.assertTrue(r_ball["process_plan"]["non_billet_process_detected"])

            # 4B: Helical spring -> CNC_SPRING_COILING + BSpline area > 75% (not 0%!)
            b_spr = occ_builder.build_part_occ({
                "version": "2.0", "unit": "mm", "name": "Test_Spring",
                "features": [{
                    "id": "SP", "op": "helix", "mode": "add", "plane": "front",
                    "cx": 0, "cy": 0, "diameter": 12.0, "pitch": 4.0, "revolutions": 5.0,
                    "section": {"type": "circle", "diameter": 1.6},
                }],
            }, out_dir=tdp / "spring")
            r_spr = cnc_cost_planner.estimate_cnc_manufacturing(b_spr["step"], material="40Cr_QT")
            self.assertGreater(r_spr["geometry_analysis"]["bspline_area_pct"], 75.0)
            self.assertGreater(r_spr["geometry_analysis"]["freeform_area_pct"], 75.0)
            adv_spr = r_spr["process_plan"]["alternative_process_advisory"]
            self.assertIsNotNone(adv_spr)
            self.assertEqual(adv_spr["category"], "CNC_SPRING_COILING")

            # 4C: 3D bent hollow tube -> CNC_TUBE_BENDING
            b_pipe = occ_builder.build_part_occ({
                "version": "2.0", "unit": "mm", "name": "Test_Pipe3D",
                "features": [{
                    "id": "P3D", "op": "sweep", "plane": "front",
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 5.0},
                    "wall_thickness": 1.5,
                    "path": {"points": [[0, 0, 0], [0, 0, 60], [60, 0, 60], [60, 70, 60]], "bend_radius": 14.0},
                }],
            }, out_dir=tdp / "pipe")
            r_pipe = cnc_cost_planner.estimate_cnc_manufacturing(b_pipe["step"], material="304")
            adv_pipe = r_pipe["process_plan"]["alternative_process_advisory"]
            self.assertIsNotNone(adv_pipe, r_pipe["geometry_analysis"])
            self.assertEqual(adv_pipe["category"], "CNC_TUBE_BENDING")

            # 4D: Normal CNC milled block -> NO non-billet advisory
            b_blk = occ_builder.build_part_occ({
                "version": "2.0", "unit": "mm", "name": "Test_MilledBlock",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}, "depth": 20},
                    {"id": "H", "op": "hole", "on": "B.top", "diameter": 8, "through": True, "positions": [[15, 20], [45, 20]]},
                ],
            }, out_dir=tdp / "block")
            r_blk = cnc_cost_planner.estimate_cnc_manufacturing(b_blk["step"], material="6061_T6")
            self.assertFalse(r_blk["process_plan"]["non_billet_process_detected"])
            self.assertIsNone(r_blk["process_plan"]["alternative_process_advisory"])

    # ------------------------------------------------------------------
    # Upgrade #5: C360 Brass & POM catalog material density without breaking unknown-grade guard
    # ------------------------------------------------------------------
    def test_5_c360_brass_and_pom_catalog_resolution_preserving_unknown_guards(self):
        c360 = mfg_prim.resolve_sw_material("C360_Brass")
        self.assertTrue(c360["known_in_catalog"])
        self.assertEqual(c360["canonical_key"], "C360")
        self.assertAlmostEqual(c360["density_kg_m3"], 8500.0, delta=1.0)

        pom = mfg_prim.resolve_sw_material("POM")
        self.assertTrue(pom["known_in_catalog"])
        self.assertEqual(pom["canonical_key"], "POM")
        self.assertAlmostEqual(pom["density_kg_m3"], 1410.0, delta=1.0)

        # Red Line #6 guard: distinct non-catalog grades MUST remain unknown_grade!
        for raw_unknown in ("H62 黄铜", "TC4", "316L 不锈钢", "PEEK", "Inconel 718"):
            u = mfg_prim.resolve_sw_material(raw_unknown)
            self.assertFalse(u["known_in_catalog"], f"{raw_unknown} must stay unknown_grade: {u}")
            self.assertEqual(u["grade_status"], "unknown_grade")

    # ------------------------------------------------------------------
    # Upgrade #6: Multi-body assembly/COTS DFM exemption + 07_Interactive_3D_and_Visual_QA
    # ------------------------------------------------------------------
    def test_6_release_pack_exemptions_and_visual_qa_folder_verified(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v171_rel_") as td:
            root = Path(td)
            out_dir = root / "output" / "v171_pack_test"
            out_dir.mkdir(parents=True, exist_ok=True)

            # Build 2 simple clean custom parts + 1 COTS-named STEP + 1 multi-body assembly STEP
            p1 = occ_builder.build_part_occ({
                "version": "2.0", "unit": "mm", "name": "01_Custom_Plate",
                "manufacturing": {"material": "6061_T6"},
                "features": [{"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}, "depth": 12}],
            }, out_dir=out_dir / "p1")
            p2 = occ_builder.build_part_occ({
                "version": "2.0", "unit": "mm", "name": "GB70_1_SHCS_M8x25",
                "features": [
                    {"id": "HD", "op": "extrude", "plane": "front", "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 6.5}, "depth": 8},
                    {"id": "SH", "op": "extrude", "plane": "front", "start_offset": 8.0, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 4.0}, "depth": 25},
                ],
            }, out_dir=out_dir / "p2")

            asm = occ_assembly.build_occ_assembly(
                assembly_name="Test_V171_2inst_Assembly",
                parts=[
                    {"id": "P1", "name": "01_Custom_Plate", "step_path": p1["step"], "material": "6061_T6", "pos_mm": [0, 0, 0], "rot_deg": [0, 0, 0]},
                    {"id": "P2", "name": "GB70_1_SHCS_M8x25", "step_path": p2["step"], "material": "40Cr_QT", "pos_mm": [80, 0, 0], "rot_deg": [0, 0, 0]},
                ],
                out_dir=out_dir / "asm",
                project_root=root,
            )
            asm_step = asm.get("step") or asm.get("step_path") or asm.get("assembly_step")

            # Create genuine valid-header HTML, PNG, and GLB visual QA assets inside output/
            qa_html = out_dir / "viewer_3d.html"
            qa_html.write_text("<!DOCTYPE html><html><body>AIMR 3D</body></html>", encoding="utf-8")
            qa_png = out_dir / "cutaway_qa.png"
            qa_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
            qa_glb = out_dir / "model.glb"
            qa_glb.write_bytes(b"glTF\x02\x00\x00\x00" + b"\x00" * 16)

            pkg = factory_release_pack.build_factory_release_package(
                project_name="V171_Test_Release",
                artifact_paths=[p1["step"], p2["step"], asm_step, qa_html, qa_png, qa_glb],
                custom_parts=[{
                    "name": "01_Custom_Plate",
                    "material": "6061_T6",
                    "heat_treatment": "T6 固溶时效",
                    "general_tolerance": "GB/T 1804-m",
                    "qty": 1,
                }],
                auto_generate_drawings=False,
                project_root=root,
            )
            self.assertTrue(Path(pkg["zip_path"]).is_file(), pkg)
            # Assembly & COTS STEPs MUST be exempted -> total_fail == 0 and NOT DFM_BLOCKED!
            self.assertEqual(pkg["dfm_summary"]["total_fail"], 0, pkg["dfm_summary"])
            self.assertNotEqual(pkg["readiness_status"], "DFM_BLOCKED")
            import zipfile
            with zipfile.ZipFile(pkg["zip_path"], "r") as zf:
                dfm_receipt = json.loads(zf.read("06_DFM_Receipt/DFM_AUDIT_SUMMARY.json").decode("utf-8"))
            exempt_reasons = {r.get("exempt_reason") for r in dfm_receipt["step_reports"] if r.get("exempt_reason")}
            self.assertIn("COTS_PURCHASED_HARDWARE", exempt_reasons)
            self.assertIn("MULTI_BODY_ASSEMBLY_STEP", exempt_reasons)
            # Precision guard: custom machined housings with 'Bearing' or 'Nut' in name must NOT match COTS regex!
            self.assertIsNone(factory_release_pack._COTS_STEP_NAME_RE.search("02_Fixed_Bearing_Block"))
            self.assertIsNone(factory_release_pack._COTS_STEP_NAME_RE.search("09_Leadscrew_Nut_Flange"))
            self.assertIsNotNone(factory_release_pack._COTS_STEP_NAME_RE.search("Bearing_6002_15x32x9"))
            self.assertIsNotNone(factory_release_pack._COTS_STEP_NAME_RE.search("GB70_1_SHCS_M8x25"))

            # 07_Interactive_3D_and_Visual_QA folder must contain all 3 visual QA files & verify cleanly
            self.assertEqual(pkg["folder_counts"].get("07_Interactive_3D_and_Visual_QA"), 3)
            ver = factory_release_pack.verify_release_package_zip(pkg["zip_path"], project_root=root)
            self.assertTrue(ver["ok"], ver)
            self.assertTrue(ver["crc_ok"])
            self.assertTrue(ver["cross_file_checks"]["folder_counts_ok"])
            self.assertEqual(ver["issues"], [])


if __name__ == "__main__":
    unittest.main()
