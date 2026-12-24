"""Offline regression tests for PCD geometry and release receipt propagation."""
import json
import math
import os
import site
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
from core import factory_release_pack, occ_acceptance, occ_builder


class PitchCircleTests(unittest.TestCase):
    text = "在分度圆直径60mm上均布四个直径6mm通孔"
    alternate = "在直径60mm分度圆上均布四个直径6mm通孔"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"AIMR_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def plate(self, angles=(0, 90, 180, 270), depth=None, central=False):
        # Use separate, reproducible STEP solids. No external service or native CAD.
        positions = [[0, 0]] if central else [
            [round(30 * math.cos(math.radians(a)), 6), round(30 * math.sin(math.radians(a)), 6)]
            for a in angles
        ]
        hole = {"op": "hole", "id": "H1", "plane": "front", "start_offset": 10,
                "diameter": 60 if central else 6, "positions": positions, "through": depth is None}
        if depth is not None:
            hole["depth"] = depth
        instruction = {"version": "2.0", "unit": "mm", "name": "PCD", "features": [
            {"op": "extrude", "id": "F1", "plane": "front", "depth": 10, "merge": False,
             "profile": {"type": "rect", "x": -48, "y": -48, "w": 96, "h": 96}}, hole,
        ]}
        report = occ_builder.build_part_occ(instruction, project_root=self.root)
        self.assertTrue(report["ok"])
        return Path(report["step"])

    def test_phrasing_does_not_turn_pcd_into_a_bore(self):
        step = self.plate((37, 127, 217, 307))
        for text in (self.text, self.alternate, "分度圆 Ø60 均布 4 个 Ø6 通孔", "PCD60 均布4×Ø6通孔"):
            with self.subTest(text=text):
                result = occ_acceptance.evaluate_step_acceptance(step, requirements_text=text)
                self.assertEqual(result["status"], "PASS", result["failures"])
                hole, = result["requirements"]["expected_holes"]
                self.assertEqual((hole["pcd_radius_mm"], hole["count"], hole["diameter_mm"]), (30, 4, 6))
        bad = occ_acceptance.evaluate_step_acceptance(self.plate(central=True), requirements_text=self.alternate)
        self.assertFalse(bad["passed"])

    def test_count_pitch_and_hole_type(self):
        for args, code in [
            ({"angles": (0, 90, 180)}, "HOLE_PCD_MISMATCH"),
            ({"angles": (0, 72, 144, 216, 288)}, "HOLE_PCD_MISMATCH"),
            ({"angles": (0, 25, 50, 75)}, "HOLE_PCD_SPACING"),
            ({"depth": 5}, "HOLE_NOT_THROUGH"),
        ]:
            with self.subTest(code=code, args=args):
                result = occ_acceptance.evaluate_step_acceptance(self.plate(**args), requirements_text=self.text)
                self.assertFalse(result["passed"])
                self.assertIn(code, occ_acceptance.format_acceptance_feedback_for_ai(result))
                self.assertNotIn("hole_pcd_0", [c["id"] for c in result["checks"]])

    def test_structured_blind_holes_depth_and_spacing(self):
        group = {"pcd_radius_mm": 30, "count": 4, "diameter_mm": 6, "axis": "z",
                 "through": False, "depth_mm": 5}
        def check(step, **changes):
            return occ_acceptance.evaluate_step_acceptance(
                step, requirements={"expected_holes": [dict(group, **changes)]})
        blind = self.plate(depth=5)
        self.assertEqual(check(blind)["status"], "PASS")
        self.assertEqual(check(blind, depth_mm=4)["failures"][0]["code"], "HOLE_DEPTH_MISMATCH")
        self.assertEqual(check(self.plate())["failures"][0]["code"], "BLIND_HOLE_PIERCED")
        clustered = self.plate((0, 25, 50, 75), depth=5)
        self.assertFalse(check(clustered)["passed"])
        self.assertTrue(check(clustered, equally_spaced=False)["passed"])
        self.assertTrue(check(self.plate((0, 90.02, 180, 270), depth=5))["passed"])

    def test_incomplete_pcd_is_not_assumed_to_have_four_holes(self):
        result = occ_acceptance.evaluate_step_acceptance(
            self.plate(), requirements_text="分度圆直径60上均布直径6通孔")
        self.assertTrue(result["review_items"])
        self.assertNotEqual(result["status"], "PASS")

    def test_structured_inputs_keep_manual_checks_and_handle_position_only_holes(self):
        result = occ_acceptance.evaluate_step_acceptance(
            self.plate(), requirements_text="倒角C1",
            requirements={"review_items": [], "expected_holes": [{"axis": "x", "center_2d_mm": [1, 2]}]})
        self.assertEqual(result["failures"][0]["code"], "HOLE_MISSING")
        self.assertIn("倒角", str(result["review_items"]))

    def test_review_is_preserved_in_release(self):
        step = self.plate()
        report_path = step.parent / "build_report.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        for text, status in [("倒角C1", "REVIEW_REQUIRED"), (self.text + "，倒角C1", "PASS_WITH_REVIEW"),
                             ("做一个零件", "NOT_APPLICABLE"), (self.text, "PASS")]:
            with self.subTest(status=status):
                report["acceptance"] = occ_acceptance.evaluate_step_acceptance(step, requirements_text=text)
                self.assertEqual(report["acceptance"]["status"], status)
                report_path.write_text(json.dumps(report), encoding="utf-8")
                issues = factory_release_pack._step_review_issues(step)
                self.assertEqual(bool(issues), status != "PASS")
                if status == "REVIEW_REQUIRED":
                    package = factory_release_pack.build_factory_release_package(
                        project_name="review", scan_dir=step.parent, project_root=self.root)
                    self.assertEqual(package["readiness_status"], "REVIEW_REQUIRED")
                    self.assertIn("倒角", str(package["missing_checklist"]))


if __name__ == "__main__":
    unittest.main()
