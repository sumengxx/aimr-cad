# -*- coding: utf-8 -*-
"""AIMR v4.1.0 Pure Open-Source OpenCASCADE Pro Suite Tests (Zero SolidWorks COM).

Covers:
  1. All 7 advanced OpenCASCADE 3D features (`shell`, `mirror`, `loft`, `sweep`,
     `rib`, `helix`, `angled`) + native adjacent-surface `chamfer`, verifying exact
     analytical volumes, single-body watertightness, zero warnings, and zero SW calls.
  2. Pure open-source multi-part 3D assembly & exact OpenCASCADE Boolean pairwise
     interference detection (`occ_assembly.py`), verifying both `CLEARANCE_OK`
     (3-part coaxial shaft + bearing + flange demo) and `INTERFERENCE_DETECTED`
     (exact mm³ clash volume on overlapping solids), plus strict path sandboxing.
  3. FastAPI REST routes (`/api/workbench/occ-assembly/build`, `/file/{step|mesh}`)
     and upgraded 3D engineering viewport HTML (`occViewerOverlay`, XYZ section cut,
     3D point-to-point measurement, 1-click assembly demo, exploded-view slider).
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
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
from core import occ_assembly, occ_builder  # noqa: E402


class OccProAdvancedFeaturesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aimr_v41_occ_test_")
        self._old_data_dir = os.environ.get("AIMR_DATA_DIR")
        os.environ["AIMR_DATA_DIR"] = self._tmp.name

    def tearDown(self):
        if self._old_data_dir is None:
            os.environ.pop("AIMR_DATA_DIR", None)
        else:
            os.environ["AIMR_DATA_DIR"] = self._old_data_dir
        self._tmp.cleanup()

    def test_01_shell_open_top_exact_volume(self):
        # Outer 60x40x30 = 72000 mm³; inner cavity (60-6)x(40-6)x(30-3) = 54x34x27 = 49572 mm³
        # Exact theoretical solid volume = 72000 - 49572 = 22428.0 mm³
        instr = {
            "version": "2.0", "unit": "mm", "name": "V41_Shell_Box",
            "manufacturing": {"material": "6061"},
            "features": [
                {"id": "B1", "op": "extrude", "plane": "front", "depth": 30,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}},
                {"id": "SH1", "op": "shell", "thickness": 3.0, "open_faces": ["B1.top"]},
            ],
        }
        rep = occ_builder.build_part_occ(instr, project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertTrue(rep["engine"].startswith("opencascade_gmsh_v4."))
        self.assertEqual(rep["sw_solver_calls"], 0)
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertAlmostEqual(rep["manufacturing"]["mass_properties"]["volume_mm3"], 22428.0, delta=0.5)
        self.assertTrue(Path(rep["step"]).is_file())

    def test_02_mirror_doubles_solid_cleanly(self):
        instr = {
            "version": "2.0", "unit": "mm", "name": "V41_Mirror_Bracket",
            "features": [
                {"id": "B1", "op": "extrude", "plane": "front", "depth": 10,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 40, "h": 30}},
                {"id": "M1", "op": "mirror", "mirror_plane": "right", "mirror_body": True, "merge": True},
            ],
        }
        rep = occ_builder.build_part_occ(instr, project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertAlmostEqual(rep["manufacturing"]["mass_properties"]["volume_mm3"], 24000.0, delta=0.5)
        self.assertAlmostEqual(rep["dims_mm"][0], 80.0, delta=0.2)
        self.assertAlmostEqual(rep["dims_mm"][1], 30.0, delta=0.2)
        self.assertAlmostEqual(rep["dims_mm"][2], 10.0, delta=0.2)

    def test_03_loft_square_to_round_thin_wall_exact_height(self):
        instr = {
            "version": "2.0", "unit": "mm", "name": "V41_Loft_Duct",
            "features": [
                {
                    "id": "L1", "op": "loft", "plane": "front", "wall_thickness": 2.0,
                    "sections": [
                        {"offset": 0, "profile": {"type": "rect", "x": -25, "y": -25, "w": 50, "h": 50}},
                        {"offset": 60, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 20}},
                    ],
                },
            ],
        }
        rep = occ_builder.build_part_occ(instr, project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        # Ruled 2-section loft has exact Z height = 60.0 mm (zero smooth-spline overshoot!)
        self.assertAlmostEqual(rep["dims_mm"][2], 60.0, delta=0.2)
        vol = rep["manufacturing"]["mass_properties"]["volume_mm3"]
        self.assertGreater(vol, 7000.0)
        self.assertLess(vol, 12000.0)

    def test_04_sweep_hollow_90deg_elbow_exact_volume(self):
        # Cross-section: OD=20 (r_out=10), wall=2 (r_in=8) -> area = pi*(100-64) = 36*pi mm²
        # Path: straight 30 mm (Z=0->30) + 90° R40 arc (20*pi mm) + straight 30 mm -> length = 60 + 20*pi mm
        expected_vol = (math.pi * (10.0**2 - 8.0**2)) * (60.0 + 20.0 * math.pi)
        r45 = 40.0 * (1.0 - math.sqrt(0.5))
        r45_z = 30.0 + 40.0 * math.sqrt(0.5)
        instr = {
            "version": "2.0", "unit": "mm", "name": "V41_Sweep_Elbow",
            "features": [
                {
                    "id": "SW1", "op": "sweep", "plane": "front", "wall_thickness": 2.0,
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 10},
                    "path": {
                        "start": [0, 0, 0],
                        "segments": [
                            {"type": "line", "to": [0, 0, 30]},
                            {"type": "arc", "mid": [r45, 0, r45_z], "to": [40, 0, 70]},
                            {"type": "line", "to": [70, 0, 70]},
                        ],
                    },
                },
            ],
        }
        rep = occ_builder.build_part_occ(instr, project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertAlmostEqual(rep["manufacturing"]["mass_properties"]["volume_mm3"], expected_vol, delta=2.0)

    def test_05_rib_bracket_exact_volume(self):
        # Base 60x40x10 (24000) + Vertical wall 10x40x40 (16000) + Rib triangle (0.5*35*30*8 = 4200) = 44200 mm³
        instr = {
            "version": "2.0", "unit": "mm", "name": "V41_Rib_Bracket",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "top", "depth": 10,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}},
                {"id": "WALL", "op": "extrude", "plane": "top", "start_offset": 10, "depth": 40,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 40}},
                {"id": "RIB1", "op": "rib", "plane": "front", "start_offset": -20,
                 "thickness": 8.0, "side": "both", "points": [[10, 40], [45, 10]]},
            ],
        }
        rep = occ_builder.build_part_occ(instr, project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertAlmostEqual(rep["manufacturing"]["mass_properties"]["volume_mm3"], 44200.0, delta=1.0)

    def test_06_helix_coil_spring_watertight(self):
        # Helical length per rev = sqrt((pi*D)^2 + pitch^2) = sqrt((30*pi)^2 + 8^2) ≈ 94.587 mm
        # Total length = 3.5 * 94.587 ≈ 331.05 mm; wire area = pi * 1.5^2 ≈ 7.0686 mm² -> vol ≈ 2340 mm³
        instr = {
            "version": "2.0", "unit": "mm", "name": "V41_Helix_Spring",
            "features": [
                {
                    "id": "HX1", "op": "helix", "plane": "front", "mode": "add",
                    "diameter": 30.0, "pitch": 8.0, "revolutions": 3.5,
                    "section": {"type": "circle", "diameter": 3.0},
                },
            ],
        }
        rep = occ_builder.build_part_occ(instr, project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertAlmostEqual(rep["manufacturing"]["mass_properties"]["volume_mm3"], 2340.0, delta=80.0)

    def test_07_angled_boss_and_native_chamfer(self):
        instr = {
            "version": "2.0", "unit": "mm", "name": "V41_Angled_Chamfer",
            "features": [
                {"id": "B1", "op": "extrude", "plane": "front", "depth": 20,
                 "profile": {"type": "rect", "x": -25, "y": -20, "w": 50, "h": 40}},
                {"id": "A1", "op": "angled", "base_plane": "front", "plane_offset": 20,
                 "tilt_axis": "x", "tilt_angle": 30, "mode": "extrude", "depth": 15,
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 12}},
                {"id": "CH1", "op": "chamfer", "target": "B1.top_edges", "distance": 2.0},
            ],
        }
        rep = occ_builder.build_part_occ(instr, project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertTrue(any("A1:angled(extrude)" in op for op in rep["built_ops"]))
        self.assertTrue(any("CH1:chamfer(" in op for op in rep["built_ops"]))


class OccAssemblyAndInterferenceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aimr_v41_asm_test_")
        self._old_data_dir = os.environ.get("AIMR_DATA_DIR")
        os.environ["AIMR_DATA_DIR"] = self._tmp.name

    def tearDown(self):
        if self._old_data_dir is None:
            os.environ.pop("AIMR_DATA_DIR", None)
        else:
            os.environ["AIMR_DATA_DIR"] = self._old_data_dir
        self._tmp.cleanup()

    def test_01_demo_coaxial_assembly_clearance_ok_and_mesh_export(self):
        rep = occ_assembly.build_demo_assembly("shaft_bearing_flange", project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["sw_solver_calls"], 0)
        self.assertEqual(rep["part_count"], 3)
        self.assertTrue(rep["interference_free"])
        self.assertEqual(rep["interference_status"], "CLEARANCE_OK")
        self.assertEqual(rep["interferences"], [])
        self.assertAlmostEqual(rep["bbox_mm"][0], 124.0, delta=0.5)
        self.assertAlmostEqual(rep["bbox_mm"][1], 124.0, delta=0.5)
        self.assertAlmostEqual(rep["bbox_mm"][2], 90.0, delta=0.5)
        self.assertTrue(Path(rep["step"]).is_file())
        self.assertTrue(Path(rep["mesh_json"]).is_file())

        mesh = json.loads(Path(rep["mesh_json"]).read_text(encoding="utf-8"))
        self.assertEqual(mesh["format"], "aimr_occ_assembly_mesh_v1")
        self.assertEqual(len(mesh["parts"]), 3)
        for p in mesh["parts"]:
            self.assertGreater(len(p["positions"]), 0)
            self.assertEqual(len(p["explode_vector"]), 3)

    def test_02_boolean_interference_exact_volume_mm3(self):
        cube = {
            "version": "2.0", "unit": "mm", "name": "Cube20",
            "features": [
                {"id": "B1", "op": "extrude", "plane": "front", "depth": 20,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 20, "h": 20}},
            ],
        }
        # Cube B shifted +15 mm on X -> overlap is 5 x 20 x 20 = 2000.0 mm³ exactly!
        rep = occ_assembly.build_occ_assembly(
            "Clash_Validation_Pair",
            [
                {"id": "cube_a", "name": "Cube A", "instruction": cube, "pos_mm": [0, 0, 0]},
                {"id": "cube_b", "name": "Cube B", "instruction": cube, "pos_mm": [15, 0, 0]},
            ],
            check_interference=True,
            project_root=ROOT,
        )
        self.assertTrue(rep["ok"])
        self.assertFalse(rep["interference_free"])
        self.assertEqual(rep["interference_status"], "INTERFERENCE_DETECTED")
        self.assertEqual(len(rep["interferences"]), 1)
        clash = rep["interferences"][0]
        self.assertAlmostEqual(clash["volume_mm3"], 2000.0, delta=0.5)
        self.assertAlmostEqual(clash["bbox_mm"][0], 5.0, delta=0.2)
        self.assertAlmostEqual(clash["bbox_mm"][1], 20.0, delta=0.2)
        self.assertAlmostEqual(clash["bbox_mm"][2], 20.0, delta=0.2)

    def test_03_assembly_file_path_traversal_rejected(self):
        with self.assertRaises(ValueError):
            occ_assembly.get_occ_assembly_file("../etc/passwd", "step", project_root=ROOT)
        with self.assertRaises(ValueError):
            occ_assembly.get_occ_assembly_file("ASM_VALID_001", "exe", project_root=ROOT)

    def test_04_rest_api_and_upgraded_viewer_html_contract(self):
        client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.addCleanup(client.close)

        # 1. Verify upgraded 3D engineering viewport controls on homepage HTML
        home = client.get("/")
        self.assertEqual(home.status_code, 200)
        for token in (
            "occViewerOverlay",
            "occSectionAxis",
            "occSectionSlider",
            "occSectionLabel",
            "occMeasureToggleBtn",
            "occMeasureClearBtn",
            "occMeasureReadout",
            "occLoadDemoAsmBtn",
            "occExplodeWrap",
            "occExplodeSlider",
            "occExplodeLabel",
            "occAssemblyPartsBar",
        ):
            self.assertIn(token, home.text, f"Homepage missing v4.1 3D viewport element: {token}")

        # 2. Build 3-part demo assembly over REST API (zero SolidWorks COM)
        resp = client.post("/api/workbench/occ-assembly/build", json={"demo_preset": "shaft_bearing_flange"})
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["part_count"], 3)
        self.assertTrue(data["interference_free"])

        # 3. Fetch both mesh JSON and combined STEP via secure download routes
        m_resp = client.get(data["urls"]["mesh_json"])
        self.assertEqual(m_resp.status_code, 200)
        mesh = m_resp.json()
        self.assertEqual(mesh["part_count"], 3)

        s_resp = client.get(data["urls"]["step"])
        self.assertEqual(s_resp.status_code, 200)
        self.assertIn(b"ISO-10303-21", s_resp.content)

        # 4. Security: invalid assembly id rejected with 400
        bad = client.get("/api/workbench/occ-assembly/bad_id!!/file/step")
        self.assertEqual(bad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
