"""Open-Source Public Release Governance, Privacy Gate & CI Workflow Verification Tests (v4.0.0)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import site
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_web  # noqa: E402
from core import update_checker  # noqa: E402


def _load_tool(name: str):
    path = ROOT / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"test_oss_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class OpenSourceGovernanceAndPrivacyTests(unittest.TestCase):
    def test_license_and_bilingual_governance_docs_present_and_clean(self):
        lic = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("GNU GENERAL PUBLIC LICENSE", lic)
        self.assertIn("Version 3, 29 June 2007", lic)

        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("GPL", readme)
        self.assertIn("v4.8.0", readme)
        self.assertIn("OpenCASCADE", readme)

        contrib = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertIn("test_workbench_*.py", contrib)
        self.assertIn("GPL-3.0", contrib)

        sec = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
        self.assertIn("DPAPI", sec)
        self.assertIn("AIMR_OFFLINE", sec)

        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [4.8.0]", changelog)
        self.assertIn("## [4.7.0]", changelog)
        self.assertIn("## [4.5.0]", changelog)
        self.assertIn("## [4.4.4]", changelog)
        self.assertIn("## [4.4.3]", changelog)
        self.assertIn("## [4.4.2]", changelog)
        self.assertIn("## [4.4.1]", changelog)
        self.assertIn("## [4.4.0]", changelog)
        self.assertIn("## [4.2.0]", changelog)
        self.assertIn("## [4.1.0]", changelog)
        self.assertIn("## [4.0.0]", changelog)
        self.assertIn("## [3.9.0]", changelog)

        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        for rule in (".env", "!.env.example", "settings.bin", "output/", ".aimr_tasks/", "deliverables/", "*.sqlite3"):
            self.assertIn(rule, gitignore)

    def test_github_actions_ci_and_release_workflows_valid(self):
        ci_p = ROOT / ".github" / "workflows" / "ci.yml"
        rel_p = ROOT / ".github" / "workflows" / "release.yml"
        self.assertTrue(ci_p.is_file())
        self.assertTrue(rel_p.is_file())

        ci_txt = ci_p.read_text(encoding="utf-8")
        self.assertIn("windows-latest", ci_txt)
        self.assertIn("test_workbench_*.py", ci_txt)
        self.assertIn("test_workbench_*.cjs", ci_txt)
        self.assertIn("tools/package_release.py", ci_txt)

        rel_txt = rel_p.read_text(encoding="utf-8")
        self.assertIn("tools/build_windows_installer.py", rel_txt)
        self.assertIn("SHA256SUMS.txt", rel_txt)
        self.assertIn("action-gh-release", rel_txt)

        # Issue templates exist
        self.assertTrue((ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.md").is_file())
        self.assertTrue((ROOT / ".github" / "ISSUE_TEMPLATE" / "feature_request.md").is_file())

    def test_v400_version_alignment_and_zero_privacy_leaks_in_release_payload(self):
        self.assertEqual(update_checker.APP_VERSION, "4.8.0")
        self.assertEqual(run_web.app.version, "4.8.0")
        iss_txt = (ROOT / "installer" / "AIMR_Setup.iss").read_text(encoding="utf-8")
        self.assertIn('#define MyAppVersion "4.8.0"', iss_txt)

        pkg = _load_tool("package_release")
        entries = pkg.collect_release_files(ROOT)
        rels = {rel for rel, _ in entries}
        for must_have in (
            "LICENSE",
            "README.md",
            "CONTRIBUTING.md",
            "SECURITY.md",
            "CHANGELOG.md",
            "src/core/model_adapters.py",
            "src/core/factory_release_pack.py",
            "web/workbench/ai-settings.js",
            "web/workbench/project-workspace.js",
            "assets/workbench.ico",
            "assets/aimr_icon_256.png",
            "assets/aimr_icon_512.png",
            "web/workbench/favicon.ico",
            "web/workbench/icon.svg",
            "web/workbench/mark.png",
            "installer/AIMR_Setup.iss",
            "tools/desktop_shell.py",
            "tools/build_windows_installer.py",
            "启动桌面版.bat",
        ):
            self.assertIn(must_have, rels)

        self.assertIn("SetupIconFile=", iss_txt)
        from fastapi.testclient import TestClient
        client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.addCleanup(client.close)
        fav = client.get("/favicon.ico")
        self.assertEqual(fav.status_code, 200)
        self.assertGreater(len(fav.content), 500)
        home = client.get("/")
        self.assertIn("/workbench-static/favicon.ico", home.text)
        self.assertIn("/workbench-static/icon.svg", home.text)

        # Must pass BOTH secret scanner AND personal user-profile path privacy gate with 0 issues!
        issues = pkg.audit_release_entries(entries)
        self.assertEqual(issues, [], f"Release security/privacy gate failed: {issues}")


if __name__ == "__main__":
    unittest.main()
