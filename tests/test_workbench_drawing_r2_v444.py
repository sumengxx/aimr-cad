# -*- coding: utf-8 -*-
"""v4.4.4 High-Difficulty Engineering Drawing Generalization Tests (zero COM / zero network)."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import site
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
site.addsitedir(str(PROJECT_ROOT / "output/software_v01_runtime"))
for _p in (PROJECT_ROOT, PROJECT_ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from PIL import Image  # noqa: E402
from core import drawing_planner, instruction_autofix, occ_acceptance, occ_builder, part_intake  # noqa: E402


def _blank_png_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (64, 64), (255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


class TestHighDifficultyDrawingGeneralization(unittest.TestCase):
    def test_per_body_l1_catches_air_cut_inside_concave_u_slot(self):
        # U-bracket: base Z=0..12, left ear X=0..16 Z=0..58, right ear X=94..110 Z=0..58.
        # Cut H1_2 at X=55, Z=48 (r=5 -> Z=43..53) sits completely inside the empty U-slot!
        u_bad = {
            "version": "2.0",
            "unit": "mm",
            "name": "UBracketAirCut",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 110, "h": 64}, "depth": 12, "merge": False},
                {"id": "F2", "op": "extrude", "plane": "front", "start_offset": 0,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 16, "h": 64}, "depth": 58, "merge": True},
                {"id": "F3", "op": "extrude", "plane": "front", "start_offset": 0,
                 "profile": {"type": "rect", "x": 94, "y": 0, "w": 16, "h": 64}, "depth": 58, "merge": True},
                {"id": "H1_2", "op": "cut", "plane": "top", "from_plane": True, "start_offset": 64.0,
                 "profile": {"type": "circle", "cx": 55.0, "cy": 48.0, "r": 5.0}, "reverse": False, "through": True},
            ],
        }
        res_bad = instruction_autofix.autofix_instruction(u_bad)
        self.assertFalse(res_bad["l1_ok"])
        self.assertIn("DATUM_CUT_NO_INTERSECTION", [i["code"] for i in res_bad["l1_issues"]])

        # Valid X-axis through-bore across both ears + Z-axis base holes pass L1 cleanly
        u_good = {
            "version": "2.0",
            "unit": "mm",
            "name": "UBracketValid",
            "features": u_bad["features"][:3] + [
                {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 10, "positions": [[55, 16], [55, 48]], "through": True},
                {"id": "H2", "op": "cut", "plane": "right", "from_plane": True, "start_offset": 110.0,
                 "profile": {"type": "circle", "cx": 32.0, "cy": 38.0, "r": 11.0}, "reverse": False, "through": True},
            ],
        }
        res_good = instruction_autofix.autofix_instruction(u_good)
        self.assertTrue(res_good["l1_ok"], res_good["l1_issues"])

    def test_countersink_with_conflicting_cs_depth_is_rejected_not_silently_dropped(self):
        bad_cs = {
            "version": "2.0",
            "unit": "mm",
            "name": "WrongCountersink",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 140, "h": 90}, "depth": 20, "merge": False},
                {"id": "H1", "op": "hole", "on": "F1.top", "type": "countersink",
                 "diameter": 9, "cs_diameter": 15, "cs_angle": 90, "cs_depth": 9,
                 "positions": [[20, 20]], "through": True},
            ],
        }
        res = instruction_autofix.autofix_instruction(bad_cs)
        self.assertFalse(res["l1_ok"])
        self.assertIn("COUNTERSINK_DEPTH_CONFLICT", [i["code"] for i in res["l1_issues"]])
        self.assertTrue(any("counterbore" in h for h in res["actionable_hints"]))

    def test_blueprint_and_fast_mode_refuse_cross_view_dimension_conflicts(self):
        # 1. Deterministic normalize_blueprint catches same-axis chain conflict (56 vs 12+40=52)
        bp = drawing_planner.normalize_blueprint({
            "part_name": "矛盾支座",
            "view_chains": [
                {"axis": "X", "view": "主视图", "segments": [100], "rule": "direct"},
                {"axis": "Y", "view": "侧视图", "segments": [60], "rule": "direct"},
                {"axis": "Z", "view": "主视图总高", "segments": [56], "rule": "direct"},
                {"axis": "Z", "view": "侧视图底厚+立高", "segments": [12, 40], "rule": "chain_sum"},
            ],
        })
        self.assertTrue(bp["dimension_conflicts"])
        self.assertTrue(any("56" in c and "52" in c for c in bp["dimension_conflicts"]))

        # 2. fast_mode immediately honors honest review_reasons with empty features (never falls through to guess)
        png = _blank_png_bytes()
        with patch.object(
            part_intake,
            "complete_vision_json",
            return_value={
                "version": "2.0",
                "unit": "mm",
                "name": "待核对零件",
                "features": [],
                "review_reasons": ["主视图总高 56 mm 与侧视图 12+40=52 mm 存在矛盾"],
            },
        ) as mock_vis:
            planned = drawing_planner.plan_from_drawing(
                png, provider="openai", model="mock", authorization="Bearer k", fast_mode=True
            )
        self.assertEqual(mock_vis.call_count, 1)
        self.assertEqual(planned["instruction"]["features"], [])
        self.assertTrue(planned["instruction"]["review_reasons"])
        self.assertFalse(planned["l1_ok"])

        # 3. Stage-1 blueprint conflict also blocks build cleanly without calling Stage-2
        with patch.object(drawing_planner, "extract_drawing_blueprint", return_value=bp):
            planned2 = drawing_planner.plan_from_drawing(
                png, provider="openai", model="mock", authorization="Bearer k", fast_mode=False
            )
        self.assertEqual(planned2["instruction"]["features"], [])
        self.assertTrue(planned2["instruction"]["review_reasons"])
        self.assertFalse(planned2["l1_ok"])

    def test_keyway_axis_and_floor_level_acceptance_catches_90deg_rotation(self):
        bp = {
            "part_name": "平键槽阶梯轴",
            "overall_bbox_mm": [130.0, 46.0, 46.0],
            "features_plan": [
                {
                    "id": "F2",
                    "op": "cut",
                    "plane": "front",
                    "description": "左轴段顶部 (+Z) 铣矩形平键槽，宽 8，深 4，槽底 Z=11",
                    "world_span": {"x": [6, 44], "y": [-4, 4], "z": [11, 15]},
                    "sketch_notes": "矩形 X=6..44, Y=-4..4",
                }
            ],
        }
        geom_reqs = drawing_planner.blueprint_to_geometry_requirements(bp)
        self.assertIsNotNone(geom_reqs)
        assert geom_reqs is not None
        self.assertEqual(len(geom_reqs["expected_pockets"]), 1)
        self.assertEqual(geom_reqs["expected_pockets"][0]["axis"], "z")
        self.assertEqual(geom_reqs["expected_pockets"][0]["level_mm"], 11.0)
        self.assertEqual(geom_reqs["expected_pockets"][0]["bounds_2d_mm"], [6.0, -4.0, 44.0, 4.0])

        shaft_base = {
            "id": "F1", "op": "revolve", "plane": "front", "axis": "x", "angle": 360, "merge": False,
            "profile": {
                "type": "path", "start": [0, 0],
                "segments": [
                    {"type": "line", "to": [0, 15]}, {"type": "line", "to": [50, 15]},
                    {"type": "line", "to": [50, 23]}, {"type": "line", "to": [80, 23]},
                    {"type": "line", "to": [80, 17]}, {"type": "line", "to": [130, 17]},
                    {"type": "line", "to": [130, 0]}, {"type": "line", "to": [0, 0]},
                ],
            },
        }
        wrong_y_keyway = {
            "version": "2.0", "unit": "mm", "name": "ShaftWrongY",
            "features": [
                shaft_base,
                {"id": "F2", "op": "cut", "plane": "top", "from_plane": True, "start_offset": 11, "reverse": True,
                 "profile": {"type": "rect", "x": 6, "y": -4, "w": 38, "h": 8}, "depth": 4},
            ],
        }
        right_z_keyway = {
            "version": "2.0", "unit": "mm", "name": "ShaftRightZ",
            "features": [
                shaft_base,
                {"id": "F2", "op": "cut", "plane": "front", "from_plane": True, "start_offset": 15, "reverse": False,
                 "profile": {"type": "rect", "x": 6, "y": -4, "w": 38, "h": 8}, "depth": 4},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            b_wrong = occ_builder.build_part_occ(wrong_y_keyway, out_dir=Path(tmp) / "w", geometry_requirements=geom_reqs)
            self.assertFalse(b_wrong["accepted"])
            self.assertIn("POCKET_MISSING", [f["code"] for f in b_wrong["acceptance"]["failures"]])
            self.assertIn("plane='front'", b_wrong["acceptance"]["failures"][0]["repair_hint"])

            b_right = occ_builder.build_part_occ(right_z_keyway, out_dir=Path(tmp) / "r", geometry_requirements=geom_reqs)
            self.assertTrue(b_right["accepted"])
            self.assertEqual(b_right["acceptance"]["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
