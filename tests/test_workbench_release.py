"""Offline tests for workbench environment doctor, SolidWorks TLB discovery, and release packager."""

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import run_web
from fastapi.testclient import TestClient


def _load_tool(name: str):
    path = Path(run_web.PROJECT_ROOT) / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"test_loaded_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class WorkbenchReleaseAndDoctorTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)

    def test_doctor_endpoint_enforces_local_header_and_reports_checks(self):
        blocked = self.client.get("/api/workbench/doctor")
        self.assertEqual(blocked.status_code, 403)
        ok = self.client.get("/api/workbench/doctor", headers={"X-AIMR-AI-Settings": "1"})
        self.assertEqual(ok.status_code, 200, ok.text)
        data = ok.json()
        self.assertIn("ok", data)
        self.assertIn("checks", data)
        ids = {c["id"] for c in data["checks"]}
        self.assertTrue({"python", "python_packages", "solidworks_tlb", "native_guards", "workbench_files"}.issubset(ids))

    def test_release_packager_excludes_secrets_and_blocks_embedded_keys(self):
        pkg = _load_tool("package_release")
        tmp = Path(tempfile.mkdtemp(prefix="aimr_pkg_test_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        # Build a minimal synthetic project tree with forbidden secrets and bloat
        (tmp / "run_web.py").write_text("# clean app\n", encoding="utf-8")
        (tmp / "requirements-workbench.txt").write_text("fastapi>=0.110\n", encoding="utf-8")
        (tmp / ".env.example").write_text("OPENAI_API_KEY=your_key_here\n", encoding="utf-8")
        (tmp / ".env").write_text("OPENAI_API_KEY=sk-REALKEY12345678901234567890\n", encoding="utf-8")
        (tmp / "src" / "core").mkdir(parents=True)
        (tmp / "src" / "core" / "mod.py").write_text("X = 1\n", encoding="utf-8")
        (tmp / "web" / "workbench").mkdir(parents=True)
        (tmp / "web" / "workbench" / "app.js").write_text("console.log('ok');\n", encoding="utf-8")
        (tmp / ".aimr_tasks").mkdir()
        (tmp / ".aimr_tasks" / "settings.bin").write_bytes(b"secret-dpapi")
        (tmp / "output").mkdir()
        (tmp / "output" / "huge.SLDPRT").write_bytes(b"cad-bytes")

        out_zip = tmp / "dist" / "release.zip"
        built = pkg.build_release_zip(tmp, out_zip, version="0.1.0")
        self.assertTrue(out_zip.is_file())
        self.assertGreaterEqual(built["file_count"], 5)

        with ZipFile(out_zip) as zf:
            names = set(zf.namelist())
            self.assertIn("run_web.py", names)
            self.assertIn(".env.example", names)
            self.assertIn("RELEASE_MANIFEST.json", names)
            self.assertNotIn(".env", names)
            self.assertNotIn(".aimr_tasks/settings.bin", names)
            self.assertNotIn("output/huge.SLDPRT", names)

        verified = pkg.verify_release_zip(out_zip, verify_boot=False)
        self.assertTrue(verified["ok"])

        # Now inject a leaked API key inside src/ and confirm the secret gate aborts packaging!
        (tmp / "src" / "core" / "leaked.py").write_text('KEY = "sk-AbCdEfGhIjKlMnOpQrStUvWxYz123456"\n', encoding="utf-8")
        with self.assertRaises(RuntimeError) as ctx:
            pkg.build_release_zip(tmp, tmp / "dist" / "bad.zip", version="0.1.0")
        self.assertIn("发布安全门禁拦截", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
