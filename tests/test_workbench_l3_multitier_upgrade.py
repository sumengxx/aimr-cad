"""Regression tests for v3.2.0 L3 Complex Multi-Tier Drawing-to-CAD upgrades."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core import api_functions, compiler, drawing_planner, instruction_autofix, schema


def _sample_png_bytes() -> bytes:
    img = Image.new("RGB", (320, 240), (255, 255, 255))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class L3MultiTierUpgradeTests(unittest.TestCase):
    def test_extrude_profile_at_uses_sketch_plane_for_zero_start_and_diagnostic_error(self):
        fake_fm = MagicMock()
        fake_fm.FeatureExtrusion3.return_value = object()
        fake_model = MagicMock()
        fake_model.FeatureManager = fake_fm

        with patch.object(api_functions, "sketch_profile_only"), \
             patch.object(api_functions, "cast", side_effect=lambda obj, _: obj):
            # start_mm == 0.0 -> StartCond = 0 (swStartSketchPlane)
            api_functions.extrude_profile_at(
                fake_model, "top", {"type": "circle", "cx": 0, "cy": 0, "r": 25}, 40.0, start_mm=0.0, merge=False
            )
            args0 = fake_fm.FeatureExtrusion3.call_args[0]
            self.assertEqual(args0[20], 0)
            self.assertAlmostEqual(args0[21], 0.0)
            self.assertFalse(args0[22])

            # start_mm == 40.0 -> StartCond = 3 (swStartOffset), offset = 0.04 m
            api_functions.extrude_profile_at(
                fake_model, "top", {"type": "circle", "cx": 0, "cy": 0, "r": 75}, 15.0, start_mm=40.0, merge=True
            )
            args1 = fake_fm.FeatureExtrusion3.call_args[0]
            self.assertEqual(args1[20], 3)
            self.assertAlmostEqual(args1[21], 0.04)
            self.assertFalse(args1[22])

            # start_mm == -15.0 -> StartCond = 3, FlipStartOffset = True
            api_functions.extrude_profile_at(
                fake_model, "top", {"type": "circle", "cx": 0, "cy": 0, "r": 30}, 10.0, start_mm=-15.0, merge=True
            )
            args2 = fake_fm.FeatureExtrusion3.call_args[0]
            self.assertEqual(args2[20], 3)
            self.assertAlmostEqual(args2[21], 0.015)
            self.assertTrue(args2[22])

            # FeatureExtrusion3 returns None -> actionable zero-thickness diagnostic
            fake_fm.FeatureExtrusion3.return_value = None
            with self.assertRaises(RuntimeError) as ctx:
                api_functions.extrude_profile_at(
                    fake_model, "top", {"type": "circle", "cx": 0, "cy": 0, "r": 75}, 15.0, start_mm=40.0, merge=True
                )
            msg = str(ctx.exception)
            self.assertIn("StartOffset 拉伸失败", msg)
            self.assertIn("零厚度", msg)
            self.assertIn("增材拉伸", msg)

    def test_autofix_strips_disjoint_cut_after_and_orders_all_bodies_before_cuts(self):
        # Drawing #72 pattern: F1 base Y=[0,40], F2 bottom cut Y=[0,40], F3 upper flange Y=[40,55]
        # with spurious after=["F2"], F4 upper boss Y=[55,70] with spurious after=["F2"].
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "multitier_housing_72_pattern",
            "features": [
                {
                    "id": "F1", "op": "extrude", "plane": "top", "start_offset": 0, "depth": 40, "merge": False,
                    "profile": {"type": "rect", "x": -90, "y": -75, "w": 180, "h": 150},
                },
                {
                    "id": "F2", "op": "cut", "plane": "top", "from_plane": True, "start_offset": 40,
                    "reverse": False, "depth": 40,
                    "profile": {"type": "rect", "x": -75, "y": -75, "w": 150, "h": 95},
                },
                {
                    "id": "F3", "op": "extrude", "plane": "top", "start_offset": 40, "depth": 15, "merge": True,
                    "after": ["F2"],
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 75},
                },
                {
                    "id": "F4", "op": "extrude", "plane": "top", "start_offset": 55, "depth": 15, "merge": True,
                    "after": ["F2"],
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 50},
                },
            ],
        }
        res = instruction_autofix.autofix_instruction(instr)
        self.assertTrue(res["l1_ok"], res)
        f3 = next(f for f in res["instruction"]["features"] if f["id"] == "F3")
        f4 = next(f for f in res["instruction"]["features"] if f["id"] == "F4")
        self.assertNotIn("after", f3)
        self.assertNotIn("after", f4)
        self.assertTrue(any("三维不相交" in fx for fx in res["fixes"]), res["fixes"])

        plan = compiler.compile_plan(schema.validate_instruction(res["instruction"]))
        self.assertEqual(plan["order"], ["F1", "F3", "F4", "F2"])

    def test_autofix_preserves_truly_overlapping_internal_boss_after_cut(self):
        # Drawing #86 pattern: cavity cut F2 spans Z=[2,20], internal boss F3 spans Z=[0,16] -> truly overlaps in 3D!
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "cavity_with_internal_boss",
            "features": [
                {
                    "id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 20, "merge": False,
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 60},
                },
                {
                    "id": "F2", "op": "cut", "plane": "front", "from_plane": True, "start_offset": 2,
                    "reverse": True, "depth": 18,
                    "profile": {"type": "rect", "x": 4, "y": 4, "w": 72, "h": 52},
                },
                {
                    "id": "F3", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 16, "merge": True,
                    "profile": {"type": "circle", "cx": 40, "cy": 30, "r": 10},
                },
            ],
        }
        res = instruction_autofix.autofix_instruction(instr)
        self.assertTrue(res["l1_ok"], res)
        f3 = next(f for f in res["instruction"]["features"] if f["id"] == "F3")
        self.assertIn("F2", f3.get("after") or [])
        plan = compiler.compile_plan(schema.validate_instruction(res["instruction"]))
        self.assertEqual(plan["order"], ["F1", "F2", "F3"])

    def test_autofix_detects_obliteration_floating_tier_and_avoids_shelf_false_buried_hint(self):
        # Stepped flange: F1 base Y=[0,40], F2 flange r=75 Y=[40,55], F3 hub r=20 Y=[55,135],
        # C_notch on lower flange shelf at Z=[60,75], Y=[40,55] (MUST NOT be flagged buried!),
        # F_float disconnected at Y=[160,175] (MUST be flagged floating!),
        # C_wipe r=20 Y=[0,135] obliterating F3 r=20 (MUST be flagged obliterating!).
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "stepped_flange_diagnostics",
            "features": [
                {
                    "id": "F1", "op": "extrude", "plane": "top", "start_offset": 0, "depth": 40, "merge": False,
                    "profile": {"type": "rect", "x": -90, "y": -75, "w": 180, "h": 150},
                },
                {
                    "id": "F2", "op": "extrude", "plane": "top", "start_offset": 40, "depth": 15, "merge": True,
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 75},
                },
                {
                    "id": "F3", "op": "extrude", "plane": "top", "start_offset": 55, "depth": 80, "merge": True,
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 20},
                },
                {
                    "id": "F_float", "op": "extrude", "plane": "top", "start_offset": 160, "depth": 15, "merge": True,
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 15},
                },
                {
                    "id": "C_notch", "op": "cut", "plane": "top", "from_plane": True, "start_offset": 55,
                    "reverse": False, "depth": 15,
                    "profile": {"type": "rect", "x": -10, "y": 60, "w": 20, "h": 15},
                },
                {
                    "id": "C_wipe", "op": "cut", "plane": "top", "from_plane": True, "start_offset": 135,
                    "reverse": False, "depth": 135,
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 20},
                },
            ],
        }
        res = instruction_autofix.autofix_instruction(instr)
        hints = res["actionable_hints"]
        self.assertTrue(any("C_wipe" in h and "完全覆盖并吞没" in h and "F3" in h for h in hints), hints)
        self.assertTrue(any("F_float" in h and "悬空" in h for h in hints), hints)
        self.assertFalse(any("C_notch" in h and "完全埋藏" in h for h in hints), hints)

    def test_normalize_blueprint_handles_out_of_scope_and_elevation_layers(self):
        bp = drawing_planner.normalize_blueprint({
            "part_name": "阶梯法兰座",
            "out_of_scope": False,
            "out_of_scope_reason": "ignored when false",
            "overall_bbox_mm": [200, 135, 180],
            "elevation_layers": [
                {"axis": "Y", "from_mm": 0, "to_mm": 40, "outer": "底座"},
                {"axis": "Y", "from_mm": 40, "to_mm": 55, "outer": "Ø150法兰"},
                {"axis": "Y", "from_mm": 70, "to_mm": 135, "outer": "上筒"},
            ],
        })
        self.assertFalse(bp["out_of_scope"])
        self.assertEqual(bp["out_of_scope_reason"], "")
        self.assertEqual(bp["elevation_layers_span_mm"], 135.0)
        self.assertEqual(bp.get("elevation_layers_gaps"), ["[55..70]"])

        oos = drawing_planner.normalize_blueprint({
            "part_name": "双刃弹簧羊毛剪",
            "out_of_scope": True,
            "out_of_scope_reason": "含三维空间扭转双刃曲面，超出参数化特征树范围",
        })
        self.assertTrue(oos["out_of_scope"])
        self.assertIn("三维空间扭转", oos["out_of_scope_reason"])

    def test_plan_from_drawing_escalates_complex_fast_mode_and_short_circuits_out_of_scope(self):
        png = _sample_png_bytes()

        # Case A: fast_mode with >= 10 features escalates to Stage-1 Blueprint
        ten_feats = [
            {
                "id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 10, "merge": False,
                "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 80},
            }
        ] + [
            {
                "id": f"H{i}", "op": "hole", "on": "F1.top", "diameter": 6,
                "positions": [[10 + i * 8, 40]], "through": True,
            }
            for i in range(1, 10)
        ]
        fast_ten = {"version": "2.0", "unit": "mm", "name": "ten_feat_part", "features": ten_feats}
        simple_bp = {
            "part_name": "ten_feat_part", "part_type": "prismatic", "unit": "mm", "out_of_scope": False,
            "overall_bbox_mm": [100, 80, 10], "view_chains": [], "features_plan": [],
        }
        with patch.object(drawing_planner.part_intake, "complete_vision_json", side_effect=[fast_ten, simple_bp, fast_ten]) as mock_v:
            out = drawing_planner.plan_from_drawing(
                png, provider="discovery", model="kimi-k3.1-pro", authorization="Bearer x", fast_mode=True, max_repairs=0
            )
        self.assertFalse(out["fast_mode_hit"])
        self.assertFalse(out["out_of_scope"])
        self.assertEqual(mock_v.call_count, 3)  # fast attempt + Stage 1 blueprint + Stage 2 draft

        # Case B: Stage-1 blueprint returns out_of_scope=True -> short-circuits immediately (only 1 call!)
        oos_bp = {
            "part_name": "扭转双刃弹簧剪",
            "part_type": "shell",
            "out_of_scope": True,
            "out_of_scope_reason": "存在 172°/112° 三维空间扭曲薄片刀刃曲面，无法用参数化基准特征忠实重建。",
            "overall_bbox_mm": [280, 70, 25],
            "view_chains": [],
            "features_plan": [],
        }
        with patch.object(drawing_planner.part_intake, "complete_vision_json", return_value=oos_bp) as mock_oos:
            out_oos = drawing_planner.plan_from_drawing(
                png, provider="discovery", model="kimi-k3.1-pro", authorization="Bearer x", fast_mode=False
            )
        self.assertTrue(out_oos["out_of_scope"])
        self.assertIn("三维空间扭曲", out_oos["out_of_scope_reason"])
        self.assertEqual(out_oos["instruction"]["features"], [])
        self.assertEqual(out_oos["l1_issues"][0]["code"], "OUT_OF_SCOPE_GEOMETRY")
        self.assertEqual(mock_oos.call_count, 1)

    def test_autofix_exact_arc_mismatch_hint_and_sweep_plane_heal_plus_right_hole_conversion(self):
        # 1. Arc mismatch produces exact segment r1 != r2 diagnostic
        arc_bad = {
            "version": "2.0", "unit": "mm", "name": "arc_diag",
            "features": [{
                "id": "F2", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 10, "merge": False,
                "profile": {
                    "type": "path", "start": [-34, 68],
                    "segments": [
                        {"type": "line", "to": [0, 68]},
                        {"type": "arc", "to": [-34, 68], "center": [0, 34], "clockwise": False},
                    ],
                },
            }],
        }
        res_arc = instruction_autofix.autofix_instruction(arc_bad)
        self.assertTrue(any("F2.profile segments[1]" in h and "34.00" in h and "48.08" in h for h in res_arc["actionable_hints"]), res_arc["actionable_hints"])

        # 2. Sweep starting on Y=0 along -Y with wrong plane="front" auto-heals to plane="top" + centered profile;
        #    and right-plane hole without `on` converts to from_plane circle cuts!
        sweep_on_zero = {
            "version": "2.0", "unit": "mm", "name": "elbow_heal",
            "features": [
                {
                    "id": "F1", "op": "sweep", "plane": "front", "start_offset": 0, "merge": False,
                    "wall_thickness": 5,
                    "profile": {"type": "circle", "cx": 99, "cy": 99, "r": 25},
                    "path": {
                        "start": [0, 0, 0],
                        "segments": [
                            {"type": "line", "to": [0, -450, 0]},
                            {"type": "arc", "mid": [29.2893218813, -520.7106781187, 0], "to": [100, -550, 0]},
                            {"type": "line", "to": [405, -550, 0]},
                        ],
                    },
                },
                {
                    "id": "F3", "op": "extrude", "plane": "right", "start_offset": 405, "depth": 5, "merge": True,
                    "profile": {"type": "rect", "x": -75, "y": -625, "w": 150, "h": 150},
                },
                {
                    "id": "H1", "op": "hole", "plane": "right", "start_offset": 405, "diameter": 10,
                    "positions": [[-485, 65], [-615, -65]], "through": True,
                },
            ],
        }
        res_sw = instruction_autofix.autofix_instruction(sweep_on_zero)
        self.assertTrue(res_sw["l1_ok"], res_sw)
        f1 = res_sw["instruction"]["features"][0]
        self.assertEqual(f1["plane"], "top")
        self.assertAlmostEqual(f1["profile"]["cx"], 0.0)
        self.assertAlmostEqual(f1["profile"]["cy"], 0.0)
        # Right-plane holes converted into 2 from_plane circle cuts
        h_cuts = [f for f in res_sw["instruction"]["features"] if f["id"].startswith("H1_")]
        self.assertEqual(len(h_cuts), 2)
        self.assertTrue(all(f["op"] == "cut" and f["plane"] == "right" and f["from_plane"] for f in h_cuts))

        # 3. Sweep starting off-origin (Y=550 != 0) emits exact translation diagnostic hint
        sweep_off = {
            "version": "2.0", "unit": "mm", "name": "elbow_off",
            "features": [{
                "id": "F1", "op": "sweep", "plane": "front", "start_offset": 0, "merge": False,
                "profile": {"type": "circle", "cx": 0, "cy": 550, "r": 25},
                "path": {
                    "start": [0, 550, 0],
                    "segments": [{"type": "line", "to": [0, 100, 0]}],
                },
            }],
        }
        res_off = instruction_autofix.autofix_instruction(sweep_off)
        self.assertTrue(any("plane='top'" in h and "-550" in h and "wall_thickness" in h for h in res_off["actionable_hints"]), res_off["actionable_hints"])

    def test_autofix_clamps_negative_through_hole_offset_and_flags_3pt_l_shaped_rib(self):
        instr = {
            "version": "2.0", "unit": "mm", "name": "rib_and_hole_guard",
            "features": [
                {
                    "id": "F1", "op": "extrude", "plane": "front", "start_offset": -20, "depth": 40, "merge": False,
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 80},
                },
                {
                    "id": "RB1", "op": "rib", "plane": "front", "start_offset": 0,
                    "points": [[20, 20], [80, 20], [80, 70]], "thickness": 2, "side": "both", "direction": "parallel",
                },
                {
                    "id": "H1", "op": "hole", "plane": "front", "start_offset": -15,
                    "diameter": 10, "positions": [[50, 40]], "through": True,
                },
            ],
        }
        res = instruction_autofix.autofix_instruction(instr)
        self.assertTrue(res["l1_ok"], res)
        h1 = next(f for f in res["instruction"]["features"] if f["id"] == "H1")
        self.assertEqual(h1["start_offset"], 0)
        self.assertTrue(any("3 点直角边" in h for h in res["actionable_hints"]), res["actionable_hints"])
        self.assertTrue(drawing_planner._needs_further_repair(res, None))

    def test_feature_layering_preserves_base_body_before_negative_offset_orthogonal_gussets(self):
        from core import feature_layering as fl
        feats = [
            {"id": "F1", "op": "sweep", "plane": "top", "merge": False},
            {"id": "F2", "op": "extrude", "plane": "right", "start_offset": 405, "depth": 5, "merge": True},
            {"id": "F3", "op": "extrude", "plane": "front", "start_offset": -2.5, "depth": 5, "merge": True},
            {"id": "F4", "op": "extrude", "plane": "front", "start_offset": -2.5, "depth": 5, "merge": True},
            {"id": "C1", "op": "cut", "plane": "right", "from_plane": True, "start_offset": 405, "through": True},
        ]
        ordered, _ = fl.plan_execution_order(feats)
        self.assertEqual([f["id"] for f in ordered], ["F1", "F2", "F3", "F4", "C1"])


if __name__ == "__main__":
    unittest.main()
