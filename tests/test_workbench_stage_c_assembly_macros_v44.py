# -*- coding: utf-8 -*-
"""Zero-COM Stage C Verification Tests (v4.4):
  - Multi-body OpenCASCADE Boolean primitives (`subtract_body`, `intersect_body`)
  - Seam/axis fillet targeting & structured `fillet_diagnostics`
  - Multi-axis parametric mate solver (`axis_align`, `face_coincident`, `bolt_circle_align`)
  - Rigid-body motion-stroke interference sweep (`prismatic` & `revolute`, clear + clash proof)
  - Cross-structure transfer of reusable parametric macros (`flange_joint_macro`,
    `bearing_shaft_seat_macro`, `gland_stuffing_box_macro`, `bolted_boss_rib_feature_macro`)
  - REST APIs (`/api/workbench/macros`, `/api/workbench/occ-assembly/build` with `motion_joints`)
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import site
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import run_web  # noqa: E402
from core import app_paths, occ_assembly, occ_builder, parametric_macros  # noqa: E402


class StageCAssemblyAndMacrosTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="aimr_stage_c_v44_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.prev_data = os.environ.get(app_paths.ENV_DATA_DIR)
        os.environ[app_paths.ENV_DATA_DIR] = str(self.tmp)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        if self.prev_data is not None:
            os.environ[app_paths.ENV_DATA_DIR] = self.prev_data
        else:
            os.environ.pop(app_paths.ENV_DATA_DIR, None)

    def test_01_multi_body_subtract_and_intersect_primitives(self):
        # 60x60x40 = 144,000 mm³ minus 40x40x20 cavity = 112,000 mm³
        sub_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "StageC_Boolean_Subtract",
            "features": [
                {
                    "id": "BASE",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0,
                    "depth": 40,
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 60},
                },
                {
                    "id": "CORE",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 10,
                    "depth": 20,
                    "merge": False,
                    "profile": {"type": "rect", "x": 10, "y": 10, "w": 40, "h": 40},
                },
                {
                    "id": "SUB1",
                    "op": "subtract_body",
                    "target": "BASE",
                    "tool": "CORE",
                },
            ],
        }
        res_sub = occ_builder.build_part_occ(sub_instr, project_root=ROOT)
        self.assertTrue(res_sub["ok"])
        self.assertTrue(res_sub["accepted"])
        vol_sub = res_sub["manufacturing"]["mass_properties"]["volume_mm3"]
        self.assertAlmostEqual(vol_sub, 112000.0, delta=5.0)
        self.assertIn("SUB1:subtract_body", res_sub["built_ops"])

        # Intersection of [0..60]x[0..60]x[0..40] with [20..80]x[20..80]x[10..50] -> 40x40x30 = 48,000 mm³
        int_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "StageC_Boolean_Intersect",
            "features": [
                {
                    "id": "A",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0,
                    "depth": 40,
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 60},
                },
                {
                    "id": "INT1",
                    "op": "intersect_body",
                    "plane": "front",
                    "start_offset": 10,
                    "depth": 40,
                    "profile": {"type": "rect", "x": 20, "y": 20, "w": 60, "h": 60},
                },
            ],
        }
        res_int = occ_builder.build_part_occ(int_instr, project_root=ROOT)
        self.assertTrue(res_int["ok"])
        self.assertTrue(res_int["accepted"])
        vol_int = res_int["manufacturing"]["mass_properties"]["volume_mm3"]
        self.assertAlmostEqual(vol_int, 48000.0, delta=5.0)
        self.assertEqual([round(d, 1) for d in res_int["dims_mm"]], [40.0, 40.0, 30.0])

    def test_02_seam_fillet_targeting_and_structured_diagnostics(self):
        # Cylinder boss on flange plate with seam fillet at z=12 (succeeds) + impossible radius fillet (reports diagnostics & accepted=False)
        ok_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "StageC_SeamFillet_OK",
            "features": [
                {"id": "FL", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 12,
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 40}},
                {"id": "BS", "op": "extrude", "plane": "front", "start_offset": 12, "depth": 24,
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 20}},
                {"id": "F_SEAM", "op": "fillet", "target": "BS.z=12", "radius": 3.0},
            ],
        }
        r_ok = occ_builder.build_part_occ(ok_instr, project_root=ROOT)
        self.assertTrue(r_ok["ok"])
        self.assertTrue(r_ok["accepted"])
        self.assertEqual(len(r_ok["fillet_diagnostics"]), 1)
        self.assertTrue(r_ok["fillet_diagnostics"][0]["applied"])

        bad_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "StageC_Fillet_SkipDiag",
            "features": [
                {"id": "B", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 4,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 20, "h": 20}},
                {"id": "F_BAD", "op": "fillet", "target": "B.top_edges", "radius": 8.0},  # exceeds thickness 4 mm!
            ],
        }
        r_bad = occ_builder.build_part_occ(bad_instr, project_root=ROOT)
        self.assertTrue(r_bad["ok"])
        self.assertFalse(r_bad["accepted"])
        self.assertEqual(len(r_bad["fillet_diagnostics"]), 1)
        self.assertFalse(r_bad["fillet_diagnostics"][0]["applied"])
        self.assertTrue(r_bad["fillet_diagnostics"][0]["reason"])

    def test_03_multi_axis_mates_side_x_flange_and_top_z_gland_on_tee_housing(self):
        # Structure 1: Multi-axis tee valve housing (+Z barrel + +X side nozzle)
        # Reuses BOTH `flange_joint_macro` (on +X side nozzle!) AND `gland_stuffing_box_macro` (on +Z top face!)
        host_body = {
            "version": "2.0",
            "unit": "mm",
            "name": "Tee_Valve_Host",
            "manufacturing": {"material": "HT200"},
            "features": [
                {"id": "MAIN", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 140.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 46.0}},
                {"id": "NECK", "op": "extrude", "plane": "right", "start_offset": 40.0, "depth": 50.0,
                 "profile": {"type": "circle", "cx": -70.0, "cy": 0.0, "r": 36.0}},
                {"id": "SFLG", "op": "extrude", "plane": "right", "start_offset": 90.0, "depth": 14.0,
                 "profile": {"type": "circle", "cx": -70.0, "cy": 0.0, "r": 60.0}},
                {"id": "ZBORE", "op": "hole", "on": "MAIN.top", "diameter": 26.0, "through": True, "positions": [[0.0, 0.0]]},
                {"id": "XBORE", "op": "cut", "plane": "right", "start_offset": 106.0, "depth": 106.0, "reverse": False,
                 "profile": {"type": "circle", "cx": -70.0, "cy": 0.0, "r": 24.0}},
            ],
        }
        side_flange = parametric_macros.flange_joint_macro(
            prefix="side_x",
            target_id="tee_body",
            axis="+x",
            target_face="+x",
            center_mm=[104.0, 0.0, 70.0],
            od_mm=120.0,
            bore_mm=48.0,
            pcd_mm=92.0,
            bolt_count=4,
        )
        top_gland = parametric_macros.gland_stuffing_box_macro(
            prefix="top_z",
            target_id="tee_body",
            axis="+z",
            target_face="+z",
            center_mm=[0.0, 0.0, 140.0],
            gland_lift_mm=8.0,
        )
        parts = [
            {"id": "tee_body", "name": "三通阀体宿主", "instruction": host_body, "pos_mm": [0, 0, 0], "color": "#22d3ee"},
            *side_flange["parts"],
            *top_gland["parts"],
        ]
        asm = occ_assembly.build_occ_assembly(
            "StageC_MultiAxis_Tee_Assembly",
            parts,
            check_interference=True,
            motion_joints=top_gland["motion_joints"],
            project_root=ROOT,
        )
        self.assertTrue(asm["ok"])
        self.assertEqual(asm["interference_status"], "CLEARANCE_OK", asm["interferences"])
        self.assertEqual(len(asm["interferences"]), 0)
        # Verify multi-axis mate report covers both X and Z axes with <= 0.01 mm residual
        self.assertGreaterEqual(len(asm["mate_report"]), 9)
        axes_used = {m["axis"] for m in asm["mate_report"]}
        self.assertTrue({"x", "z"}.issubset(axes_used))
        self.assertTrue(all(m["ok"] and m["pos_error_mm"] <= 0.01 for m in asm["mate_report"]))
        # Verify prismatic gland travel sweep is 100% clear across all 5 stations
        self.assertEqual(len(asm["motion_sweeps"]), 1)
        self.assertTrue(asm["motion_sweeps"][0]["all_clear"])

    def test_04_cross_structure_macro_transfer_pump_bearing_end_cover(self):
        # Structure 2: Pump/Reducer Bearing End-Cover Assembly
        # Transfers the EXACT SAME `flange_joint_macro` onto `bearing_shaft_seat_macro` (+Z) + 360° revolute spin check!
        brg_sub = parametric_macros.bearing_shaft_seat_macro(prefix="pump", axis="+z")
        end_flange = parametric_macros.flange_joint_macro(
            prefix="cover_z",
            target_id=brg_sub["end_face_target"],
            axis="+z",
            target_face="+z",
            od_mm=124.0,
            bore_mm=82.0,  # clears shaft & bearing cleanly
            pcd_mm=102.0,
            bolt_count=4,
            bolt_d_mm=8.0,
        )
        asm = occ_assembly.build_occ_assembly(
            "StageC_CrossStructure_Pump_Bearing_Cover",
            [*brg_sub["parts"], *end_flange["parts"]],
            check_interference=True,
            motion_joints=brg_sub["motion_joints"],
            project_root=ROOT,
        )
        self.assertTrue(asm["ok"])
        self.assertEqual(asm["interference_status"], "CLEARANCE_OK", asm["interferences"])
        self.assertEqual(len(asm["interferences"]), 0)
        self.assertTrue(all(m["ok"] for m in asm["mate_report"]))
        # 360° revolute shaft spin sweep across 5 stations must be 100% clash-free
        self.assertEqual(len(asm["motion_sweeps"]), 1)
        self.assertEqual(asm["motion_sweeps"][0]["type"], "revolute")
        self.assertTrue(asm["motion_sweeps"][0]["all_clear"])

    def test_05_feature_macro_transfers_into_host_part(self):
        feats = parametric_macros.bolted_boss_rib_feature_macro(
            prefix="PUMP_MNT", flange_od_mm=110.0, boss_od_mm=52.0, bore_mm=26.0, bolt_count=6
        )
        built = occ_builder.build_part_occ(
            {
                "version": "2.0",
                "unit": "mm",
                "name": "Pump_Boss_Bracket",
                "manufacturing": {"material": "6061"},
                "features": feats,
            },
            project_root=ROOT,
        )
        self.assertTrue(built["ok"])
        self.assertTrue(built["accepted"])
        self.assertGreater(built["manufacturing"]["mass_properties"]["volume_mm3"], 100000.0)

    def test_06_motion_sweep_passes_valve_stroke_and_catches_real_collision(self):
        # 1. Real 24-pc Feed Check Valve 5-station stroke sweep (0..12 mm)
        valve = occ_assembly.build_demo_assembly("feed_check_valve", project_root=ROOT)
        self.assertEqual(valve["part_count"], 24)
        self.assertEqual(valve["interference_status"], "CLEARANCE_OK")
        self.assertEqual(len(valve["motion_sweeps"]), 1)
        self.assertTrue(valve["motion_sweeps"][0]["all_clear"])
        self.assertEqual(valve["motion_sweeps"][0]["station_count"], 5)

        # 2. Intentional collision stroke: slider starts 10 mm away from fixed wall, travels +25 mm INTO wall!
        block_a = {
            "version": "2.0", "unit": "mm", "name": "Fixed_Wall",
            "features": [{"id": "W", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 20,
                          "profile": {"type": "rect", "x": 0, "y": 0, "w": 40, "h": 40}}],
        }
        block_b = {
            "version": "2.0", "unit": "mm", "name": "Moving_Plunger",
            "features": [{"id": "P", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 20,
                          "profile": {"type": "rect", "x": 10, "y": 10, "w": 20, "h": 20}}],
        }
        clash_asm = occ_assembly.build_occ_assembly(
            "StageC_Collision_Stroke_Proof",
            [
                {"id": "wall", "name": "固定挡板", "instruction": block_a, "pos_mm": [0, 0, 30]},
                {"id": "plunger", "name": "推杆滑块", "instruction": block_b, "pos_mm": [0, 0, 0]},
            ],
            check_interference=True,
            motion_joints=[{
                "id": "over_travel",
                "label": "超程碰撞验证",
                "type": "prismatic",
                "parts": ["plunger"],
                "axis": "z",
                "min_val": 0.0,
                "max_val": 25.0,
                "steps": 5,
            }],
            project_root=ROOT,
        )
        # Static baseline (z=0..20 vs wall z=30..50) is clear, but over-travel motion sweep MUST detect clash!
        self.assertEqual(clash_asm["interference_status"], "CLEARANCE_OK")
        sw = clash_asm["motion_sweeps"][0]
        self.assertFalse(sw["all_clear"])
        self.assertGreaterEqual(sw["max_clash_count"], 1)
        self.assertEqual(sw["stations"][0]["status"], "CLEARANCE_OK")
        self.assertEqual(sw["stations"][-1]["status"], "INTERFERENCE_DETECTED")

    def test_07_rest_macros_and_viewer_motion_slider_controls(self):
        client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50222))
        self.addCleanup(client.close)

        home = client.get("/")
        self.assertEqual(home.status_code, 200)
        for token in ('id="occMotionWrap"', 'id="occMotionSlider"', 'id="occMotionLabel"'):
            self.assertIn(token, home.text)

        cat = client.get("/api/workbench/macros")
        self.assertEqual(cat.status_code, 200, cat.text)
        macros = cat.json()["macros"]
        ids = {m["macro_id"] for m in macros}
        self.assertTrue({
            "flange_joint_macro",
            "bearing_shaft_seat_macro",
            "gland_stuffing_box_macro",
            "bolted_boss_rib_feature_macro",
        }.issubset(ids))

        built = client.post("/api/workbench/macros/bolted_boss_rib_feature_macro/build", json={"params": {"bolt_count": 4}})
        self.assertEqual(built.status_code, 200, built.text)
        self.assertTrue(built.json()["ok"])
        self.assertTrue(built.json()["accepted"])


if __name__ == "__main__":
    unittest.main()
