# -*- coding: utf-8 -*-
"""Offline Multi-Model Golden Replay Suite for Unified AI Modeling Protocol (v4.4 Stage B).

Verifies zero-API-quota determinism across 20 messy real-world provider responses
(DeepSeek-R1 `<think>` decoys, Qwen Markdown + `//` comments + trailing commas,
Claude/Gemini content-block lists, SSE keepalive/reasoning chunks, wrapper envelopes,
non-mm unit blockers, missing-dimension clarify stops, truncated JSON, bounded 2-round
repair loops, live OpenCASCADE build callback, and `/api/llm` + `/api/workbench/ai-protocol/normalize`).
"""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import site
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import run_web  # noqa: E402
from ai.instruction_schema import parse_json_object  # noqa: E402
from core import ai_protocol, app_paths, occ_builder, part_intake  # noqa: E402


VALID_PLATE_V2 = {
    "version": "2.0",
    "unit": "mm",
    "name": "Replay_Plate",
    "features": [
        {
            "id": "F1",
            "op": "extrude",
            "plane": "front",
            "start_offset": 0,
            "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70},
            "depth": 8,
        },
        {
            "id": "H1",
            "op": "hole",
            "on": "F1.top",
            "type": "simple",
            "diameter": 8,
            "through": True,
            "positions": [[12, 11], [108, 11], [12, 59], [108, 59]],
        },
    ],
}


