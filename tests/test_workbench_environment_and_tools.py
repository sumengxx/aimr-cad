"""Offline coverage for the workbench status bar and advanced tools."""

from io import BytesIO
import json
import os
import re
import shutil
import subprocess
import unittest
from unittest.mock import MagicMock, patch

import run_web
from core import llm_client, native_session_guard, part_intake
from core.workbench_ai_settings import Profile, SettingsError
from fastapi.testclient import TestClient


ENVIRONMENT_URL = "/api/workbench/environment"
AI_HEADERS = {"X-AIMR-AI-Settings": "1"}
DRAWING_HEADERS = {"X-AIMR-Drawing": "1"}
BASE_URL = "http://127.0.0.1:8621"
STATIC = run_web.PROJECT_ROOT / "web" / "workbench"
TEMPLATES = json.loads((STATIC / "feature-templates.json").read_text(encoding="utf-8"))


class WorkbenchEnvironmentAndToolsTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(run_web.app, base_url=BASE_URL, client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)
        self.profile = Profile("discovery", "fixture-model", "fixture-private-key")

    def test_environment_requires_local_peer_origin_and_either_marker(self):
        with patch.object(run_web, "_solidworks_pids") as probe:
            remote = TestClient(run_web.app, base_url=BASE_URL, client=("192.0.2.1", 50000))
            self.addCleanup(remote.close)
            for client, headers in ((self.client, {}), (remote, AI_HEADERS),
                                    (self.client, {**AI_HEADERS, "Origin": "https://other.example"}),
                                    (self.client, {**DRAWING_HEADERS, "Host": "other.example"}),
                                    (self.client, {"X-AIMR-Drawing": "0"})):
                response = client.get(ENVIRONMENT_URL, headers=headers)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
            probe.assert_not_called()

    def test_environment_state_matrix_and_redaction(self):
        guard = native_session_guard.GUARDS[0]
        cases = [
            ("123", {123}, (), True, "已就绪"),
            ("", {123}, (), False, "尚未绑定"),
            ("not-a-pid", {123}, (), False, "尚未绑定"),
            ("123", {321}, (), False, "已退出"),
            ("123", {123, 321}, (), False, "多个"),
            ("123", {123}, (guard,), False, "待复核"),
        ]
        for i, (raw_pid, pids, guards, ready, hint) in enumerate(cases):
            with (
                self.subTest(raw_pid=raw_pid, pids=pids, guards=guards),
                patch.dict(os.environ, AIMR_NATIVE_PID=raw_pid),
                patch.object(run_web, "_solidworks_pids", return_value=pids),
                patch.object(native_session_guard, "pending_guards", return_value=guards) as pending,
                patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
            ):
                marker = AI_HEADERS if i % 2 else DRAWING_HEADERS
                response = self.client.get(ENVIRONMENT_URL, headers=marker)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertNotIn(self.profile.key, response.text)
                data = response.json()
                self.assertEqual(data["ai"], {"configured": True, "provider": "discovery", "model": "fixture-model"})
                native = data["solidworks"]
                self.assertEqual(native["bound_pid"], int(raw_pid) if raw_pid.isdecimal() else None)
                self.assertEqual(native["pid_running"], native["bound_pid"] in pids)
                self.assertEqual(native["sldworks_count"], len(pids))
                self.assertEqual(native["guards_pending"], bool(guards))
                self.assertEqual(native["guard_files"], list(guards))
                self.assertEqual(native["ready"], ready)
                self.assertIn(hint, native["hint"])
                pending.assert_called_once_with(run_web.PROJECT_ROOT)

    def test_environment_probes_fail_independently(self):
        with (
            patch.dict(os.environ, AIMR_NATIVE_PID="123"),
            patch.object(run_web, "_solidworks_pids", side_effect=OSError("process access")),
            patch.object(native_session_guard, "pending_guards", return_value=()),
            patch.object(run_web._AI_SETTINGS, "load", side_effect=SettingsError("unavailable")),
        ):
            data = self.client.get(ENVIRONMENT_URL, headers=AI_HEADERS).json()
        self.assertEqual(data["ai"], {"configured": False, "provider": "", "model": ""})
        self.assertEqual(data["solidworks"]["bound_pid"], 123)
        self.assertIsNone(data["solidworks"]["sldworks_count"])
        self.assertIn("无法读取", data["solidworks"]["hint"])

    def test_llm_uses_saved_profile_and_streaming_transport(self):
        answer = TEMPLATES["stepped_shaft"]
        event = {"choices": [{"delta": {"content": json.dumps(answer)}}]}
        stream = BytesIO(("data: " + json.dumps(event) + "\n\ndata: [DONE]\n").encode("utf-8"))
        response = MagicMock()
        response.__enter__.return_value = response
        response.headers = {"Content-Type": "text/event-stream"}
        response.readline.side_effect = stream.readline
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
            patch.object(part_intake, "build_opener") as opener,
            patch.object(llm_client, "text_to_instruction") as legacy,
        ):
            call = opener.return_value.open
            call.return_value = response
            result = self.client.post("/api/llm", json={"text": "三段轴"}, headers=AI_HEADERS)
            legacy.assert_not_called()
            outbound = call.call_args.args[0]
            self.assertEqual(outbound.full_url, part_intake.PROVIDERS["discovery"])
            self.assertEqual(outbound.get_header("Authorization"), self.profile.authorization)
            self.assertEqual(call.call_args.kwargs["timeout"], 180)
            payload = json.loads(outbound.data)
            self.assertEqual(payload["model"], self.profile.model)
            self.assertIs(payload["stream"], True)
            self.assertEqual(payload["messages"][0]["content"], llm_client.SYSTEM_PROMPT_V2)
            self.assertEqual(payload["messages"][1]["content"], "三段轴")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["instruction"], answer)
        self.assertTrue(result.json()["compliance_ok"])
        self.assertNotIn(self.profile.key, result.text)

    def test_llm_handles_model_override_and_explicit_credentials(self):
        answer = TEMPLATES["round_flange"]
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile) as load,
            patch.object(part_intake, "_complete", return_value=answer) as complete,
        ):
            saved = self.client.post("/api/llm", json={"text": "法兰", "model": "override"})
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(complete.call_args.args[:3], ("discovery", "override", self.profile.key))
            rejected = self.client.post("/api/llm", json={"text": "法兰", "provider": "qwen", "model": "model"})
            self.assertEqual(rejected.status_code, 422, rejected.text)
            load.reset_mock()
            passed = self.client.post("/api/llm", json={"text": "法兰", "provider": "qwen", "model": "model"},
                                      headers={"Authorization": "Bearer explicit-key"})
            self.assertEqual(passed.status_code, 200, passed.text)
            self.assertEqual(complete.call_args.args[:3], ("qwen", "model", "explicit-key"))
            load.assert_not_called()

    def test_llm_retains_legacy_route_and_falls_back_when_unconfigured(self):
        answer = TEMPLATES["boss_plate"]
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=None) as load,
            patch.object(llm_client, "text_to_instruction", return_value=answer) as legacy,
        ):
            plain = self.client.post("/api/llm", json={"text": "旧请求"})
            self.assertEqual(plain.status_code, 200, plain.text)
            load.assert_not_called()
            fallback = self.client.post("/api/llm", json={"text": "回退请求"}, headers=AI_HEADERS)
            self.assertEqual(fallback.status_code, 200, fallback.text)
            load.assert_called_once()
            self.assertTrue({"instruction", "compliance_ok", "compliance_text"}.issubset(set(fallback.json())))
            self.assertEqual([call.args for call in legacy.call_args_list], [("旧请求",), ("回退请求",)])
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=None),
            patch.object(llm_client, "_load_credentials", return_value=(None, None, None)),
        ):
            missing = self.client.post("/api/llm", json={"text": "无密钥"}, headers=AI_HEADERS)
            self.assertEqual(missing.status_code, 400)
            self.assertIn("顶部「配置 AI」", missing.json()["detail"])

    def test_llm_rejects_cross_origin_and_does_not_fallback_on_provider_failure(self):
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile) as load,
            patch.object(part_intake, "_complete", side_effect=part_intake.ProviderError("AI 请求超时。")),
            patch.object(llm_client, "text_to_instruction") as legacy,
        ):
            denied = self.client.post("/api/llm", json={"text": "test"},
                                      headers={**AI_HEADERS, "Origin": "https://other.example"})
            self.assertEqual(denied.status_code, 403)
            load.assert_not_called()
            failed = self.client.post("/api/llm", json={"text": "test"}, headers=AI_HEADERS)
            self.assertEqual(failed.status_code, 502)
            self.assertEqual(failed.json()["detail"], "AI 请求超时。")
            legacy.assert_not_called()

    def test_five_schema_v2_templates_use_the_same_offline_check_endpoint(self):
        html = self.client.get("/").text
        keys = re.findall(r'data-feature-template="([^"]+)"', html)
        self.assertEqual(len(keys), 5)
        self.assertEqual(set(keys), set(TEMPLATES))
        self.assertEqual(self.client.get("/workbench-static/feature-templates.json").json(), TEMPLATES)
        for key, instruction in TEMPLATES.items():
            with self.subTest(template=key):
                self.assertEqual(instruction["version"], "2.0")
                report = run_web.validate_compliance(instruction)
                self.assertTrue(report.ok, report.format_text())
                response = self.client.post("/api/check", json={"instruction": instruction})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(response.json()["ok"], response.text)

    def test_solidworks_connect_binds_launches_and_enforces_safety_gates(self):
        connect_url = "/api/workbench/solidworks/connect"
        self.assertEqual(self.client.get("/").text.count(' id="connectSolidWorks"'), 1)
        self.assertEqual(self.client.post(connect_url).status_code, 403)
        self.assertEqual(
            self.client.post(connect_url, headers={**AI_HEADERS, "Origin": "https://other.example"}).status_code,
            403,
        )
        # Blocks on guards, active simulation solver, or multiple instances
        with (
            patch.object(native_session_guard, "pending_guards", return_value=(native_session_guard.GUARDS[0],)),
            patch.object(run_web, "_launch_solidworks") as launch,
        ):
            self.assertEqual(self.client.post(connect_url, headers=AI_HEADERS).status_code, 409)
            launch.assert_not_called()
        with (
            patch.object(native_session_guard, "pending_guards", return_value=()),
            patch.object(run_web, "_simulation_solver_pids", return_value={9999}),
            patch.object(run_web, "_launch_solidworks") as launch,
        ):
            self.assertEqual(self.client.post(connect_url, headers=AI_HEADERS).status_code, 409)
            launch.assert_not_called()
        with (
            patch.object(native_session_guard, "pending_guards", return_value=()),
            patch.object(run_web, "_simulation_solver_pids", return_value=set()),
            patch.object(run_web, "_solidworks_pids", return_value={111, 222}),
            patch.object(run_web, "_launch_solidworks") as launch,
        ):
            self.assertEqual(self.client.post(connect_url, headers=AI_HEADERS).status_code, 409)
            launch.assert_not_called()
        # Hot-binds unique running SolidWorks without launching
        with (
            patch.dict(os.environ, {"AIMR_NATIVE_PID": ""}, clear=False),
            patch.object(native_session_guard, "pending_guards", return_value=()),
            patch.object(run_web, "_simulation_solver_pids", return_value=set()),
            patch.object(run_web, "_solidworks_pids", return_value={4321}),
            patch.object(run_web, "_launch_solidworks") as launch,
        ):
            res = self.client.post(connect_url, headers=AI_HEADERS)
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.json()["action"], "bound")
            self.assertEqual(res.json()["pid"], 4321)
            self.assertEqual(os.environ.get("AIMR_NATIVE_PID"), "4321")
            launch.assert_not_called()
        # Launches and binds when 0 SolidWorks running
        with (
            patch.dict(os.environ, {"AIMR_NATIVE_PID": ""}, clear=False),
            patch.object(native_session_guard, "pending_guards", return_value=()),
            patch.object(run_web, "_simulation_solver_pids", return_value=set()),
            patch.object(run_web, "_solidworks_pids", return_value=set()),
            patch.object(run_web, "_find_solidworks_exe", return_value=run_web.PROJECT_ROOT / "SLDWORKS.exe"),
            patch.object(run_web, "_launch_solidworks", return_value=8765) as launch,
        ):
            res = self.client.post(connect_url, headers=AI_HEADERS)
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.json()["action"], "launched")
            self.assertEqual(res.json()["pid"], 8765)
            self.assertEqual(os.environ.get("AIMR_NATIVE_PID"), "8765")
            launch.assert_called_once()
        # 404 when SLDWORKS.exe cannot be located
        with (
            patch.object(native_session_guard, "pending_guards", return_value=()),
            patch.object(run_web, "_simulation_solver_pids", return_value=set()),
            patch.object(run_web, "_solidworks_pids", return_value=set()),
            patch.object(run_web, "_find_solidworks_exe", return_value=None),
        ):
            self.assertEqual(self.client.post(connect_url, headers=AI_HEADERS).status_code, 404)

    def test_external_and_inline_javascript_syntax(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required for the workbench syntax check")
        html = self.client.get("/").text
        scripts = {
            f"inline script {i}": code for i, code in
            enumerate(re.findall(r"<script>(.*?)</script>", html, re.S), start=1)
        }
        self.assertTrue(scripts)
        for path in STATIC.glob("*.js"):
            self.assertIn(f'src="/workbench-static/{path.name}"', html)
            scripts[path.name] = path.read_text(encoding="utf-8")
        for name, script in scripts.items():
            with self.subTest(script=name):
                check = subprocess.run([node, "--check"], input=script, capture_output=True,
                                       encoding="utf-8", timeout=10)
                self.assertEqual(check.returncode, 0, check.stderr)


if __name__ == "__main__":
    unittest.main()
