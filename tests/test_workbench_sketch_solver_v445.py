# -*- coding: utf-8 -*-
"""Offline unit & OpenCASCADE integration tests for v4.4.5 analytical sketch primitives,
inverted-arc self-healing, and over-sensitive drawing refusal fixes."""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
RUNTIME = ROOT / "output" / "software_v01_runtime"
for p in (SRC, RUNTIME):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

from core import drawing_planner, instruction_autofix, occ_builder, profile_geometry as paths, schema


class TestAnalyticalSketchPrimitives(unittest.TestCase):
    def test_arc_radius_only_solves_foot_lever_r50_and_builds_occ(self):
        # Exact FOOT LEVER F5 pedal arc: [57, -5] -> [121, -16], R=50, clockwise=True
        prof = {
            "type": "path",
            "start": [57, -5],
            "segments": [
                {"type": "arc", "to": [121, -16], "radius": 50, "clockwise": True},
                {"type": "line", "to": [121, -24]},
                {"type": "line", "to": [57, -15]},
                {"type": "line", "to": [57, -5]},
            ],
        }
        norm = paths.normalize_path(prof)
        arc0 = norm["segments"][0]
        cx, cy = arc0["center"]
        r1 = math.dist((57.0, -5.0), (cx, cy))
        r2 = math.dist((121.0, -16.0), (cx, cy))
        self.assertAlmostEqual(r1, 50.0, places=6)
        self.assertAlmostEqual(r2, 50.0, places=6)

        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "FootLeverR50Arc",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 18, "profile": prof},
            ],
        }
        auto = instruction_autofix.autofix_instruction(instr)
        self.assertTrue(auto["l1_ok"], auto["schema_errors"] + [str(i) for i in auto["l1_issues"]])
        self.assertTrue(any("解析求解" in f for f in auto["fixes"]))

        with tempfile.TemporaryDirectory() as td:
            res = occ_builder.build_part_occ(auto["instruction"], out_dir=Path(td))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["bodies"], 1)
            self.assertGreater(res["manufacturing"]["mass_properties"]["volume_mm3"], 1000.0)

    def test_arc_radius_overrides_imprecise_center_and_rejects_chord_gt_2r(self):
        # Imprecise center (off by 20 mm) + exact radius -> solved cleanly
        prof = {
            "type": "path",
            "start": [0, 0],
            "segments": [
                {"type": "arc", "to": [60, 0], "center": [20, -25], "radius": 50, "clockwise": True},
                {"type": "line", "to": [60, -20]},
                {"type": "line", "to": [0, -20]},
                {"type": "line", "to": [0, 0]},
            ],
        }
        norm = paths.normalize_path(prof)
        cx, cy = norm["segments"][0]["center"]
        self.assertAlmostEqual(cx, 30.0, places=6)
        self.assertAlmostEqual(cy, -40.0, places=6)

        # Impossible chord > 2R raises clean ValueError
        bad = {
            "type": "path",
            "start": [0, 0],
            "segments": [
                {"type": "arc", "to": [120, 0], "radius": 50, "clockwise": True},
                {"type": "line", "to": [0, 0]},
            ],
        }
        with self.assertRaises(ValueError):
            paths.normalize_path(bad)

    def test_rounded_polygon_mixed_convex_and_concave_builds_occ(self):
        # L-shaped / stepped lobed flange with convex R8 corners, concave R6 inner corner, and sharp r=0 corner
        prof = {
            "type": "rounded_polygon",
            "points": [
                [0, 0, 8],
                [80, 0, 8],
                [80, 30, 8],
                [40, 30, 6],   # concave inner corner!
                [40, 70, 10],
                [0, 70, 0],    # sharp corner!
            ],
        }
        compiled = paths.rounded_polygon_to_path(prof)
        self.assertEqual(compiled["type"], "path")
        # Every arc junction must be tangent-aligned (dot >= 0.999)
        parts = list(paths.segments(compiled))
        n = len(parts)
        arc_count = 0
        for i, seg in enumerate(parts):
            if seg["type"] != "arc":
                continue
            arc_count += 1
            tp = paths._tangent(parts[(i - 1) % n], at_end=True)
            ti = paths._tangent(seg, at_end=False)
            to = paths._tangent(seg, at_end=True)
            tn = paths._tangent(parts[(i + 1) % n], at_end=False)
            self.assertGreater(tp[0] * ti[0] + tp[1] * ti[1], 0.999)
            self.assertGreater(to[0] * tn[0] + to[1] * tn[1], 0.999)
        self.assertEqual(arc_count, 5)

        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "RoundedPolyMixed",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 15, "profile": prof},
            ],
        }
        # Test both direct schema validation and autofix + OCC build
        norm_instr = schema.validate_instruction(instr)
        self.assertEqual(norm_instr["features"][0]["profile"]["type"], "path")
        auto = instruction_autofix.autofix_instruction(instr)
        self.assertTrue(auto["l1_ok"], auto["schema_errors"])
        self.assertEqual(sorted(round(x, 2) for x in auto["expected_dims_mm"]), [15.0, 70.0, 80.0])

        with tempfile.TemporaryDirectory() as td:
            res = occ_builder.build_part_occ(instr, out_dir=Path(td))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["bodies"], 1)
            self.assertEqual(sorted(round(x, 1) for x in res["dims_mm"]), [15.0, 70.0, 80.0])

    def test_rounded_polygon_rejects_overlapping_radii(self):
        bad = {
            "type": "rounded_polygon",
            "points": [[0, 0, 15], [20, 0, 15], [20, 40, 5], [0, 40, 5]],
        }
        with self.assertRaises(ValueError):
            paths.rounded_polygon_to_path(bad)

    def test_tangent_hull_equal_and_unequal_circles_build_occ(self):
        # Unequal radii: FOOT LEVER main pivot R14 at (0,0) -> clevis R10 at R46 @ 30 deg
        cx2 = 46.0 * math.cos(math.radians(30.0))
        cy2 = 46.0 * math.sin(math.radians(30.0))
        hull = {
            "type": "tangent_hull",
            "circles": [
                {"cx": 0.0, "cy": 0.0, "r": 14.0},
                {"cx": cx2, "cy": cy2, "r": 10.0},
            ],
        }
        compiled = paths.tangent_hull_to_path(hull)
        parts = list(paths.segments(compiled))
        self.assertEqual(len(parts), 4)
        for i, seg in enumerate(parts):
            nxt = parts[(i + 1) % 4]
            t1 = paths._tangent(seg, at_end=True)
            t2 = paths._tangent(nxt, at_end=False)
            self.assertGreater(t1[0] * t2[0] + t1[1] * t2[1], 0.9999)

        # Equal radii obround slot area check
        slot = {
            "type": "tangent_hull",
            "circles": [{"cx": 0, "cy": 0, "r": 8}, {"cx": 30, "cy": 0, "r": 8}],
        }
        slot_path = paths.tangent_hull_to_path(slot)
        expected_area = math.pi * 8.0 * 8.0 + 30.0 * 16.0
        self.assertAlmostEqual(abs(paths.signed_area(slot_path)), expected_area, places=3)

        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "FootLeverArmHull",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 18, "profile": hull},
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            res = occ_builder.build_part_occ(instr, out_dir=Path(td))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["bodies"], 1)
            # X span: [-14, cx2 + 10], Y span: [-14, cy2 + 10], Z span: 18
            exp_dims = sorted([cx2 + 24.0, cy2 + 24.0, 18.0])
            got_dims = sorted(res["dims_mm"])
            for g, e in zip(got_dims, exp_dims):
                self.assertAlmostEqual(g, e, delta=0.2)


