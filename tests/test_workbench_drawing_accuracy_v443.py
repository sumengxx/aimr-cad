# -*- coding: utf-8 -*-
"""v4.4.3 Drawing Accuracy, L1 Air-Cut / Buried-Hole Guards, and Multimodal STEP Acceptance Tests.

Zero SolidWorks COM calls, zero external network calls.
"""

from __future__ import annotations

from base64 import b64encode
from io import BytesIO
import math
import os
from pathlib import Path
import site
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = PROJECT_ROOT / "src"
site.addsitedir(str(PROJECT_ROOT / "output/software_v01_runtime"))
for _p in (PROJECT_ROOT, SRC_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

import run_web  # noqa: E402
from core import compiler, drawing_planner, instruction_autofix, occ_acceptance, occ_builder, schema  # noqa: E402


def _l_bracket_instruction(*, h2_reverse: bool = True, include_y_holes: bool = True) -> dict:
    feats = [
        {
            "id": "F1",
            "op": "extrude",
            "plane": "front",
            "start_offset": 0,
            "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60},
            "depth": 10,
            "merge": False,
        },
        {
            "id": "F2",
            "op": "extrude",
            "plane": "front",
            "start_offset": 10,
            "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 12},
            "depth": 46,
            "merge": True,
        },
    ]
    if include_y_holes:
        feats.extend([
            {
                "id": "H1_1",
                "op": "cut",
                "plane": "top",
                "from_plane": True,
                "start_offset": 0.0,
                "profile": {"type": "circle", "cx": 25.0, "cy": 36.0, "r": 4.0},
                "reverse": True,
                "through": True,
            },
            {
                "id": "H1_2",
                "op": "cut",
                "plane": "top",
                "from_plane": True,
                "start_offset": 0.0,
                "profile": {"type": "circle", "cx": 75.0, "cy": 36.0, "r": 4.0},
                "reverse": True,
                "through": True,
            },
        ])
    feats.append({
        "id": "H2",
        "op": "hole",
        "plane": "front",
        "start_offset": 0,
        "diameter": 9,
        "positions": [[25, 36], [75, 36]],
        "through": True,
        "reverse": h2_reverse,
    })
    return {
        "version": "2.0",
        "unit": "mm",
        "name": "LBracketV443",
        "features": feats,
    }


def _stepped_flange_instruction(*, h1_on: str = "F1.top") -> dict:
    return {
        "version": "2.0",
        "unit": "mm",
        "name": "SteppedFlangeV443",
        "features": [
            {
                "id": "F1",
                "op": "extrude",
                "plane": "front",
                "start_offset": 0,
                "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 60},
                "depth": 14,
                "merge": False,
            },
            {
                "id": "F2",
                "op": "extrude",
                "plane": "front",
                "start_offset": 14,
                "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 32},
                "depth": 18,
                "merge": True,
            },
            {
                "id": "H1",
                "op": "hole",
                "on": h1_on,
                "diameter": 28,
                "positions": [[0, 0]],
                "through": True,
            },
            {
                "id": "H2",
                "op": "hole",
                "on": "F1.top",
                "diameter": 10,
                "positions": [[47, 0], [-47, 0], [0, 47], [0, -47]],
                "through": True,
            },
        ],
    }


def _l_bracket_blueprint() -> dict:
    return {
        "part_name": "L型双面安装支座",
        "part_type": "bracket",
        "out_of_scope": False,
        "overall_bbox_mm": [100.0, 60.0, 56.0],
        "dimensions_read": ["100", "总高56", "底厚10", "立板厚12", "立高46", "宽60"],
        "coordinate_origin": "世界原点位于左后下角，X=0~100，Y=0~60，Z=0~56",
        "features_plan": [
            {
                "id": "F1",
                "op": "extrude",
                "plane": "front",
                "description": "底板 X=0~100, Y=0~60, Z=0~10",
                "world_span": {"x": [0, 100], "y": [0, 60], "z": [0, 10]},
                "sketch_notes": "100x60 矩形",
            },
            {
                "id": "F2",
                "op": "extrude",
                "plane": "front",
                "description": "立板 X=0~100, Y=0~12, Z=10~56",
                "world_span": {"x": [0, 100], "y": [0, 12], "z": [10, 56]},
                "sketch_notes": "100x12 矩形",
            },
            {
                "id": "F3",
                "op": "hole",
                "plane": "top",
                "description": "2个Ø8水平通孔，沿Y方向穿透立板；孔中心分别为(X=25,Z=36)和(X=75,Z=36)",
                "world_span": {"x": [21, 79], "y": [0, 12], "z": [32, 40]},
                "sketch_notes": "两圆心为(25,36)、(75,36)，直径8",
            },
            {
                "id": "F4",
                "op": "hole",
                "plane": "front",
                "description": "2个Ø9竖直通孔，沿Z方向贯穿底板；孔中心坐标为(25,36)和(75,36)",
                "world_span": {"x": [20.5, 79.5], "y": [31.5, 40.5], "z": [0, 10]},
                "sketch_notes": "圆心(25,36)、(75,36)，直径9",
            },
        ],
    }


class TestDrawingAccuracyV443(unittest.TestCase):
    def test_occ_from_plane_top_and_right_match_world_coords(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. top plane with from_plane=True: (u, v) = world (X, +Z)
            res = occ_builder.build_part_occ(_l_bracket_instruction(h2_reverse=True), out_dir=Path(tmp) / "lbracket")
            meas = occ_acceptance.measure_step_geometry(res["step"])
            self.assertTrue(meas["ok"])
            self.assertEqual(meas["body_count"], 1)
            self.assertEqual(meas["dims_mm"], [100.0, 60.0, 56.0])

            y_holes = sorted([h for h in meas["holes"] if h["axis"] == "y"], key=lambda h: h["center_2d_mm"][0])
            z_holes = sorted([h for h in meas["holes"] if h["axis"] == "z"], key=lambda h: h["center_2d_mm"][0])
            self.assertEqual(len(y_holes), 2)
            self.assertEqual(len(z_holes), 2)
            self.assertEqual([h["center_2d_mm"] for h in y_holes], [[25.0, 36.0], [75.0, 36.0]])
            self.assertTrue(all(abs(h["diameter_mm"] - 8.0) < 0.02 and h["is_through"] for h in y_holes))
            self.assertEqual([h["center_2d_mm"] for h in z_holes], [[25.0, 36.0], [75.0, 36.0]])
            self.assertTrue(all(abs(h["diameter_mm"] - 9.0) < 0.02 and h["is_through"] for h in z_holes))

            expected_vol = (
                100.0 * 60.0 * 10.0
                + 100.0 * 12.0 * 46.0
                - 2.0 * math.pi * (4.0 ** 2) * 12.0
                - 2.0 * math.pi * (4.5 ** 2) * 10.0
            )
            self.assertAlmostEqual(meas["volume_mm3"], expected_vol, delta=0.5)

            # 2. right plane with from_plane=True: (u, v) = world (Y, Z)
            right_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "RightPlaneCutV443",
                "features": [
                    {
                        "id": "F1",
                        "op": "extrude",
                        "plane": "front",
                        "start_offset": 0,
                        "profile": {"type": "rect", "x": 0, "y": 0, "w": 20, "h": 50},
                        "depth": 40,
                    },
                    {
                        "id": "C1",
                        "op": "cut",
                        "plane": "right",
                        "from_plane": True,
                        "start_offset": 0,
                        "reverse": True,
                        "through": True,
                        "profile": {"type": "circle", "cx": 25.0, "cy": 20.0, "r": 5.0},
                    },
                ],
            }
            res_r = occ_builder.build_part_occ(right_instr, out_dir=Path(tmp) / "rightcut")
            meas_r = occ_acceptance.measure_step_geometry(res_r["step"])
            x_holes = [h for h in meas_r["holes"] if h["axis"] == "x"]
            self.assertEqual(len(x_holes), 1)
            self.assertEqual(x_holes[0]["center_2d_mm"], [25.0, 20.0])
            self.assertAlmostEqual(x_holes[0]["diameter_mm"], 10.0, delta=0.02)
            self.assertTrue(x_holes[0]["is_through"])

    def test_l1_catches_datum_air_cut_holes_and_heals_only_through_holes(self):
        # 1. Through hole cutting into empty air (Z <= 0 on Z>=0 plate)
        air_through = _l_bracket_instruction(h2_reverse=False)
        plan = compiler.compile_plan(schema.validate_instruction(air_through, strict=False))
        codes = [i["code"] for i in plan["issues"] if i["severity"] == "error"]
        self.assertIn("DATUM_HOLE_NO_INTERSECTION", codes)

        healed = instruction_autofix.autofix_instruction(air_through)
        self.assertTrue(healed["l1_ok"])
        h2 = [f for f in healed["instruction"]["features"] if f["id"] == "H2"][0]
        self.assertTrue(h2["reverse"])

        # 2. Blind hole cutting into empty air MUST stay a hard L1 error (never guess top vs bottom face)
        air_blind = {
            "version": "2.0",
            "unit": "mm",
            "name": "AirBlindHoleV443",
            "features": [
                {
                    "id": "F1",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0,
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40},
                    "depth": 15,
                },
                {
                    "id": "H1",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 0,
                    "reverse": False,
                    "through": False,
                    "depth": 6,
                    "diameter": 8,
                    "positions": [[30, 20]],
                },
            ],
        }
        auto_blind = instruction_autofix.autofix_instruction(air_blind)
        self.assertFalse(auto_blind["l1_ok"])
        self.assertIn("DATUM_HOLE_NO_INTERSECTION", [i["code"] for i in auto_blind["l1_issues"]])

    def test_l1_catches_through_hole_buried_by_upper_boss(self):
        bad_flange = _stepped_flange_instruction(h1_on="F1.top")
        auto_bad = instruction_autofix.autofix_instruction(bad_flange)
        self.assertFalse(auto_bad["l1_ok"])
        buried = [i for i in auto_bad["l1_issues"] if i["code"] == "THROUGH_HOLE_BURIED_BY_UPPER_BOSS"]
        self.assertEqual(len(buried), 1)
        self.assertEqual(buried[0]["feature"], "H1")
        self.assertIn('on="F2.top"', buried[0]["message"])

        # Datum-plane front through-hole starting at Z=14 downward while F2 sits at Z=14..32 is also caught
        bad_datum = _stepped_flange_instruction(h1_on="F2.top")
        bad_datum["features"][2] = {
            "id": "H1",
            "op": "hole",
            "plane": "front",
            "start_offset": 14,
            "reverse": False,
            "diameter": 28,
            "positions": [[0, 0]],
            "through": True,
        }
        auto_datum = instruction_autofix.autofix_instruction(bad_datum)
        self.assertFalse(auto_datum["l1_ok"])
        self.assertIn("THROUGH_HOLE_BURIED_BY_UPPER_BOSS", [i["code"] for i in auto_datum["l1_issues"]])

        # Moving H1 to F2.top passes L1 cleanly while H2 on F1.top (outside F2) also passes
        good_flange = _stepped_flange_instruction(h1_on="F2.top")
        auto_good = instruction_autofix.autofix_instruction(good_flange)
        self.assertTrue(auto_good["l1_ok"])

    def test_blueprint_to_geometry_requirements_and_step_acceptance(self):
        req = drawing_planner.blueprint_to_geometry_requirements(_l_bracket_blueprint())
        self.assertIsNotNone(req)
        assert req is not None
        self.assertEqual(req["expected_dims_mm"], [100.0, 60.0, 56.0])
        self.assertNotIn("min_floor_thickness_mm", req)
        self.assertEqual(len(req["expected_holes"]), 4)
        self.assertEqual(len([h for h in req["expected_holes"] if h["axis"] == "y"]), 2)
        self.assertEqual(len([h for h in req["expected_holes"] if h["axis"] == "z"]), 2)

        with tempfile.TemporaryDirectory() as tmp:
            built = occ_builder.build_part_occ(
                _l_bracket_instruction(h2_reverse=True),
                out_dir=Path(tmp) / "acc",
                geometry_requirements=req,
            )
            self.assertTrue(built["accepted"])
            self.assertEqual(built["acceptance"]["status"], "PASS")

            # Missing Y holes MUST fail acceptance against the blueprint requirements
            missing_y = occ_builder.build_part_occ(
                _l_bracket_instruction(h2_reverse=True, include_y_holes=False),
                out_dir=Path(tmp) / "acc_bad",
                geometry_requirements=req,
            )
            self.assertFalse(missing_y["accepted"])
            self.assertIn("HOLE_MISSING", [f["code"] for f in missing_y["acceptance"]["failures"]])

    def test_occ_build_verify_uses_multimodal_drawing_repair_when_read_id_provided(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            tmp_tasks = type(run_web._TASKS)(tmp_root / ".aimr_tasks")
            client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
            buf = BytesIO()
            Image.new("RGB", (64, 64), (255, 255, 255)).save(buf, format="PNG")

            geom_reqs = drawing_planner.blueprint_to_geometry_requirements(_l_bracket_blueprint())
            bad_instr = _l_bracket_instruction(h2_reverse=True, include_y_holes=False)
            good_instr = _l_bracket_instruction(h2_reverse=True, include_y_holes=True)

            captured_calls: list[dict] = []

            def fake_mm_repair(instruction, error_info, **kwargs):
                captured_calls.append({"error_info": error_info, "drawing_source": kwargs.get("drawing_source")})
                return {"instruction": good_instr, "used_vision": True, "l1_ok": True, "compliance_ok": True}

            with (
                patch.dict(os.environ, {"AIMR_DATA_DIR": str(tmp_root)}),
                patch.object(run_web, "_TASKS", tmp_tasks),
                patch.object(run_web, "PROJECT_ROOT", tmp_root),
                patch.object(drawing_planner, "repair_instruction_multimodal", side_effect=fake_mm_repair),
            ):
                prep = client.post(
                    "/api/workbench/drawing-reads/prepare",
                    json={"drawing": {"name": "lbracket_v443.png", "content": b64encode(buf.getvalue()).decode("ascii")}},
                    headers={"Origin": "http://127.0.0.1:8621", "X-AIMR-Drawing": "1"},
                )
                self.assertEqual(prep.status_code, 200, prep.text)
                read_id = prep.json()["read_id"]

                resp = client.post(
                    "/api/workbench/occ-build-verify",
                    json={
                        "instruction": bad_instr,
                        "geometry_requirements": geom_reqs,
                        "read_id": read_id,
                        "page": 1,
                        "auto_repair": True,
                        "max_repair_rounds": 1,
                        "provider": "openai",
                        "model": "mock-vision-v443",
                    },
                    headers={
                        "Origin": "http://127.0.0.1:8621",
                        "Authorization": "Bearer test-only-key",
                        "X-AIMR-AI-Settings": "1",
                    },
                )
            self.assertEqual(resp.status_code, 200, resp.text)
            data = resp.json()
            self.assertTrue(data["accepted"])
            self.assertTrue(data["repaired"])
            self.assertTrue(data["used_vision_repair"])
            self.assertEqual(len(captured_calls), 1)
            self.assertIsNotNone(captured_calls[0]["drawing_source"])
            self.assertIn("HOLE_MISSING", captured_calls[0]["error_info"]["message"])


if __name__ == "__main__":
    unittest.main()
