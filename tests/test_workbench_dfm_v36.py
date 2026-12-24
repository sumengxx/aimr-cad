"""Comprehensive verification tests for v3.6.0 Industrial Multi-Process DFM Audit Engine."""

from __future__ import annotations

import pathlib
import site
import sys
import tempfile
import unittest

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
site.addsitedir(str(PROJECT_ROOT / "output/software_v01_runtime"))
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from fastapi.testclient import TestClient  # noqa: E402
import gmsh  # noqa: E402

import run_web  # noqa: E402
from validation import dfm_audit  # noqa: E402


class TestIndustrialDfmRules(unittest.TestCase):
    def test_rules_catalog_complete(self):
        cat = dfm_audit.get_dfm_rules_catalog()
        self.assertEqual(cat["engine_version"], "3.6.0")
        ids = {p["id"] for p in cat["processes"]}
        self.assertEqual(ids, {"cnc_machining", "shaft_bearing", "sheet_metal", "casting_molding", "fdm_3d_print"})
        self.assertIn("30211", cat["skf_bearing_table"])
        self.assertIn("6314", cat["skf_bearing_table"])

    def test_cnc_flags_sharp_pocket_deep_cut_thin_wall_and_rms_order(self):
        bad_instr = {
            "schema_version": "2.0",
            "material": "6061",
            "features": [
                {"id": "F1", "op": "extrude", "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 80}, "depth": 30},
                {"id": "R1", "op": "fillet", "radius": 0.0},  # Early cosmetic before cuts -> RMS violation!
                {"id": "C1", "op": "cut", "profile": {"type": "rect", "x": 20, "y": 20, "w": 10, "h": 10}, "depth": 120},  # sharp pocket + 12D deep!
                {"id": "S1", "op": "shell", "thickness": 0.5},  # < 0.8 mm metal thin wall!
                {"id": "H1", "op": "tapped_hole", "size": "M8", "diameter_mm": 6.8, "depth_mm": 12.0, "thread_depth_mm": 11.0, "drill_depth_mm": 12.0, "positions": [[4.0, 40.0]]},
            ],
        }
        rep = dfm_audit.audit_instruction_dfm(bad_instr, process="cnc_machining", material="6061")
        codes = {f["code"] for f in rep["findings"]}
        self.assertEqual(rep["grade"], "BLOCKED_UNMANUFACTURABLE")
        self.assertFalse(rep["manufacturing_ready"])
        self.assertIn("DFM-RMS-ORDER", codes)
        self.assertIn("DFM-CNC-WALL", codes)
        self.assertIn("DFM-CNC-CORNER", codes)
        self.assertIn("DFM-CNC-POCKET", codes)
        self.assertIn("DFM-CNC-EDGE", codes)
        self.assertIn("DFM-CNC-THREAD", codes)

    def test_cnc_clean_part_passes(self):
        good_instr = {
            "schema_version": "2.0",
            "material": "45钢",
            "general_tolerance": "GB/T 1804-m",
            "features": [
                {"id": "F1", "op": "extrude", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 80}, "depth": 20},
                {"id": "C1", "op": "cut", "profile": {"type": "rect", "x": 25, "y": 20, "w": 70, "h": 40, "corner_radius": 6.0}, "depth": 10},
                {"id": "H1", "op": "hole_wizard", "size": "M8", "diameter_mm": 6.8, "depth_mm": 18.0, "thread_depth_mm": 12.0, "drill_depth_mm": 18.0, "positions": [[12, 12], [108, 68]]},
                {"id": "R1", "op": "fillet", "radius": 3.0},
            ],
        }
        rep = dfm_audit.audit_instruction_dfm(good_instr, process="cnc_machining", material="45钢")
        self.assertEqual(rep["fail_count"], 0)
        self.assertEqual(rep["warn_count"], 0)
        self.assertTrue(rep["manufacturing_ready"])
        self.assertEqual(rep["score"], 100)

    def test_skf_bearing_fillet_and_shoulder_checks(self):
        # Bearing 30211: rs_min=2.0, ra_max=1.5, shoulder 64.5..72.0
        bad = dfm_audit.audit_instruction_dfm(
            {"name": "shaft_bad", "features": []},
            process="shaft_bearing",
            material="40Cr",
            options={"bearing_code": "30211", "shoulder_fillet_r_mm": 2.5, "shoulder_d_mm": 60.0},
        )
        codes = {f["code"] for f in bad["findings"]}
        self.assertIn("DFM-SKF-FILLET", codes)
        self.assertIn("DFM-SKF-SHOULDER", codes)
        self.assertIn("DFM-SKF-UNDERCUT", codes)

        good = dfm_audit.audit_instruction_dfm(
            {"name": "shaft_good", "features": []},
            process="shaft_bearing",
            material="40Cr",
            options={"bearing_code": "30211", "shoulder_fillet_r_mm": 1.2, "shoulder_d_mm": 68.0, "has_grinding_undercut": True},
        )
        self.assertEqual(good["fail_count"], 0)
        self.assertTrue(good["manufacturing_ready"])

    def test_sheet_metal_bend_radius_and_hole_to_bend_clearance(self):
        # t=2.0, R=1.0 (<t FAIL!), hole_to_bend=5.0 (< 2.5*2+2=7.0 FAIL!), flange=6.0 (< 4*2+2=10 FAIL!)
        bad = dfm_audit.audit_instruction_dfm(
            {"name": "bracket_sm", "features": []},
            process="sheet_metal",
            material="Q235",
            options={"thickness_mm": 2.0, "bend_radius_mm": 1.0, "hole_to_bend_mm": 5.0, "min_flange_height_mm": 6.0, "has_bend_relief": False},
        )
        codes = {f["code"] for f in bad["findings"]}
        self.assertIn("DFM-SM-BENDR", codes)
        self.assertIn("DFM-SM-HOLEBEND", codes)
        self.assertIn("DFM-SM-FLANGE", codes)
        self.assertIn("DFM-SM-RELIEF", codes)

        good = dfm_audit.audit_instruction_dfm(
            {"name": "bracket_sm_ok", "features": []},
            process="sheet_metal",
            material="Q235",
            options={"thickness_mm": 2.0, "bend_radius_mm": 2.0, "hole_to_bend_mm": 8.0, "min_flange_height_mm": 12.0, "has_bend_relief": True},
        )
        self.assertEqual(good["fail_count"], 0)
        self.assertEqual(good["warn_count"], 0)
        self.assertTrue(good["manufacturing_ready"])

    def test_casting_and_3d_print_rules(self):
        cast_bad = dfm_audit.audit_instruction_dfm(
            {"name": "housing", "features": []},
            process="casting_molding",
            material="HT200",
            options={"draft_deg": 0.0, "wall_thickness_mm": 4.0, "rib_thickness_mm": 4.0},
        )
        ccodes = {f["code"] for f in cast_bad["findings"]}
        self.assertIn("DFM-CAST-DRAFT", ccodes)
        self.assertIn("DFM-CAST-WALL", ccodes)
        self.assertIn("DFM-CAST-RIB", ccodes)

        fdm_bad = dfm_audit.audit_instruction_dfm(
            {"name": "proto", "features": [{"id": "H1", "op": "hole", "diameter_mm": 1.4}]},
            process="fdm_3d_print",
            material="PLA",
            options={"wall_thickness_mm": 0.8, "assembly_clearance_mm": 0.04},
        )
        fcodes = {f["code"] for f in fdm_bad["findings"]}
        self.assertIn("DFM-3DP-WALL", fcodes)
        self.assertIn("DFM-3DP-CLEARANCE", fcodes)
        self.assertIn("DFM-3DP-HOLE", fcodes)


