"""Tests for zero-COM GB standard-part wizards and part-history snapshot browser."""

import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

import run_web
from fastapi.testclient import TestClient

from core import standard_parts


BASE = "http://127.0.0.1:8621"
MARKER = {"X-AIMR-AI-Settings": "1"}


class StandardPartsAndHistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = run_web.PROJECT_ROOT / "output" / ("std-parts-fixture-" + uuid4().hex)
        self.root.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root)
        self.client = TestClient(run_web.app, base_url=BASE, client=("127.0.0.1", 50100))
        self.addCleanup(self.client.close)

    def test_security_headers_and_loopback_guards(self):
        remote = TestClient(run_web.app, base_url=BASE, client=("192.0.2.5", 50100))
        self.addCleanup(remote.close)
        self.assertEqual(remote.get("/api/workbench/standard-parts/catalog").status_code, 403)
        self.assertEqual(remote.get("/api/workbench/part-history").status_code, 403)
        self.assertEqual(
            self.client.post("/api/workbench/standard-parts/generate", json={"kind": "bearing", "params": {"code": "6206"}}).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/api/workbench/standard-parts/generate",
                headers={**MARKER, "Origin": "https://evil.example"},
                json={"kind": "bearing", "params": {"code": "6206"}},
            ).status_code,
            403,
        )

    def test_bearing_gb276_lookup_suggestions_and_custom_override(self):
        cat = self.client.get("/api/workbench/standard-parts/catalog")
        self.assertEqual(cat.status_code, 200, cat.text)
        self.assertEqual(cat.headers["Cache-Control"], "no-store")
        body = cat.json()
        self.assertEqual(len(body["wizards"]), 5)
        self.assertGreaterEqual(len(body["bearings"]), 45)

        # Standard bearing with suffix
        res = self.client.post(
            "/api/workbench/standard-parts/generate",
            headers=MARKER,
            json={"kind": "bearing", "params": {"code": "6212-2RS"}},
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertTrue(data["compliance_ok"])
        self.assertEqual(data["instruction"]["name"], "深沟球轴承_6212_包络")
        self.assertEqual(data["instruction"]["features"][0]["profile"]["r"], 55.0)
        self.assertEqual(data["instruction"]["features"][0]["depth"], 22.0)
        self.assertEqual(data["instruction"]["features"][1]["diameter"], 60.0)

        # Non-standard 6612 gives exact bore-60 suggestions without hallucinating
        bad = self.client.post(
            "/api/workbench/standard-parts/generate",
            headers=MARKER,
            json={"kind": "bearing", "params": {"code": "6612"}},
        )
        self.assertEqual(bad.status_code, 400, bad.text)
        detail = bad.json()["detail"]
        self.assertEqual(detail["suggestions"], ["6012", "6212", "6312"])
        self.assertIn("60", detail["message"])

        # Custom d/D/B envelope works cleanly
        custom = self.client.post(
            "/api/workbench/standard-parts/generate",
            headers=MARKER,
            json={"kind": "bearing", "params": {"code": "6612", "d": 60, "D": 115, "B": 24}},
        )
        self.assertEqual(custom.status_code, 200, custom.text)
        self.assertTrue(custom.json()["compliance_ok"])
        self.assertEqual(custom.json()["instruction"]["features"][0]["profile"]["r"], 57.5)

    def test_all_five_parametric_wizards_and_geometry_guards(self):
        for wizard in standard_parts.wizard_catalog()["wizards"]:
            with self.subTest(wizard=wizard["id"]):
                res = self.client.post(
                    "/api/workbench/standard-parts/generate",
                    headers=MARKER,
                    json={"kind": wizard["id"], "params": wizard["defaults"]},
                )
                self.assertEqual(res.status_code, 200, res.text)
                payload = res.json()
                self.assertTrue(payload["compliance_ok"], payload)
                self.assertEqual(payload["instruction"]["version"], "2.0")
                self.assertEqual(payload["instruction"]["unit"], "mm")

        # Keyed hub thin-wall rejection
        thin = self.client.post(
            "/api/workbench/standard-parts/generate",
            headers=MARKER,
            json={"kind": "keyed_hub", "params": {"outer_d": 32, "length": 20, "bore_d": 25, "key_w": 8, "key_depth": 3.3}},
        )
        self.assertEqual(thin.status_code, 400)
        self.assertIn("壁厚", thin.json()["detail"]["message"])

        # Flanged bushing invalid diameter ordering
        bad_bush = self.client.post(
            "/api/workbench/standard-parts/generate",
            headers=MARKER,
            json={"kind": "flanged_bushing", "params": {"flange_d": 30, "flange_t": 8, "body_d": 36, "body_l": 20, "bore_d": 20}},
        )
        self.assertEqual(bad_bush.status_code, 400)

    def test_part_history_listing_loading_and_path_traversal_protection(self):
        hist_root = self.root / "output" / "history"
        v1 = hist_root / "带凸台底板" / "v1"
        v2 = hist_root / "带凸台底板" / "v2"
        other = hist_root / "old_shaft" / "v1"
        for d in (v1, v2, other):
            d.mkdir(parents=True)
        instr = standard_parts.generate_wizard_instruction("stepped_shaft", standard_parts.wizard_catalog()["wizards"][1]["defaults"])["instruction"]
        (other / "instruction.json").write_text(json.dumps(instr, ensure_ascii=False), encoding="utf-8")
        os.utime(other / "instruction.json", (100, 100))
        (v1 / "instruction.json").write_text(json.dumps(instr, ensure_ascii=False), encoding="utf-8")
        os.utime(v1 / "instruction.json", (200, 200))
        (v2 / "instruction.json").write_text(json.dumps(instr, ensure_ascii=False), encoding="utf-8")
        os.utime(v2 / "instruction.json", (300, 300))
        (v2 / "validation.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
        (v2 / "带凸台底板.sldprt").write_bytes(b"sldprt-bytes")

        with patch.object(run_web, "PROJECT_ROOT", self.root):
            res = self.client.get("/api/workbench/part-history")
            self.assertEqual(res.status_code, 200, res.text)
            parts = res.json()["parts"]
            self.assertEqual([p["name"] for p in parts], ["带凸台底板", "old_shaft"])
            self.assertEqual([v["version"] for v in parts[0]["versions"]], ["v2", "v1"])
            self.assertTrue(parts[0]["versions"][0]["has_sldprt"])
            self.assertTrue(parts[0]["versions"][0]["validation_ok"])

            item = self.client.get("/api/workbench/part-history/带凸台底板/v2")
            self.assertEqual(item.status_code, 200, item.text)
            loaded = item.json()
            self.assertEqual(loaded["instruction"], instr)
            self.assertIn("%E5%B8%A6%E5%87%B8%E5%8F%B0%E5%BA%95%E6%9D%BF", loaded["sldprt_url"])

            # Invalid version & traversal
            self.assertEqual(self.client.get("/api/workbench/part-history/带凸台底板/v0").status_code, 400)
            self.assertIn(self.client.get("/api/workbench/part-history/..%2Fsecret/v1").status_code, (400, 404))
            self.assertEqual(self.client.get("/api/workbench/part-history/missing/v1").status_code, 404)

    def test_html_exposes_wizard_and_history_controls(self):
        html = self.client.get("/").text
        for elem_id in (
            "standardPartWizard", "wizardKind", "wizardFields", "wizardGenerate",
            "wizardSuggestions", "partHistorySection", "partHistoryFilter", "partHistoryRefresh", "partHistoryList",
        ):
            self.assertEqual(html.count(f' id="{elem_id}"'), 1, elem_id)
        self.assertIn('src="/workbench-static/part-wizard.js"', html)
        self.assertEqual(self.client.get("/workbench-static/part-wizard.js").status_code, 200)


if __name__ == "__main__":
    unittest.main()