class TestInvertedArcAutoHealing(unittest.TestCase):
    def test_heals_kimi_left_box_lid_7_inverted_arcs_including_180_top_ear(self):
        # Exact 14-segment CW profile from Kimi's v4.4.4 LEFT BOX LID failure (all 7 arcs wrongly set clockwise=False)
        prof = {
            "type": "path",
            "start": [-45, -30],
            "segments": [
                {"type": "line", "to": [-45, 20]},
                {"type": "arc", "to": [-35, 30], "center": [-35, 20], "clockwise": False},
                {"type": "line", "to": [-30, 30]},
                {"type": "arc", "to": [-20, 40], "center": [-20, 30], "clockwise": False},
                {"type": "line", "to": [-8, 43]},
                {"type": "arc", "to": [8, 43], "center": [0, 43], "clockwise": False},
                {"type": "line", "to": [20, 40]},
                {"type": "arc", "to": [30, 30], "center": [20, 30], "clockwise": False},
                {"type": "line", "to": [35, 30]},
                {"type": "arc", "to": [45, 20], "center": [35, 20], "clockwise": False},
                {"type": "line", "to": [45, -30]},
                {"type": "arc", "to": [35, -40], "center": [35, -30], "clockwise": False},
                {"type": "line", "to": [-35, -40]},
                {"type": "arc", "to": [-45, -30], "center": [-35, -30], "clockwise": False},
            ],
        }
        # Confirm raw path fails self-intersection
        with self.assertRaises(ValueError):
            paths.normalize_path(prof)

        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "LeftBoxLidHealed",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 28, "profile": prof},
            ],
        }
        auto = instruction_autofix.autofix_instruction(instr)
        self.assertTrue(auto["l1_ok"], auto["schema_errors"] + [str(i) for i in auto["l1_issues"]])
        # Top 180 deg semicircle at (0, 43) R=8 must bulge UPWARD to Y=+51 (total Y = 51 - (-40) = 91 mm!)
        healed_dims = sorted(round(x, 2) for x in auto["expected_dims_mm"])
        self.assertEqual(healed_dims, [28.0, 90.0, 91.0])

        with tempfile.TemporaryDirectory() as td:
            res = occ_builder.build_part_occ(auto["instruction"], out_dir=Path(td))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["bodies"], 1)
            self.assertEqual(sorted(round(x, 1) for x in res["dims_mm"]), [28.0, 90.0, 91.0])

    def test_occ_legacy_front_cut_start_offset_zero_matches_sw_cut_profile_at(self):
        # Solid Z in [0, 30]; legacy cut (plane='front', start_offset=0, depth=30/15, no from_plane)
        # must cut INTO the solid from z_top=30 downward (matching SolidWorks cut_profile_at), NOT into air [-30, 0]!
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "LegacyFrontCutParity",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 30,
                 "profile": {"type": "rect", "x": -30, "y": -30, "w": 60, "h": 60}, "merge": False},
                {"id": "C1", "op": "cut", "plane": "front", "start_offset": 0, "depth": 30,
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 10}},
                {"id": "C2", "op": "cut", "plane": "front", "start_offset": 0, "depth": 15,
                 "profile": {"type": "circle", "cx": 18, "cy": 18, "r": 4}},
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            res = occ_builder.build_part_occ(instr, out_dir=Path(td))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["bodies"], 1)
            expected_vol = 60.0 * 60.0 * 30.0 - math.pi * 10.0 * 10.0 * 30.0 - math.pi * 4.0 * 4.0 * 15.0
            got_vol = res["manufacturing"]["mass_properties"]["volume_mm3"]
            self.assertAlmostEqual(got_vol, expected_vol, delta=50.0)

    def test_heals_only_inverted_outer_corners_while_preserving_valid_concave_fillet(self):
        # Start from a valid mixed convex+concave rounded_polygon, then invert ONLY the 4 convex arcs (>180°)
        valid = paths.rounded_polygon_to_path({
            "type": "rounded_polygon",
            "points": [[0, 0, 8], [80, 0, 8], [80, 30, 8], [40, 30, 6], [40, 70, 8], [0, 70, 8]],
        })
        # Invert only CCW convex arcs (keep the CW concave corner at (40,30) untouched!)
        broken = json.loads(json.dumps(valid))
        flipped_idxs = []
        for idx, seg in enumerate(broken["segments"]):
            if seg["type"] == "arc" and seg["clockwise"] is False:
                seg["clockwise"] = True
                flipped_idxs.append(idx)
        self.assertGreaterEqual(len(flipped_idxs), 4)
        with self.assertRaises(ValueError):
            paths.normalize_path(broken)

        healed = paths.heal_inverted_path_arcs(broken)
        self.assertIsNotNone(healed)
        # Recovered area must match the original valid contour area accurately
        self.assertAlmostEqual(abs(paths.signed_area(healed)), abs(paths.signed_area(valid)), places=3)


