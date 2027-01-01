# -*- coding: utf-8 -*-
"""Regression tests for AIMR v1.7.0 Wave-2 capabilities:
  1. `export_interactive_3d_html` (zero-CDN offline WebGL viewer for STEP & 6-DOF mechanism.mesh.json)
  2. `estimate_cnc_manufacturing` (B-rep turning / 3-axis / 5-axis classification, cycle time, batch quotes & DFC)
  3. Schema v2 `op: "import_step"` (hybrid blank machining, instant mold cavity subtraction, and path traversal guard)
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from core import (  # noqa: E402
    cnc_cost_planner,
    mcp_cad_engine as eng,
    occ_acceptance,
    occ_builder,
    occ_html_viewer,
    schema,
)


def _call_mcp(name: str, args: dict) -> dict:
    res = eng.dispatch_tool(name, args, project_root=ROOT)
    payload = json.loads(res["content"][0]["text"])
    if res.get("isError"):
        raise AssertionError(f"MCP tool {name} returned error: {payload}")
    return payload


class Wave2HtmlCncAndImportStepTests(unittest.TestCase):
    def test_01_export_interactive_3d_html_step_and_animation(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT / "output") as td:
            tdir = Path(td)
            # Build a small part STEP
            instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Viewer_Demo_Block",
                "features": [
                    {
                        "id": "BASE",
                        "op": "extrude",
                        "plane": "front",
                        "profile": {"type": "rect", "x": -25, "y": -15, "w": 50, "h": 30},
                        "depth": 12,
                    },
                    {
                        "id": "BORE",
                        "op": "hole",
                        "plane": "front",
                        "start_offset": 12,
                        "diameter": 10,
                        "through": True,
                        "positions": [[0, 0]],
                    },
                ],
            }
            built = occ_builder.build_part_occ(instr, out_dir=tdir / "part", project_root=ROOT)
            step_p = Path(built["step"])

            # 1A. Export from .STEP via MCP tool
            r_step = _call_mcp("export_interactive_3d_html", {
                "source_path": str(step_p),
                "out_dir": str(tdir / "html"),
                "output_name": "block_viewer",
                "title": "Test Block Viewer",
            })
            self.assertTrue(r_step["ok"])
            self.assertTrue(r_step["offline_zero_cdn"])
            self.assertEqual(r_step["part_count"], 1)
            self.assertGreater(r_step["triangle_count"], 10)
            self.assertFalse(r_step["has_animation"])
            html_txt = Path(r_step["html_path"]).read_text(encoding="utf-8")
            self.assertNotIn("http://", html_txt)
            self.assertNotIn("https://", html_txt)
            self.assertNotIn("__SCENE_JSON__", html_txt)
            self.assertIn("Test Block Viewer", html_txt)

            # 1B. Export from synthetic 2-station mechanism.mesh.json
            mech_p = tdir / "demo_sim.mechanism.mesh.json"
            ident = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
            shifted = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 10, 0, 0, 1]
            mech_payload = {
                "assembly_name": "Mini_Slider_Sim",
                "driver_unit": "mm",
                "overall_status": "CLEARANCE_OK",
                "bounds": [0, 0, 0, 20, 10, 10],
                "parts": [
                    {
                        "id": "P1",
                        "name": "Slider",
                        "color": [0.3, 0.5, 0.8],
                        "explode_vector": [0, 0, 5],
                        "positions": [0, 0, 0, 10, 0, 0, 0, 10, 0],
                        "normals": [0, 0, 1, 0, 0, 1, 0, 0, 1],
                        "edges": [0, 0, 0, 10, 0, 0],
                    }
                ],
                "mechanism_stations": [
                    {"station": 0, "fraction": 0.0, "driver_value": 0.0, "driver_unit": "mm", "clash_count": 0, "poses": {"P1": ident}},
                    {"station": 1, "fraction": 1.0, "driver_value": 10.0, "driver_unit": "mm", "clash_count": 0, "poses": {"P1": shifted}},
                ],
            }
            mech_p.write_text(json.dumps(mech_payload), encoding="utf-8")
            r_anim = occ_html_viewer.export_interactive_3d_html(mech_p, out_dir=tdir / "html", output_name="anim_viewer")
            self.assertTrue(r_anim["has_animation"])
            self.assertEqual(r_anim["station_count"], 2)
            anim_html = Path(r_anim["html_path"]).read_text(encoding="utf-8")
            m = re.search(r"const SCENE = (\{.*?\});\n", anim_html, re.S)
            self.assertIsNotNone(m)
            parsed = json.loads(m.group(1))
            self.assertEqual(len(parsed["stations"]), 2)

    def test_02_estimate_cnc_manufacturing_classifies_turning_3axis_and_5axis(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT / "output") as td:
            tdir = Path(td)

            # A. Turned stepped shaft -> CNC Turning
            shaft_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Stepped_Shaft",
                "features": [
                    {
                        "id": "SHAFT",
                        "op": "revolve",
                        "plane": "front",
                        "axis": "x",
                        "profile": {
                            "type": "polygon",
                            "points": [[0, 0], [0, 15], [30, 15], [30, 10], [80, 10], [80, 0]],
                        },
                        "angle": 360,
                    }
                ],
            }
            shaft_step = Path(occ_builder.build_part_occ(shaft_instr, out_dir=tdir / "shaft", project_root=ROOT)["step"])
            r_turn = _call_mcp("estimate_cnc_manufacturing", {
                "step_path": str(shaft_step),
                "material": "45_QT",
                "quantities": [1, 10, 100, 1000],
                "currency": "USD",
            })
            self.assertIn("Turning", r_turn["process_plan"]["machining_class"])
            self.assertIn("Round Bar", r_turn["process_plan"]["stock_description"])
            unit_costs = [q["unit_cost"] for q in r_turn["batch_quotes"]]
            self.assertEqual(unit_costs, sorted(unit_costs, reverse=True))
            self.assertIn("estimate_disclaimer", r_turn)

            # B. 2.5D tapered polygon plate (angled vertical contour walls + vertical holes) -> MUST stay 3-Axis!
            plate_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Tapered_Bracket_Plate",
                "features": [
                    {
                        "id": "BODY",
                        "op": "extrude",
                        "plane": "front",
                        "profile": {"type": "polygon", "points": [[0, 0], [100, 0], [90, 45], [10, 60]]},
                        "depth": 18,
                    },
                    {
                        "id": "HOLES",
                        "op": "hole",
                        "plane": "front",
                        "start_offset": 18,
                        "diameter": 8,
                        "through": True,
                        "positions": [[25, 25], [75, 20]],
                    },
                ],
            }
            plate_step = Path(occ_builder.build_part_occ(plate_instr, out_dir=tdir / "plate", project_root=ROOT)["step"])
            r_3ax = cnc_cost_planner.estimate_cnc_manufacturing(plate_step, material="6061_T6", currency="CNY")
            self.assertIn("3-Axis", r_3ax["process_plan"]["machining_class"])
            self.assertEqual(r_3ax["geometry_analysis"]["oblique_hole_count"], 0)
            self.assertEqual(r_3ax["process_plan"]["currency"], "CNY")

            # C. Prismatic block with 30-deg oblique through bore -> MUST classify as 5-Axis / 3+2 Indexed!
            oblique_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Oblique_Bore_Block",
                "features": [
                    {
                        "id": "BLOCK",
                        "op": "extrude",
                        "plane": "front",
                        "profile": {"type": "rect", "x": -35, "y": -35, "w": 70, "h": 70},
                        "depth": 40,
                    },
                    {
                        "id": "OBLIQUE_HOLE",
                        "op": "angled",
                        "mode": "cut",
                        "plane": "front",
                        "origin": [0, 0, 20],
                        "tilt_axis": "y",
                        "tilt_angle": 30,
                        "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 7},
                        "through": True,
                    },
                ],
            }
            oblique_step = Path(occ_builder.build_part_occ(oblique_instr, out_dir=tdir / "oblique", project_root=ROOT)["step"])
            r_5ax = cnc_cost_planner.estimate_cnc_manufacturing(oblique_step, material="6061_T6", tolerance_tier="precision")
            self.assertIn("5-Axis", r_5ax["process_plan"]["machining_class"])
            self.assertGreaterEqual(r_5ax["geometry_analysis"]["oblique_hole_count"], 1)
            self.assertTrue(any("斜向孔" in tip for tip in r_5ax["dfc_recommendations"]))

    def test_03_import_step_hybrid_machining_mold_cavity_and_security(self) -> None:
        # Path traversal must be rejected at schema validation layer
        with self.assertRaises(schema.SchemaError):
            schema.validate_instruction({
                "version": "2.0",
                "unit": "mm",
                "name": "Bad_Path",
                "features": [
                    {"id": "BAD", "op": "import_step", "step_path": "../secret.step", "mode": "add"}
                ],
            })

        with tempfile.TemporaryDirectory(dir=ROOT / "output") as td:
            tdir = Path(td)
            # Build reusable blank STEP (40 x 30 x 20 = 24,000 mm^3)
            blank_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Stock_Blank",
                "features": [
                    {
                        "id": "B",
                        "op": "extrude",
                        "plane": "front",
                        "profile": {"type": "rect", "x": -20, "y": -15, "w": 40, "h": 30},
                        "depth": 20,
                    }
                ],
            }
            blank_step = Path(occ_builder.build_part_occ(blank_instr, out_dir=tdir / "blank", project_root=ROOT)["step"])
            v_blank = 40.0 * 30.0 * 20.0

            # 3A. Hybrid blank machining (import_step mode='add' + through Ø10 bore)
            hybrid_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Hybrid_Drilled_Blank",
                "features": [
                    {"id": "IMP", "op": "import_step", "step_path": str(blank_step), "mode": "add"},
                    {
                        "id": "BORE",
                        "op": "hole",
                        "plane": "front",
                        "start_offset": 20,
                        "diameter": 10,
                        "through": True,
                        "positions": [[0, 0]],
                    },
                ],
            }
            r_hyb = _call_mcp("occ_build_part", {
                "instruction": hybrid_instr,
                "out_dir": str(tdir / "hybrid"),
                "autofix": False,
            })
            m_hyb = occ_acceptance.measure_step_geometry(Path(r_hyb["step_path"]))
            v_hyb_exp = v_blank - math.pi * (5.0 ** 2) * 20.0
            self.assertEqual(m_hyb["body_count"], 1)
            self.assertAlmostEqual(m_hyb["volume_mm3"], v_hyb_exp, delta=2.0)

            # 3B. Instant mold cavity (80 x 60 x 30 block minus imported blank lifted to z=10)
            mold_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Mold_Cavity_Half",
                "features": [
                    {
                        "id": "CORE",
                        "op": "extrude",
                        "plane": "front",
                        "profile": {"type": "rect", "x": -40, "y": -30, "w": 80, "h": 60},
                        "depth": 30,
                    },
                    {
                        "id": "CAV",
                        "op": "import_step",
                        "step_path": str(blank_step),
                        "mode": "cut",
                        "pos_mm": [0, 0, 10],
                        "rot_deg": [0, 0, 15],
                    },
                ],
            }
            r_mold = _call_mcp("occ_build_part", {
                "instruction": mold_instr,
                "out_dir": str(tdir / "mold"),
                "autofix": False,
            })
            m_mold = occ_acceptance.measure_step_geometry(Path(r_mold["step_path"]))
            v_mold_exp = (80.0 * 60.0 * 30.0) - v_blank
            self.assertEqual(m_mold["body_count"], 1)
            self.assertAlmostEqual(m_mold["volume_mm3"], v_mold_exp, delta=2.0)


if __name__ == "__main__":
    unittest.main()
