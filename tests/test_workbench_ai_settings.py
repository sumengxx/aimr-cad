"""Saved workbench AI profiles survive reload and rotate without restarting."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run_web
from core import part_intake, part_task, workflow_runner
from core.workbench_ai_settings import AISettings
from fastapi.testclient import TestClient


@unittest.skipUnless(os.name == "nt", "Windows user encryption")
class WorkbenchAISettingsTests(unittest.TestCase):
    headers = {"X-AIMR-AI-Settings": "1"}
    url = "/api/workbench/ai-settings"

    def setUp(self):
        self.scratch = Path(self.enterContext(tempfile.TemporaryDirectory(dir=workflow_runner.ROOT / "output")))
        self.path = self.scratch / "settings.bin"
        self.enterContext(patch.object(run_web, "_AI_SETTINGS", AISettings(self.path)))
        self.enterContext(patch.object(run_web, "_TASKS", part_task.TaskStore(self.scratch / "tasks")))
        self.client = self.enterContext(TestClient(run_web.app, base_url="http://127.0.0.1:8621"))

    def put(self, key=None, provider="deepseek", model="demo-model"):
        headers = dict(self.headers)
        if key is not None:
            headers["Authorization"] = "Bearer " + key
        return self.client.put(self.url, json={"provider": provider, "model": model}, headers=headers)

    def test_round_trip_keeps_key_out_of_http_and_plaintext_files(self):
        secret = "mock-private-token-123456"
        response = self.put(secret)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(
            {k: body[k] for k in ("provider", "model", "has_key", "base_url", "fallback_models")},
            {"provider": "deepseek", "model": "demo-model", "has_key": True, "base_url": "", "fallback_models": []},
        )
        self.assertNotIn("key", body)
        self.assertNotIn("authorization", body)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertNotIn(secret.encode(), self.path.read_bytes())
        self.assertEqual(AISettings(self.path).load().key, secret)
        refreshed = self.client.get(self.url, headers=self.headers)
        self.assertEqual(refreshed.json(), body)
        self.assertNotIn(secret, refreshed.text)

    def test_hot_rotation_affects_intake_and_answer_without_restart(self):
        calls = []

        def complete(provider, model, key, system, message, *, timeout, stream):
            calls.append((provider, model, key))
            self.assertEqual((timeout, stream), (120, True))
            return {"family": part_task.PLATE} if "description" in message else {"measurement": "8 mm"}

        self.assertEqual(self.put("fixture-v1").status_code, 200)
        settings = {"provider": "deepseek", "model": "demo-model"}
        with patch.object(part_intake, "_complete", side_effect=complete):
            task = self.client.post("/api/workbench/intake", headers=self.headers, json={
                **settings, "text": "我需要固定传感器的机械底座，长120 mm，宽80 mm，横向孔距100 mm，纵向孔距60 mm。",
            })
            self.assertEqual(task.status_code, 200, task.text)
            draft = task.json()
            self.assertEqual(draft["question"]["field"], "thickness")
            self.assertEqual(self.put("fixture-v2").status_code, 200)
            answer = self.client.post("/api/part-tasks/" + draft["task_id"] + "/answer", headers=self.headers, json={
                **settings, "field": "thickness", "answer": "厚度就做 8 mm 吧。",
            })
            self.assertEqual(answer.status_code, 200, answer.text)
            self.assertEqual(answer.json()["parsed"]["thickness"], 8)
        self.assertEqual(calls, [("deepseek", "demo-model", "fixture-v1"), ("deepseek", "demo-model", "fixture-v2")])
        task_file = self.scratch / "tasks" / draft["task_id"] / "task.json"
        self.assertNotIn("fixture-v", task_file.read_text(encoding="utf-8"))

    def test_keep_same_provider_key_switch_provider_and_clear(self):
        self.assertEqual(self.put("fixture-key").status_code, 200)
        self.assertEqual(self.put(provider="openai").status_code, 422)
        self.assertEqual(self.put(model="model-v2").status_code, 200)
        profile = AISettings(self.path).load()
        self.assertEqual((profile.model, profile.key), ("model-v2", "fixture-key"))
        self.assertEqual(self.put("other-provider-key", "openai", "openai-fixture").status_code, 200)
        self.assertFalse(self.put(provider="", model="").json()["has_key"])
        self.assertFalse(self.path.exists())

    def test_cross_origin_and_unmarked_reads_are_rejected(self):
        self.assertEqual(self.client.get(self.url).status_code, 403)
        response = self.client.put(self.url, json={"provider": "", "model": ""}, headers={
            **self.headers, "Origin": "https://another-site.example",
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get(self.url, headers={**self.headers, "Host": "foreign.example"}).status_code, 403)

    def test_connection_probe_reuses_saved_key_and_reports_text_and_vision(self):
        secret = "probe-secret-token-987654"
        self.assertEqual(self.put(secret, provider="discovery", model="model-old").status_code, 200)
        seen = []

        def fake_complete(provider, model, key, system, message, *, timeout=20, stream=False):
            seen.append((provider, model, key, isinstance(message, list), timeout, stream))
            if isinstance(message, list):
                raise part_intake.ProviderError("视觉模型暂不支持。", "http_400")
            return {"ok": True}

        with patch.object(part_intake, "_complete", side_effect=fake_complete):
            res = self.client.post(
                self.url + "/test",
                json={"provider": "discovery", "model": "intern-s2", "timeout_s": 30},
                headers=self.headers,
            )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertFalse(body["ok"])
        self.assertTrue(body["text"]["ok"])
        self.assertFalse(body["vision"]["ok"])
        self.assertEqual(body["vision"]["code"], "http_400")
        self.assertNotIn(secret, res.text)
        self.assertEqual(seen, [
            ("discovery", "intern-s2", secret, False, 30, True),
            ("discovery", "intern-s2", secret, True, 30, True),
        ])
        self.assertEqual(self.client.post(self.url + "/test", json={"provider": "discovery", "model": "m"}).status_code, 403)

    def test_domestic_providers_bypass_system_proxy_by_default_and_default_probe_timeout_is_60(self):
        from urllib.request import ProxyHandler

        with patch.dict(os.environ, {"AIMR_USE_SYSTEM_PROXY": ""}, clear=False):
            for provider in ("discovery", "deepseek", "qwen"):
                handlers = part_intake._opener_handlers(provider)
                self.assertTrue(any(isinstance(h, ProxyHandler) and h.proxies == {} for h in handlers), provider)
            openai_handlers = part_intake._opener_handlers("openai")
            self.assertFalse(any(isinstance(h, ProxyHandler) for h in openai_handlers))
        with patch.dict(os.environ, {"AIMR_USE_SYSTEM_PROXY": "1"}, clear=False):
            self.assertFalse(any(isinstance(h, ProxyHandler) for h in part_intake._opener_handlers("discovery")))

        seen = []

        def fake_complete(provider, model, key, system, message, *, timeout=20, stream=False):
            seen.append((isinstance(message, list), timeout, stream))
            return {"vision": True} if isinstance(message, list) else {"ok": True}

        self.assertEqual(self.put("key-for-default-timeout", provider="discovery", model="intern-s2").status_code, 200)
        with patch.object(part_intake, "_complete", side_effect=fake_complete):
            res = self.client.post(
                self.url + "/test",
                json={"provider": "discovery", "model": "intern-s2"},
                headers=self.headers,
            )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(seen, [(False, 60, True), (True, 60, True)])


if __name__ == "__main__":
    unittest.main()
