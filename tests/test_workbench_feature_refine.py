"""Offline HTTP and provider routing coverage for AI feature-tree refinement."""

from copy import deepcopy
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import run_web
from core import llm_client, part_intake
from core.workbench_ai_settings import Profile
from fastapi.testclient import TestClient


BASE = {
    "version": "2.0", "unit": "mm", "name": "台阶板",
    "features": [
        {"id": "F1", "op": "extrude", "plane": "front", "depth": 8,
         "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}},
        {"id": "H1", "op": "hole", "on": "F1.top", "spec": "M6",
         "positions": [[12, 10]], "through": True},
    ],
    "extra": {"source": "人工核对"},
}
MARKER = {"X-AIMR-AI-Settings": "1"}
MESSAGE = "把主特征厚度改为 15 mm，保留安装孔。"
SCHEMA_URL = "/api/workbench/feature-tree/validate"


class FeatureRefineTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)
        self.profile = Profile("discovery", "fixture-model", "test-secret")
        self.edited = deepcopy(BASE)
        self.edited["features"][0]["depth"] = 15

    def test_saved_route_uses_full_base_and_returns_unchanged_contract(self):
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
            patch.object(part_intake, "complete_text_json", return_value=self.edited) as complete,
            patch.object(llm_client, "refine_instruction") as legacy,
        ):
            result = self.client.post("/api/llm", headers=MARKER, json={
                "mode": "refine", "text": MESSAGE, "base_instruction": BASE,
            })
            provider, model, token, system, message = complete.call_args.args
            self.assertEqual((provider, model, token), ("discovery", "fixture-model", self.profile.authorization))
            self.assertEqual(system, llm_client.REFINE_PROMPT_V2)
            self.assertEqual(json.loads(message), {"request": MESSAGE, "base_instruction": BASE})
            legacy.assert_not_called()
        self.assertEqual(result.status_code, 200, result.text)
        data = result.json()
        self.assertTrue({"instruction", "compliance_ok", "compliance_text"}.issubset(set(data)))
        self.assertIn("fixes_applied", data)
        self.assertIn("l1_ok", data)
        self.assertTrue(data["compliance_ok"], data)
        self.assertEqual(data["instruction"], self.edited)
        self.assertNotIn(self.profile.key, result.text)

    def test_implicit_refine_prefers_saved_profile_without_marker(self):
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile) as load,
            patch.object(part_intake, "complete_text_json", return_value=self.edited) as complete,
        ):
            result = self.client.post("/api/llm", json={"text": MESSAGE, "base_instruction": BASE})
            self.assertEqual(result.status_code, 200, result.text)
            load.assert_called_once()
            self.assertEqual(complete.call_args.args[3], llm_client.REFINE_PROMPT_V2)

    def test_legacy_refine_and_explicit_generate_dispatch_to_different_helpers(self):
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=None) as load,
            patch.object(llm_client, "refine_instruction", return_value=self.edited) as refine,
            patch.object(llm_client, "text_to_instruction", return_value=BASE) as generate,
        ):
            result = self.client.post("/api/llm", json={"text": MESSAGE, "base_instruction": BASE})
            self.assertEqual(result.status_code, 200, result.text)
            load.assert_called_once()
            refine.assert_called_once_with(MESSAGE, BASE)
            fallback = self.client.post("/api/llm", json={
                "mode": "generate", "text": "新零件", "base_instruction": {"bad": True},
            })
            self.assertEqual(fallback.status_code, 200, fallback.text)
            generate.assert_called_once_with("新零件")

    def test_invalid_bases_return_chinese_400_before_provider_lookup(self):
        forward = dict(BASE, features=BASE["features"][::-1])
        duplicate = dict(BASE, features=[*BASE["features"], BASE["features"][0]])
        early_fillet = dict(BASE, features=[
            {"op": "fillet", "id": "R1", "target": "F1.vertical_corners", "radius": 1}, *BASE["features"],
        ])
        for base in (None, [], "bad", {"version": "1.0"}, dict(BASE, unit="inch"),
                     dict(BASE, features=[]), forward, duplicate, early_fillet, dict(BASE, features=[{"op": "sphere"}])):
            with (
                self.subTest(base=base),
                patch.object(run_web._AI_SETTINGS, "load") as load,
                patch.object(llm_client, "refine_instruction") as refine,
            ):
                response = self.client.post("/api/llm", headers=MARKER, json={
                    "text": MESSAGE, "mode": "refine", "base_instruction": base,
                })
                self.assertEqual(response.status_code, 400, response.text)
                self.assertIn("特征树", response.json()["detail"])
                load.assert_not_called()
                refine.assert_not_called()
        for payload in ({"text": MESSAGE, "mode": "refine"}, {"text": MESSAGE, "base_instruction": None}):
            self.assertEqual(self.client.post("/api/llm", json=payload).status_code, 400)

    def test_base_size_is_limited_in_utf8(self):
        title = "轴" * 23000
        self.assertLess(len(title), 64 * 1024)
        base = dict(BASE, extra=title)
        with patch.object(run_web._AI_SETTINGS, "load") as load:
            result = self.client.post("/api/llm", json={"text": MESSAGE, "base_instruction": base})
            self.assertEqual(result.status_code, 400, result.text)
            self.assertIn("64 KB", result.json()["detail"])
            load.assert_not_called()

    def test_invalid_ai_output_returns_502_instead_of_a_replacement_instruction(self):
        bad = dict(BASE, features=BASE["features"][::-1])
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=None),
            patch.object(llm_client, "refine_instruction", return_value=bad),
        ):
            result = self.client.post("/api/llm", json={"text": MESSAGE, "base_instruction": BASE})
        self.assertEqual(result.status_code, 502, result.text)
        self.assertIn("原方案", result.json()["detail"])
        self.assertNotIn("instruction", result.json())

    def test_local_schema_check_allows_nonstandard_size_for_later_refinement(self):
        nonstandard = dict(BASE, features=[*BASE["features"], {
            "id": "R1", "op": "fillet", "target": "F1.vertical_corners", "radius": 5.5,
        }])
        valid = self.client.post(SCHEMA_URL, json={"instruction": nonstandard})
        self.assertEqual(valid.status_code, 200, valid.text)
        implicit_target = deepcopy(nonstandard)
        del implicit_target["features"][-1]["target"]
        alias = self.client.post(SCHEMA_URL, json={"instruction": implicit_target})
        self.assertEqual(alias.status_code, 200, alias.text)
        broken = self.client.post(SCHEMA_URL, json={"instruction": dict(BASE, features=[])})
        self.assertEqual(broken.status_code, 400, broken.text)

    def test_env_helper_uses_the_v2_prompt_and_base_without_mutating_the_input(self):
        mock_sdk = SimpleNamespace(OpenAI=Mock())
        original = deepcopy(BASE)
        with (
            patch.dict(sys.modules, {"openai": mock_sdk}),
            patch.object(llm_client, "_load_credentials", return_value=("key", "https://example.test/v1", "model")),
            patch.object(llm_client, "_chat_json", return_value=self.edited) as chat,
        ):
            self.assertEqual(llm_client.refine_instruction(MESSAGE, BASE), self.edited)
            _client, model, messages = chat.call_args.args
            self.assertEqual(model, "model")
            self.assertEqual(messages[0]["content"], llm_client.REFINE_PROMPT_V2)
            self.assertEqual(json.loads(messages[1]["content"])["base_instruction"], original)
            self.assertIs(chat.call_args.kwargs["schema"], llm_client.V2_INSTRUCTION_SCHEMA)
        self.assertEqual(BASE, original)

    def test_missing_env_key_has_existing_configuration_hint(self):
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=None),
            patch.object(llm_client, "_load_credentials", return_value=(None, None, None)),
        ):
            result = self.client.post("/api/llm", json={"text": MESSAGE, "base_instruction": BASE})
        self.assertEqual(result.status_code, 400, result.text)
        self.assertIn("顶部「配置 AI」", result.json()["detail"])

    def test_existing_and_new_html_ids_and_all_seven_feature_tiles(self):
        html = self.client.get("/").text
        ids = [
            "advanced", "instr", "advancedCheck", "advancedBuild", "advancedParse", "nl", "out", "plist", "draw",
            "featureTree", "featurePartName", "featureImport", "featureExport", "advancedRefine", "advancedUndoAI",
            "advancedDeliverables", "advancedRepairRow", "advancedRepairAI",
            "drawingToFeatureBuilder", "drawingReviewManual", "textToFeatureBuilder",
        ]
        for id in ids:
            with self.subTest(id=id):
                self.assertEqual(html.count(f' id="{id}"'), 1)
        for op in ("extrude", "cut", "hole", "pattern", "fillet", "chamfer", "revolve"):
            self.assertIn(f'data-feature-op="{op}"', html)
        self.assertEqual(html.count("data-feature-template="), 5)
        self.assertIn('src="/workbench-static/feature-builder.js"', html)
        self.assertEqual(self.client.get("/workbench-static/feature-builder.js").status_code, 200)

    def test_ai_repair_endpoint_saved_profile_fallback_and_validation(self):
        repair_url = "/api/workbench/feature-tree/repair"
        broken = deepcopy(BASE)
        broken["features"].append({"id": "R1", "op": "fillet", "target": "F1.vertical_corners", "radius": 5.5})
        fixed = deepcopy(BASE)
        fixed["features"].append({"id": "R1", "op": "fillet", "target": "F1.vertical_corners", "radius": 5.0})

        self.assertEqual(self.client.post(repair_url, json={"instruction": broken}).status_code, 403)
        self.assertEqual(
            self.client.post(repair_url, headers={**MARKER, "Origin": "https://evil.example"},
                             json={"instruction": broken}).status_code,
            403,
        )
        # Saved profile route
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
            patch.object(part_intake, "complete_text_json", return_value=fixed) as complete,
        ):
            res = self.client.post(repair_url, headers=MARKER, json={
                "instruction": broken, "stage": "check", "step": "国标离线校验",
                "message": "R5.5 不在 GB/T 6403.4 推荐系列", "detail": {"compliance": {"findings": []}},
            })
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.headers["Cache-Control"], "no-store")
            self.assertNotIn(self.profile.key, res.text)
            body = res.json()
            self.assertTrue(body["compliance_ok"], body)
            self.assertEqual(body["instruction"], fixed)
            self.assertIn("R5.5", complete.call_args.args[4])
            self.assertEqual(complete.call_args.kwargs["timeout"], 180)
        # Bad AI structural output -> 502 without returning replacement
        bad_ai = dict(BASE, features=BASE["features"][::-1])
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
            patch.object(part_intake, "complete_text_json", return_value=bad_ai),
        ):
            bad_res = self.client.post(repair_url, headers=MARKER, json={"instruction": broken})
            self.assertEqual(bad_res.status_code, 502, bad_res.text)
            self.assertIn("原方案已保留", bad_res.json()["detail"])
        # Legacy .env fallback
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=None),
            patch.object(llm_client, "fix_instruction", return_value=fixed) as fallback,
        ):
            fb = self.client.post(repair_url, headers=MARKER, json={"instruction": broken, "message": "圆角超规"})
            self.assertEqual(fb.status_code, 200, fb.text)
            fallback.assert_called_once()
        # Size guard
        oversized = dict(BASE, extra="圆" * 23000)
        self.assertEqual(self.client.post(repair_url, headers=MARKER, json={"instruction": oversized}).status_code, 400)

    def test_build_downloads_url_encodes_output_files_and_blocks_outside_paths(self):
        import shutil
        from uuid import uuid4

        fixture_dir = run_web.PROJECT_ROOT / "output" / ("build-dl-fixture-" + uuid4().hex)
        fixture_dir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, fixture_dir)
        sldprt = fixture_dir / "法兰零件.SLDPRT"
        pdf = fixture_dir / "法兰零件.pdf"
        sldprt.write_bytes(b"sldprt")
        pdf.write_bytes(b"pdf")
        report = {
            "saved": str(sldprt),
            "step": str(run_web.PROJECT_ROOT / "AGENTS.md"),  # outside output/, must be ignored
            "drawing": {"pdf": str(pdf)},
        }
        downloads = run_web._build_downloads(report, preview_url="/output/preview/demo/preview.html")
        roles = [item["role"] for item in downloads]
        self.assertEqual(roles, ["sldprt", "preview", "pdf"])
        self.assertTrue(downloads[0]["primary"])
        self.assertEqual(downloads[0]["filename"], "法兰零件.SLDPRT")
        self.assertIn("%E6%B3%95%E5%85%B0%E9%9B%B6%E4%BB%B6.SLDPRT", downloads[0]["url"])
        self.assertTrue(downloads[1]["external"])
        self.assertNotIn("step", roles)

    def test_api_build_initializes_com_uses_guarded_session_and_rejects_bad_schema_before_com(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from unittest.mock import Mock

        fake_session = object()
        calls = []

        @contextmanager
        def fake_guard(pid, *, visible=False, instruction=None):
            calls.append(("guard_enter", pid, visible))
            yield fake_session, run_web.PROJECT_ROOT / "output/assembly_execution/fake/session.json"
            calls.append(("guard_exit", pid))

        fake_pythoncom = SimpleNamespace(
            COINIT_APARTMENTTHREADED=2,
            CoInitializeEx=Mock(side_effect=lambda mode: calls.append(("coinit", mode))),
            CoUninitialize=Mock(side_effect=lambda: calls.append(("couninit",))),
        )
        fake_builder = Mock(return_value={
            "ok": True,
            "saved": str(run_web.PROJECT_ROOT / "output/fake_part.SLDPRT"),
            "stl": str(run_web.PROJECT_ROOT / "output/fake_part.stl"),
        })

        with (
            patch.dict(sys.modules, {"pythoncom": fake_pythoncom}),
            patch.object(run_web, "_bound_native_pid", return_value=36344),
            patch.object(run_web.native_session_guard, "session", side_effect=fake_guard),
            patch("core.builder.build", fake_builder),
            patch("tools.make_preview.make_preview", Mock()) as preview_mock,
        ):
            # 1) Compliance block & SchemaError must return BEFORE CoInitializeEx or native_session_guard
            blocked = self.client.post("/api/build", json={"instruction": {"version": "2.0", "unit": "mm", "name": "坏件", "features": []}})
            self.assertEqual(blocked.status_code, 200, blocked.text)
            self.assertFalse(blocked.json()["ok"])
            self.assertEqual(blocked.json()["report"]["blocked_by"], "compliance")
            self.assertEqual(calls, [])

            with patch.object(run_web, "validate_instruction", side_effect=run_web.SchemaError(["bad"])):
                bad = self.client.post("/api/build", json={"instruction": BASE})
                self.assertEqual(bad.status_code, 400, bad.text)
                self.assertEqual(calls, [])

            # 2) Valid schema initializes COM, enters guarded session, passes session, uninitializes COM
            ok = self.client.post("/api/build", json={"instruction": BASE, "preview": True, "draw": False})
            self.assertEqual(ok.status_code, 200, ok.text)
            body = ok.json()
            self.assertTrue(body["ok"])
            self.assertEqual(body["preview_url"], "/output/preview/fake_part/preview.html")
            self.assertIs(fake_builder.call_args.kwargs["session"], fake_session)
            preview_mock.assert_called_once()
            self.assertEqual(calls, [
                ("coinit", 2),
                ("guard_enter", 36344, False),
                ("guard_exit", 36344),
                ("couninit",),
            ])

    def test_workbench_static_no_cache_and_build_error_cleans_temp_doc(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from unittest.mock import Mock

        static_res = self.client.get("/workbench-static/drawing.js")
        self.assertEqual(static_res.status_code, 200)
        self.assertEqual(static_res.headers.get("cache-control"), "no-cache")

        events = []
        fake_session = SimpleNamespace(
            close_current=Mock(side_effect=lambda: events.append("close_current")),
            app=SimpleNamespace(GetDocuments=Mock(return_value=None), ActiveDoc=None),
        )

        @contextmanager
        def fake_guard(pid, *, visible=False, instruction=None):
            events.append("guard_enter")
            yield fake_session, run_web.PROJECT_ROOT / "output/assembly_execution/fake/session.json"
            events.append("guard_exit_clean")

        fake_pythoncom = SimpleNamespace(
            COINIT_APARTMENTTHREADED=2,
            CoInitializeEx=Mock(),
            CoUninitialize=Mock(),
        )
        with (
            patch.dict(sys.modules, {"pythoncom": fake_pythoncom}),
            patch.object(run_web, "_bound_native_pid", return_value=12464),
            patch.object(run_web.native_session_guard, "session", side_effect=fake_guard),
            patch("core.builder.build", side_effect=run_web.BuildError("C1", "StartOffset failed")),
        ):
            res = self.client.post("/api/build", json={"instruction": BASE, "preview": True, "draw": False})
            self.assertEqual(res.status_code, 400, res.text)
            self.assertEqual(res.json()["detail"]["stage"], "build")
            self.assertEqual(events, ["guard_enter", "close_current", "guard_exit_clean"])




if __name__ == "__main__":
    unittest.main()
