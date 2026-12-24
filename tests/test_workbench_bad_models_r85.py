"""R8.5 Negative / Adversarial CAD Bad-Model Regression Suite (zero COM / zero network).

Builds real defective OpenCASCADE STEP models from the frozen fixture `tests/fixtures/bad_models_r85.json`
and asserts 100% rejection (0% false-green pass rate), plus positive controls (0% false-reject rate)
and instruction-vs-STEP feature-completeness mismatch rejection.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core import occ_acceptance, occ_builder  # noqa: E402

FIXTURE_PATH = ROOT / "tests" / "fixtures" / "bad_models_r85.json"


class TestR85BadModelsCorpus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    def test_all_30_frozen_bad_models_are_rejected_with_zero_false_passes(self):
        cases = self.corpus["cases"]
        self.assertGreaterEqual(len(cases), 30)
        false_passes = []
        with tempfile.TemporaryDirectory(prefix="aimr_r85_bad_") as td:
            td_p = Path(td)
            for case in cases:
                cid = case["id"]
                with self.subTest(case=cid):
                    if case.get("reject_stage") == "l1_compile":
                        with self.assertRaises(ValueError) as ctx:
                            occ_builder.build_part_occ(
                                case["instruction"],
                                out_dir=td_p / cid,
                                project_root=td_p,
                            )
                        self.assertIn("编译失败", str(ctx.exception))
                        continue
                    build_res = occ_builder.build_part_occ(
                        case["instruction"],
                        out_dir=td_p / cid,
                        project_root=td_p,
                    )
                    self.assertTrue(build_res["ok"], f"{cid} should export STEP to test acceptance")
                    acc = occ_acceptance.evaluate_step_acceptance(
                        build_res["step"],
                        requirements_text=case.get("requirements_text"),
                        requirements=case.get("geometry_requirements"),
                        instruction=case["instruction"],
                        build_warnings=build_res.get("warnings"),
                    )
                    if acc["passed"]:
                        false_passes.append(cid)
                    self.assertFalse(acc["passed"], f"{cid} MUST NOT pass acceptance: {acc}")
                    self.assertEqual(acc["status"], "FAIL")
                    got_codes = {f["code"] for f in acc["failures"]}
                    expected = set(case["expected_reject_codes"])
                    self.assertTrue(
                        bool(got_codes & expected),
                        f"{cid}: expected one of {expected}, got {got_codes} (failures={acc['failures']})",
                    )
        self.assertEqual(false_passes, [], f"Zero false passes allowed, got: {false_passes}")

    def test_feature_completeness_catches_silently_dropped_hole_and_skipped_warning(self):
        # Build a plate with only 2 real holes, then validate against an instruction claiming 4 holes
        # (simulating a broken pattern / air-cut feature) AND a skipped-feature warning.
        instr_2holes = {
            "version": "2.0",
            "unit": "mm",
            "name": "ActualTwoHoles",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 10},
                {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[12, 11], [108, 11]], "diameter": 8, "through": True},
            ],
        }
        instr_claimed_4holes = {
            "version": "2.0",
            "unit": "mm",
            "name": "ClaimedFourHoles",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 10},
                {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[12, 11], [108, 11], [12, 59], [108, 59]], "diameter": 8, "through": True},
            ],
        }
        with tempfile.TemporaryDirectory(prefix="aimr_r85_comp_") as td:
            td_p = Path(td)
            br = occ_builder.build_part_occ(instr_2holes, out_dir=td_p / "b", project_root=td_p)
            acc = occ_acceptance.evaluate_step_acceptance(
                br["step"],
                instruction=instr_claimed_4holes,
                build_warnings=["特征 P1 已跳过：阵列目标未生效"],
            )
            self.assertFalse(acc["passed"])
            codes = {f["code"] for f in acc["failures"]}
            self.assertIn("FEATURE_COMPLETENESS_MISMATCH", codes)
            self.assertIn("FEATURE_SKIPPED", codes)

    def test_positive_controls_pass_cleanly_with_zero_false_rejections(self):
        # Verify valid 4-corner rect_grid + valid 1D linear_array + valid counterbore ALL pass!
        good_plate = {
            "version": "2.0",
            "unit": "mm",
            "name": "GoodPlateGrid",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 10},
                {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[12, 11], [108, 11], [12, 59], [108, 59]], "diameter": 8, "through": True},
            ],
        }
        good_linear = {
            "version": "2.0",
            "unit": "mm",
            "name": "GoodLinearStrip",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 30}, "depth": 10},
                {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[20, 15], [45, 15], [70, 15], [95, 15]], "diameter": 6, "through": True},
            ],
        }
        good_cb = {
            "version": "2.0",
            "unit": "mm",
            "name": "GoodCounterbore",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 16},
                {"id": "H1", "op": "hole", "on": "BASE.top", "type": "counterbore", "positions": [[25, 30], [75, 30]], "diameter": 8, "cb_diameter": 14, "cb_depth": 6, "through": True},
            ],
        }
        good_linear_centered = {
            "version": "2.0",
            "unit": "mm",
            "name": "GoodLinearStartCenterline",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 130, "h": 36}, "depth": 14},
                {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[25, 18], [50, 18], [75, 18], [100, 18]], "diameter": 6, "depth": 8, "through": False},
            ],
        }
        good_plate_center_bore = {
            "version": "2.0",
            "unit": "mm",
            "name": "GoodPlateCenterBore",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 12},
                {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[60, 35]], "diameter": 20, "through": True},
            ],
        }
        good_top_pocket = {
            "version": "2.0",
            "unit": "mm",
            "name": "GoodTopPocket",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 20},
                {"id": "PK1", "op": "cut", "on": "BASE.top", "profile": {"type": "rect", "x": 25, "y": 15, "w": 70, "h": 40}, "depth": 6, "through": False},
            ],
        }
        good_right_side_blind = {
            "version": "2.0",
            "unit": "mm",
            "name": "GoodRightSideBlind",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 50}, "depth": 30},
                {"id": "HR", "op": "cut", "plane": "right", "start_offset": 80, "reverse": False, "from_plane": True, "profile": {"type": "circle", "cx": 25, "cy": 15, "r": 4}, "depth": 15, "through": False},
            ],
        }
        good_bottom_blind = {
            "version": "2.0",
            "unit": "mm",
            "name": "GoodBottomBlind",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 20},
                {"id": "HB", "op": "cut", "plane": "front", "start_offset": 0, "reverse": True, "from_plane": True, "profile": {"type": "circle", "cx": 50, "cy": 30, "r": 5}, "depth": 8, "through": False},
            ],
        }
        good_requested_fillet = {
            "version": "2.0",
            "unit": "mm",
            "name": "GoodRequestedFillet",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 10},
                {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[12, 11], [108, 11], [12, 59], [108, 59]], "diameter": 8, "through": True},
                {"id": "R1", "op": "fillet", "target": "BASE.vertical_corners", "radius": 2},
            ],
        }
        with tempfile.TemporaryDirectory(prefix="aimr_r85_good_") as td:
            td_p = Path(td)
            for name, instr, req_txt, exp_statuses in (
                ("grid", good_plate, "矩形安装板 X 从 0 到 120，Y 从 0 到 70，Z 从 0 到 10；四角有 4 个 Ø8 通孔，横向孔距 96，纵向孔距 48（居中对称布置）。", ("PASS",)),
                ("linear", good_linear, "矩形条板 X 从 0 到 120，Y 从 0 到 30，Z 从 0 到 10；沿 X 方向阵列 4 个 Ø6 通孔，间距 25。", ("PASS",)),
                ("linear_start_cl", good_linear_centered, "矩形导轨压板 X 从 0 到 130，Y 从 0 到 36，Z 从 0 到 14；从顶面沿 X 方向在 Y=18 中心线上线性阵列 4 个 Ø6 盲孔深 8（X 起始 25，间距 25），留底至少 5。", ("PASS",)),
                ("cb", good_cb, "矩形板 X 从 0 到 100，Y 从 0 到 60，Z 从 0 到 16；从顶面在 (25, 30) 和 (75, 30) 打沉头孔沉头 Ø14 深 6 配通孔 Ø8。", ("PASS",)),
                ("plate_center", good_plate_center_bore, "矩形过渡板 X 从 0 到 120，Y 从 0 到 70，Z 从 0 到 12；中心通孔直径 20。", ("PASS",)),
                ("top_pocket", good_top_pocket, "矩形腔体底板 X 从 0 到 120，Y 从 0 到 70，Z 从 0 到 20；从顶面切一个矩形盲腔，X 从 25 到 95，Y 从 15 到 55，深度 6。", ("PASS",)),
                ("right_side_blind", good_right_side_blind, "长方体支座 X 从 0 到 80，Y 从 0 到 50，Z 从 0 到 30；从右侧面在 (25, 15) 打一个 Ø8 盲孔深 15。", ("PASS",)),
                ("bottom_blind", good_bottom_blind, "矩形底板 X 从 0 到 100，Y 从 0 到 60，Z 从 0 到 20；从底面在 (50, 30) 打一个 Ø10 盲孔深 8。", ("PASS",)),
                ("requested_fillet", good_requested_fillet, "矩形安装板 X 从 0 到 120，Y 从 0 到 70，Z 从 0 到 10；四角有 4 个 Ø8 通孔，横向孔距 96，纵向孔距 48（居中对称布置）；四周外角加 R2 圆角。", ("PASS", "PASS_WITH_REVIEW")),
            ):
                with self.subTest(control=name):
                    br = occ_builder.build_part_occ(instr, out_dir=td_p / name, project_root=td_p)
                    acc = occ_acceptance.evaluate_step_acceptance(
                        br["step"], requirements_text=req_txt, instruction=instr, build_warnings=br.get("warnings"),
                    )
                    self.assertTrue(acc["passed"], f"{name} unexpectedly failed: {acc['failures']}")
                    self.assertIn(acc["status"], exp_statuses)
                    self.assertTrue(acc["feature_completeness"]["ok"])


if __name__ == "__main__":
    unittest.main()
