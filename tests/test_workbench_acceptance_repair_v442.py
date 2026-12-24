# -*- coding: utf-8 -*-
"""v4.4.2 tests: independent STEP geometric acceptance & deviation-driven AI repair loop (zero COM / zero network)."""

from __future__ import annotations

import json
import os
import site
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core import ai_protocol, occ_acceptance, occ_builder, part_intake  # noqa: E402


STEPPED_FLANGE_PROMPT = (
    "生成一个沿全局 Z 轴的同轴阶梯圆盘：底盘底面在 Z=0，外径112，厚13；"
    "上面接一个外径58、高17的圆台；轴线上直径26的通孔；"
    "底盘上在 X 轴和 Y 轴正负方向径向距离44处各打一个直径9的通孔。无需圆角或倒角。"
)

HOUSING_BLOCK_PROMPT = (
    "建一个长方体机座：X 从 0 到 140，Y 从 0 到 88，Z 从 0 到 24。"
    "从顶面切一个矩形盲腔，X 从 36 到 104，Y 从 24 到 64，深度 10。"
    "腔底中心 (70, 44) 打一个直径 18 的通孔穿到底面。"
    "顶面在 (22, 22) 打一个直径 10、深 12 的平底盲孔，在 (118, 66) 打一个直径 12、深 16 的平底盲孔。"
    "留底至少 8 毫米。无需圆角或倒角。"
)


def _wrong_y_flange_instruction() -> dict:
    """Deliberately rotated onto Y-axis (same volume as Z-axis flange, mimics Round-1 F2 bug)."""
    return {
        "version": "2.0",
        "unit": "mm",
        "name": "WrongYFlange",
        "features": [
            {
                "id": "F1",
                "op": "revolve",
                "plane": "front",
                "axis": "y",
                "angle": 360,
                "merge": False,
                "profile": {
                    "type": "path",
                    "start": [13, 0],
                    "segments": [
                        {"type": "line", "to": [56, 0]},
                        {"type": "line", "to": [56, 13]},
                        {"type": "line", "to": [29, 13]},
                        {"type": "line", "to": [29, 30]},
                        {"type": "line", "to": [13, 30]},
                        {"type": "line", "to": [13, 0]},
                    ],
                },
            },
            {
                "id": "H1",
                "op": "hole",
                "plane": "top",
                "start_offset": 13,
                "diameter": 9,
                "positions": [[44, 0], [-44, 0], [0, 44], [0, -44]],
                "through": True,
            },
        ],
    }


def _correct_z_flange_instruction() -> dict:
    return {
        "version": "2.0",
        "unit": "mm",
        "name": "CorrectZFlange",
        "features": [
            {
                "id": "F1",
                "op": "extrude",
                "plane": "front",
                "start_offset": 0,
                "depth": 13,
                "merge": False,
                "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 56},
            },
            {
                "id": "F2",
                "op": "extrude",
                "plane": "front",
                "start_offset": 13,
                "depth": 17,
                "merge": True,
                "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 29},
            },
            {
                "id": "H_CENTER",
                "op": "hole",
                "on": "F2.top",
                "diameter": 26,
                "positions": [[0, 0]],
                "through": True,
            },
            {
                "id": "H_FLANGE",
                "op": "hole",
                "on": "F1.top",
                "diameter": 9,
                "positions": [[44, 0], [-44, 0], [0, 44], [0, -44]],
                "through": True,
            },
        ],
    }


def _housing_block_instruction(h2_depth: float = 16.0, h2_through: bool = False) -> dict:
    h2_feat: dict = {
        "id": "H2",
        "op": "hole",
        "on": "BASE.top",
        "diameter": 12,
        "positions": [[118, 66]],
    }
    if h2_through:
        h2_feat["through"] = True
    else:
        h2_feat["through"] = False
        h2_feat["depth"] = h2_depth

    return {
        "version": "2.0",
        "unit": "mm",
        "name": "HousingBlock",
        "features": [
            {
                "id": "BASE",
                "op": "extrude",
                "plane": "front",
                "start_offset": 0,
                "depth": 24,
                "merge": False,
                "profile": {"type": "rect", "x": 0, "y": 0, "w": 140, "h": 88},
            },
            {
                "id": "POCKET",
                "op": "cut",
                "on": "BASE.top",
                "through": False,
                "depth": 10,
                "profile": {"type": "rect", "x": 36, "y": 24, "w": 68, "h": 40},
            },
            {
                "id": "H_CENTER",
                "op": "hole",
                "on": "BASE.top",
                "diameter": 18,
                "positions": [[70, 44]],
                "through": True,
            },
            {
                "id": "H1",
                "op": "hole",
                "on": "BASE.top",
                "diameter": 10,
                "positions": [[22, 22]],
                "through": False,
                "depth": 12,
            },
            h2_feat,
        ],
    }


