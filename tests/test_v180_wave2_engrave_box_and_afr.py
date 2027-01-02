# -*- coding: utf-8 -*-
"""Regression tests for aimr-cad v1.8.0 Wave 2 Upgrades:
  1. Schema v2 `op: "engrave_text"` (3D vector engraved cut & raised embossed text, zero external fonts)
  2. `sheet_metal_base` with `box_flanges` (4-sided bent box, corner reliefs & 1:1 cross flat-pattern DXF)
  3. MCP Tool #41 `recognize_step_features` (counterbores, countersinks, PCD bolt circles, stepped shafts,
     multi-body contact matrix & standalone STEP splitter)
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


class TestV180Wave2EngraveBoxAndAfr(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.run_tag = f"_v180_w2_{uuid4().hex[:8]}"
        cls.out_dir = ROOT / "output" / cls.run_tag
        cls.out_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_01_engrave_and_emboss_3d_text(self) -> None:
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "AIMR_Nameplate_Text",
            "manufacturing": {"material": "6061-T6"},
            "features": [
                {
                    "id": "BASE",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "rect", "x": -60, "y": -25, "w": 120, "h": 50},
                    "depth": 10.0,
                },
                {
                    "id": "TXT_ENGRAVE",
                    "op": "engrave_text",
                    "on": "BASE.top",
                    "text": "AIMR",
                    "mode": "engrave",
                    "font_height": 10.0,
                    "depth": 0.8,
                    "cx": 0.0,
                    "cy": 10.0,
                },
                {
                    "id": "TXT_EMBOSS",
                    "op": "engrave_text",
                    "on": "BASE.top",
                    "text": "V1.8",
                    "mode": "emboss",
                    "font_height": 9.0,
                    "depth": 1.2,
                    "cx": 0.0,
                    "cy": -10.0,
                },
            ],
        }
        res, built = _dispatch("occ_build_part", {"instruction": instr, "out_dir": f"{self.run_tag}/nameplate"})
        self.assertFalse(res.get("isError"), built)
        self.assertTrue(built["ok"], built)
        self.assertEqual(built["sw_solver_calls"], 0)
        self.assertTrue(Path(built["step_path"]).is_file())

        # Independent B-rep metrology check: single solid, outer height = 10.0 + 1.2 = 11.2 mm!
        _, meas = _dispatch("occ_measure_and_accept_step", {"step_path": built["step_path"]})
        self.assertTrue(meas["ok"], meas)
        m = meas["measured"]
        self.assertEqual(m["body_count"], 1)
        dims = sorted(m["dims_mm"])
        self.assertAlmostEqual(dims[0], 11.2, delta=0.08)
        self.assertAlmostEqual(dims[1], 50.0, delta=0.10)
        self.assertAlmostEqual(dims[2], 120.0, delta=0.10)

    def test_02_sheet_metal_4sided_box_and_cross_flat_dxf(self) -> None:
        # 4-sided 100x80x25 enclosure box (t=2.0, R=2.0, K=0.42, E/W=20mm, N/S=25mm)
        box_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "Enclosure_Box_4Side",
            "manufacturing": {"material": "304"},
            "features": [
                {
                    "id": "BOX",
                    "op": "sheet_metal_base",
                    "plane": "front",
                    "profile": {"type": "rect", "x": -50, "y": -40, "w": 100, "h": 80},
                    "thickness": 2.0,
                    "bend_radius": 2.0,
                    "k_factor": 0.42,
                    "box_flanges": {"north": 25.0, "south": 25.0, "east": 20.0, "west": 20.0},
                    "corner_gap": 0.5,
                    "corner_relief_r": 2.0,
                    "export_flat_dxf": True,
                }
            ],
        }
        res, built = _dispatch("occ_build_part", {"instruction": box_instr, "out_dir": f"{self.run_tag}/sm_box4"})
        self.assertFalse(res.get("isError"), built)
        self.assertTrue(built["ok"], built)
        self.assertTrue(Path(built["step_path"]).is_file())
        flat_dxf = Path(built["flat_dxf_path"])
        self.assertTrue(flat_dxf.is_file())

        # Independent B-rep verification: exact 100x80x25 single watertight solid!
        _, meas = _dispatch("occ_measure_and_accept_step", {"step_path": built["step_path"]})
        self.assertTrue(meas["ok"], meas)
        self.assertEqual(meas["measured"]["body_count"], 1)
        dims = sorted(meas["measured"]["dims_mm"])
        self.assertAlmostEqual(dims[0], 25.0, delta=0.10)
        self.assertAlmostEqual(dims[1], 80.0, delta=0.10)
        self.assertAlmostEqual(dims[2], 100.0, delta=0.10)

        # Verify K-factor 1:1 cross-shaped DXF contents (4 corner relief circles + 4 bend lines!)
        dxf_txt = flat_dxf.read_text(encoding="utf-8")
        self.assertIn("OUTER_CONTOUR", dxf_txt)
        self.assertIn("CORNER_RELIEFS", dxf_txt)
        self.assertIn("BEND_LINES", dxf_txt)
        self.assertEqual(dxf_txt.count("\nCIRCLE\n"), 4)
        self.assertIn("B1 WEST UP 90deg", dxf_txt)
        self.assertIn("B4 NORTH UP 90deg", dxf_txt)
        # Check exact flat-blank math: BA90 = 0.5*pi*(2 + 0.42*2) = 4.4611 -> W_flat = 100-8+2*(4.4611+16) = 132.92
        ba90 = 0.5 * math.pi * (2.0 + 0.42 * 2.0)
        exp_flat_x = (100.0 - 8.0) + 2.0 * (ba90 + 16.0)
        exp_flat_y = (80.0 - 8.0) + 2.0 * (ba90 + 21.0)
        self.assertIn(f"{exp_flat_x:.2f} x {exp_flat_y:.2f} mm", dxf_txt)

        # Asymmetric 3-sided tray (north + east + west -> 2 corner reliefs)
        tray_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "Tray_3Side",
            "features": [
                {
                    "id": "TRAY",
                    "op": "sheet_metal_base",
                    "plane": "front",
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 60},
                    "thickness": 1.5,
                    "bend_radius": 1.5,
                    "box_flanges": {"north": 18.0, "east": 18.0, "west": 18.0},
                }
            ],
        }
        res_t, built_t = _dispatch("occ_build_part", {"instruction": tray_instr, "out_dir": f"{self.run_tag}/sm_tray3"})
        self.assertFalse(res_t.get("isError"), built_t)
        self.assertTrue(built_t["ok"])
        dxf_t = Path(built_t["flat_dxf_path"]).read_text(encoding="utf-8")
        self.assertEqual(dxf_t.count("\nCIRCLE\n"), 2)

    def test_03_step_afr_pcd_counterbore_shaft_and_multibody_split(self) -> None:
        # 3a. Flanged Plate with 6x Counterbore on PCD Ø80 + 2x Countersink + Central Ø30 Through Bore
        pcd_r = 40.0
        cbore_pts = [
            [round(pcd_r * math.cos(math.radians(k * 60.0)), 4), round(pcd_r * math.sin(math.radians(k * 60.0)), 4)]
            for k in range(6)
        ]
        flange_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "AFR_Test_Flange",
            "features": [
                {
                    "id": "FLANGE",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 55.0},
                    "depth": 18.0,
                },
                {
                    "id": "CENTER_BORE",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 18.0,
                    "diameter": 30.0,
                    "through": True,
                    "positions": [[0, 0]],
                },
                {
                    "id": "PCD_CBORES",
                    "op": "hole",
                    "type": "counterbore",
                    "plane": "front",
                    "start_offset": 18.0,
                    "diameter": 9.0,
                    "cb_diameter": 15.0,
                    "cb_depth": 8.0,
                    "through": True,
                    "positions": cbore_pts,
                },
                {
                    "id": "CSINK_PAIR",
                    "op": "hole",
                    "type": "countersink",
                    "plane": "front",
                    "start_offset": 18.0,
                    "diameter": 5.5,
                    "cs_diameter": 11.0,
                    "cs_angle": 90.0,
                    "through": True,
                    "positions": [[-24.0, 0.0], [24.0, 0.0]],
                },
            ],
        }
        _, flg = _dispatch("occ_build_part", {"instruction": flange_instr, "out_dir": f"{self.run_tag}/afr_flange"})
        self.assertTrue(flg["ok"], flg)

        res_f, afr_f = _dispatch("recognize_step_features", {"step_path": flg["step_path"]})
        self.assertFalse(res_f.get("isError"), afr_f)
        self.assertTrue(afr_f["ok"])
        self.assertEqual(afr_f["sw_solver_calls"], 0)
        self.assertEqual(afr_f["body_count"], 1)
        self.assertEqual(afr_f["summary"]["counterbore_count"], 6)
        self.assertEqual(afr_f["summary"]["countersink_count"], 2)
        self.assertEqual(afr_f["summary"]["through_hole_count"], 1)
        self.assertGreaterEqual(afr_f["summary"]["bolt_circle_pcd_count"], 1)

        pcd_pat = next(
            p for p in afr_f["bodies"][0]["features"]["hole_patterns"]
            if p["pattern_type"] == "bolt_circle_pcd"
        )
        self.assertEqual(pcd_pat["count"], 6)
        self.assertEqual(pcd_pat["hole_type"], "counterbore_hole")
        self.assertAlmostEqual(pcd_pat["pcd_mm"], 80.0, delta=0.15)
        self.assertTrue(pcd_pat["equal_spaced"])
        self.assertAlmostEqual(pcd_pat["angular_spacing_deg"], 60.0, delta=0.2)

        # 3b. Stepped Gearbox Shaft (Ø20x30 -> Ø32x40 -> Ø24x25)
        shaft_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "AFR_Stepped_Shaft",
            "features": [
                {
                    "id": "S1",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 10.0},
                    "depth": 30.0,
                },
                {
                    "id": "S2",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 30.0,
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 16.0},
                    "depth": 40.0,
                },
                {
                    "id": "S3",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 70.0,
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 12.0},
                    "depth": 25.0,
                },
            ],
        }
        _, shf = _dispatch("occ_build_part", {"instruction": shaft_instr, "out_dir": f"{self.run_tag}/afr_shaft"})
        self.assertTrue(shf["ok"], shf)

        res_s, afr_s = _dispatch("recognize_step_features", {"step_path": shf["step_path"]})
        self.assertFalse(res_s.get("isError"), afr_s)
        self.assertEqual(afr_s["summary"]["stepped_shaft_count"], 1)
        shaft_rec = afr_s["bodies"][0]["features"]["stepped_shafts"][0]
        self.assertEqual(shaft_rec["step_count"], 3)
        self.assertAlmostEqual(shaft_rec["min_diameter_mm"], 20.0, delta=0.1)
        self.assertAlmostEqual(shaft_rec["max_diameter_mm"], 32.0, delta=0.1)
        self.assertAlmostEqual(shaft_rec["total_length_mm"], 95.0, delta=0.1)

        # 3c. Multi-Body Assembly STEP Contact Matrix + Standalone Splitter (`split_bodies=True`)
        _, asm = _dispatch(
            "occ_assemble_and_check_clash",
            {
                "assembly_name": "AFR_Flange_Shaft_Asm",
                "parts": [
                    {"name": "Flange", "step_path": flg["step_path"], "pos_mm": [0, 0, 0]},
                    {"name": "Shaft", "step_path": shf["step_path"], "pos_mm": [0, 0, 18.0]},
                ],
                "out_dir": f"{self.run_tag}/afr_asm",
            },
        )
        self.assertTrue(asm["ok"], asm)
        self.assertTrue(asm["interference_free"])

        res_a, afr_a = _dispatch(
            "recognize_step_features",
            {
                "step_path": asm["step_path"],
                "split_bodies": True,
                "out_dir": f"{self.run_tag}/afr_split",
            },
        )
        self.assertFalse(res_a.get("isError"), afr_a)
        self.assertTrue(afr_a["is_multi_body_assembly"])
        self.assertEqual(afr_a["body_count"], 2)
        self.assertEqual(len(afr_a["pairwise_contacts"]), 1)
        self.assertEqual(afr_a["pairwise_contacts"][0]["relation"], "touching_or_mated")
        self.assertEqual(len(afr_a["split_files"]), 2)
        for sf in afr_a["split_files"]:
            self.assertTrue(Path(sf["step_path"]).is_file())
            self.assertEqual(len(sf["sha256"]), 64)
            self.assertGreater(sf["volume_mm3"], 1000.0)


if __name__ == "__main__":
    unittest.main()