class TestBlueprintPlanningNotesAndEscalation(unittest.TestCase):
    def test_reclassifies_left_box_lid_planning_notes_but_blocks_real_conflicts(self):
        # Real Kimi LEFT BOX LID notes -> should move to planning_notes, NOT dimension_conflicts!
        raw_bp_ok = {
            "part_name": "左箱盖",
            "view_chains": [
                {"axis": "X", "view": "主视图", "segments": [90], "rule": "direct"},
                {"axis": "Y", "view": "主视图", "segments": [91], "rule": "direct"},
                {"axis": "Z", "view": "剖视图", "segments": [30], "rule": "direct"},
            ],
            "overall_bbox_mm": [90, 91, 30],
            "dimension_conflicts": [
                "主视图底部凸台宽标注为60，俯视图底部宽标注为90（总宽），二者对应不同结构层，本蓝图按60为下部凸台宽、90为外壳最大总宽规划",
                "俯视图左侧标出厚28与主剖面标出总高30，二者分别对应壳体边缘与中心圆环凸起，不重复累加，按总高30处理",
                "多个视图均标注了Ø26K7与Ø42K7，按重复标注保留，不重复累加",
                "A-A 剖视轴向分段 20、28、30 与 15、9、10、8、6.5 等标注的基准界线在图中存在重叠，无法唯一确认 30 是否为总厚度；建模时以 30 作为最大轴向包络，并将 20、28 作为局部台阶链保留。",
                "A-A 剖视轴向总厚标注 30，而同视图分段 20+10=30、15+9+6.5=30.5；15、9、6.5 可能并非同一首尾相接链，需建模时按各自台阶端面归属，不能强行串接。",
                "背视图标下部总宽 90mm，主视图标底部宽 82；两者可能分别指外轮廓与安装孔/耳位控制宽，但图中界线密集，需保留两值并按各自视图轮廓使用。",
                "BACK VIEW 底部总宽标注为 90mm，而 FRONT VIEW 底部安装耳孔中心距为 82；两者对象不同，可分别使用，但图纸未给出底部外轮廓相对孔中心的完整水平定位尺寸，外轮廓精确闭合需依赖相切圆弧关系。",
            ],
        }
        bp_ok = drawing_planner.normalize_blueprint(raw_bp_ok)
        self.assertEqual(bp_ok["dimension_conflicts"], [])
        self.assertEqual(len(bp_ok["planning_notes"]), 7)

        # Genuine contradiction in LLM text -> MUST remain in dimension_conflicts
        raw_bp_conflict = {
            "part_name": "冲突阶梯板",
            "view_chains": [
                {"axis": "X", "view": "主视图", "segments": [100], "rule": "direct"},
                {"axis": "Y", "view": "主视图", "segments": [60], "rule": "direct"},
                {"axis": "Z", "view": "主视图总高", "segments": [56], "rule": "direct"},
                {"axis": "Z", "view": "侧视图分段", "segments": [12, 40], "rule": "chain_sum"},
            ],
            "overall_bbox_mm": [100, 60, 56],
            "dimension_conflicts": [
                "主视图总高 56 mm 与侧视图 12+40=52 mm 矛盾",
                "缺少通孔中心距尺寸",
            ],
        }
        bp_conflict = drawing_planner.normalize_blueprint(raw_bp_conflict)
        self.assertGreaterEqual(len(bp_conflict["dimension_conflicts"]), 3)
        self.assertTrue(any("56" in c and "52" in c for c in bp_conflict["dimension_conflicts"]))

    def test_fast_mode_blocks_crisp_2_reason_conflict_but_escalates_speculative_6_reason_refusal(self):
        # Create a tiny valid dummy JPEG in memory
        from io import BytesIO
        from PIL import Image
        buf = BytesIO()
        Image.new("RGB", (240, 240), (255, 255, 255)).save(buf, format="JPEG")
        img_bytes = buf.getvalue()

        # Case A: Crisp 1-2 reason genuine conflict -> blocks immediately in fast_mode (no Stage-1 call)
        with mock.patch("core.part_intake.complete_vision_json") as m_call:
            m_call.return_value = {
                "version": "2.0",
                "unit": "mm",
                "name": "冲突零件",
                "features": [],
                "review_reasons": ["主视图总高 56 mm 与侧视图 12+40=52 mm 存在算术矛盾"],
            }
            res = drawing_planner.plan_from_drawing(
                img_bytes, provider="mock", model="mock", authorization="Bearer test", fast_mode=True,
            )
            self.assertEqual(m_call.call_count, 1)
            self.assertTrue(res["fast_mode_hit"])
            self.assertEqual(res["instruction"]["features"], [])
            self.assertEqual(res["l1_issues"][0]["code"], "DRAWING_DIMENSION_CONFLICT_OR_MISSING")

        # Case B: Speculative 5-reason fast_mode panic -> escalates cleanly to Stage-1 Blueprint + Stage-2!
        with mock.patch("core.part_intake.complete_vision_json") as m_call:
            m_call.side_effect = [
                # Call 1 (fast_mode): speculative 5-item refusal
                {
                    "version": "2.0",
                    "unit": "mm",
                    "name": "复杂铸件",
                    "features": [],
                    "review_reasons": ["疑点1", "疑点2", "疑点3", "疑点4", "疑点5"],
                },
                # Call 2 (Stage-1 Blueprint): valid blueprint with planning note only
                {
                    "part_name": "复杂铸件",
                    "part_type": "prismatic",
                    "unit": "mm",
                    "out_of_scope": False,
                    "planning_notes": ["中心对称标注，正常完整"],
                    "dimension_conflicts": [],
                    "view_chains": [
                        {"axis": "X", "view": "主视图", "segments": [80], "rule": "direct"},
                        {"axis": "Y", "view": "主视图", "segments": [50], "rule": "direct"},
                        {"axis": "Z", "view": "俯视图", "segments": [20], "rule": "direct"},
                    ],
                    "overall_bbox_mm": [80, 50, 20],
                    "features_plan": [],
                },
                # Call 3 (Stage-2 Synthesis): clean valid Schema v2 instruction
                {
                    "version": "2.0",
                    "unit": "mm",
                    "name": "复杂铸件",
                    "features": [
                        {
                            "id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 20,
                            "profile": {"type": "rounded_polygon", "points": [[0, 0, 8], [80, 0, 8], [80, 50, 8], [0, 50, 8]]},
                        }
                    ],
                },
            ]
            res = drawing_planner.plan_from_drawing(
                img_bytes, provider="mock", model="mock", authorization="Bearer test", fast_mode=True,
            )
            self.assertEqual(m_call.call_count, 3)
            self.assertFalse(res["fast_mode_hit"])
            self.assertTrue(res["l1_ok"])
            self.assertEqual(len(res["instruction"]["features"]), 1)
            self.assertEqual(sorted(round(x, 1) for x in res["expected_dims_mm"]), [20.0, 50.0, 80.0])


if __name__ == "__main__":
    unittest.main()
