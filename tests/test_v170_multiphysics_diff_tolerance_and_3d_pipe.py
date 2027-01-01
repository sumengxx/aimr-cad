"""Cross-platform zero-COM regression tests for v1.7.0 major capability expansions:
1. Multi-physics visual C3D10 FEA: cylindrical `fixed_bores`, multi-face `fixed_faces`, pure `torque_nm`,
   exact thermo-elastic `delta_temp_c`, 2-level `verify_convergence`, and 2x2 stress/deformed PNG output.
2. Exact 3D B-rep CAD Diff (`occ_compare_steps`): Boolean added/removed volumes, 3D IoU, exact
   bidirectional surface Hausdorff distance, and Red/Green 4-view diff PNG.
3. ISO 286 / GB/T 1800.2 fits, Worst-Case + RSS + Monte-Carlo tolerance stack-up, and VDI 2230 bolted joint
   calculator (`analyze_tolerance_and_joint`).
4. 3D spatial multi-bend hollow pipe sweep (`sweep` with `path: {points, bend_radius}` + `wall_thickness`).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import sys
import unittest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from core import mcp_cad_engine as mce
from core import sweep_geometry


def _call(name: str, args: dict) -> dict:
    resp = mce.dispatch_tool(name, args, project_root=PROJECT_ROOT)
    data = json.loads(resp["content"][0]["text"])
    if resp.get("isError"):
        raise AssertionError(f"MCP tool {name} returned error: {data}")
    return data


class TestV170MajorCapabilities(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_rel = "output/_test_v170_caps"
        cls.tmp_abs = PROJECT_ROOT / cls.tmp_rel
        if cls.tmp_abs.exists():
            shutil.rmtree(cls.tmp_abs, ignore_errors=True)
        cls.tmp_abs.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.tmp_abs.exists():
            shutil.rmtree(cls.tmp_abs, ignore_errors=True)

    def test_1_multiphysics_fea_bore_clamp_thermal_torque_and_stress_png(self) -> None:
        # Build a lug plate with a Ø10 cylindrical mounting bore at (15, 0, z)
        lug_spec = {
            "version": "2.0",
            "name": "Test_Lug_Bore",
            "unit": "mm",
            "features": [
                {
                    "id": "F1_PLATE",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": -5.0,
                    "depth": 10.0,
                    "profile": {"type": "polygon", "points": [[0, -15], [70, -15], [70, 15], [0, 15]]},
                },
                {
                    "id": "F2_BORE",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "reverse": True,
                    "start_offset": -6.0,
                    "depth": 12.0,
                    "profile": {"type": "circle", "cx": 15.0, "cy": 0.0, "r": 5.0},
                },
            ],
        }
        lug = _call("occ_build_part", {"instruction": lug_spec, "out_dir": f"{self.tmp_rel}/lug"})
        # Clamp INSIDE the Ø10 bore, apply 400 N shear + 2-level convergence + stress PNG
        fea_lug = _call("run_fea_c3d10", {
            "step_path": lug["step_path"],
            "fixed_bores": [{"axis": "z", "center": [15.0, 0.0, 0.0], "radius_mm": 5.0}],
            "load_face": "x_max",
            "load_vector_n": [0.0, 400.0, 0.0],
            "material": "45_QT",
            "n_modes": 1,
            "verify_convergence": True,
            "render_stress_png": True,
            "out_dir": f"{self.tmp_rel}/lug_fea",
        })
        self.assertTrue(fea_lug["ok"])
        self.assertGreater(fea_lug["boundary_conditions"]["fixed_node_count"], 20)
        self.assertEqual(fea_lug["results"]["negative_jacobians"], 0)
        self.assertLess(fea_lug["results"]["equilibrium_rel_err"], 1e-6)
        self.assertIsNotNone(fea_lug["convergence"])
        self.assertTrue(Path(fea_lug["stress_png_path"]).is_file())

        # Cylinder Ø24 x 100 mm for exact analytical thermal & pure torque verification
        bar_spec = {
            "version": "2.0",
            "name": "Test_Shaft_24",
            "unit": "mm",
            "features": [
                {
                    "id": "F1_BAR",
                    "op": "extrude",
                    "plane": "right",
                    "start_offset": 0.0,
                    "depth": 100.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 12.0},
                }
            ],
        }
        bar = _call("occ_build_part", {"instruction": bar_spec, "out_dir": f"{self.tmp_rel}/bar"})

        # Clamped-clamped +100 C thermal compression on 45_QT
        th = _call("run_fea_c3d10", {
            "step_path": bar["step_path"],
            "fixed_faces": ["x_min", "x_max"],
            "delta_temp_c": 100.0,
            "material": "45_QT",
            "n_modes": 0,
        })
        self.assertTrue(th["ok"])
        self.assertEqual(th["results"]["negative_jacobians"], 0)
        self.assertLess(th["results"]["equilibrium_rel_err"], 1e-9)
        self.assertGreater(th["results"]["engineering_vm_mpa"], 220.0)
        self.assertIsNotNone(th["results"]["thermal_analysis"])

        # Pure 80 N·m torque on Ø24 shaft (analytical surface VM = sqrt(3)*16*T/(pi*d^3) = 51.05 MPa)
        tq = _call("run_fea_c3d10", {
            "step_path": bar["step_path"],
            "fixed_face": "x_min",
            "load_face": "x_max",
            "torque_nm": 80.0,
            "torque_axis": "x",
            "material": "45_QT",
            "n_modes": 0,
        })
        self.assertTrue(tq["ok"])
        self.assertLess(tq["results"]["equilibrium_rel_err"], 1e-9)
        self.assertAlmostEqual(tq["results"]["engineering_vm_mpa"], 48.0, delta=6.0)

    def test_2_occ_compare_steps_exact_boolean_and_hausdorff(self) -> None:
        # Base 40x30x20 block (Rev A) vs Rev B with 10x10x5 boss added (+500 mm3) and 8x8x6 pocket cut (-384 mm3)
        rev_a = {
            "version": "2.0",
            "name": "Block_RevA",
            "unit": "mm",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 20.0,
                 "profile": {"type": "polygon", "points": [[0, 0], [40, 0], [40, 30], [0, 30]]}},
            ],
        }
        rev_b = {
            "version": "2.0",
            "name": "Block_RevB",
            "unit": "mm",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 20.0,
                 "profile": {"type": "polygon", "points": [[0, 0], [40, 0], [40, 30], [0, 30]]}},
                {"id": "F2_BOSS", "op": "extrude", "plane": "front", "start_offset": 20.0, "depth": 5.0,
                 "profile": {"type": "polygon", "points": [[25, 10], [35, 10], [35, 20], [25, 20]]}},
                {"id": "F3_POCKET", "op": "cut", "plane": "front", "from_plane": True, "reverse": True,
                 "start_offset": 14.0, "depth": 7.0,
                 "profile": {"type": "polygon", "points": [[5, 11], [13, 11], [13, 19], [5, 19]]}},
            ],
        }
        sa = _call("occ_build_part", {"instruction": rev_a, "out_dir": f"{self.tmp_rel}/rev_a"})["step_path"]
        sb = _call("occ_build_part", {"instruction": rev_b, "out_dir": f"{self.tmp_rel}/rev_b"})["step_path"]

        # Self-diff must be exact zero deviation
        same = _call("occ_compare_steps", {"step_a": sa, "step_b": sa, "render_diff_png": False})
        self.assertTrue(same["geometry_equivalent"])
        self.assertAlmostEqual(same["boolean_diff"]["volumetric_iou"], 1.0, places=5)
        self.assertLess(same["surface_deviation"]["hausdorff_mm"], 1e-3)

        # Rev A -> Rev B exact Boolean added/removed & Hausdorff = 6.0 mm (pocket depth!)
        diff = _call("occ_compare_steps", {
            "step_a": sa,
            "step_b": sb,
            "render_diff_png": True,
            "out_dir": f"{self.tmp_rel}/diff_ab",
            "output_name": "RevA_vs_RevB",
        })
        self.assertFalse(diff["geometry_equivalent"])
        self.assertAlmostEqual(diff["boolean_diff"]["added_volume_mm3"], 500.0, delta=1.0)
        self.assertAlmostEqual(diff["boolean_diff"]["removed_volume_mm3"], 384.0, delta=1.0)
        self.assertAlmostEqual(diff["surface_deviation"]["hausdorff_mm"], 6.0, delta=0.15)
        self.assertTrue(Path(diff["diff_png_path"]).is_file())

    def test_3_tolerance_iso_fit_stackup_and_bolted_joint(self) -> None:
        # Exact ISO 286 Ø45 H7/k6 transition fit: H7=[0,+25], k6=[+2,+18] -> clr=[-18, +23] um
        fit = _call("analyze_tolerance_and_joint", {"mode": "iso_fit", "nominal_mm": 45.0, "fit_code": "H7/k6"})
        self.assertEqual(fit["fit_class"], "transition")
        self.assertAlmostEqual(fit["min_clearance_um"], -18.0, places=2)
        self.assertAlmostEqual(fit["max_clearance_um"], 23.0, places=2)

        # Mixed ISO + asymmetric tolerance stack-up
        st = _call("analyze_tolerance_and_joint", {
            "mode": "tolerance_stackup",
            "contributors": [
                {"name": "Housing_Bore", "nominal_mm": 20.0, "sign": +1, "iso_code": "H7"},
                {"name": "Pin_Shaft", "nominal_mm": 20.0, "sign": -1, "iso_code": "g6"},
            ],
            "target_min_mm": 0.005,
            "target_max_mm": 0.050,
            "n_samples": 40000,
        })
        self.assertTrue(st["ok"])
        self.assertAlmostEqual(st["worst_case"]["min_mm"], 0.007, places=4)
        self.assertAlmostEqual(st["worst_case"]["max_mm"], 0.041, places=4)
        self.assertTrue(st["spec_evaluation"]["worst_case_pass"])
        pct_sum = sum(r["contribution_pct"] for r in st["sensitivity_ranking"])
        self.assertAlmostEqual(pct_sum, 100.0, delta=0.2)

        # VDI 2230 bolted joint: 4x M10 Class 8.8 under 10 kN axial + 4 kN shear
        bj = _call("analyze_tolerance_and_joint", {
            "mode": "bolted_joint",
            "bolt_size": "M10",
            "property_class": "8.8",
            "n_bolts": 4,
            "axial_load_n": 10000.0,
            "shear_load_n": 4000.0,
            "clamped_bearing_limit_mpa": 350.0,
        })
        self.assertTrue(bj["ok"])
        self.assertTrue(bj["overall_pass"])
        self.assertAlmostEqual(bj["tightening"]["recommended_torque_nm"], 42.0, delta=6.0)
        self.assertGreater(bj["safety_factors"]["S_separation"], 3.0)
        self.assertGreater(bj["safety_factors"]["S_slip"], 1.5)

    def test_4_spatial_3d_multibend_hollow_pipe_sweep(self) -> None:
        # Validate pure 3D polyline expansion with oblique spatial bends
        pts = [[0, 0, 0], [0, 0, 45], [55, 0, 45], [55, 45, 45], [90, 45, 80]]
        norm = sweep_geometry.normalize_path({"points": pts, "bend_radius": 15.0})
        L_path = sweep_geometry.path_length(norm)
        # Expected analytical centerline length:
        #   Corners: 90 deg (sb=15), 90 deg (sb=15), 45 deg? Wait: leg2=(0,1,0), leg3=(35,0,35)/sqrt(2450) -> dot=0 -> 90 deg!
        #   All 3 corners are 90 deg! Length = (45+55+45+hypot(35,35)) - 3*(2*15 - pi/2*15)
        L_poly = 45.0 + 55.0 + 45.0 + math.hypot(35.0, 35.0)
        L_exp = L_poly - 3.0 * (30.0 - 0.5 * math.pi * 15.0)
        self.assertAlmostEqual(L_path, L_exp, delta=1e-4)

        # Build actual 3D hollow tube (OD=16, wall=2.0 -> A = pi*(8^2 - 6^2) = 28*pi)
        pipe_spec = {
            "version": "2.0",
            "name": "Test_3D_Pipe",
            "unit": "mm",
            "features": [
                {
                    "id": "F1_PIPE",
                    "op": "sweep",
                    "plane": "front",
                    "start_offset": 0.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 8.0},
                    "wall_thickness": 2.0,
                    "path": {"points": pts, "bend_radius": 15.0},
                }
            ],
        }
        res = _call("occ_build_part", {"instruction": pipe_spec, "out_dir": f"{self.tmp_rel}/pipe3d"})
        self.assertEqual(res["bodies"], 1)
        self.assertEqual(res["warnings"], [])
        meas = _call("occ_measure_and_accept_step", {"step_path": res["step_path"]})["measured"]
        v_theory = math.pi * (8.0**2 - 6.0**2) * L_exp
        rel_err = abs(meas["volume_mm3"] - v_theory) / v_theory
        self.assertLess(rel_err, 0.005, f"Hollow 3D pipe volume {meas['volume_mm3']} vs theory {v_theory}")


if __name__ == "__main__":
    unittest.main()
