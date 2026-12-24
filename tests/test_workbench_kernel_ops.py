"""Offline zero-COM tests for Schema v2 kernel ops: shell, mirror, sweep, and loft."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import run_web  # noqa: E402
from ai import instruction_schema  # noqa: E402
from core import compiler, feature_layering, instruction_autofix, llm_client, schema  # noqa: E402
from core.instruction_autofix import autofix_instruction  # noqa: E402
from validation.engine import validate_compliance  # noqa: E402


class KernelOpsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))

    @classmethod
    def tearDownClass(cls):
        cls.client.close()

    def test_shell_schema_l1_breach_and_layering(self):
        instr = {
            "version": "2.0", "unit": "mm", "name": "shelled_box",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}, "depth": 30, "merge": False},
                {"id": "F2", "op": "extrude", "on": "F1.top",
                 "profile": {"type": "rect", "x": 15, "y": 10, "w": 30, "h": 20}, "depth": 10, "merge": True},
                {"id": "SH1", "op": "shell", "thickness": 3.0, "open_faces": ["F2.top", "F1.bottom"]},
            ],
        }
        norm = schema.validate_instruction(instr, strict=True)
        plan = compiler.compile_plan(norm)
        self.assertEqual(compiler.plan_errors(plan), [])
        self.assertEqual(plan["order"], ["F1", "F2", "SH1"])
        self.assertEqual(plan["expected_dims_mm"], [60.0, 40.0, 40.0])
        self.assertTrue(validate_compliance(instr).ok)

        # Inward thickness >= half min body dimension must fail L1
        too_thick = {
            "version": "2.0", "unit": "mm", "name": "too_thick_shell",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}, "depth": 10, "merge": False},
                {"id": "SH1", "op": "shell", "thickness": 6.0, "open_faces": ["F1.top"]},
            ],
        }
        norm_bad = schema.validate_instruction(too_thick, strict=True)
        plan_bad = compiler.compile_plan(norm_bad)
        self.assertTrue(any(i["code"] == "SHELL_THICKNESS_EXCEEDS_BODY" for i in compiler.plan_errors(plan_bad)))

        # Autofix alias normalization (wall_thickness + single string faces)
        aliased = {
            "version": "2.0", "unit": "mm", "name": "alias_shell",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 50, "h": 50}, "depth": 20, "merge": False},
                {"id": "SH1", "op": "shell", "wall_thickness": 2.5, "faces": "F1.top"},
            ],
        }
        auto = instruction_autofix.autofix_instruction(aliased)
        self.assertTrue(auto["l1_ok"], auto)
        self.assertEqual(auto["instruction"]["features"][1]["thickness"], 2.5)
        self.assertEqual(auto["instruction"]["features"][1]["open_faces"], ["F1.top"])

    def test_mirror_body_and_feature_source_bounds_and_order(self):
        # Mirror whole half-body across right plane (x=0): [0..40] -> [-40..40] = 80mm!
        body_mirror = {
            "version": "2.0", "unit": "mm", "name": "sym_bracket",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 40, "h": 30}, "depth": 12, "merge": False},
                {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 8, "positions": [[25, 15]], "through": True},
                {"id": "M1", "op": "mirror", "mirror_plane": "right", "plane_offset": 0, "mirror_body": True, "merge": True},
            ],
        }
        norm = schema.validate_instruction(body_mirror, strict=True)
        plan = compiler.compile_plan(norm)
        self.assertEqual(compiler.plan_errors(plan), [])
        # Whole-body mirror MUST execute AFTER H1 so the hole is mirrored too!
        self.assertEqual(plan["order"], ["F1", "H1", "M1"])
        self.assertEqual(plan["expected_dims_mm"], [80.0, 30.0, 12.0])
        self.assertEqual(plan["expected_bodies"], 1)

        # Mirror single boss feature with offset plane (x=50 -> [10..20] mirrors to [80..90])
        feat_mirror = {
            "version": "2.0", "unit": "mm", "name": "mirrored_boss",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 40}, "depth": 10, "merge": False},
                {"id": "F2", "op": "extrude", "on": "F1.top",
                 "profile": {"type": "rect", "x": 10, "y": 10, "w": 10, "h": 20}, "depth": 15, "merge": True},
                {"id": "M1", "op": "mirror", "mirror_plane": "right", "plane_offset": 50,
                 "source": ["F2"], "mirror_body": False, "merge": True},
            ],
        }
        norm2 = schema.validate_instruction(feat_mirror, strict=True)
        plan2 = compiler.compile_plan(norm2)
        self.assertEqual(compiler.plan_errors(plan2), [])
        self.assertEqual(plan2["expected_dims_mm"], [100.0, 40.0, 25.0])

        # Invalid: mirror_body=False without source
        with self.assertRaises(schema.SchemaError):
            schema.validate_instruction({
                "version": "2.0", "unit": "mm", "name": "bad_mirror",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front",
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 40, "h": 30}, "depth": 10, "merge": False},
                    {"id": "M1", "op": "mirror", "mirror_plane": "right", "mirror_body": False},
                ],
            })

    def test_sweep_boss_solid_and_thin_pipe_validation(self):
        elbow = {
            "version": "2.0", "unit": "mm", "name": "pipe_elbow_90",
            "features": [
                {
                    "id": "SW1", "op": "sweep", "plane": "front",
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 12},
                    "path": {
                        "start": [0, 0, 0],
                        "segments": [
                            {"type": "line", "to": [0, 0, 40]},
                            {"type": "arc", "mid": [11.715729, 0, 68.284271], "to": [40, 0, 80]},
                            {"type": "line", "to": [70, 0, 80]},
                        ],
                    },
                    "wall_thickness": 2.5,
                    "merge": False,
                },
            ],
        }
        norm = schema.validate_instruction(elbow, strict=True)
        plan = compiler.compile_plan(norm)
        self.assertEqual(compiler.plan_errors(plan), [])
        # X: [-12, 70] -> 82; Y: [-12, 12] -> 24; Z: [0, 92] -> 92
        self.assertEqual(plan["expected_dims_mm"], [82.0, 24.0, 92.0])
        self.assertTrue(validate_compliance(elbow).ok)

        # Path start not piercing profile rejected
        bad_sweep = {
            "version": "2.0", "unit": "mm", "name": "bad_sweep",
            "features": [
                {
                    "id": "SW1", "op": "sweep", "plane": "front",
                    "profile": {"type": "circle", "cx": 50, "cy": 50, "r": 5},
                    "path": {"start": [0, 0, 0], "segments": [{"type": "line", "to": [0, 0, 30]}]},
                    "merge": False,
                },
            ],
        }
        with self.assertRaises(schema.SchemaError):
            schema.validate_instruction(bad_sweep, strict=True)

    def test_loft_sections_monotonicity_and_shell_combination(self):
        adapter = {
            "version": "2.0", "unit": "mm", "name": "square_to_round",
            "features": [
                {
                    "id": "LF1", "op": "loft", "plane": "front",
                    "sections": [
                        {"offset": 0, "profile": {"type": "rect", "x": -25, "y": -25, "w": 50, "h": 50}},
                        {"offset": 30, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 22}},
                        {"offset": 60, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 16}},
                    ],
                    "merge": False,
                },
                {"id": "SH1", "op": "shell", "thickness": 3.0, "open_faces": ["LF1.top", "LF1.bottom"]},
            ],
        }
        norm = schema.validate_instruction(adapter, strict=True)
        plan = compiler.compile_plan(norm)
        self.assertEqual(compiler.plan_errors(plan), [])
        self.assertEqual(plan["expected_dims_mm"], [50.0, 50.0, 60.0])
        self.assertTrue(validate_compliance(adapter).ok)

        # Non-monotonic offsets rejected
        with self.assertRaises(schema.SchemaError):
            schema.validate_instruction({
                "version": "2.0", "unit": "mm", "name": "bad_loft",
                "features": [
                    {
                        "id": "LF1", "op": "loft", "plane": "front",
                        "sections": [
                            {"offset": 0, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 20}},
                            {"offset": 50, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 15}},
                            {"offset": 25, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 10}},
                        ],
                    },
                ],
            })

    def test_api_check_prompts_schema_and_ui_expose_all_four_ops(self):
        for op in ("shell", "mirror", "sweep", "loft", "rib", "helix", "angled"):
            self.assertIn(op, schema.V2_OPS)
            self.assertIn(op, instruction_schema.FEATURE_OPS)
            self.assertIn(op, llm_client.SYSTEM_PROMPT_V2)

        html = self.client.get("/").text
        for op in ("shell", "mirror", "loft", "sweep", "rib", "helix", "angled"):
            self.assertIn(f'data-feature-op="{op}"', html)

        # /api/check succeeds on a combined loft + shell instruction
        r = self.client.post("/api/check", json={
            "instruction": {
                "version": "2.0", "unit": "mm", "name": "loft_shell_check",
                "features": [
                    {
                        "id": "LF1", "op": "loft", "plane": "front",
                        "sections": [
                            {"offset": 0, "profile": {"type": "rect", "x": -20, "y": -20, "w": 40, "h": 40}},
                            {"offset": 50, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 12}},
                        ],
                        "merge": False,
                    },
                    {"id": "SH1", "op": "shell", "thickness": 2.5, "open_faces": ["LF1.top", "LF1.bottom"]},
                ],
            },
        })
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["ok"], r.json())

    def test_v150_rib_schema_layering_autofix_and_l1_guards(self):
        # 1) Valid L-bracket + central gusset rib with thickness_mm alias normalized by autofix
        raw = {
            "version": "2.0", "unit": "mm", "name": "L形带筋支座",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                 "profile": {"type": "polygon", "points": [[0, 0], [60, 0], [60, 10], [10, 10], [10, 50], [0, 50]]},
                 "depth": 40, "merge": False},
                {"id": "RB1", "op": "rib", "plane": "front", "start_offset": 20,
                 "points": [[10, 42], [52, 10]], "thickness_mm": 8, "side": "both", "direction": "parallel"},
            ],
        }
        af = autofix_instruction(raw)
        self.assertTrue(af["l1_ok"], af)
        self.assertTrue(af["compliance_ok"], af)
        self.assertEqual(af["instruction"]["features"][1]["thickness"], 8)
        plan = compiler.compile_plan(schema.validate_instruction(af["instruction"], strict=True))
        self.assertEqual(plan["order"], ["F1", "RB1"])

        # 2) Rib without any preceding solid body is blocked by schema/L1
        orphan = {
            "version": "2.0", "unit": "mm", "name": "orphan_rib",
            "features": [
                {"id": "RB1", "op": "rib", "plane": "front", "points": [[0, 30], [30, 0]], "thickness": 6},
            ],
        }
        af_bad = autofix_instruction(orphan)
        self.assertFalse(af_bad["l1_ok"])
        self.assertTrue(
            bool(af_bad["schema_errors"]) or any(it["code"] == "RIB_NO_BASE_BODY" for it in af_bad["l1_issues"])
        )

    def test_v150_helix_spring_thread_autofix_and_self_intersection_guard(self):
        # 1) Compression spring with wire_diameter + turns aliases normalized & exact differential-geometry bbox
        spring_raw = {
            "version": "2.0", "unit": "mm", "name": "圆柱压缩弹簧",
            "features": [
                {"id": "HX1", "op": "helix", "mode": "add", "plane": "front",
                 "coil_diameter": 20, "pitch_mm": 6, "turns": 5, "wire_diameter": 2.5, "merge": False},
            ],
        }
        af = autofix_instruction(spring_raw)
        self.assertTrue(af["l1_ok"], af)
        self.assertTrue(af["compliance_ok"], af)
        dims = af["expected_dims_mm"]
        self.assertAlmostEqual(dims[0], 22.5, places=2)
        self.assertAlmostEqual(dims[1], 22.5, places=2)
        self.assertGreater(dims[2], 32.3)
        self.assertLess(dims[2], 32.6)

        # 2) Real V-thread cut on cylindrical shaft
        thread_instr = {
            "version": "2.0", "unit": "mm", "name": "真实外螺纹轴",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 8}, "depth": 30, "merge": False},
                {"id": "HX1", "op": "helix", "mode": "cut", "plane": "front", "start_offset": 4,
                 "diameter": 16, "pitch": 2.5, "revolutions": 7,
                 "section": {"type": "polygon", "points": [[0.2, -1.0], [-1.3, 0.0], [0.2, 1.0]]}},
            ],
        }
        af_t = autofix_instruction(thread_instr)
        self.assertTrue(af_t["l1_ok"], af_t)
        self.assertTrue(af_t["compliance_ok"], af_t)

        # 3) Self-intersecting spring (wire_diameter >= pitch) blocked by BOTH L1 and compliance
        bad_spring = {
            "version": "2.0", "unit": "mm", "name": "bad_spring",
            "features": [
                {"id": "HX1", "op": "helix", "mode": "add", "plane": "front",
                 "diameter": 20, "pitch": 3.0, "revolutions": 5,
                 "section": {"type": "circle", "diameter": 3.5}, "merge": False},
            ],
        }
        af_bad = autofix_instruction(bad_spring)
        self.assertFalse(af_bad["l1_ok"])
        self.assertFalse(af_bad["compliance_ok"])
        self.assertTrue(any(it["code"] == "HELIX_SELF_INTERSECTION" for it in af_bad["l1_issues"]))

    def test_v150_angled_feature_and_multi_branch_side_cut_wall_breach_guard(self):
        # 1) Offset angled flange (base plate + 30 deg angled boss at Z=15)
        angled_raw = {
            "version": "2.0", "unit": "mm", "name": "斜装支座",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                 "profile": {"type": "rect", "x": -30, "y": -20, "w": 60, "h": 40}, "depth": 15, "merge": False},
                {"id": "AG1", "op": "angled", "base_plane": "front", "plane_offset": 15,
                 "tilt_axis": "x", "tilt_angle": 30, "mode": "extrude",
                 "profile": {"type": "rect", "x": -15, "y": -10, "w": 30, "h": 20}, "depth": 20, "merge": True},
            ],
        }
        af_a = autofix_instruction(angled_raw)
        self.assertTrue(af_a["l1_ok"], af_a)
        self.assertTrue(af_a["compliance_ok"], af_a)
        # Invalid axis on front (z is normal to front) must be rejected
        with self.assertRaises(schema.SchemaError):
            bad_a = {
                "version": "2.0", "unit": "mm", "name": "bad_axis",
                "features": [
                    {"id": "AG1", "op": "angled", "base_plane": "front", "tilt_axis": "z", "tilt_angle": 30,
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 20, "h": 20}, "depth": 10},
                ],
            }
            schema.validate_instruction(bad_a)

        # 2) Multi-branch T-valve body: asymmetric side branch + through=true side bore triggers SIDE_CUT_WALL_BREACH
        bad_tee = {
            "version": "2.0", "unit": "mm", "name": "三通阀体误穿",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "top", "start_offset": 0,
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 32}, "depth": 90, "merge": False},
                {"id": "F2", "op": "extrude", "plane": "right", "start_offset": 20,
                 "profile": {"type": "circle", "cx": 0, "cy": 45, "r": 24}, "depth": 45, "merge": True},
                {"id": "C1", "op": "cut", "plane": "right", "from_plane": True, "start_offset": 65,
                 "profile": {"type": "circle", "cx": 45, "cy": 0, "r": 16}, "through": True},
            ],
        }
        af_tee_bad = autofix_instruction(bad_tee)
        self.assertFalse(af_tee_bad["l1_ok"])
        self.assertTrue(any(it["code"] == "SIDE_CUT_WALL_BREACH" for it in af_tee_bad["l1_issues"]), af_tee_bad["l1_issues"])

        # Replacing through=true with blind depth=65 stopping at center X=0 passes clean!
        good_tee = {
            "version": "2.0", "unit": "mm", "name": "三通阀体盲切",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "top", "start_offset": 0,
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 32}, "depth": 90, "merge": False},
                {"id": "F2", "op": "extrude", "plane": "right", "start_offset": 20,
                 "profile": {"type": "circle", "cx": 0, "cy": 45, "r": 24}, "depth": 45, "merge": True},
                {"id": "C1", "op": "cut", "plane": "right", "from_plane": True, "start_offset": 65,
                 "profile": {"type": "circle", "cx": 45, "cy": 0, "r": 16}, "depth": 65},
            ],
        }
        af_tee_good = autofix_instruction(good_tee)
        self.assertTrue(af_tee_good["l1_ok"], af_tee_good)
        self.assertFalse(any(it["code"] == "SIDE_CUT_WALL_BREACH" for it in af_tee_good["l1_issues"]))


if __name__ == "__main__":
    unittest.main()
