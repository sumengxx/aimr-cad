# -*- coding: utf-8 -*-
"""Comprehensive offline & API unit tests for v3.7.0 Production-Grade Manufacturing Primitives."""

from __future__ import annotations

import math
import site
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_RT = PROJECT_ROOT / "output" / "software_v01_runtime"
if _RT.is_dir():
    site.addsitedir(str(_RT))

from fastapi.testclient import TestClient

from core import compiler, feature_layering, intent_ir, manufacturing_primitives as mfg, schema
from validation import dfm_audit
import run_web


class TestManufacturingPrimitivesV37(unittest.TestCase):
    """Test real SW material DB mapping, enterprise props, GB holes, SKF undercuts, and sheet-metal math."""

    def test_01_material_resolution_and_db_lookup(self):
        cat = mfg.get_mfg_primitives_catalog()
        self.assertEqual(cat["engine_version"], "3.7.0")
        for key in ("Q235", "Q355", "45", "40Cr", "304", "6061", "7075", "HT200", "ABS"):
            info = mfg.resolve_sw_material(key)
            self.assertEqual(info["canonical_key"], key)
            self.assertGreater(info["density_kg_m3"], 900.0)
            self.assertTrue(info["sw_material_name"])
            if cat["installed_sw_material_db"]:
                self.assertTrue(info["verified_in_installed_db"], f"{key} should match installed .sldmat")

        # Common Chinese / industry aliases
        self.assertEqual(mfg.resolve_sw_material("45钢")["canonical_key"], "45")
        self.assertEqual(mfg.resolve_sw_material("SUS304不锈钢")["canonical_key"], "304")
        self.assertEqual(mfg.resolve_sw_material("6061-T6铝合金")["canonical_key"], "6061")
        self.assertEqual(mfg.resolve_sw_material("灰铸铁HT200")["canonical_key"], "HT200")

    def test_02_enterprise_custom_properties(self):
        props = mfg.build_standard_custom_properties(
            part_name="输出轴",
            material="45",
            drawing_no="AIMR-SH-001",
            process="车削 + 精磨",
            model_filename="output_shaft.sldprt",
        )
        self.assertEqual(len(props), 19)
        self.assertEqual(props["图号"], "AIMR-SH-001")
        self.assertEqual(props["DrawingNo"], "AIMR-SH-001")
        self.assertIn("45", props["材料"])
        self.assertIn("GB/T 699", props["材料"])
        self.assertEqual(props["重量"], '"SW-Mass@output_shaft.sldprt"')
        self.assertEqual(props["未注公差"], "GB/T 1804-m")
        self.assertIn("调质", props["热处理"])

    def test_03_gb_hole_wizard_specs(self):
        tap = mfg.resolve_gb_hole_wizard_spec("M8", hole_kind="tapped", thread_depth_mm=12.0, through=False)
        self.assertEqual(tap["tap_drill_diameter_mm"], 6.8)
        self.assertEqual(tap["pitch_mm"], 1.25)
        self.assertAlmostEqual(tap["lead_in_allowance_mm"], 4.38, places=2)
        self.assertAlmostEqual(tap["recommended_drill_depth_mm"], 16.38, places=2)
        self.assertEqual(tap["sw_hole_wizard_hint"]["size"], "M8")
        self.assertEqual(tap["sw_hole_wizard_hint"]["standard_index"], 7)

        tap_thru = mfg.resolve_gb_hole_wizard_spec("M10", hole_kind="tapped", through=True)
        self.assertTrue(tap_thru["through"])
        self.assertIsNone(tap_thru["recommended_drill_depth_mm"])
        self.assertIn("贯通", tap_thru["drawing_callout"])

        cb = mfg.resolve_gb_hole_wizard_spec("M10", hole_kind="counterbore")
        self.assertEqual(cb["clearance_diameter_mm"], 11.0)
        self.assertEqual(cb["cbore_diameter_mm"], 17.5)
        self.assertEqual(cb["cbore_depth_mm"], 10.6)

        clr = mfg.resolve_gb_hole_wizard_spec("M12", hole_kind="clearance")
        self.assertEqual(clr["clearance_diameter_mm"], 13.5)

        with self.assertRaises(ValueError):
            mfg.resolve_gb_hole_wizard_spec("M99")

    def test_04_skf_shaft_undercut_spec(self):
        uc_f = mfg.skf_shaft_shoulder_spec(
            shaft_d_mm=55.0,
            bearing_code="30211",
            z_shoulder_mm=50.0,
            journal_side="negative",
            shoulder_d_mm=68.0,
            undercut_form="F",
        )
        self.assertEqual(uc_f["groove_width_b_mm"], 4.0)
        self.assertEqual(uc_f["groove_depth_t_mm"], 0.5)
        self.assertEqual(uc_f["face_relief_depth_f_mm"], 0.3)
        self.assertEqual(uc_f["max_allowed_fillet_ra_mm"], 1.5)
        self.assertEqual(uc_f["recommended_shaft_fit"], "m6")
        self.assertIsNone(uc_f["bearing_mismatch_note"])
        pts = uc_f["revolve_profile_rz_mm"]
        self.assertEqual(len(pts), 5)
        # Verify cut cuts into journal radius (27.5 - 0.5 = 27.0) and slightly past z_shoulder (50.3)
        r_vals = [p[0] for p in pts]
        z_vals = [p[1] for p in pts]
        self.assertAlmostEqual(min(r_vals), 27.0, places=3)
        self.assertGreater(max(r_vals), 27.5)
        self.assertAlmostEqual(min(z_vals), 46.0, places=3)
        self.assertAlmostEqual(max(z_vals), 50.3, places=3)

        uc_e = mfg.skf_shaft_shoulder_spec(shaft_d_mm=30.0, bearing_code="6206", undercut_form="E")
        self.assertEqual(uc_e["face_relief_depth_f_mm"], 0.0)
        self.assertEqual(uc_e["groove_width_b_mm"], 2.5)

        uc_mis = mfg.skf_shaft_shoulder_spec(shaft_d_mm=40.0, bearing_code="30211")
        self.assertIsNotNone(uc_mis["bearing_mismatch_note"])

    def test_05_sheet_metal_k_factor_flat_blank(self):
        # 90-deg L-bracket: legs [60, 40], t=2.0, R=2.0, K=0.42
        res = mfg.compute_sheet_metal_flat_blank(
            thickness_mm=2.0, legs_mm=[60.0, 40.0], bend_angles_deg=[90.0],
            bend_radius_mm=2.0, k_factor=0.42, width_mm=50.0,
        )
        expected_ba = math.radians(90.0) * (2.0 + 0.42 * 2.0)
        expected_ossb = (2.0 + 2.0) * math.tan(math.radians(45.0))
        expected_bd = 2.0 * expected_ossb - expected_ba
        expected_flat = 100.0 - expected_bd
        self.assertAlmostEqual(res["total_bend_allowance_mm"], expected_ba, places=3)
        self.assertAlmostEqual(res["total_bend_deduction_mm"], expected_bd, places=3)
        self.assertAlmostEqual(res["flat_blank_length_mm"], expected_flat, places=3)
        self.assertTrue(res["is_standard_gb708_thickness"])
        self.assertTrue(res["dfm_limits"]["bend_radius_ok"])
        self.assertTrue(res["dfm_limits"]["all_flanges_ok"])
        self.assertEqual(res["dfm_limits"]["min_hole_to_bend_mm"], 7.0)
        self.assertEqual(res["dfm_limits"]["min_flange_height_mm"], 10.0)

        # Violation case: R < t and too-short flange
        bad = mfg.compute_sheet_metal_flat_blank(
            thickness_mm=3.0, legs_mm=[8.0, 40.0], bend_radius_mm=1.5, k_factor=0.42,
        )
        self.assertFalse(bad["dfm_limits"]["bend_radius_ok"])
        self.assertFalse(bad["dfm_limits"]["all_flanges_ok"])

        with self.assertRaises(ValueError):
            mfg.compute_sheet_metal_flat_blank(thickness_mm=2.0, legs_mm=[50.0, 50.0], k_factor=0.85)

    def test_06_schema_layering_compiler_dfm_sheet_metal_e2e(self):
        # 6a. Open-profile bent sheet-metal L-bracket
        instr_bent = {
            "version": "2.0",
            "unit": "mm",
            "name": "SM_L_Bracket_Q235",
            "manufacturing": {
                "material": "Q235",
                "drawing_no": "AIMR-SM-01",
                "process": "激光下料 + 数控折弯",
                "general_tolerance": "GB/T 1804-m",
            },
            "features": [
                {
                    "id": "SM1",
                    "op": "sheet_metal_base",
                    "plane": "front",
                    "bend_points": [[0, 40], [0, 0], [60, 0]],
                    "width": 50.0,
                    "thickness": 2.0,
                    "bend_radius": 2.0,
                    "k_factor": 0.42,
                    "export_flat_dxf": True,
                }
            ],
        }
        norm = schema.validate_instruction(instr_bent)
        self.assertEqual(norm["manufacturing"]["material"], "Q235")
        self.assertEqual(norm["features"][0]["op"], "sheet_metal_base")
        ordered, meta = feature_layering.plan_execution_order(norm["features"])
        self.assertEqual(meta[0]["layer"], feature_layering.LAYER_BODY)
        plan = compiler.compile_plan(norm)
        errors = [x for x in plan["issues"] if x["severity"] == "error"]
        self.assertEqual(errors, [])
        intent = intent_ir.build_intent(norm, plan=plan)
        self.assertEqual(intent["features"][0]["role"], "body")

        dfm = dfm_audit.audit_instruction_dfm(norm, process="sheet_metal")
        self.assertEqual(dfm["fail_count"], 0)
        self.assertEqual(dfm["grade"], "READY_FOR_QUOTE")

        # 6b. Closed-profile flat sheet-metal plate + hole referencing SM1.top
        instr_flat = {
            "version": "2.0",
            "unit": "mm",
            "name": "SM_Flat_Plate",
            "features": [
                {
                    "id": "SM1",
                    "op": "sheet_metal_base",
                    "plane": "front",
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 50},
                    "thickness": 2.0,
                    "bend_radius": 2.0,
                },
                {
                    "id": "H1",
                    "op": "hole",
                    "on": "SM1.top",
                    "diameter": 6.6,
                    "through": True,
                    "positions": [[20, 20]],
                },
            ],
        }
        norm_flat = schema.validate_instruction(instr_flat)
        ordered_flat, _ = feature_layering.plan_execution_order(norm_flat["features"])
        self.assertEqual([f["id"] for f in ordered_flat], ["SM1", "H1"])
        plan_flat = compiler.compile_plan(norm_flat)
        self.assertEqual([x for x in plan_flat["issues"] if x["severity"] == "error"], [])

    def test_07_schema_layering_compiler_dfm_shaft_undercut_e2e(self):
        instr_shaft = {
            "version": "2.0",
            "unit": "mm",
            "name": "Stepped_Shaft_45_30211",
            "manufacturing": {
                "material": "45",
                "drawing_no": "AIMR-SH-30211",
                "heat_treatment": "调质 HB220~250",
                "surface_roughness": "Ra 1.6（轴承位 Ra 0.8）",
                "general_tolerance": "GB/T 1804-m",
                "process": "数控车削 + 外圆精磨",
            },
            "features": [
                {
                    "id": "UC1",
                    "op": "shaft_undercut",
                    "shaft_diameter": 55.0,
                    "shoulder_diameter": 68.0,
                    "z_shoulder": 50.0,
                    "journal_side": "negative",
                    "form": "F",
                    "bearing_code": "30211",
                },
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
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 34.0},
                },
            ],
        }
        norm = schema.validate_instruction(instr_shaft)
        uc_f = [f for f in norm["features"] if f["id"] == "UC1"][0]
        self.assertEqual(uc_f["shaft_axis"], "z")
        self.assertEqual(uc_f["plane"], "right")

        ordered, _ = feature_layering.plan_execution_order(norm["features"])
        # Bodies J1, S1 must execute BEFORE cut UC1!
        self.assertEqual([f["id"] for f in ordered], ["J1", "S1", "UC1"])
        plan = compiler.compile_plan(norm)
        self.assertEqual([x for x in plan["issues"] if x["severity"] == "error"], [])

        # DFM shaft_bearing auto-picks bearing_code=30211, shoulder_diameter=68, has_grinding_undercut=True!
        dfm = dfm_audit.audit_instruction_dfm(norm, process="shaft_bearing")
        self.assertEqual(dfm["fail_count"], 0)
        self.assertEqual(dfm["warn_count"], 0)
        self.assertEqual(dfm["grade"], "READY_FOR_QUOTE")

    def test_08_schema_rejects_invalid_mfg_ops(self):
        with self.assertRaises(schema.SchemaError) as cm1:
            schema.validate_instruction({
                "version": "2.0",
                "unit": "mm",
                "name": "bad_sm",
                "features": [{
                    "id": "SM1", "op": "sheet_metal_base", "thickness": 2.0,
                    "k_factor": 0.9, "profile": {"type": "rect", "x": 0, "y": 0, "w": 50, "h": 50},
                }],
            })
        self.assertIn("k_factor", str(cm1.exception))
        with self.assertRaises(schema.SchemaError) as cm2:
            schema.validate_instruction({
                "version": "2.0",
                "unit": "mm",
                "name": "bad_uc",
                "features": [
                    {"id": "B1", "op": "extrude", "depth": 50, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 25}},
                    {"id": "UC1", "op": "shaft_undercut", "shaft_diameter": 50, "form": "Z"},
                ],
            })
        self.assertIn("E/F", str(cm2.exception))

    def test_09_mocked_sw_com_material_and_mass_readback(self):
        fake_part = MagicMock()
        # Simulate makepy early-binding 2-tuple return from IPartDoc.GetMaterialPropertyName2
        fake_part.GetMaterialPropertyName2.return_value = ("AISI 1045 钢，冷拔", "solidworks materials.sldmat")
        fake_mp = MagicMock()
        fake_mp.Mass = 2.45678
        fake_mp.Density = 7850.0
        fake_mp.Volume = 0.00031296
        fake_mp.SurfaceArea = 0.03215
        fake_mp.CenterOfMass = (0.0, 0.0, 0.065)
        fake_ext = MagicMock()
        fake_ext.CreateMassProperty2.return_value = fake_mp
        fake_model = MagicMock()
        fake_model.Extension = fake_ext

        with patch("bridge.sw_session.cast", side_effect=lambda obj, iface: fake_part if iface == "IPartDoc" else obj):
            mat_res = mfg.apply_sw_material(fake_model, "45")
            self.assertTrue(mat_res["applied"])
            self.assertEqual(mat_res["sw_readback_name"], "AISI 1045 钢，冷拔")
            mass_res = mfg.read_sw_mass_properties(fake_model)
            self.assertTrue(mass_res["ok"])
            self.assertAlmostEqual(mass_res["mass_kg"], 2.45678, places=5)
            self.assertAlmostEqual(mass_res["density_kg_m3"], 7850.0, places=1)
            self.assertEqual(mass_res["center_of_mass_mm"], [0.0, 0.0, 65.0])

    def test_10_workbench_mfg_rest_endpoints(self):
        client = TestClient(run_web.app)

        r_cat = client.get("/api/workbench/mfg-catalog")
        self.assertEqual(r_cat.status_code, 200)
        self.assertEqual(r_cat.json()["engine_version"], "3.7.0")
        self.assertIn("45", r_cat.json()["materials"])

        r_sm = client.post("/api/workbench/mfg-sheet-blank", json={
            "thickness_mm": 2.0, "legs_mm": [60, 40], "bend_angles_deg": [90], "bend_radius_mm": 2.0, "k_factor": 0.42, "width_mm": 50,
        })
        self.assertEqual(r_sm.status_code, 200)
        self.assertAlmostEqual(r_sm.json()["flat_blank_length_mm"], 96.461, places=2)

        r_sm_bad = client.post("/api/workbench/mfg-sheet-blank", json={
            "thickness_mm": 2.0, "legs_mm": [60, 40], "k_factor": 0.99,
        })
        self.assertEqual(r_sm_bad.status_code, 400)

        r_uc = client.post("/api/workbench/mfg-shaft-relief", json={
            "shaft_d_mm": 55.0, "bearing_code": "30211", "z_shoulder_mm": 50.0, "shoulder_d_mm": 68.0, "undercut_form": "F",
        })
        self.assertEqual(r_uc.status_code, 200)
        self.assertEqual(r_uc.json()["groove_width_b_mm"], 4.0)
        self.assertEqual(r_uc.json()["recommended_shaft_fit"], "m6")

        r_hole = client.post("/api/workbench/mfg-hole-spec", json={
            "spec": "M8", "hole_kind": "tapped", "thread_depth_mm": 12.0, "through": False,
        })
        self.assertEqual(r_hole.status_code, 200)
        self.assertEqual(r_hole.json()["tap_drill_diameter_mm"], 6.8)
        self.assertAlmostEqual(r_hole.json()["recommended_drill_depth_mm"], 16.38, places=2)

        r_hole_bad = client.post("/api/workbench/mfg-hole-spec", json={"spec": "M99"})
        self.assertEqual(r_hole_bad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