class TestStepBrepGeometricDfm(unittest.TestCase):
    def test_brep_discriminates_sharp_pocket_vs_filleted_pocket_and_deep_hole(self):
        with tempfile.TemporaryDirectory() as td:
            p_sharp = pathlib.Path(td) / "sharp.step"
            p_good = pathlib.Path(td) / "good.step"

            with dfm_audit._OCC_LOCK:
                if not gmsh.isInitialized():
                    gmsh.initialize(interruptible=False)
                else:
                    gmsh.clear()
                gmsh.option.setNumber("General.Terminal", 0)
                gmsh.model.add("sharp")
                b1 = gmsh.model.occ.addBox(0, 0, 0, 100, 80, 30)
                b2 = gmsh.model.occ.addBox(20, 15, 10, 60, 50, 25)
                c1 = gmsh.model.occ.addCylinder(10, 10, 0, 0, 0, 30, 2.0)  # Ø4 x 30 = 7.5D
                gmsh.model.occ.cut([(3, b1)], [(3, b2), (3, c1)])
                gmsh.model.occ.synchronize()
                gmsh.write(str(p_sharp))
                gmsh.clear()

                gmsh.model.add("good")
                g1 = gmsh.model.occ.addBox(0, 0, 0, 100, 80, 30)
                px = gmsh.model.occ.addBox(26, 15, 10, 48, 50, 25)
                py = gmsh.model.occ.addBox(20, 21, 10, 60, 38, 25)
                pcs = [gmsh.model.occ.addCylinder(cx, cy, 10, 0, 0, 25, 6.0) for cx in (26, 74) for cy in (21, 59)]
                pocket, _ = gmsh.model.occ.fuse([(3, px)], [(3, py)] + [(3, t) for t in pcs])
                hok = gmsh.model.occ.addCylinder(10, 10, 0, 0, 0, 30, 5.0)  # Ø10 x 30 = 3.0D
                gmsh.model.occ.cut([(3, g1)], pocket + [(3, hok)])
                gmsh.model.occ.synchronize()
                gmsh.write(str(p_good))
                gmsh.clear()

            r_sharp = dfm_audit.audit_step_brep_dfm(p_sharp, process="cnc_machining", material="6061")
            r_good = dfm_audit.audit_step_brep_dfm(p_good, process="cnc_machining", material="6061")
            r_cast = dfm_audit.audit_step_brep_dfm(p_sharp, process="casting_molding", material="HT200", pull_axis="Z")

            sharp_codes = {f["code"] for f in r_sharp["findings"]}
            good_codes = {f["code"] for f in r_good["findings"]}
            cast_codes = {f["code"] for f in r_cast["findings"]}

            self.assertIn("DFM-BREP-SHARP-CORNER", sharp_codes)
            self.assertIn("DFM-BREP-DEEPHOLE", sharp_codes)
            self.assertEqual(r_sharp["geometry_metrics"]["internal_hole_count"], 1)
            self.assertAlmostEqual(r_sharp["geometry_metrics"]["max_hole_l_over_d"], 7.5, places=1)

            self.assertNotIn("DFM-BREP-SHARP-CORNER", good_codes)
            self.assertNotIn("DFM-BREP-DEEPHOLE", good_codes)
            self.assertTrue(r_good["manufacturing_ready"])
            self.assertGreaterEqual(r_good["score"], 95)

            self.assertIn("DFM-BREP-ZERODRAFT", cast_codes)
            self.assertEqual(r_cast["sw_solver_calls"], 0)
            self.assertEqual(r_cast["scratch_files_created"], 0)


class TestWorkbenchDfmApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(run_web.app)

    def test_dfm_rules_and_instruction_audit_endpoints(self):
        r_rules = self.client.get("/api/workbench/dfm-rules")
        self.assertEqual(r_rules.status_code, 200)
        self.assertEqual(r_rules.json()["engine_version"], "3.6.0")

        r_audit = self.client.post(
            "/api/workbench/dfm-audit",
            json={
                "process": "sheet_metal",
                "material": "Q235",
                "instruction": {"name": "sm_bracket", "features": []},
                "options": {"thickness_mm": 2.0, "bend_radius_mm": 1.0, "hole_to_bend_mm": 4.0},
            },
        )
        self.assertEqual(r_audit.status_code, 200)
        body = r_audit.json()
        self.assertFalse(body["manufacturing_ready"])
        self.assertIn("markdown", body)
        self.assertIn("DFM-SM-HOLEBEND", {f["code"] for f in body["findings"]})

    def test_step_path_traversal_refused(self):
        r = self.client.post(
            "/api/workbench/dfm-audit",
            json={"process": "cnc_machining", "step_path": "C:/Windows/win.ini"},
        )
        self.assertEqual(r.status_code, 400)

    def test_api_check_backward_compatible_with_dfm(self):
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "test_plate",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 12},
                {"id": "H1", "op": "hole", "plane": "front", "start_offset": 0, "positions": [[15, 15], [85, 45]], "diameter": 6.6, "through": True},
            ],
        }
        r = self.client.post("/api/check", json={"instruction": instr})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIn("ok", data)
        self.assertIn("findings", data)
        self.assertIn("dfm", data)
        self.assertEqual(data["dfm"]["process"], "cnc_machining")


if __name__ == "__main__":
    unittest.main()
