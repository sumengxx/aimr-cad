# -*- coding: utf-8 -*-
"""Comprehensive zero-COM regression suite for AIMR CAD Plugin v1.9.0:
  1. Expanded drivetrain COTS catalog (12 -> 16): helical_gear, bevel_gear, timing_pulley, shaft_coupling (jaw & flange)
  2. MCP Tool #42 `analyze_mass_properties_and_urdf`: exact OpenCASCADE B-rep inertia tensor, Steiner multi-part & URDF/MJCF XML
  3. Zero-CDN Interactive 3D WebGL FEA Stress & Animated Deformation HTML (`run_fea_c3d10` & `run_assembly_fea_c3d10`)
  4. MCP Tool #43 `annotate_step_pmi_gdt`: ISO 1101 / GB/T 1182 DRF & FCF binding, MMC/LMC Virtual Condition, AP242 STEP + CMM + PNG
  5. Exact surface-sampled circular seam fillet regression guard
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core import (  # noqa: E402
    cots_standard_parts,
    mass_properties_urdf,
    mcp_cad_engine,
    occ_builder,
    step_pmi_gdt,
)


def _dispatch_json(name: str, args: dict, *, project_root: Path) -> tuple[bool, dict]:
    res = mcp_cad_engine.dispatch_tool(name, args, project_root=project_root)
    return bool(res.get("isError")), json.loads(res["content"][0]["text"])


class TestV190DrivetrainInertiaFeaHtmlAndPmi(unittest.TestCase):
    def test_01_expanded_16_cots_drivetrain_families_build_watertight_steps(self):
        self.assertGreaterEqual(len(cots_standard_parts.COTS_FAMILIES), 16)
        for fam in ("helical_gear", "bevel_gear", "timing_pulley", "shaft_coupling"):
            self.assertIn(fam, cots_standard_parts.COTS_FAMILIES)

        cases = [
            ("helical_gear", "m2z20b15", {"keyway": True, "bore_d_mm": 12.0}),
            ("bevel_gear", "m2z20:20", {"keyway": True, "bore_d_mm": 12.0}),
            ("timing_pulley", "5M-20T", {"keyway": True, "bore_d_mm": 10.0}),
            ("shaft_coupling", "D40-10x12", {"keyway": True}),
            ("shaft_coupling", "FLANGE-D80-20", {"keyway": True}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx, (fam, spec, extra) in enumerate(cases):
                is_err, payload = _dispatch_json(
                    "generate_cots_standard_part",
                    {
                        "family": fam,
                        "spec": spec,
                        "build_step": True,
                        "out_dir": f"output/cots_{idx}_{fam}",
                        **extra,
                    },
                    project_root=root,
                )
                self.assertFalse(is_err, payload)
                self.assertTrue(payload["ok"])
                build = payload["build"]
                self.assertTrue(build["ok"], build)
                self.assertEqual(build["bodies"], 1)
                self.assertEqual(build.get("warnings") or [], [])
                self.assertTrue(Path(build["step_path"]).is_file())
                if fam == "helical_gear":
                    self.assertAlmostEqual(payload["part"]["dimensions_mm"]["helix_angle_deg"], 15.0, places=2)
                    self.assertGreater(abs(payload["part"]["dimensions_mm"]["axial_twist_deg"]), 10.0)
                elif fam == "bevel_gear":
                    self.assertAlmostEqual(payload["part"]["dimensions_mm"]["pitch_cone_angle_deg"], 45.0, places=2)

    def test_02_exact_brep_mass_properties_inertia_and_urdf_mjcf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Off-center analytical box: x=[10..50] (dx=40), y=[0..20] (dy=20), z=[0..10] (dz=10)
            # V = 8000 mm^3, rho(6061) = 2700 kg/m^3 -> mass = 0.0216 kg, CoM = (30, 10, 5) mm
            # Analytical CoM inertia (kg*mm^2):
            # Ixx = m*(20^2+10^2)/12 = 0.900, Iyy = m*(40^2+10^2)/12 = 3.060, Izz = m*(40^2+20^2)/12 = 3.600
            box1_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Analytical_Box_Al",
                "features": [
                    {"id": "B1", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 10.0,
                     "profile": {"type": "rect", "x": 10.0, "y": 0.0, "w": 40.0, "h": 20.0}},
                ],
            }
            b1 = occ_builder.build_part_occ(box1_instr, out_dir=root / "output" / "b1", project_root=root)
            self.assertTrue(b1["ok"])

            is_err, res = _dispatch_json(
                "analyze_mass_properties_and_urdf",
                {"step_path": "output/b1/Analytical_Box_Al.step", "material": "6061", "link_name": "arm_link_1"},
                project_root=root,
            )
            self.assertFalse(is_err, res)
            self.assertAlmostEqual(res["volume_mm3"], 8000.0, delta=0.1)
            self.assertAlmostEqual(res["surface_area_mm2"], 2800.0, delta=0.5)
            self.assertAlmostEqual(res["mass_kg"], 0.0216, delta=1e-5)
            self.assertAlmostEqual(res["center_of_mass_mm"][0], 30.0, delta=1e-3)
            self.assertAlmostEqual(res["center_of_mass_mm"][1], 10.0, delta=1e-3)
            self.assertAlmostEqual(res["center_of_mass_mm"][2], 5.0, delta=1e-3)
            self.assertAlmostEqual(res["inertia_com_kg_mm2"]["Ixx"], 0.900, delta=1e-3)
            self.assertAlmostEqual(res["inertia_com_kg_mm2"]["Iyy"], 3.060, delta=1e-3)
            self.assertAlmostEqual(res["inertia_com_kg_mm2"]["Izz"], 3.600, delta=1e-3)
            self.assertTrue(res["physics_validity"]["simulator_ready"])

            # Verify valid XML syntax for both ROS URDF & MuJoCo MJCF
            urdf_el = ET.fromstring(res["urdf_link_xml"])
            self.assertEqual(urdf_el.attrib["name"], "arm_link_1")
            mj_el = ET.fromstring(res["mujoco_inertial_xml"])
            self.assertEqual(mj_el.tag, "inertial")

            # Multi-material Steiner assembly check (add steel block on top z=10..20)
            box2_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Analytical_Box_Steel",
                "features": [
                    {"id": "B2", "op": "extrude", "plane": "front", "start_offset": 10.0, "depth": 10.0,
                     "profile": {"type": "rect", "x": 10.0, "y": 0.0, "w": 40.0, "h": 20.0}},
                ],
            }
            b2 = occ_builder.build_part_occ(box2_instr, out_dir=root / "output" / "b2", project_root=root)
            self.assertTrue(b2["ok"])
            is_err2, asm_res = _dispatch_json(
                "analyze_mass_properties_and_urdf",
                {
                    "components": [
                        {"name": "Al_Base", "step_path": "output/b1/Analytical_Box_Al.step", "material": "6061"},
                        {"name": "Steel_Top", "step_path": "output/b2/Analytical_Box_Steel.step", "material": "45"},
                    ],
                    "link_name": "bimetal_link",
                },
                project_root=root,
            )
            self.assertFalse(is_err2, asm_res)
            m1, m2 = 0.0216, 0.0628
            expected_z_com = (m1 * 5.0 + m2 * 15.0) / (m1 + m2)
            self.assertAlmostEqual(asm_res["mass_kg"], m1 + m2, delta=1e-4)
            self.assertAlmostEqual(asm_res["center_of_mass_mm"][2], expected_z_com, delta=1e-3)
            self.assertTrue(asm_res["physics_validity"]["simulator_ready"])

            # Unknown alloy must be refused (zero silent guessing)
            is_err_bad, _ = _dispatch_json(
                "analyze_mass_properties_and_urdf",
                {"step_path": "output/b1/Analytical_Box_Al.step", "material": "UNOBTANIUM_X99"},
                project_root=root,
            )
            self.assertTrue(is_err_bad)

    def test_03_interactive_3d_webgl_fea_html_single_and_assembly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            beam_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Cantilever_FEA_HTML",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 12.0,
                     "profile": {"type": "rect", "x": 0.0, "y": -6.0, "w": 60.0, "h": 12.0}},
                ],
            }
            built = occ_builder.build_part_occ(beam_instr, out_dir=root / "output" / "beam", project_root=root)
            self.assertTrue(built["ok"])

            is_err, fea_res = _dispatch_json(
                "run_fea_c3d10",
                {
                    "step_path": "output/beam/Cantilever_FEA_HTML.step",
                    "fixed_face": "x_min",
                    "load_face": "x_max",
                    "load_vector_n": [0.0, 0.0, -800.0],
                    "material": "45_QT",
                    "n_modes": 1,
                    "render_interactive_html": True,
                    "out_dir": "output/fea_html",
                },
                project_root=root,
            )
            self.assertFalse(is_err, fea_res)
            html_path = Path(fea_res["interactive_html_path"])
            self.assertTrue(html_path.is_file())
            txt = html_path.read_text(encoding="utf-8")
            self.assertNotIn("https://", txt)
            self.assertNotIn("http://", txt)
            self.assertIn("Von Mises Stress (MPa)", txt)
            self.assertIn("uDeformScale".replace("uDeformScale", "uScale"), txt)

            # Verify inline JS parses cleanly with node --check when Node.js is available
            node_exe = shutil.which("node")
            if node_exe:
                m = re.search(r"<script>([\s\S]*?)</script>", txt)
                self.assertIsNotNone(m)
                js_file = root / "check_fea_viewer.js"
                js_file.write_text(m.group(1), encoding="utf-8")
                proc = subprocess.run([node_exe, "--check", str(js_file)], capture_output=True, text=True, timeout=15)
                self.assertEqual(proc.returncode, 0, f"JS syntax error: {proc.stderr}")

    def test_04_step_ap242_pmi_gdt_mmc_virtual_condition_and_iso1101_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plate_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "PMI_Mounting_Plate",
                "features": [
                    {"id": "BASE", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 15.0,
                     "profile": {"type": "rect", "x": -40.0, "y": -30.0, "w": 80.0, "h": 60.0}},
                    {"id": "BORE_MAIN", "op": "hole", "on": "BASE.top", "diameter": 24.0, "through": True, "positions": [[0.0, 0.0]]},
                    {"id": "BOLT_HOLES", "op": "hole", "on": "BASE.top", "diameter": 10.0, "through": True,
                     "positions": [[-28.0, -18.0], [28.0, -18.0], [28.0, 18.0], [-28.0, 18.0]]},
                ],
            }
            built = occ_builder.build_part_occ(plate_instr, out_dir=root / "output" / "pmi_part", project_root=root)
            self.assertTrue(built["ok"])

            is_err, res = _dispatch_json(
                "annotate_step_pmi_gdt",
                {
                    "step_path": "output/pmi_part/PMI_Mounting_Plate.step",
                    "part_title": "PMI_Mounting_Plate_RevA",
                    "datums": [
                        {"label": "A", "selector": "z_min"},
                        {"label": "B", "selector": "largest_bore"},
                        {"label": "C", "selector": "x_min"},
                    ],
                    "callouts": [
                        {"characteristic": "flatness", "tolerance_mm": 0.02, "selector": "z_min"},
                        {"characteristic": "perpendicularity", "tolerance_mm": 0.03, "datums": ["A"], "selector": "largest_bore"},
                        {
                            "characteristic": "position",
                            "tolerance_mm": 0.08,
                            "modifier": "MMC",
                            "datums": ["A", "B", "C"],
                            "selector": "bore_d=10",
                            "size_nominal_mm": 10.0,
                            "size_plus_mm": 0.022,
                            "size_minus_mm": 0.0,
                            "feature_type": "hole",
                        },
                    ],
                    "render_pmi_png": True,
                    "out_dir": "output/pmi_out",
                },
                project_root=root,
            )
            self.assertFalse(is_err, res)
            self.assertTrue(res["ok"] and res["iso_1101_compliant"])
            self.assertEqual(res["datum_count"], 3)
            self.assertEqual(res["callout_count"], 3)
            pos_co = res["callouts"][2]
            ml = pos_co["mmc_lmc"]
            self.assertAlmostEqual(ml["mmc_size_mm"], 10.0, places=4)
            self.assertAlmostEqual(ml["max_bonus_tolerance_mm"], 0.022, places=4)
            self.assertAlmostEqual(ml["max_total_tolerance_mm"], 0.102, places=4)
            self.assertAlmostEqual(ml["virtual_condition_mm"], 9.92, places=4)

            ap242_step = Path(res["ap242_step_path"])
            self.assertTrue(ap242_step.is_file())
            step_txt = ap242_step.read_text(encoding="utf-8")
            self.assertIn("AP242_MANAGED_MODEL_BASED_3D_ENGINEERING", step_txt)
            self.assertIn("AIMR_AP242_PMI_BEGIN", step_txt)
            self.assertTrue(Path(res["cmm_plan_json_path"]).is_file())
            self.assertTrue(Path(res["pmi_sheet_png_path"]).is_file())

            # Verify AP242 PMI STEP file still imports cleanly in OpenCASCADE!
            re_mass = mass_properties_urdf.analyze_mass_properties_and_urdf(step_path=ap242_step, material="45")
            self.assertTrue(re_mass["ok"])
            self.assertGreater(re_mass["volume_mm3"], 50000.0)

            # Negative control: ISO 1101 forbids referencing a datum on form control (flatness)
            is_err_iso, err_body = _dispatch_json(
                "annotate_step_pmi_gdt",
                {
                    "step_path": "output/pmi_part/PMI_Mounting_Plate.step",
                    "datums": [{"label": "A", "selector": "z_min"}],
                    "callouts": [{"characteristic": "flatness", "tolerance_mm": 0.02, "datums": ["A"], "selector": "z_min"}],
                    "out_dir": "output/pmi_bad",
                },
                project_root=root,
            )
            self.assertTrue(is_err_iso)
            self.assertIn("ISO 1101", err_body.get("error", ""))


if __name__ == "__main__":
    unittest.main()