class TestStepAcceptanceAndRepairV442(unittest.TestCase):
    def test_stepped_flange_axis_swap_caught_and_z_axis_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = occ_builder.build_part_occ(_wrong_y_flange_instruction(), out_dir=Path(tmp) / "bad")
            acc_bad = occ_acceptance.evaluate_step_acceptance(bad["step"], requirements_text=STEPPED_FLANGE_PROMPT)
            self.assertFalse(acc_bad["passed"])
            self.assertEqual(acc_bad["status"], "FAIL")
            codes = {f["code"] for f in acc_bad["failures"]}
            self.assertIn("AXIS_MISMATCH", codes)
            self.assertIn("BOUNDS_MISMATCH", codes)
            self.assertIn("BOSS_STEP_MISMATCH", codes)
            self.assertIn("HOLE_MISSING", codes)

            good = occ_builder.build_part_occ(_correct_z_flange_instruction(), out_dir=Path(tmp) / "good")
            acc_good = occ_acceptance.evaluate_step_acceptance(good["step"], requirements_text=STEPPED_FLANGE_PROMPT)
            self.assertTrue(acc_good["passed"], f"Unexpected failures: {acc_good['failures']}")
            self.assertEqual(acc_good["status"], "PASS")
            self.assertEqual(acc_good["measurement"]["dominant_axis"], "z")
            # Stepped flange outer shoulder MUST NOT trigger a fake pocket or thin pocket wall!
            self.assertEqual(acc_good["measurement"]["pockets"], [])
            # All 5 holes (1 center + 4 flange) must be detected as through holes with 7.5 mm radial wall on flange holes
            holes = acc_good["measurement"]["holes"]
            self.assertEqual(len(holes), 5)
            self.assertTrue(all(h["is_through"] for h in holes))
            flange_holes = [h for h in holes if abs(h["diameter_mm"] - 9.0) < 0.05]
            self.assertEqual(len(flange_holes), 4)
            for fh in flange_holes:
                self.assertAlmostEqual(fh["min_edge_wall_mm"], 7.5, places=2)

    def test_pocket_multi_depth_blind_holes_and_wall_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_build = occ_builder.build_part_occ(_housing_block_instruction(), out_dir=Path(tmp) / "ok")
            acc_ok = occ_acceptance.evaluate_step_acceptance(ok_build["step"], requirements_text=HOUSING_BLOCK_PROMPT)
            self.assertTrue(acc_ok["passed"], f"Unexpected failures: {acc_ok['failures']}")
            self.assertEqual(acc_ok["status"], "PASS")
            self.assertEqual(len(acc_ok["measurement"]["pockets"]), 1)
            p = acc_ok["measurement"]["pockets"][0]
            self.assertAlmostEqual(p["depth_mm"], 10.0, places=3)
            self.assertAlmostEqual(p["floor_thickness_mm"], 14.0, places=3)
            self.assertAlmostEqual(p["min_side_wall_mm"], 24.0, places=3)
            self.assertAlmostEqual(acc_ok["measurement"]["wall_summary"]["min_blind_floor_mm"], 8.0, places=3)

            # Enforce stricter min_floor_mm=10.0 -> must catch THIN_FLOOR (actual 8.0 mm)
            acc_thin_floor = occ_acceptance.evaluate_step_acceptance(
                ok_build["step"], requirements_text=HOUSING_BLOCK_PROMPT, min_floor_mm=10.0
            )
            self.assertFalse(acc_thin_floor["passed"])
            self.assertIn("THIN_FLOOR", {f["code"] for f in acc_thin_floor["failures"]})

            # Depth mismatch (+2 mm too deep)
            deep_build = occ_builder.build_part_occ(_housing_block_instruction(h2_depth=18.0), out_dir=Path(tmp) / "deep")
            acc_deep = occ_acceptance.evaluate_step_acceptance(deep_build["step"], requirements_text=HOUSING_BLOCK_PROMPT)
            self.assertFalse(acc_deep["passed"])
            deep_codes = {f["code"] for f in acc_deep["failures"]}
            self.assertIn("HOLE_DEPTH_MISMATCH", deep_codes)
            self.assertIn("THIN_FLOOR", deep_codes)

            # Blind hole pierced through -> must catch BLIND_HOLE_PIERCED
            pierced_build = occ_builder.build_part_occ(_housing_block_instruction(h2_through=True), out_dir=Path(tmp) / "pierced")
            acc_pierced = occ_acceptance.evaluate_step_acceptance(pierced_build["step"], requirements_text=HOUSING_BLOCK_PROMPT)
            self.assertFalse(acc_pierced["passed"])
            self.assertIn("BLIND_HOLE_PIERCED", {f["code"] for f in acc_pierced["failures"]})

            # Thin edge wall & thin hole-to-hole ligament
            tight_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "TightWallPlate",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 10, "merge": False,
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}},
                    {"id": "H", "op": "hole", "on": "B.top", "diameter": 10, "positions": [[6, 20], [17, 20]], "through": True},
                ],
            }
            tight_build = occ_builder.build_part_occ(tight_instr, out_dir=Path(tmp) / "tight")
            acc_tight = occ_acceptance.evaluate_step_acceptance(tight_build["step"], min_wall_mm=2.0)
            self.assertFalse(acc_tight["passed"])
            tight_codes = {f["code"] for f in acc_tight["failures"]}
            # Edge wall = 6 - 5 = 1.0 mm (< 2.0), hole ligament = 11 - 10 = 1.0 mm (< 2.0)
            self.assertIn("THIN_EDGE_WALL", tight_codes)
            self.assertIn("THIN_HOLE_LIGAMENT", tight_codes)

    def test_occ_builder_hard_gate_never_accepts_failed_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = occ_builder.build_part_occ(
                _wrong_y_flange_instruction(),
                out_dir=Path(tmp) / "bad_gate",
                requirements_text=STEPPED_FLANGE_PROMPT,
            )
            self.assertTrue(bad["ok"])
            self.assertFalse(bad["accepted"])
            self.assertIsInstance(bad["acceptance"], dict)
            self.assertFalse(bad["acceptance"]["passed"])
            self.assertTrue(any("AXIS_MISMATCH" in w for w in bad["warnings"]))

            good = occ_builder.build_part_occ(
                _correct_z_flange_instruction(),
                out_dir=Path(tmp) / "good_gate",
                requirements_text=STEPPED_FLANGE_PROMPT,
            )
            self.assertTrue(good["ok"])
            self.assertTrue(good["accepted"])
            self.assertTrue(good["acceptance"]["passed"])

    def test_ai_protocol_closed_loop_repair_preserves_history_and_passes(self):
        received_feedback: list[tuple[str, dict]] = []

        def fake_ai_repair(cur_instr, feedback_text, diag_detail, round_idx):
            received_feedback.append((feedback_text, diag_detail))
            self.assertEqual(round_idx, 1)
            self.assertIn("AXIS_MISMATCH", feedback_text)
            self.assertEqual(diag_detail["stage"], "step_acceptance")
            return _correct_z_flange_instruction()

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"AIMR_DATA_DIR": tmp}):
                res = ai_protocol.build_and_verify_with_repair(
                    _wrong_y_flange_instruction(),
                    requirements_text=STEPPED_FLANGE_PROMPT,
                    repair_fn=fake_ai_repair,
                    max_repair_rounds=2,
                )

        self.assertEqual(len(received_feedback), 1)
        self.assertTrue(res["ok"])
        self.assertTrue(res["accepted"])
        self.assertTrue(res["repaired"])
        self.assertEqual(res["repair_rounds"], 1)
        # Original failed attempt MUST be preserved intact alongside post-repair verified output
        self.assertFalse(res["initial_attempt"]["accepted"])
        self.assertFalse(res["initial_attempt"]["acceptance"]["passed"])
        self.assertNotEqual(res["initial_attempt"]["step_sha256"], res["step_sha256"])
        self.assertEqual(len(res["repair_history"]), 1)
        self.assertTrue(res["repair_history"][0]["improved"])
        self.assertTrue(res["repair_history"][0]["adopted"])
        self.assertEqual(res["original_requirements"]["requirements_text"], STEPPED_FLANGE_PROMPT)

    def test_ai_protocol_stubborn_model_bounded_and_rejected(self):
        calls = 0

        def stubborn_repair(cur_instr, feedback_text, diag_detail, round_idx):
            nonlocal calls
            calls += 1
            # Keeps returning wrong blind hole depth (18 mm instead of 16 mm)
            return _housing_block_instruction(h2_depth=18.0)

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"AIMR_DATA_DIR": tmp}):
                res = ai_protocol.build_and_verify_with_repair(
                    _housing_block_instruction(h2_depth=18.0),
                    requirements_text=HOUSING_BLOCK_PROMPT,
                    repair_fn=stubborn_repair,
                    max_repair_rounds=5,  # Must still be hard-capped at 2!
                )

        self.assertEqual(calls, 2)
        self.assertEqual(res["repair_rounds"], 2)
        self.assertFalse(res["accepted"])
        self.assertFalse(res["repaired"])
        self.assertFalse(res["acceptance"]["passed"])

    def test_web_rest_endpoints_occ_accept_and_build_verify(self):
        from fastapi.testclient import TestClient
        import run_web

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"AIMR_DATA_DIR": tmp, "AIMR_OFFLINE": "1"}):
                with TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50011)) as client:
                    # 1. /api/workbench/occ-build with requirements_text catches axis mismatch
                    r_bad = client.post("/api/workbench/occ-build", json={
                        "instruction": _wrong_y_flange_instruction(),
                        "requirements_text": STEPPED_FLANGE_PROMPT,
                    })
                    self.assertEqual(r_bad.status_code, 200)
                    d_bad = r_bad.json()
                    self.assertFalse(d_bad["accepted"])
                    self.assertFalse(d_bad["acceptance"]["passed"])

                    # 2. /api/workbench/occ-accept re-inspects by build_id and emits AI feedback
                    r_acc = client.post("/api/workbench/occ-accept", json={
                        "build_id": d_bad["build_id"],
                        "requirements_text": STEPPED_FLANGE_PROMPT,
                    })
                    self.assertEqual(r_acc.status_code, 200)
                    d_acc = r_acc.json()
                    self.assertFalse(d_acc["passed"])
                    self.assertIn("AXIS_MISMATCH", d_acc["ai_feedback"])

                    # 3. /api/workbench/occ-build-verify runs mocked AI deviation-driven repair loop
                    with patch.object(
                        part_intake,
                        "complete_text_json",
                        return_value=_correct_z_flange_instruction(),
                    ) as mock_llm:
                        r_fix = client.post(
                            "/api/workbench/occ-build-verify",
                            json={
                                "instruction": _wrong_y_flange_instruction(),
                                "requirements_text": STEPPED_FLANGE_PROMPT,
                                "auto_repair": True,
                                "max_repair_rounds": 2,
                                "provider": "deepseek",
                                "model": "deepseek-chat",
                            },
                            headers={
                                "Authorization": "Bearer sk-mock-test-key",
                                "X-AIMR-AI-Settings": "1",
                            },
                        )
                    self.assertEqual(r_fix.status_code, 200, r_fix.text)
                    d_fix = r_fix.json()
                    self.assertEqual(mock_llm.call_count, 1)
                    self.assertTrue(d_fix["accepted"])
                    self.assertTrue(d_fix["repaired"])
                    self.assertFalse(d_fix["initial_attempt"]["accepted"])
                    self.assertEqual(d_fix["repair_rounds"], 1)

                    # 4. Home page HTML & static JS wire the v4.4.2 acceptance + repair UI controls
                    home = client.get("/")
                    self.assertEqual(home.status_code, 200)
                    for token in (
                        'id="occAutoVerifyCheck"',
                        'id="occAutoRepairCheck"',
                        'id="occAcceptanceCard"',
                        'id="occRepairByDeviationBtn"',
                        'id="occReverifyBtn"',
                        '/workbench-static/occ-acceptance.js',
                    ):
                        self.assertIn(token, home.text)
                    js_resp = client.get("/workbench-static/occ-acceptance.js")
                    self.assertEqual(js_resp.status_code, 200)
                    self.assertIn("summarizeAcceptance", js_resp.text)


if __name__ == "__main__":
    unittest.main()
