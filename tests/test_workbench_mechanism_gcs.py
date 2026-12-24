# -*- coding: utf-8 -*-
"""Comprehensive tests for Breakthrough 4: 3D Closed-Loop GCS Solver & Coupled Mechanism Simulation."""

from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import run_web  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import mcp_server as mcp  # noqa: E402
from core import occ_kinematics_gcs as gcs, occ_mechanism_sim as msim  # noqa: E402


class TestBreakthrough4ClosedLoopMechanismGcs(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.run_tag = f"_b4_test_{uuid4().hex[:8]}"
        cls.work_dir = ROOT / "output" / cls.run_tag
        cls.work_dir.mkdir(parents=True, exist_ok=True)
        cls.extra_cleanup: list[Path] = []
        cls.client = TestClient(run_web.app)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.work_dir, ignore_errors=True)
        for p in cls.extra_cleanup:
            shutil.rmtree(p, ignore_errors=True)

    def test_01_gcs_slider_crank_analytical_and_3d_spatial_constraints(self) -> None:
        R, L = 30.0, 90.0
        sc = gcs.solve_mechanism_trajectory(
            bodies=[
                {"id": "ground", "fixed": True, "pos_mm": [0, 0, 0]},
                {"id": "crank", "pos_mm": [0, 0, 0]},
                {"id": "rod", "pos_mm": [R, 0, 0]},
                {"id": "slider", "pos_mm": [R + L, 0, 0]},
            ],
            constraints=[
                {"id": "J_CRANK", "type": "revolute", "body_a": "ground", "body_b": "crank", "anchor_a": [0, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1], "ref_a": [1, 0, 0], "ref_b": [1, 0, 0]},
                {"id": "J_PIN", "type": "revolute", "body_a": "crank", "body_b": "rod", "anchor_a": [R, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1]},
                {"id": "J_WRIST", "type": "revolute", "body_a": "rod", "body_b": "slider", "anchor_a": [L, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1]},
                {"id": "J_RAIL", "type": "prismatic", "body_a": "ground", "body_b": "slider", "anchor_a": [0, 0, 0], "anchor_b": [0, 0, 0], "axis": [1, 0, 0], "ref_a": [0, 1, 0], "ref_b": [0, 1, 0]},
            ],
            driver={"constraint_id": "J_CRANK", "start": 0.0, "end": 360.0, "steps": 37},
        )
        self.assertTrue(sc["all_converged"])
        self.assertEqual(sc["sw_solver_calls"], 0)
        self.assertLess(sc["max_pos_err_mm"], 1e-3)
        for st in sc["stations"]:
            th = math.radians(st["driver_value"])
            x_exact = R * math.cos(th) + math.sqrt(L * L - (R * math.sin(th)) ** 2)
            x_sol = st["poses"]["slider"]["pos_mm"][0]
            self.assertAlmostEqual(x_sol, x_exact, delta=1e-3)

        # True 3D spatial constraints: spherical + point_distance + plane_coincident
        sp = gcs.solve_mechanism_trajectory(
            bodies=[
                {"id": "ground", "fixed": True, "pos_mm": [0, 0, 0]},
                {"id": "arm", "pos_mm": [0, 0, 0]},
                {"id": "puck", "pos_mm": [50, 0, 20]},
            ],
            constraints=[
                {"id": "BALL", "type": "spherical", "body_a": "ground", "body_b": "arm", "anchor_a": [0, 0, 0], "anchor_b": [0, 0, 0]},
                {"id": "PLANE", "type": "plane_coincident", "body_a": "ground", "body_b": "puck", "anchor_a": [0, 0, 20], "anchor_b": [0, 0, 0], "normal": [0, 0, 1]},
                {"id": "LINK", "type": "point_distance", "body_a": "arm", "body_b": "puck", "anchor_a": [30, 0, 0], "anchor_b": [0, 0, 0], "distance_mm": 40.0},
            ],
        )
        self.assertTrue(sp["all_converged"])
        self.assertLess(sp["max_pos_err_mm"], 1e-3)
        self.assertAlmostEqual(sp["stations"][0]["poses"]["puck"]["pos_mm"][2], 20.0, delta=1e-3)

    def test_02_gcs_four_bar_gear_ratio_and_unreachable_honesty(self) -> None:
        # Grashof four-bar
        fb_spec = msim.get_demo_mechanism_spec("four_bar")
        fb = gcs.solve_mechanism_trajectory(fb_spec["parts"], fb_spec["constraints"], driver=fb_spec["driver"])
        self.assertTrue(fb["all_converged"])
        self.assertEqual(fb["converged_count"], 37)
        self.assertLess(fb["max_pos_err_mm"], 1e-3)

        # Non-integer -2/3 external gear ratio over 360 deg -> -240 deg (== +120 deg)
        gt_spec = msim.get_demo_mechanism_spec("gear_train")
        gt = gcs.solve_mechanism_trajectory(gt_spec["parts"], gt_spec["constraints"], driver=gt_spec["driver"])
        self.assertTrue(gt["all_converged"])
        m_end = gt["stations"][-1]["poses"]["gear2"]["mat4_col"]
        ang_end = math.degrees(math.atan2(m_end[1], m_end[0]))
        self.assertAlmostEqual(ang_end, 120.0, delta=0.05)

        # Impossible dead-center slider-crank (R=60 > L=40) MUST honestly report KINEMATIC_UNREACHABLE
        imp = gcs.solve_mechanism_trajectory(
            bodies=[
                {"id": "ground", "fixed": True},
                {"id": "crank"},
                {"id": "rod", "pos_mm": [60, 0, 0]},
                {"id": "slider", "pos_mm": [100, 0, 0]},
            ],
            constraints=[
                {"id": "J_CRANK", "type": "revolute", "body_a": "ground", "body_b": "crank", "anchor_a": [0, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1], "ref_a": [1, 0, 0], "ref_b": [1, 0, 0]},
                {"id": "J_PIN", "type": "revolute", "body_a": "crank", "body_b": "rod", "anchor_a": [60, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1]},
                {"id": "J_WRIST", "type": "revolute", "body_a": "rod", "body_b": "slider", "anchor_a": [40, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1]},
                {"id": "J_RAIL", "type": "prismatic", "body_a": "ground", "body_b": "slider", "anchor_a": [0, 0, 0], "anchor_b": [0, 0, 0], "axis": [1, 0, 0], "ref_a": [0, 1, 0], "ref_b": [0, 1, 0]},
            ],
            driver={"constraint_id": "J_CRANK", "start": 0.0, "end": 180.0, "steps": 13},
        )
        self.assertFalse(imp["all_converged"])
        self.assertEqual(imp["status"], "KINEMATIC_UNREACHABLE")
        self.assertGreaterEqual(len(imp["unreachable_stations"]), 4)

    def test_03_occ_3d_mechanisms_and_obstacle_collision_detection(self) -> None:
        # 1. All 3 built-in closed-loop 3D mechanisms pass full-cycle 3D Boolean collision sweep!
        for preset, samples in (("slider_crank", 10), ("four_bar", 10), ("gear_train", 6)):
            r = msim.build_demo_mechanism(
                preset,
                check_collision=True,
                collision_samples=samples,
                out_dir=self.work_dir / preset,
                project_root=ROOT,
            )
            self.assertTrue(r["ok"])
            self.assertEqual(r["sw_solver_calls"], 0)
            self.assertEqual(r["overall_status"], "CLEARANCE_OK", f"{preset}: {r['collision_check']}")
            self.assertTrue(Path(r["step_path"]).is_file())
            mesh = json.loads(Path(r["mesh_path"]).read_text(encoding="utf-8"))
            self.assertTrue(mesh["mechanism_mode"])
            self.assertEqual(len(mesh["mechanism_stations"]), 37)

        # 2. Inject a fixed obstacle block into crank path -> MUST detect collision + emit 3D red overlay!
        spec = msim.get_demo_mechanism_spec("slider_crank")
        spec["parts"].append(
            {
                "id": "obstacle",
                "name": "ObstacleBlock",
                "fixed": True,
                "pos_mm": [0, 0, 0],
                "instruction": {
                    "version": "2.0",
                    "unit": "mm",
                    "name": "Obstacle",
                    "features": [
                        {
                            "id": "OBS",
                            "op": "extrude",
                            "plane": "front",
                            "start_offset": 2,
                            "profile": {"type": "rect", "x": -6, "y": 18, "w": 12, "h": 14},
                            "depth": 8,
                        }
                    ],
                },
            }
        )
        rc = msim.build_occ_mechanism_assembly(
            "SC_Obstacle_Clash",
            spec["parts"],
            spec["constraints"],
            driver=spec["driver"],
            check_collision=True,
            collision_samples=12,
            out_dir=self.work_dir / "sc_clash",
            project_root=ROOT,
        )
        self.assertEqual(rc["overall_status"], "INTERFERENCE_DETECTED")
        self.assertGreaterEqual(rc["collision_check"]["clashing_stations"], 1)
        self.assertGreaterEqual(rc["collision_check"]["clash_overlay_count"], 1)

    def test_04_fastapi_routes_and_mcp_v2_mechanism_tools(self) -> None:
        # 1. FastAPI /api/workbench/mechanism/solve
        spec = msim.get_demo_mechanism_spec("four_bar")
        r_solve = self.client.post(
            "/api/workbench/mechanism/solve",
            json={"bodies": spec["parts"], "constraints": spec["constraints"], "driver": spec["driver"]},
        )
        self.assertEqual(r_solve.status_code, 200, r_solve.text)
        sol = r_solve.json()
        self.assertTrue(sol["all_converged"])

        # 2. FastAPI /api/workbench/mechanism/build + artifact downloads
        r_build = self.client.post(
            "/api/workbench/mechanism/build",
            json={"demo_preset": "four_bar", "check_collision": True, "collision_samples": 6},
        )
        self.assertEqual(r_build.status_code, 200, r_build.text)
        b = r_build.json()
        self.assertEqual(b["overall_status"], "CLEARANCE_OK")
        self.extra_cleanup.append(Path(b["step_path"]).parent)

        r_step = self.client.get(b["urls"]["step"])
        self.assertEqual(r_step.status_code, 200)
        self.assertIn(b"ISO-10303-21;", r_step.content[:256])
        r_mesh = self.client.get(b["urls"]["mesh_json"])
        self.assertEqual(r_mesh.status_code, 200)
        self.assertTrue(r_mesh.json()["mechanism_mode"])

        # 3. MCP v2 tools: solve_mechanism_gcs + build_mechanism_simulation
        m_sol = mcp.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 201,
                "method": "tools/call",
                "params": {
                    "name": "solve_mechanism_gcs",
                    "arguments": {"bodies": spec["parts"], "constraints": spec["constraints"], "driver": spec["driver"]},
                },
            },
            project_root=ROOT,
        )
        ms = json.loads(m_sol["result"]["content"][0]["text"])
        self.assertTrue(ms["all_converged"])

        m_sim = mcp.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 202,
                "method": "tools/call",
                "params": {
                    "name": "build_mechanism_simulation",
                    "arguments": {
                        "demo_preset": "slider_crank",
                        "check_collision": True,
                        "collision_samples": 6,
                        "out_dir": f"{self.run_tag}/mcp_mech",
                    },
                },
            },
            project_root=ROOT,
        )
        mb = json.loads(m_sim["result"]["content"][0]["text"])
        self.assertTrue(mb["ok"])
        self.assertEqual(mb["overall_status"], "CLEARANCE_OK")
        self.assertEqual(mb["sw_solver_calls"], 0)


if __name__ == "__main__":
    unittest.main()
