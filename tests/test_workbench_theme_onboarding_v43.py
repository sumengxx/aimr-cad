"""Offline integration checks for workbench themes and first-run entry points."""

import base64
from pathlib import Path
import re
import site
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))

from tools import desktop_shell, package_release  # noqa: E402


class WorkbenchThemeHttpTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        import run_web

        self.client = TestClient(
            run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000),
        )
        self.addCleanup(self.client.close)

    def test_theme_assets_are_served_from_the_repo(self):
        assets = {
            "hero-anime.jpg": "image/jpeg",
            "theme-anime.css": "text/css",
            "theme-switcher.js": "javascript",
        }
        for name, media_type in assets.items():
            with self.subTest(name=name):
                response = self.client.get(f"/workbench-static/{name}")
                self.assertEqual(response.status_code, 200)
                self.assertIn(media_type, response.headers["content-type"])
                self.assertEqual(response.content, (ROOT / "web" / "workbench" / name).read_bytes())

    def test_home_wires_theme_and_onboarding_valve_shortcut(self):
        from core import update_checker

        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        html = response.text
        startup = html.index("document.documentElement.dataset.theme = theme")
        self.assertLess(html.index("localStorage.getItem('aimr_theme')"), startup)
        self.assertLess(startup, html.index('<link rel="stylesheet" href="/workbench-static/style.css">'))
        for token in (
            'href="/workbench-static/theme-anime.css"',
            'src="/workbench-static/theme-switcher.js"',
            "mountThemeSwitcher()",
            'id="themeToggleBtn"',
            'id="onboardingWizardDialog"',
            'id="onboardingModal"',
            'id="onboardingDemoGrid"',
            'id="onboardingLaunchValveBtn"',
            'id="occLoadValveAsmBtn"',
            'id="onboardingProgress0" aria-current="step"',
            "晴空下的开源机械工坊 · 零商业授权门槛",
            'id="sidebarVersionFooter"',
            f"v{update_checker.APP_VERSION} · GPL-3.0",
        ):
            self.assertIn(token, html)
        note = "无中转站 AI 额度也能全离线畅玩：内置纯开源 OpenCASCADE 3D 建模、24 件截止止回阀装配与国标 A3 工程图"
        for step in (1, 2):
            with self.subTest(step=step):
                body = html.split(f'id="onboardingStep{step}" hidden>', 1)[1]
                self.assertIn(note, body.split("</p>", 1)[0])
        demos = self.client.get("/api/workbench/demos")
        self.assertEqual(demos.status_code, 200)
        self.assertEqual(len(demos.json()["demos"]), 3)


class WorkbenchThemeDesktopReleaseTests(unittest.TestCase):
    def test_desktop_splash_embeds_the_original_jpeg_with_gradient_fallback(self):
        url = "http://127.0.0.1:8621/"
        html = desktop_shell.build_splash_html(target_url=url, backend_label="本地窗口")
        self.assertIn("机设 AI", html)
        self.assertIn(url, html)
        self.assertIn("本地窗口", html)
        encoded = re.search(r'src="data:image/jpeg;base64,([^"]+)"', html)
        self.assertIsNotNone(encoded)
        self.assertEqual(base64.b64decode(encoded.group(1), validate=True), (ROOT / "assets" / "hero_anime.jpg").read_bytes())
        with tempfile.TemporaryDirectory() as tmp, patch.object(desktop_shell, "ROOT", Path(tmp)):
            fallback = desktop_shell.build_splash_html(url, "本地窗口")
        self.assertNotIn("data:image/jpeg;base64,", fallback)
        self.assertIn('<div class="hero"', fallback)
        self.assertIn("linear-gradient", fallback)
        self.assertIn(url, fallback)

    def test_release_collects_all_theme_assets_and_passes_privacy_gate(self):
        entries = package_release.collect_release_files(ROOT)
        self.assertTrue({
            "web/workbench/hero-anime.jpg",
            "web/workbench/theme-anime.css",
            "web/workbench/theme-switcher.js",
            "assets/hero_anime.jpg",
        }.issubset(dict(entries)))
        self.assertEqual(package_release.audit_release_entries(entries), [])


if __name__ == "__main__":
    unittest.main()
