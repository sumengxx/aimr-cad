"""Tests for runtime identity, safe launcher reuse, and drawing-to-workshop UI."""

from unittest.mock import patch
import shutil
import unittest
from uuid import uuid4

import run_web
from fastapi.testclient import TestClient

from core import workbench_version
from tools import desktop_shell


BASE = "http://127.0.0.1:8621"


class WorkbenchLauncherAndHandoffTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(run_web.app, base_url=BASE, client=("127.0.0.1", 50200))
        self.addCleanup(self.client.close)

    def test_runtime_endpoint_security_and_fingerprint_match(self):
        remote = TestClient(run_web.app, base_url=BASE, client=("192.0.2.9", 50200))
        self.addCleanup(remote.close)
        self.assertEqual(remote.get("/api/workbench/runtime").status_code, 403)

        res = self.client.get("/api/workbench/runtime")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.headers["Cache-Control"], "no-store")
        body = res.json()
        self.assertIsInstance(body["pid"], int)
        self.assertEqual(body["code_fingerprint"], run_web._SERVER_CODE_FINGERPRINT)
        self.assertEqual(body["code_fingerprint"], workbench_version.code_fingerprint(run_web.PROJECT_ROOT))
        self.assertIsInstance(body["busy"], bool)
        self.assertIsInstance(body["guards_pending"], bool)

    def test_code_fingerprint_detects_edits_in_tracked_files(self):
        tmp = run_web.PROJECT_ROOT / "output" / ("fp-fixture-" + uuid4().hex)
        (tmp / "src" / "core").mkdir(parents=True)
        (tmp / "web" / "workbench").mkdir(parents=True)
        self.addCleanup(shutil.rmtree, tmp)
        (tmp / "run_web.py").write_text("x = 1\n", encoding="utf-8")
        (tmp / "src" / "core" / "mod.py").write_text("y = 2\n", encoding="utf-8")
        (tmp / "web" / "workbench" / "app.js").write_text("const z = 3;\n", encoding="utf-8")

        fp1 = workbench_version.code_fingerprint(tmp)
        self.assertEqual(fp1, workbench_version.code_fingerprint(tmp))
        (tmp / "web" / "workbench" / "app.js").write_text("const z = 4;\n", encoding="utf-8")
        fp2 = workbench_version.code_fingerprint(tmp)
        self.assertNotEqual(fp1, fp2)

        (tmp / "src" / "ai").mkdir()
        (tmp / "src" / "ai" / "assembly_spec.py").write_text("z = 5", encoding="utf-8")
        self.assertNotEqual(fp2, workbench_version.code_fingerprint(tmp))

    def test_launcher_reuses_only_the_same_workspace_and_version(self):
        runtime = self.client.get("/api/workbench/runtime").json()
        with (patch.object(desktop_shell, "probe_runtime", return_value=runtime) as probe,
              patch.object(desktop_shell.webbrowser, "open") as browser,
              patch.object(desktop_shell.subprocess, "Popen") as spawn):
            self.assertTrue(desktop_shell.reuse_workbench(8621))
            browser.assert_called_once_with(BASE + "/")
            browser.reset_mock()
            for other in (None, {**runtime, "workspace_id": "another workspace"}):
                probe.return_value = other
                self.assertFalse(desktop_shell.reuse_workbench(8621))
            for flags in ({}, {"busy": True}, {"guards_pending": True}):
                probe.return_value = {**runtime, "code_fingerprint": "old", **flags}
                with self.assertRaisesRegex(RuntimeError, "旧版"):
                    desktop_shell.reuse_workbench(8621)
            browser.assert_not_called()
            spawn.assert_not_called()

    def test_browser_entry_never_force_stops_an_existing_process(self):
        for entry in ("启动工作台.bat", "tools/open_workbench.pyw"):
            script = (run_web.PROJECT_ROOT / entry).read_text(encoding="utf-8").lower()
            self.assertNotRegex(script, r"stop-process|taskkill|os\.kill")
            self.assertIn("desktop_shell", script)

    def test_runtime_marks_occ_build_as_busy(self):
        with run_web.occ_builder._OCC_BUILD_LOCK:
            self.assertTrue(self.client.get("/api/workbench/runtime").json()["busy"])

    def test_html_exposes_drawing_side_by_side_workshop_handoff_controls(self):
        html = self.client.get("/").text
        for elem_id in (
            "drawingToFeatureBuilder", "drawingToFeatureBuilderAI",
            "featureDrawingRefCard", "featureDrawingRef", "featureDrawingRefBack", "featureDrawingRefClose",
        ):
            self.assertEqual(html.count(f' id="{elem_id}"'), 1, elem_id)
        self.assertEqual(self.client.get("/workbench-static/drawing.js").status_code, 200)


if __name__ == "__main__":
    unittest.main()
