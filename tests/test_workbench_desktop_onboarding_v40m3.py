"""Zero-COM Unit, Live Embedded Server & REST API Tests for v4.0-M3:
Native Windows Desktop Shell, First-Run 3-Step Onboarding Wizard & 3 Built-In Open-Source Demos.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import site
import socket
import sys
import tempfile
import unittest
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import run_web  # noqa: E402
from core import app_paths, onboarding_demos  # noqa: E402


def _load_desktop_shell():
    path = ROOT / "tools" / "desktop_shell.py"
    spec = importlib.util.spec_from_file_location("test_desktop_shell_mod", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DesktopShellTests(unittest.TestCase):
    def test_free_port_avoids_bound_socket_and_probe_reports_backend(self):
        ds = _load_desktop_shell()

        # Occupy an ephemeral port and verify find_free_port picks a different available port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
            holder.bind(("127.0.0.1", 0))
            holder.listen(1)
            busy_port = holder.getsockname()[1]
            self.assertFalse(ds.is_port_free(busy_port))
            chosen = ds.find_free_port(busy_port)
            self.assertNotEqual(chosen, busy_port)
            self.assertTrue(ds.is_port_free(chosen))

        probe = ds.run_check_probe("auto", 0)
        self.assertTrue(probe["ok"])
        self.assertEqual(probe["sw_solver_calls"], 0)
        self.assertIn(probe["backend"]["selected_backend"], ("webview", "edge_app", "browser"))

        browser_be = ds.detect_desktop_backend("browser")
        self.assertEqual(browser_be["selected_backend"], "browser")

        splash = ds.build_splash_html("http://127.0.0.1:9999/", "Test Backend")
        self.assertIn("机设 AI", splash)
        self.assertIn("http://127.0.0.1:9999/", splash)

        cmd = ds.build_edge_app_command("msedge.exe", "http://127.0.0.1:9999/", Path("C:/tmp/prof"))
        self.assertEqual(cmd[0], "msedge.exe")
        self.assertIn("--app=http://127.0.0.1:9999/", cmd)

    def test_embedded_server_starts_serves_http_and_shuts_down_cleanly(self):
        from unittest.mock import patch
        from core import part_task

        ds = _load_desktop_shell()
        port = ds.find_free_port(0)
        srv = ds.EmbeddedWorkbenchServer(port=port)
        opener = build_opener(ProxyHandler({}))
        # Isolate _TASKS/web.lock so test succeeds even if a live workbench instance is open on port 8621!
        tmp_tasks_dir = Path(tempfile.mkdtemp(prefix="aimr_v40m3_srv_"))
        self.addCleanup(shutil.rmtree, tmp_tasks_dir, True)
        # Simulate consoleless Windows pythonw.exe where sys.stdout / sys.stderr are None!
        orig_out, orig_err = sys.stdout, sys.stderr
        sys.stdout = None  # type: ignore[assignment]
        sys.stderr = None  # type: ignore[assignment]
        try:
            with patch.object(run_web, "_TASKS", part_task.TaskStore(tmp_tasks_dir / "tasks")):
                srv.start(timeout=15.0)
                req = Request(f"http://127.0.0.1:{port}/api/workbench/demos", headers={"Origin": f"http://127.0.0.1:{port}"})
                with opener.open(req, timeout=3.0) as resp:
                    self.assertEqual(resp.status, 200)
                    data = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(len(data["demos"]), 3)
        finally:
            srv.stop(timeout=6.0)
            if sys.stdout is not orig_out and hasattr(sys.stdout, "close"):
                try:
                    sys.stdout.close()
                except Exception:
                    pass
            sys.stdout, sys.stderr = orig_out, orig_err
        # Port should be cleanly freed after server shutdown
        self.assertTrue(ds.is_port_free(port))


class OnboardingAndBuiltinDemosTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="aimr_v40m3_demo_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.prev_env = os.environ.get(app_paths.ENV_DATA_DIR)
        os.environ[app_paths.ENV_DATA_DIR] = str(self.tmp)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        if self.prev_env is not None:
            os.environ[app_paths.ENV_DATA_DIR] = self.prev_env
        else:
            os.environ.pop(app_paths.ENV_DATA_DIR, None)

    def test_onboarding_state_lifecycle_and_reset(self):
        st0 = onboarding_demos.get_onboarding_state(project_root=ROOT)
        self.assertFalse(st0["completed"])
        self.assertTrue(st0["should_show_wizard"])
        self.assertEqual(st0["readiness"]["demo_count"], 3)
        self.assertTrue(st0["readiness"]["opencascade_ready"])

        st1 = onboarding_demos.update_onboarding_state(
            preferred_mode="ai_assisted",
            completed=True,
            last_demo_id="demo_shaft_45_30211",
            project_root=ROOT,
        )
        self.assertTrue(st1["completed"])
        self.assertFalse(st1["should_show_wizard"])
        self.assertEqual(st1["preferred_mode"], "ai_assisted")
        self.assertIsNotNone(st1["completed_at"])

        with self.assertRaises(ValueError):
            onboarding_demos.update_onboarding_state(preferred_mode="invalid_mode", project_root=ROOT)

        st2 = onboarding_demos.update_onboarding_state(reset=True, project_root=ROOT)
        self.assertFalse(st2["completed"])
        self.assertTrue(st2["should_show_wizard"])

    def test_all_3_builtin_demos_launch_zero_com_with_real_cad_dfm_and_pdf(self):
        demos = onboarding_demos.list_demo_projects()
        self.assertEqual(
            [d["demo_id"] for d in demos],
            ["demo_shaft_45_30211", "demo_sheet_metal_l_bracket", "demo_cnc_servo_plate_6061"],
        )

        # 1. Stepped shaft (exact match to verified SW 2024 mass 2.925 kg)
        r_shaft = onboarding_demos.launch_demo_project("demo_shaft_45_30211", project_root=ROOT)
        self.assertTrue(r_shaft["ok"])
        self.assertEqual(r_shaft["sw_solver_calls"], 0)
        mp_s = r_shaft["occ_build"]["manufacturing"]["mass_properties"]
        self.assertAlmostEqual(mp_s["mass_kg"], 2.9249, places=3)
        self.assertTrue(Path(r_shaft["occ_build"]["step"]).is_file())
        self.assertTrue(Path(r_shaft["drawing"]["pdf_path"]).is_file())
        self.assertGreaterEqual(r_shaft["project"]["artifact_count"], 3)

        # 2. Sheet metal bent L-bracket (with 1:1 flat DXF!)
        r_sm = onboarding_demos.launch_demo_project("demo_sheet_metal_l_bracket", project_root=ROOT)
        self.assertTrue(r_sm["ok"])
        self.assertIsNotNone(r_sm["occ_build"]["flat_dxf"])
        self.assertTrue(Path(r_sm["occ_build"]["flat_dxf"]).is_file())
        self.assertAlmostEqual(r_sm["occ_build"]["sheet_metal_flat_blank"]["flat_blank_length_mm"], 100.461, places=2)
        self.assertTrue(Path(r_sm["drawing"]["pdf_path"]).is_file())
        self.assertGreaterEqual(r_sm["project"]["artifact_count"], 4)

        # 3. CNC 6061 servo plate
        r_cnc = onboarding_demos.launch_demo_project("demo_cnc_servo_plate_6061", project_root=ROOT)
        self.assertTrue(r_cnc["ok"])
        self.assertTrue(Path(r_cnc["occ_build"]["step"]).is_file())
        self.assertIsNotNone(r_cnc["dfm"])
        self.assertTrue(Path(r_cnc["drawing"]["pdf_path"]).is_file())

    def test_rest_api_onboarding_and_demo_launch_and_html(self):
        client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.addCleanup(client.close)

        home = client.get("/")
        self.assertEqual(home.status_code, 200)
        for token in (
            'id="openOnboardingBtn"',
            'id="demoProjectsCard"',
            'id="homeDemoProjectsGrid"',
            'id="onboardingWizardDialog"',
            '/workbench-static/onboarding.js',
        ):
            self.assertIn(token, home.text)

        st = client.get("/api/workbench/onboarding/state")
        self.assertEqual(st.status_code, 200, st.text)
        self.assertTrue(st.json()["should_show_wizard"])

        upd = client.post("/api/workbench/onboarding/state", json={"preferred_mode": "opensource_local", "dismissed": True})
        self.assertEqual(upd.status_code, 200, upd.text)
        self.assertFalse(upd.json()["should_show_wizard"])

        dm = client.get("/api/workbench/demos")
        self.assertEqual(dm.status_code, 200)
        self.assertEqual(len(dm.json()["demos"]), 3)

        bad = client.post("/api/workbench/demos/does_not_exist/launch", json={})
        self.assertEqual(bad.status_code, 400)

        launched = client.post("/api/workbench/demos/demo_cnc_servo_plate_6061/launch", json={"generate_drawing": True, "run_dfm": True})
        self.assertEqual(launched.status_code, 200, launched.text)
        body = launched.json()
        self.assertTrue(body["ok"])
        # Confirm generated GB A3 PDF and STEP are downloadable via REST API
        pdf_dl = client.get(body["drawing"]["download_url"])
        self.assertEqual(pdf_dl.status_code, 200)
        self.assertTrue(pdf_dl.content.startswith(b"%PDF-"))
        step_dl = client.get(body["occ_build"]["urls"]["step"])
        self.assertEqual(step_dl.status_code, 200)
        self.assertIn(b"ISO-10303-21", step_dl.content)


if __name__ == "__main__":
    unittest.main()
