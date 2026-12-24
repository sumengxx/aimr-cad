"""Zero-COM Unit & REST API Tests for v4.0-M4:
  - SolidWorks 2020–2025 EN/ZH Multi-Version Compatibility Layer (`src/bridge/sw_compat.py`)
  - Privacy-Safe Offline-Tolerant GitHub Update Checker (`src/core/update_checker.py`)
  - Zero-Python Windows Installer & Inno Setup Builder (`tools/build_windows_installer.py`)
"""

from __future__ import annotations

import importlib.util
import io
import os
from pathlib import Path
import shutil
import site
import sys
import tempfile
import unittest
from urllib.error import HTTPError, URLError
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import run_web  # noqa: E402
from bridge import sw_compat  # noqa: E402
from core import app_paths, update_checker  # noqa: E402


def _load_installer_builder():
    path = ROOT / "tools" / "build_windows_installer.py"
    spec = importlib.util.spec_from_file_location("test_win_installer_builder", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SolidWorksCompatMatrixTests(unittest.TestCase):
    def test_version_parsing_across_2020_to_2025_and_gen_py_markers(self):
        for yr, maj in ((2020, 28), (2021, 29), (2022, 30), (2023, 31), (2024, 32), (2025, 33)):
            p1 = sw_compat.parse_sw_version(f"SOLIDWORKS {yr}")
            self.assertEqual(p1["year"], yr)
            self.assertEqual(p1["major"], maj)
            self.assertTrue(p1["supported"])

            p2 = sw_compat.parse_sw_version(f"{maj}.2.0")
            self.assertEqual(p2["year"], yr)
            self.assertEqual(p2["sp"], 2)
            self.assertTrue(p2["supported"])

            p3 = sw_compat.parse_sw_version(f"{sw_compat.SW_TLB_LIBID}x0x{maj}x0.py")
            self.assertEqual(p3["year"], yr)
            self.assertEqual(p3["major"], maj)

        # Capabilities distinguish SW 2020/2021 fallback vs SW 2022–2025 CreateDefinition
        c2020 = sw_compat.capabilities_for_major(28)
        c2024 = sw_compat.capabilities_for_major(32)
        self.assertTrue(c2020["in_supported_range"])
        self.assertFalse(c2020["sheet_metal_create_definition"])
        self.assertTrue(c2020["sheet_metal_legacy_fallback"])
        self.assertTrue(c2024["sheet_metal_create_definition"])
        self.assertTrue(c2024["opencascade_zero_com_fallback"])

    def test_bilingual_en_zh_and_localized_plane_resolution(self):
        self.assertEqual(sw_compat.resolve_plane_name(["前视基准面", "上视基准面", "右视基准面"], "top"), "上视基准面")
        self.assertEqual(sw_compat.resolve_plane_name(["Front Plane", "Top Plane", "Right Plane"], "right"), "Right Plane")
        self.assertEqual(sw_compat.resolve_plane_name(["Plan de face", "Plan de dessus", "Plan de droite"], "front"), "Plan de face")
        # Unknown locale names fall back cleanly to SW invariant creation order (0=Front, 1=Top, 2=Right)
        self.assertEqual(sw_compat.resolve_plane_name(["Plane_A", "Plane_B", "Plane_C"], "top"), "Plane_B")
        self.assertEqual(sw_compat.resolve_plane_name(["Plane_A", "Plane_B", "Plane_C"], "right"), "Plane_C")

    def test_multiversion_en_zh_drawing_template_ranking_and_marker_selection(self):
        tmp = Path(tempfile.mkdtemp(prefix="aimr_sw_compat_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        # English SW 2023 directory (no gb_a3.drwdot -> picks a3 - iso.drwdot over Drawing.drwdot)
        en_dir = tmp / "sw2023_en"
        en_dir.mkdir()
        (en_dir / "Drawing.drwdot").write_bytes(b"en-generic")
        (en_dir / "a3 - ansi.drwdot").write_bytes(b"en-ansi-a3")
        (en_dir / "a3 - iso.drwdot").write_bytes(b"en-iso-a3")
        picked_en = sw_compat.discover_drawing_template("A3", template_dirs=[en_dir])
        self.assertEqual(picked_en.name, "a3 - iso.drwdot")

        # Chinese GB template beats ISO when both exist
        (en_dir / "gb_a3.drwdot").write_bytes(b"zh-gb-a3")
        picked_gb = sw_compat.discover_drawing_template("A3", template_dirs=[en_dir])
        self.assertEqual(picked_gb.name, "gb_a3.drwdot")

        # gen_py picks newest major or explicitly preferred major
        gen = tmp / "gen_py"
        gen.mkdir()
        (gen / f"{sw_compat.SW_TLB_LIBID}x0x29x0.py").write_text("# sw2021\n", encoding="utf-8")
        (gen / f"{sw_compat.SW_TLB_LIBID}x0x33x0.py").write_text("# sw2025\n", encoding="utf-8")
        self.assertEqual(sw_compat.find_best_gen_py_marker(gen).name, f"{sw_compat.SW_TLB_LIBID}x0x33x0.py")
        self.assertEqual(sw_compat.find_best_gen_py_marker(gen, preferred_major=29).name, f"{sw_compat.SW_TLB_LIBID}x0x29x0.py")

        # Zero-COM live inspection succeeds cleanly
        rep = sw_compat.inspect_solidworks_compatibility(ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["sw_solver_calls"], 0)
        self.assertEqual(rep["supported_years"], [2020, 2021, 2022, 2023, 2024, 2025])


class UpdateCheckerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="aimr_upd_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.prev_data = os.environ.get(app_paths.ENV_DATA_DIR)
        self.prev_off = os.environ.get(update_checker.ENV_OFFLINE)
        os.environ[app_paths.ENV_DATA_DIR] = str(self.tmp)
        os.environ.pop(update_checker.ENV_OFFLINE, None)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        if self.prev_data is not None:
            os.environ[app_paths.ENV_DATA_DIR] = self.prev_data
        else:
            os.environ.pop(app_paths.ENV_DATA_DIR, None)
        if self.prev_off is not None:
            os.environ[update_checker.ENV_OFFLINE] = self.prev_off
        else:
            os.environ.pop(update_checker.ENV_OFFLINE, None)

    def test_semver_precedence_and_repo_validation(self):
        self.assertEqual(update_checker.compare_versions("4.0.0-m3", "4.0.0-m4"), -1)
        self.assertEqual(update_checker.compare_versions("4.0.0-m4", "4.0.0"), -1)
        self.assertEqual(update_checker.compare_versions("4.0.0", "v4.0.0"), 0)
        self.assertEqual(update_checker.compare_versions("4.1.0", "4.0.9"), 1)
        self.assertEqual(update_checker.compare_versions("4.0.0-m2", "4.0.0-m10"), -1)
        with self.assertRaises(ValueError):
            update_checker.resolve_github_repo("https://evil.example/a/b")

    def test_offline_optout_cache_ttl_newer_release_and_hostile_url_sanitization(self):
        # 1. AIMR_OFFLINE=1 blocks network completely
        os.environ[update_checker.ENV_OFFLINE] = "1"
        called = {"n": 0}

        def _boom(url, timeout):
            called["n"] += 1
            raise AssertionError("Should never call network when AIMR_OFFLINE=1")

        off_res = update_checker.check_for_updates(fetcher=_boom, project_root=ROOT)
        self.assertEqual(off_res["status"], "disabled_offline")
        self.assertFalse(off_res["network_called"])
        self.assertEqual(called["n"], 0)
        os.environ.pop(update_checker.ENV_OFFLINE, None)

        # 2. Mocked newer release + hostile html_url -> sanitized to GitHub releases URL + cached!
        def _newer(url, timeout):
            called["n"] += 1
            return {
                "tag_name": "v4.0.0",
                "html_url": "https://evil-phishing.example/download.exe",
                "body": "Public v4.0.0 GPL-3.0 release!",
                "published_at": "2026-12-10T00:00:00Z",
            }

        r1 = update_checker.check_for_updates(current_version="4.0.0-m4", fetcher=_newer, project_root=ROOT)
        self.assertEqual(r1["status"], "update_available")
        self.assertTrue(r1["update_available"])
        self.assertEqual(r1["latest_version"], "4.0.0")
        self.assertTrue(r1["release_url"].startswith("https://github.com/"))
        self.assertEqual(called["n"], 1)

        # Second call hits TTL cache (zero extra network calls!)
        r2 = update_checker.check_for_updates(current_version="4.0.0-m4", fetcher=_newer, project_root=ROOT)
        self.assertTrue(r2["from_cache"])
        self.assertFalse(r2["network_called"])
        self.assertEqual(called["n"], 1)

        # 3. 404 and network errors degrade gracefully (ok=True, never crashes!)
        def _404(url, timeout):
            raise HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))

        r404 = update_checker.check_for_updates(force_refresh=True, fetcher=_404, project_root=ROOT)
        self.assertTrue(r404["ok"])
        self.assertEqual(r404["status"], "no_release_yet")

        def _offline(url, timeout):
            raise URLError("DNS unreachable")

        r_net = update_checker.check_for_updates(force_refresh=True, fetcher=_offline, project_root=ROOT)
        self.assertTrue(r_net["ok"])
        self.assertEqual(r_net["status"], "offline_or_unreachable")


class WindowsInstallerBuilderAndRestTests(unittest.TestCase):
    def test_installer_probe_and_zero_python_embedded_bundle_build(self):
        wb = _load_installer_builder()
        probe = wb.run_check_probe(ROOT, version="4.0.0-m4")
        self.assertTrue(probe["ok"])
        self.assertTrue(probe["iss_exists"])
        self.assertEqual(probe["security_issues"], [])
        self.assertEqual(probe["sw_solver_calls"], 0)

        # Build a synthetic embeddable Python ZIP and run portable-bundle staging end-to-end
        tmp = Path(tempfile.mkdtemp(prefix="aimr_inst_kit_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        fake_embed_zip = tmp / "python-3.13-embed-amd64.zip"
        with ZipFile(fake_embed_zip, "w") as zf:
            zf.writestr("python.exe", b"MZ-FAKE")
            zf.writestr("pythonw.exe", b"MZ-FAKE-W")
            zf.writestr("python313._pth", "python313.zip\n.\n#import site\n")

        out_dir = tmp / "out"
        built = wb.build_windows_installer(
            project_root=ROOT,
            version="4.0.0-m4",
            mode="portable-bundle",
            out_dir=out_dir,
            embed_python=fake_embed_zip,
        )
        self.assertTrue(built["ok"])
        self.assertEqual(built["artifact_kind"], "portable_installer_kit_zip")
        self.assertTrue(built["stage"]["embedded_runtime"]["embedded_python"])

        kit_zip = Path(built["output_path"])
        self.assertTrue(kit_zip.is_file())
        with ZipFile(kit_zip, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("AIMR_Desktop.cmd", names)
            self.assertIn("AIMR_Desktop.vbs", names)
            self.assertIn("installer/AIMR_Setup.iss", names)
            self.assertIn("python-embed/python313._pth", names)
            self.assertIn("python-embed/sitecustomize.py", names)
            self.assertNotIn(".env", names)
            self.assertNotIn(".aimr_tasks/settings.bin", names)
            pth_content = zf.read("python-embed/python313._pth").decode("utf-8")
            self.assertIn("../src", pth_content)
            self.assertIn("../site-packages", pth_content)
            self.assertIn("import site", pth_content)
            self.assertNotIn("#import site", pth_content)
            sc_content = zf.read("python-embed/sitecustomize.py").decode("utf-8")
            self.assertIn("site.addsitedir", sc_content)
            self.assertIn("pywin32_system32", sc_content)
            manifest_text = zf.read("INSTALLER_STAGE_MANIFEST.json").decode("utf-8")
            self.assertIn('"embed_dir": "python-embed"', manifest_text)
            self.assertNotRegex(manifest_text, r"(?i)[A-Z]:[/\\]Users[/\\]")

    def test_wheelhouse_abi_guard_isolated_env_and_batch_embed_priority(self):
        wb = _load_installer_builder()
        wheels = [
            Path("numpy-2.2.0-cp313-cp313-win_amd64.whl"),
            Path("pydantic_core-2.27.0-cp313-cp313-win_amd64.whl"),
            Path("cryptography-44.0.0-cp39-abi3-win_amd64.whl"),
            Path("fastapi-0.115.0-py3-none-any.whl"),
        ]
        self.assertEqual(wb.validate_wheelhouse_abi(wheels, "3.13"), [])
        bad = [*wheels, Path("scipy-1.14.0-cp310-cp310-win_amd64.whl")]
        mismatches = wb.validate_wheelhouse_abi(bad, "3.13")
        self.assertEqual(len(mismatches), 1)
        self.assertIn("cp310", mismatches[0])

        tmp = Path(tempfile.mkdtemp(prefix="aimr_iso_env_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        iso_env = wb.build_isolated_zero_python_env(tmp / "stage", tmp / "data")
        self.assertEqual(iso_env["AIMR_OFFLINE"], "1")
        self.assertNotIn("python", iso_env["PATH"].lower())
        self.assertNotIn("PYTHONPATH", iso_env)
        self.assertNotIn("PYTHONHOME", iso_env)

        desktop_bat = (ROOT / "启动桌面版.bat").read_text(encoding="utf-8")
        self.assertIn(r"python-embed\pythonw.exe", desktop_bat)
        self.assertLess(desktop_bat.index(r"python-embed\pythonw.exe"), desktop_bat.index(r".venv\Scripts\pythonw.exe"))

    def test_rest_endpoints_sw_compat_updates_and_html(self):
        tmp = Path(tempfile.mkdtemp(prefix="aimr_v40m4_rest_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        prev_data = os.environ.get(app_paths.ENV_DATA_DIR)
        prev_off = os.environ.get(update_checker.ENV_OFFLINE)
        os.environ[app_paths.ENV_DATA_DIR] = str(tmp)
        os.environ[update_checker.ENV_OFFLINE] = "1"
        try:
            client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
            self.addCleanup(client.close)

            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            for token in (
                'id="openSystemCompatBtn"',
                'id="systemCompatDialog"',
                'id="checkUpdatesBtn"',
                '/workbench-static/update-badge.js',
            ):
                self.assertIn(token, home.text)

            sw_r = client.get("/api/workbench/sw-compat")
            self.assertEqual(sw_r.status_code, 200, sw_r.text)
            sw_data = sw_r.json()
            self.assertEqual(sw_data["supported_years"], [2020, 2021, 2022, 2023, 2024, 2025])
            self.assertEqual(sw_data["sw_solver_calls"], 0)

            upd_r = client.get("/api/workbench/updates/check")
            self.assertEqual(upd_r.status_code, 200, upd_r.text)
            self.assertEqual(upd_r.json()["status"], "disabled_offline")
        finally:
            if prev_data is not None:
                os.environ[app_paths.ENV_DATA_DIR] = prev_data
            else:
                os.environ.pop(app_paths.ENV_DATA_DIR, None)
            if prev_off is not None:
                os.environ[update_checker.ENV_OFFLINE] = prev_off
            else:
                os.environ.pop(update_checker.ENV_OFFLINE, None)


if __name__ == "__main__":
    unittest.main()
