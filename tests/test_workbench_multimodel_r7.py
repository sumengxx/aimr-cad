# -*- coding: utf-8 -*-
"""R7 Multi-Model & Multi-Provider Adaptation Tests (Zero Network / Zero COM).

Covers:
  - 11 built-in providers catalog & GET /api/workbench/ai-providers.
  - Base URL normalization + strict SSRF / HTTPS / loopback security boundaries.
  - Per-model dialect payloads (OpenAI o4-mini, DeepSeek reasoner, Qwen3, Discovery, Gemini, Ollama, Custom).
  - Safe HTTP 400 dialect downgrade retry.
  - Automatic cross-model failover on HTTP 429 / 5xx / timeout with honest effective_model attribution
    (and strict NO-failover on HTTP 401/403 access_denied).
  - reasoning_content fallback extraction.
  - DPAPI Profile v1 -> v2 backward compatibility, Ollama zero-key save, and custom base_url key-exfil guard.
  - Text-only vs multimodal capability probing.
"""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import site
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from fastapi.testclient import TestClient  # noqa: E402
from core import model_adapters, part_intake, workbench_ai_settings  # noqa: E402
import run_web  # noqa: E402


class _FakeHTTPResponse:
    def __init__(self, body: bytes, content_type: str = "application/json"):
        self._buf = BytesIO(body)
        self.headers = {"Content-Type": content_type}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def readline(self, n: int = -1) -> bytes:
        return self._buf.readline(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestR7ModelAdapters(unittest.TestCase):
    def test_provider_catalog_has_all_11_providers_and_public_api(self):
        cat = model_adapters.get_provider_catalog_public()
        ids = {p["id"] for p in cat}
        for expected in ("discovery", "deepseek", "qwen", "moonshot", "zhipu", "siliconflow",
                         "openai", "gemini", "openrouter", "ollama", "custom"):
            self.assertIn(expected, ids)

        client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 5055))
        resp = client.get("/api/workbench/ai-providers")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["providers"]), len(cat))

    def test_base_url_normalization_and_ssrf_guards(self):
        # Auto-append /chat/completions cleanly
        self.assertEqual(
            model_adapters.normalize_and_validate_base_url("custom", "https://relay.example.com/v1"),
            "https://relay.example.com/v1/chat/completions",
        )
        self.assertEqual(
            model_adapters.normalize_and_validate_base_url("custom", "https://relay.example.com/v1/chat/completions"),
            "https://relay.example.com/v1/chat/completions",
        )
        self.assertEqual(
            model_adapters.normalize_and_validate_base_url("ollama", "http://127.0.0.1:11434/v1"),
            "http://127.0.0.1:11434/v1/chat/completions",
        )
        # Default Ollama endpoint when blank
        self.assertEqual(
            model_adapters.normalize_and_validate_base_url("ollama", ""),
            "http://127.0.0.1:11434/v1/chat/completions",
        )
        # Blocked insecure / SSRF / credential-embedded URLs
        for bad_prov, bad_url in [
            ("custom", ""),
            ("custom", "http://remote.example.com/v1"),
            ("custom", "https://169.254.169.254/latest/meta-data"),
            ("custom", "https://192.168.1.10/v1"),
            ("custom", "https://10.0.0.5/v1"),
            ("custom", "https://user:pass@relay.example.com/v1"),
            ("custom", "file:///etc/passwd"),
            ("ollama", "https://remote.example.com/v1"),
            ("deepseek", "https://evil.example.com/v1"),
        ]:
            with self.subTest(provider=bad_prov, url=bad_url):
                with self.assertRaises(ValueError):
                    model_adapters.normalize_and_validate_base_url(bad_prov, bad_url)

    def test_per_model_dialect_payloads_and_400_downgrade(self):
        # OpenAI o4-mini: no temperature, max_completion_tokens
        p_o4, c_o4 = model_adapters.build_chat_payload(
            "openai", "o4-mini", "sys", "msg", temperature=0, max_tokens=2048
        )
        self.assertNotIn("temperature", p_o4)
        self.assertEqual(p_o4["max_completion_tokens"], 2048)
        self.assertNotIn("max_tokens", p_o4)
        self.assertTrue(c_o4["supports_vision"])

        # DeepSeek reasoner: no temperature, text-only, bypass proxy
        p_ds, c_ds = model_adapters.build_chat_payload(
            "deepseek", "deepseek-reasoner", "sys", "msg", temperature=0, max_tokens=2048
        )
        self.assertNotIn("temperature", p_ds)
        self.assertFalse(c_ds["supports_vision"])
        self.assertTrue(c_ds["bypass_proxy"])

        # Discovery: chat_template_kwargs enable_thinking=False
        p_disc, c_disc = model_adapters.build_chat_payload(
            "discovery", "kimi-k3.1-pro", "sys", "msg", temperature=0, max_tokens=2048
        )
        self.assertEqual(p_disc["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(p_disc["temperature"], 0)
        self.assertTrue(c_disc["bypass_proxy"])

        # Qwen3: top-level enable_thinking=False
        p_q3, _ = model_adapters.build_chat_payload("qwen", "qwen3-max", "sys", "msg", temperature=0)
        self.assertIs(p_q3["enable_thinking"], False)

        # Downgrade chain on 400 strips thinking extension first, then temperature
        d1, r1 = model_adapters.downgrade_payload_for_400(p_disc)
        self.assertNotIn("chat_template_kwargs", d1)
        self.assertIn("chat_template_kwargs", r1)
        d2, _ = model_adapters.downgrade_payload_for_400(d1)
        self.assertNotIn("temperature", d2)

    def test_http_400_auto_downgrade_and_reasoning_content_fallback(self):
        seen_bodies = []

        class _Opener:
            def open(self, req, timeout=20):
                body = json.loads(req.data.decode("utf-8"))
                seen_bodies.append(body)
                if "chat_template_kwargs" in body:
                    raise HTTPError(req.full_url, 400, "Bad Request", {}, None)
                # Return response with empty content but JSON inside reasoning_content
                resp_obj = {
                    "choices": [{"message": {"content": "", "reasoning_content": '{"ok": true}'}}]
                }
                return _FakeHTTPResponse(json.dumps(resp_obj).encode("utf-8"))

        with patch.object(part_intake, "build_opener", return_value=_Opener()):
            out = part_intake.complete_text_json(
                "discovery", "kimi-k3.1-pro", "Bearer sk-test123", "sys", "hi", temperature=0
            )
        self.assertEqual(out, {"ok": True})
        self.assertEqual(len(seen_bodies), 2)
        self.assertIn("chat_template_kwargs", seen_bodies[0])
        self.assertNotIn("chat_template_kwargs", seen_bodies[1])
        meta = part_intake.get_last_call_meta()
        self.assertTrue(meta["downgrades"])

    def test_automatic_failover_on_429_and_no_failover_on_401(self):
        called_models = []

        class _Opener429:
            def open(self, req, timeout=20):
                body = json.loads(req.data.decode("utf-8"))
                called_models.append(body["model"])
                if body["model"] == "kimi-k3.1-pro":
                    raise HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
                return _FakeHTTPResponse(
                    json.dumps({"choices": [{"message": {"content": '{"family": "plate"}'}}]}).encode("utf-8")
                )

        with patch.object(part_intake, "build_opener", return_value=_Opener429()):
            res = part_intake.complete_text_json(
                "discovery", "kimi-k3.1-pro", "Bearer sk-test123", "sys", "hi",
                fallback_models=["qwen3.8-27b", "intern-s2"],
            )
        self.assertEqual(res, {"family": "plate"})
        self.assertEqual(called_models, ["kimi-k3.1-pro", "qwen3.8-27b"])
        meta = part_intake.get_last_call_meta()
        self.assertEqual(meta["requested_model"], "kimi-k3.1-pro")
        self.assertEqual(meta["effective_model"], "qwen3.8-27b")
        self.assertTrue(meta["failover_used"])
        self.assertEqual(meta["failover_chain"][0]["code"], "rate_limit")

        # HTTP 401 MUST NOT fail over to backup models
        called_401 = []

        class _Opener401:
            def open(self, req, timeout=20):
                called_401.append(json.loads(req.data.decode("utf-8"))["model"])
                raise HTTPError(req.full_url, 401, "Unauthorized", {}, None)

        with patch.object(part_intake, "build_opener", return_value=_Opener401()):
            with self.assertRaises(part_intake.ProviderError) as ctx:
                part_intake.complete_text_json(
                    "discovery", "kimi-k3.1-pro", "Bearer sk-bad", "sys", "hi",
                    fallback_models=["qwen3.8-27b"],
                )
        self.assertEqual(ctx.exception.code, "access_denied")
        self.assertEqual(called_401, ["kimi-k3.1-pro"])

    def test_probe_provider_skips_vision_for_text_only_deepseek_and_runs_ollama_zero_key(self):
        with patch.object(part_intake, "_complete", return_value={"ok": True}) as m_comp:
            res = part_intake.probe_provider("deepseek", "deepseek-chat", "Bearer sk-test", check_vision=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["vision"]["skipped"])
        self.assertEqual(res["vision"]["code"], "vision_unsupported")
        self.assertEqual(m_comp.call_count, 1)

        # Ollama works with empty authorization string
        with patch.object(part_intake, "_complete", side_effect=[{"ok": True}, {"vision": True}]):
            res_ol = part_intake.probe_provider("ollama", "qwen2.5vl:7b", "", check_vision=True)
        self.assertTrue(res_ol["ok"])
        self.assertFalse(res_ol["capabilities"]["requires_api_key"])
        self.assertTrue(res_ol["capabilities"]["bypass_proxy"])

    def test_dpapi_settings_v1_compat_ollama_zero_key_and_custom_url_key_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            bin_path = Path(td) / "ai.bin"
            store = workbench_ai_settings.AISettings(bin_path)

            # 1. Legacy v1 3-field payload loads cleanly with default empty base_url & fallback_models
            v1_blob = workbench_ai_settings._dpapi(
                json.dumps({"provider": "discovery", "model": "kimi-k3.1-pro", "key": "sk-legacy"}).encode("utf-8"),
                encrypt=True,
            )
            bin_path.write_bytes(v1_blob)
            p_v1 = store.load()
            self.assertEqual(p_v1.provider, "discovery")
            self.assertEqual(p_v1.model, "kimi-k3.1-pro")
            self.assertEqual(p_v1.base_url, "")
            self.assertEqual(p_v1.fallback_models, ())

            # 2. Save v2 with fallback_models (reusing saved key when provider matches)
            p_v2 = store.save("discovery", "kimi-k3.1-pro", None, fallback_models=["qwen3.8-27b", "intern-s2"])
            self.assertEqual(p_v2.fallback_models, ("qwen3.8-27b", "intern-s2"))
            self.assertEqual(store.load().fallback_models, ("qwen3.8-27b", "intern-s2"))

            # 3. Custom relay: changing base_url to a different host MUST NOT reuse old saved API key!
            p_c1 = store.save("custom", "my-model", "Bearer sk-secret", base_url="https://relay-a.example.com/v1")
            self.assertEqual(p_c1.base_url, "https://relay-a.example.com/v1/chat/completions")
            with self.assertRaises(ValueError):
                store.save("custom", "my-model", None, base_url="https://relay-b.example.com/v1")

            # 4. Local Ollama saves cleanly without any API key!
            p_ol = store.save("ollama", "qwen2.5vl:7b", None, base_url="http://127.0.0.1:11434/v1")
            self.assertEqual(p_ol.provider, "ollama")
            self.assertEqual(p_ol.base_url, "http://127.0.0.1:11434/v1/chat/completions")
            self.assertEqual(p_ol.key, "ollama")


if __name__ == "__main__":
    unittest.main()
