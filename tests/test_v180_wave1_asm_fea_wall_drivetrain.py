# -*- coding: utf-8 -*-
"""Regression tests for aimr-cad v1.8.0 Wave 1 MCP Tools (#38, #39, #40):
  - Tool #38: analyze_drivetrain_and_fatigue (ISO 6336 gear, ISO 281 bearing, Goodman fatigue, helical spring)
  - Tool #39: analyze_wall_thickness (3D ray-cast wall thickness distribution + 2x2 heatmap PNG)
  - Tool #40: run_assembly_fea_c3d10 (Multi-material conformal bonded assembly C3D10 thermo-elasticity + modal)
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from core import mcp_cad_engine as engine  # noqa: E402


def _dispatch(name: str, args: dict) -> tuple[dict, dict]:
    res = engine.dispatch_tool(name, args, project_root=ROOT)
    payload = json.loads(res["content"][0]["text"])
    return res, payload


class TestV180Wave1DrivetrainWallAndAsmFea(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.run_tag = f"_v180_w1_{uuid4().hex[:8]}"
        cls.out_dir = ROOT / "output" / cls.run_tag
        cls.out_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_01_drivetrain_gear_bearing_fatigue_spring(self) -> None:
        # 1a. ISO 6336 Helical Gear Pair (20CrMnTi_Carb, m=2.5, z1=20, z2=48, b=30, beta=15 deg, T1=45 N*m)
        res, gear = _dispatch(
            "analyze_drivetrain_and_fatigue",
            {
                "mode": "gear_iso6336",
                "module_mm": 2.5,
                "z1": 20,
                "z2": 48,
                "face_width_mm": 30.0,
                "torque_nm": 45.0,
                "rpm1": 1450.0,
                "helix_angle_deg": 15.0,
                "material_pinion": "20CrMnTi_Carb",
            },
        )
        self.assertFalse(res.get("isError"), gear)
        self.assertTrue(gear["ok"])
        self.assertEqual(gear["sw_solver_calls"], 0)
        self.assertAlmostEqual(gear["stresses_mpa"]["Z_E"], 189.8, delta=3.0)
        expected_mt = 2.5 / math.cos(math.radians(15.0))
        self.assertAlmostEqual(gear["geometry"]["pitch_d1_mm"], expected_mt * 20, delta=0.05)
        self.assertAlmostEqual(gear["geometry"]["pitch_d2_mm"], expected_mt * 48, delta=0.05)
        self.assertGreater(gear["geometry"]["overlap_ratio_beta"], 0.9)
        self.assertGreater(gear["loads"]["axial_force_fa_n"], 100.0)
        self.assertGreater(gear["safety_factors"]["S_H_min"], 2.0)
        self.assertGreater(gear["safety_factors"]["S_F_min"], 3.0)
        self.assertTrue(gear["overall_pass"])

        # 1b. Overloaded 40Cr_QT must fail contact S_H cleanly
        _, gear_ov = _dispatch(
            "analyze_drivetrain_and_fatigue",
            {
                "mode": "gear_iso6336",
                "module_mm": 2.5,
                "z1": 20,
                "z2": 48,
                "face_width_mm": 30.0,
                "torque_nm": 120.0,
                "material_pinion": "40Cr_QT",
            },
        )
        self.assertFalse(gear_ov["checks"]["contact_ok"])
        self.assertFalse(gear_ov["overall_pass"])

        # 1b. Undercut warning for spur z1=12
        _, gear_uc = _dispatch(
            "analyze_drivetrain_and_fatigue",
            {
                "mode": "gear_iso6336",
                "module_mm": 2.0,
                "z1": 12,
                "z2": 36,
                "face_width_mm": 20.0,
                "torque_nm": 15.0,
                "helix_angle_deg": 0.0,
            },
        )
        self.assertTrue(gear_uc["geometry"]["undercut_risk_z1"])
        self.assertFalse(gear_uc["checks"]["no_undercut_z1"])

        # 2a. ISO 281 Deep-Groove Ball Bearing 6002 under combined radial + axial load (Fa/Fr > e)
        res, brg = _dispatch(
            "analyze_drivetrain_and_fatigue",
            {
                "mode": "bearing_iso281",
                "bearing_code": "6002",
                "radial_load_n": 600.0,
                "axial_load_n": 400.0,
                "rpm": 1200.0,
                "target_hours": 10000.0,
                "reliability_pct": 95.0,
            },
        )
        self.assertFalse(res.get("isError"), brg)
        self.assertTrue(brg["ok"])
        self.assertAlmostEqual(brg["loads"]["X_factor"], 0.56, delta=1e-3)
        self.assertGreater(brg["loads"]["Y_factor"], 1.2)
        self.assertGreater(brg["life_and_safety"]["L10h_hours"], brg["life_and_safety"]["L_rel_hours"])
        self.assertAlmostEqual(brg["life_and_safety"]["reliability_factor_a1"], 0.64, delta=1e-3)

        # 2b. Tapered roller bearing 30205 uses roller life exponent p = 10/3
        _, brg_r = _dispatch(
            "analyze_drivetrain_and_fatigue",
            {
                "mode": "bearing_iso281",
                "bearing_code": "30205",
                "radial_load_n": 2500.0,
                "axial_load_n": 500.0,
                "rpm": 1000.0,
            },
        )
        self.assertAlmostEqual(brg_r["bearing"]["life_exponent_p"], 10.0 / 3.0, delta=1e-3)
        self.assertTrue(brg_r["overall_pass"])

        # 3a. High-Cycle Fatigue — Infinite life & Finite life Basquin + Neuber Kf
        _, fat_inf = _dispatch(
            "analyze_drivetrain_and_fatigue",
            {
                "mode": "fatigue_goodman",
                "material": "40Cr_QT",
                "sigma_max_mpa": 180.0,
                "sigma_min_mpa": -60.0,
                "diameter_mm": 25.0,
                "surface_finish": "ground",
                "kt": 1.8,
                "notch_radius_mm": 2.0,
            },
        )
        self.assertTrue(fat_inf["ok"])
        self.assertLess(fat_inf["stress_state_mpa"]["Kf"], 1.8)
        self.assertGreater(fat_inf["stress_state_mpa"]["Kf"], 1.5)
        self.assertGreater(fat_inf["safety_factors"]["n_goodman"], 1.3)
        self.assertEqual(fat_inf["life_prediction"]["regime"], "infinite_life")

        _, fat_fin = _dispatch(
            "analyze_drivetrain_and_fatigue",
            {
                "mode": "fatigue_goodman",
                "material": "45_QT",
                "sigma_a_mpa": 260.0,
                "sigma_m_mpa": 120.0,
                "kt": 1.5,
            },
        )
        self.assertEqual(fat_fin["life_prediction"]["regime"], "finite_life")
        self.assertIsInstance(fat_fin["life_prediction"]["estimated_cycles_N"], (int, float))
        self.assertGreater(fat_fin["life_prediction"]["estimated_cycles_N"], 100.0)
        self.assertFalse(fat_fin["overall_pass"])

        # 4. Helical Compression Spring (65Mn, d=3.0, D=24.0, Na=8, L0=65, F=120 N)
        _, spr = _dispatch(
            "analyze_drivetrain_and_fatigue",
            {
                "mode": "helical_spring",
                "wire_d_mm": 3.0,
                "mean_d_mm": 24.0,
                "active_coils": 8.0,
                "free_length_mm": 65.0,
                "working_force_n": 120.0,
                "material": "65Mn",
            },
        )
        self.assertTrue(spr["ok"])
        # Exact analytical C=8, Kw = (31/28) + 0.615/8 = 1.1840, k = 79000*81 / (8*13824*8) = 7.2328 N/mm
        self.assertAlmostEqual(spr["geometry"]["spring_index_C"], 8.0, delta=1e-3)
        self.assertAlmostEqual(spr["performance"]["wahl_factor_Kw"], 1.1840, delta=0.002)
        self.assertAlmostEqual(spr["performance"]["spring_rate_n_mm"], 7.2328, delta=0.02)
        self.assertAlmostEqual(spr["geometry"]["solid_height_Ls_mm"], 30.0, delta=0.05)
        self.assertTrue(spr["performance"]["buckling_stable_unassisted"])
        self.assertGreater(spr["performance"]["surge_natural_freq_hz"], 100.0)
        self.assertTrue(spr["overall_pass"])

    def test_02_wall_thickness_exact_box_and_thin_floor_alert(self) -> None:
        # 2a. Exact 3.0 mm open-top box (50x40x30 outer, pocket cut from Z=30 down 27 mm -> 3.0 mm floor + 3.0 mm walls)
        hollow_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "OpenBox_3mm",
            "features": [
                {
                    "id": "OUTER",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "rect", "x": -25, "y": -20, "w": 50, "h": 40},
                    "depth": 30,
                },
                {
                    "id": "CAVITY",
                    "op": "cut",
                    "plane": "front",
                    "start_offset": 30,
                    "profile": {"type": "rect", "x": -22, "y": -17, "w": 44, "h": 34},
                    "depth": 27,
                },
            ],
        }
        _, b_ok = _dispatch("occ_build_part", {"instruction": hollow_instr, "out_dir": f"{self.run_tag}/wall_ok"})
        self.assertTrue(b_ok["ok"], b_ok)

        res_ok, wt_ok = _dispatch(
            "analyze_wall_thickness",
            {
                "step_path": b_ok["step_path"],
                "process": "cnc_machining",
                "render_heatmap_png": True,
                "out_dir": f"{self.run_tag}/wall_ok",
            },
        )
        self.assertFalse(res_ok.get("isError"), wt_ok)
        self.assertTrue(wt_ok["ok"])
        self.assertEqual(wt_ok["sw_solver_calls"], 0)
        self.assertAlmostEqual(wt_ok["thickness_mm"]["median"], 3.0, delta=0.15)
        self.assertAlmostEqual(wt_ok["thickness_mm"]["p05"], 3.0, delta=0.20)
        self.assertTrue(wt_ok["overall_pass"])
        png_ok = Path(wt_ok["heatmap_png_path"])
        self.assertTrue(png_ok.is_file())
        self.assertTrue(png_ok.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

        # 2b. Pocket housing with dangerous 1.0 mm thin floor (Z=15 cut down 14 mm -> 1.0 mm floor under CNC min 1.5 mm)
        thin_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "ThinFloor_1mm",
            "features": [
                {
                    "id": "BLK",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "rect", "x": -25, "y": -20, "w": 50, "h": 40},
                    "depth": 15,
                },
                {
                    "id": "DEEP_POCKET",
                    "op": "cut",
                    "plane": "front",
                    "start_offset": 15,
                    "profile": {"type": "rect", "x": -18, "y": -13, "w": 36, "h": 26},
                    "depth": 14,
                },
            ],
        }
        _, b_thin = _dispatch("occ_build_part", {"instruction": thin_instr, "out_dir": f"{self.run_tag}/wall_thin"})
        self.assertTrue(b_thin["ok"], b_thin)

        res_th, wt_th = _dispatch(
            "analyze_wall_thickness",
            {
                "step_path": b_thin["step_path"],
                "process": "cnc_machining",
                "render_heatmap_png": True,
                "out_dir": f"{self.run_tag}/wall_thin",
            },
        )
        self.assertFalse(res_th.get("isError"), wt_th)
        self.assertFalse(wt_th["overall_pass"])
        self.assertFalse(wt_th["checks"]["min_wall_pass"])
        self.assertAlmostEqual(wt_th["thickness_mm"]["min"], 1.0, delta=0.15)
        self.assertGreater(wt_th["risk_metrics"]["thin_area_pct"], 5.0)
        h0 = wt_th["risk_metrics"]["thinnest_hotspots"][0]
        self.assertTrue(h0["below_min_spec"])
        # Hotspot Z should lie on the thin floor (Z=0 or Z=1.0 mm)
        self.assertLessEqual(h0["point_mm"][2], 1.2)

    def test_03_multimaterial_assembly_fea_thermal_mechanical_and_gap_guard(self) -> None:
        # Build a 50x20x20 bar segment (X=[0,50], Y=[-10,10], Z=[0,20])
        seg_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "BarSegment_50x20x20",
            "features": [
                {
                    "id": "SEG",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "rect", "x": 0, "y": -10, "w": 50, "h": 20},
                    "depth": 20,
                }
            ],
        }
        _, seg = _dispatch("occ_build_part", {"instruction": seg_instr, "out_dir": f"{self.run_tag}/asm_parts"})
        self.assertTrue(seg["ok"], seg)
        seg_step = seg["step_path"]

        # 3a. Bi-Material Thermal Compound Bar: 40Cr_QT (X=0..50) bonded to 6061_T6 (X=50..100), both ends fixed, dT=+100 C
        # 1D Analytical axial stress:
        #   eps_tot = (alpha1 + alpha2)*dT = (11.8e-6 + 23.6e-6)*100 = 3.54e-3
        #   sigma = eps_tot / (1/E1 + 1/E2) = 3.54e-3 / (1/211000 + 1/68900) = 183.87 MPa
        res_th, fea_th = _dispatch(
            "run_assembly_fea_c3d10",
            {
                "assembly_name": "BiMaterial_Thermal_Compound_Bar",
                "parts": [
                    {"id": "Steel_Bar", "step_path": seg_step, "pos_mm": [0, 0, 0], "material": "40Cr_QT"},
                    {"id": "Al_Bar", "step_path": seg_step, "pos_mm": [50, 0, 0], "material": "6061_T6"},
                ],
                "fixed_faces": ["x_min", "x_max"],
                "delta_temp_c": 100.0,
                "n_modes": 2,
                "render_stress_png": True,
                "out_dir": f"{self.run_tag}/asm_fea_thermal",
            },
        )
        self.assertFalse(res_th.get("isError"), fea_th)
        self.assertTrue(fea_th["ok"])
        self.assertEqual(fea_th["sw_solver_calls"], 0)
        self.assertTrue(fea_th["interface_connectivity"]["connected"])
        self.assertGreater(fea_th["interface_connectivity"]["total_shared_interface_nodes"], 15)
        self.assertEqual(fea_th["mesh"]["negative_jacobians"], 0)
        self.assertLess(fea_th["global_summary"]["free_dof_residual"], 1e-8)

        # Governing weakest link MUST be Al_Bar (yield 240 MPa vs 40Cr 785 MPa under same axial force!)
        self.assertEqual(fea_th["global_summary"]["governing_part_id"], "Al_Bar")
        by_id = {p["part_id"]: p for p in fea_th["per_part_results"]}
        # Mean Von Mises stress in both halves stays close to 183.9 MPa (with modest 3D clamped Poisson triaxiality)
        self.assertGreater(by_id["Steel_Bar"]["mean_vm_mpa"], 160.0)
        self.assertLess(by_id["Steel_Bar"]["mean_vm_mpa"], 220.0)
        self.assertGreater(by_id["Al_Bar"]["mean_vm_mpa"], 160.0)
        self.assertLess(by_id["Al_Bar"]["mean_vm_mpa"], 220.0)
        self.assertGreater(by_id["Steel_Bar"]["safety_factor"], by_id["Al_Bar"]["safety_factor"] * 2.0)

        # Multi-material consistent mass check: Steel (0.157 kg) + Al (0.054 kg) = 0.211 kg
        self.assertAlmostEqual(fea_th["global_summary"]["total_mass_kg"], 0.211, delta=0.005)
        self.assertIsNotNone(fea_th["modal_analysis"])
        self.assertEqual(len(fea_th["modal_analysis"]["modes"]), 2)
        self.assertGreater(fea_th["modal_analysis"]["first_natural_freq_hz"], 500.0)

        png_fea = Path(fea_th["stress_png_path"])
        self.assertTrue(png_fea.is_file())
        self.assertTrue(png_fea.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

        # 3b. Bi-Material Mechanical Cantilever load transfer across conformal interface
        res_m, fea_m = _dispatch(
            "run_assembly_fea_c3d10",
            {
                "assembly_name": "BiMaterial_Cantilever",
                "parts": [
                    {"id": "Steel_Root", "step_path": seg_step, "pos_mm": [0, 0, 0], "material": "40Cr_QT"},
                    {"id": "Al_Tip", "step_path": seg_step, "pos_mm": [50, 0, 0], "material": "6061_T6"},
                ],
                "fixed_face": "x_min",
                "load_face": "x_max",
                "load_vector_n": [0.0, 0.0, -800.0],
            },
        )
        self.assertFalse(res_m.get("isError"), fea_m)
        self.assertTrue(fea_m["ok"])
        by_m = {p["part_id"]: p for p in fea_m["per_part_results"]}
        # Bending moment is higher at root (Steel), lower at tip (Al); both must carry real load!
        self.assertGreater(by_m["Steel_Root"]["engineering_vm_mpa"], by_m["Al_Tip"]["engineering_vm_mpa"])
        self.assertGreater(by_m["Al_Tip"]["engineering_vm_mpa"], 10.0)
        self.assertGreater(fea_m["global_summary"]["max_displacement_mm"], 0.10)

        # 3c. Disconnected gap guard (5 mm air gap must reject cleanly with isError=True)
        res_gap, fea_gap = _dispatch(
            "run_assembly_fea_c3d10",
            {
                "assembly_name": "Disconnected_Gap_Test",
                "parts": [
                    {"id": "Left_Part", "step_path": seg_step, "pos_mm": [0, 0, 0], "material": "40Cr_QT"},
                    {"id": "Floating_Part", "step_path": seg_step, "pos_mm": [55, 0, 0], "material": "6061_T6"},
                ],
                "fixed_face": "x_min",
                "load_face": "x_max",
                "load_vector_n": [0.0, 0.0, -100.0],
            },
        )
        self.assertTrue(res_gap.get("isError"))
        self.assertFalse(fea_gap["ok"])
        self.assertIn("Floating_Part", fea_gap["error"])


if __name__ == "__main__":
    unittest.main()