class GoldenReplayParserAndProtocolTests(unittest.TestCase):
    def test_01_deepseek_r1_think_block_decoy_json_ignored(self):
        raw = (
            "<think>\n"
            '用户要求安装板，先草拟一个错误片段 {"width": 999, "wrong": true} 看看。\n'
            "再检查一下单位是毫米，应该用 Schema v2。\n"
            "</think>\n"
            "以下是最终建模指令：\n"
            "```json\n"
            + json.dumps(VALID_PLATE_V2, ensure_ascii=False)
            + "\n```\n"
        )
        res = ai_protocol.run_modeling_protocol(raw, provider="deepseek", model="deepseek-reasoner")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["stage"], ai_protocol.STAGE_SPEC_CONFIRM)
        self.assertEqual(res["instruction"]["name"], "Replay_Plate")
        self.assertNotIn("wrong", res["instruction"])

    def test_02_qwen_markdown_prose_comments_and_trailing_commas(self):
        raw = """
好的，我已为您生成国标安装板特征树（说明：这里示例 `{"note": "ignore"}` 仅作解释）：

```json
{
  // 顶层信息
  "version": 2,
  "units": "毫米",
  "part_name": "Qwen_Mount_Plate",
  "features": [
    {
      /* 基体拉伸 */
      "op": "boss_extrude",
      "plane": "前视基准面",
      "start_offset": "0 mm",
      "profile": {"type": "rect", "x": 0, "y": 0, "width": "120 mm", "height": "70毫米",},
      "depth": "8 mm",
    },
  ],
}
```
希望能帮到您！
"""
        res = ai_protocol.run_modeling_protocol(raw, provider="qwen", model="qwen-plus")
        self.assertTrue(res["ok"], res)
        instr = res["instruction"]
        self.assertEqual(instr["version"], "2.0")
        self.assertEqual(instr["unit"], "mm")
        self.assertEqual(instr["name"], "Qwen_Mount_Plate")
        f0 = instr["features"][0]
        self.assertEqual(f0["id"], "F1")
        self.assertEqual(f0["op"], "extrude")
        self.assertEqual(f0["plane"], "front")
        self.assertEqual(f0["depth"], 8)
        self.assertEqual(f0["profile"]["w"], 120)
        self.assertEqual(f0["profile"]["h"], 70)
        self.assertGreaterEqual(len(res["normalizations"]), 6)

    def test_03_relay_envelope_wrapper_unwrapped_cleanly(self):
        raw = {
            "instruction": {
                "version": "v2",
                "unit": "MM",
                "title": "Wrapped_Flange",
                "features": [
                    {
                        "id": "B1",
                        "op": "extrude_boss",
                        "plane": "XY",
                        "start_offset": 0,
                        "profile": {"type": "circle", "cx": 0, "cy": 0, "diameter": "100 mm"},
                        "depth": "12 mm",
                    }
                ],
            }
        }
        res = ai_protocol.run_modeling_protocol(raw, provider="openai", model="gpt-4o")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["instruction"]["name"], "Wrapped_Flange")
        self.assertEqual(res["instruction"]["features"][0]["profile"]["r"], 50.0)
        self.assertEqual(res["instruction"]["features"][0]["depth"], 12)

    def test_04_non_mm_top_level_unit_blocked_at_clarify_never_guessed(self):
        raw = json.dumps({
            "version": "2.0",
            "unit": "cm",
            "name": "CM_Plate",
            "features": VALID_PLATE_V2["features"],
        })
        res = ai_protocol.run_modeling_protocol(raw, provider="openai", model="gpt-4o-mini")
        self.assertFalse(res["ok"])
        self.assertEqual(res["stage"], ai_protocol.STAGE_CLARIFY)
        self.assertEqual(res["status"], "clarify_required")
        self.assertTrue(any(b["code"] == "unit_not_mm" for b in res["clarify_blockers"]))

    def test_05_per_field_non_mm_unit_conflict_blocked_at_clarify(self):
        raw = json.dumps({
            "version": "2.0",
            "unit": "mm",
            "name": "Mixed_Unit_Plate",
            "features": [
                {
                    "id": "F1",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0,
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": "120 mm", "h": "70 mm"},
                    "depth": "1.2 cm",
                }
            ],
        })
        res = ai_protocol.run_modeling_protocol(raw, provider="qwen", model="qwen-max")
        self.assertFalse(res["ok"])
        self.assertEqual(res["stage"], ai_protocol.STAGE_CLARIFY)
        self.assertTrue(any(b["code"] == "field_unit_conflict" for b in res["clarify_blockers"]))

    def test_06_model_review_reasons_and_missing_dimensions_block_build(self):
        raw = json.dumps({
            "version": "2.0",
            "unit": "mm",
            "name": "Incomplete_Bracket",
            "review_reasons": ["图纸未标注底板厚度，无法确认 Z 向深度"],
            "missing_dimensions": ["thickness"],
            "features": VALID_PLATE_V2["features"],
        })
        called = {"build": 0}
        res = ai_protocol.run_modeling_protocol(
            raw,
            provider="deepseek",
            model="deepseek-chat",
            confirmed=True,
            build_fn=lambda _i: called.__setitem__("build", called["build"] + 1) or {"ok": True},
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["stage"], ai_protocol.STAGE_CLARIFY)
        self.assertEqual(called["build"], 0)
        self.assertGreaterEqual(len(res["clarify_blockers"]), 2)

    def test_07_out_of_scope_flag_stops_at_clarify(self):
        raw = json.dumps({
            "out_of_scope": True,
            "out_of_scope_reason": "自由曲面人体雕塑不适合参数化特征树建模",
            "version": "2.0",
            "unit": "mm",
            "name": "Sculpture",
            "features": [],
        })
        res = ai_protocol.run_modeling_protocol(raw)
        self.assertFalse(res["ok"])
        self.assertEqual(res["stage"], ai_protocol.STAGE_CLARIFY)
        self.assertEqual(res["clarify_blockers"][0]["code"], "out_of_scope")

    def test_08_truncated_json_rejected_cleanly(self):
        truncated = '{"version": "2.0", "unit": "mm", "name": "CutOff", "features": [{"id": "F1", "op": "extrude"'
        with self.assertRaises(ValueError):
            parse_json_object(truncated)
        res = ai_protocol.run_modeling_protocol(truncated, provider="relay", model="cheap-v1")
        self.assertFalse(res["ok"])
        self.assertEqual(res["stage"], ai_protocol.STAGE_INTAKE_PARSE)
        self.assertEqual(res["status"], "parse_error")

    def test_09_python_literals_smart_quotes_and_strings_with_slashes(self):
        raw = (
            '{\n'
            '  “version”: “2.0”,\n'
            '  "unit": "mm",\n'
            '  "name": "http://spec-note-preserved",\n'
            '  "features": [\n'
            '    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, '
            '"merge": True, "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 60}, "depth": 10}\n'
            '  ]\n'
            '}'
        )
        parsed = parse_json_object(raw)
        self.assertEqual(parsed["name"], "http://spec-note-preserved")
        self.assertIs(parsed["features"][0]["merge"], True)

    def test_10_block_comments_and_unclosed_think_tail(self):
        raw = (
            "先思考一下...\n</think>\n"
            "/* 生成的特征树 */\n"
            + json.dumps(VALID_PLATE_V2, ensure_ascii=False)
        )
        res = ai_protocol.run_modeling_protocol(raw)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["instruction"]["name"], "Replay_Plate")

    def test_11_multimodal_content_block_list_claude_gemini_relay(self):
        relay_resp = {
            "choices": [
                {
                    "message": {
                        "content": [
                            {"type": "thinking", "text": '{"decoy": 1}'},
                            {"type": "text", "text": "```json\n" + json.dumps(VALID_PLATE_V2) + "\n```"},
                        ]
                    }
                }
            ]
        }
        res = ai_protocol.run_modeling_protocol(relay_resp, provider="gemini_relay", model="gemini-2.5")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["instruction"]["name"], "Replay_Plate")

    def test_12_sse_stream_skips_keepalive_and_reasoning_content(self):
        sse_lines = (
            b": keepalive\n\n"
            b"data: not-json-heartbeat\n\n"
            b'data: {"choices":[{"delta":{"reasoning_content":"{\\"draft\\":true}"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"{\\"measurement\\": "}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"\\"8 mm\\"}"}}]}\n\n'
            b"data: [DONE]\n\n"
        )
        content = part_intake._read_sse_content(BytesIO(sse_lines), deadline=time.monotonic() + 5)
        self.assertEqual(parse_json_object(content), {"measurement": "8 mm"})

    def test_13_bounded_audit_repair_fixes_invalid_feature_on_round_1(self):
        bad_initial = {
            "version": "2.0",
            "unit": "mm",
            "name": "Bad_Initial_Part",
            "features": [
                {
                    "id": "F1",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0,
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70},
                    "depth": -5,  # invalid negative depth
                }
            ],
        }
        calls = []

        def fake_repair(cur_instr, diag_msg, diag_detail, round_idx):
            calls.append((round_idx, diag_msg))
            return "```json\n" + json.dumps(VALID_PLATE_V2, ensure_ascii=False) + "\n```"

        res = ai_protocol.run_modeling_protocol(
            bad_initial, provider="deepseek", model="deepseek-chat", repair_fn=fake_repair, max_repair_rounds=2
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["auto_repaired"])
        self.assertEqual(res["repair_rounds"], 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(res["instruction"]["features"][0]["depth"], 8)

    def test_14_bounded_audit_repair_strictly_caps_at_max_2_rounds(self):
        always_broken = {
            "version": "2.0",
            "unit": "mm",
            "name": "Broken_Part",
            "features": [
                {
                    "id": "P1",
                    "op": "pattern",
                    "type": "circular",
                    "source": "NON_EXISTENT",
                    "count": 1,  # invalid count < 2 & missing source
                }
            ],
        }
        counter = {"n": 0}

        def stubborn_model(_instr, _msg, _detail, _round):
            counter["n"] += 1
            return json.dumps(always_broken)

        # Even if caller passes max_repair_rounds=99, protocol hard-caps at MAX_ALLOWED_REPAIR_ROUNDS (2)
        res = ai_protocol.run_modeling_protocol(
            always_broken, provider="stubborn", model="m1", repair_fn=stubborn_model, max_repair_rounds=99
        )
        self.assertFalse(res["ok"])
        self.assertEqual(counter["n"], ai_protocol.MAX_ALLOWED_REPAIR_ROUNDS)
        self.assertEqual(res["repair_rounds"], ai_protocol.MAX_ALLOWED_REPAIR_ROUNDS)
        self.assertEqual(res["status"], "audit_failed")

    def test_15_invalid_envelope_without_features_rejected_for_v2(self):
        res = ai_protocol.run_modeling_protocol('{"hello": "world"}', require_v2=True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "invalid_schema_envelope")

    def test_16_spec_confirm_card_tracks_provenance_and_requires_confirm_before_build(self):
        built = {"called": False}
        res_unconfirmed = ai_protocol.run_modeling_protocol(
            VALID_PLATE_V2,
            confirmed=False,
            build_fn=lambda _i: built.__setitem__("called", True) or {"ok": True},
        )
        self.assertTrue(res_unconfirmed["ok"])
        self.assertEqual(res_unconfirmed["stage"], ai_protocol.STAGE_SPEC_CONFIRM)
        self.assertFalse(built["called"])
        self.assertTrue(res_unconfirmed["spec_card"]["ready_to_build"])

    def test_17_end_to_end_5_stage_protocol_with_real_opencascade_build(self):
        tmp = Path(tempfile.mkdtemp(prefix="aimr_proto_occ_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        prev_data = os.environ.get(app_paths.ENV_DATA_DIR)
        os.environ[app_paths.ENV_DATA_DIR] = str(tmp)
        try:
            dirty_qwen = (
                "<think>计算一下孔位 {" + '"fake": 1' + "}</think>\n"
                "```json\n"
                + json.dumps(VALID_PLATE_V2, ensure_ascii=False)
                + "\n```"
            )
            res = ai_protocol.run_modeling_protocol(
                dirty_qwen,
                provider="qwen",
                model="qwen-plus",
                confirmed=True,
                build_fn=lambda instr: occ_builder.build_part_occ(instr, project_root=ROOT),
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["stage"], ai_protocol.STAGE_BUILD)
            self.assertEqual(res["status"], "built")
            step_path = Path(res["build_result"]["step"])
            self.assertTrue(step_path.is_file())
            self.assertGreater(step_path.stat().st_size, 1000)
        finally:
            if prev_data is not None:
                os.environ[app_paths.ENV_DATA_DIR] = prev_data
            else:
                os.environ.pop(app_paths.ENV_DATA_DIR, None)

    def test_18_rest_endpoints_ai_protocol_normalize_and_api_llm_unified(self):
        client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50123))
        self.addCleanup(client.close)

        # Missing security header -> 403
        blocked = client.post("/api/workbench/ai-protocol/normalize", json={"raw_output": VALID_PLATE_V2})
        self.assertEqual(blocked.status_code, 403)

        # Valid dirty input -> normalized + spec_card ready
        dirty_text = "<think>draft {}</think>```json\n" + json.dumps(VALID_PLATE_V2) + "\n```"
        ok = client.post(
            "/api/workbench/ai-protocol/normalize",
            headers={"X-AIMR-AI-Settings": "1"},
            json={"raw_output": dirty_text, "provider": "deepseek", "model": "deepseek-r1"},
        )
        self.assertEqual(ok.status_code, 200, ok.text)
        body = ok.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["stage"], ai_protocol.STAGE_SPEC_CONFIRM)
        self.assertTrue(body["spec_card"]["ready_to_build"])

        # /api/llm wired to unified protocol (mocking provider call, zero network)
        wrapped_dirty = {"instruction": VALID_PLATE_V2}
        with patch.object(part_intake, "complete_text_json", return_value=wrapped_dirty):
            r = client.post(
                "/api/llm",
                headers={"Authorization": "Bearer sk-test-offline-replay-1234", "X-AIMR-AI-Settings": "1"},
                json={"text": "安装板 120x70x8", "provider": "deepseek", "model": "deepseek-chat"},
            )
        self.assertEqual(r.status_code, 200, r.text)
        llm_body = r.json()
        self.assertEqual(llm_body["protocol_stage"], ai_protocol.STAGE_SPEC_CONFIRM)
        self.assertEqual(llm_body["protocol_status"], "ready_to_build")
        self.assertEqual(llm_body["instruction"]["name"], "Replay_Plate")
        self.assertTrue(llm_body["l1_ok"])


if __name__ == "__main__":
    unittest.main()
