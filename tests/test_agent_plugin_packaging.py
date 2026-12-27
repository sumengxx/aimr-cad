# -*- coding: utf-8 -*-
"""Verification & GitHub-hygiene tests for the cross-agent AIMR CAD Plugin (`aimr-cad`)."""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "plugin"
CLAUDE_DIR = ROOT / ".claude-plugin"
INSTALLER = ROOT / "tools" / "install_agent_plugin.py"

sys.path.insert(0, str(ROOT / "tools"))
import install_agent_plugin as installer  # noqa: E402

ALLOWED_AGY_PLUGIN_KEYS = {
    "name",
    "displayName",
    "description",
    "version",
    "author",
    "homepage",
    "repository",
    "logo",
    "suggestedPrompts",
    "disabled",
}

FORBIDDEN_LEAK_PATTERNS = (
    re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+(?!<)[A-Za-z0-9_\u4e00-\u9fff.-]+", re.IGNORECASE),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
)


class AgentPluginPackagingTests(unittest.TestCase):
    def test_antigravity_plugin_manifest_schema_and_assets(self):
        manifest_path = PLUGIN_DIR / "plugin.json"
        self.assertTrue(manifest_path.is_file(), "plugin/plugin.json missing")
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        unknown = set(data.keys()) - ALLOWED_AGY_PLUGIN_KEYS
        self.assertEqual(unknown, set(), f"Unknown top-level fields in plugin.json: {unknown}")
        self.assertRegex(data["name"], r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
        self.assertTrue(data["description"].strip())
        logo_rel = data.get("logo")
        self.assertTrue(logo_rel and not Path(logo_rel).is_absolute() and "://" not in logo_rel)
        self.assertTrue((PLUGIN_DIR / logo_rel).is_file(), f"Missing logo asset: {logo_rel}")
        prompts = data.get("suggestedPrompts") or []
        self.assertTrue(1 <= len(prompts) <= 3)

    def test_claude_plugin_manifests_and_relative_targets(self):
        p_json = json.loads((CLAUDE_DIR / "plugin.json").read_text(encoding="utf-8"))
        m_json = json.loads((CLAUDE_DIR / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(p_json["name"], "aimr-cad")
        self.assertTrue((CLAUDE_DIR / p_json["skills"]).is_dir())
        self.assertTrue((CLAUDE_DIR / p_json["mcpServers"]).is_file())
        self.assertEqual(m_json["plugins"][0]["name"], "aimr-cad")

    def test_rules_and_skills_frontmatter_contract(self):
        rules = (PLUGIN_DIR / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertFalse(rules.lstrip().startswith("---"), "plugin/rules/AGENTS.md must NOT have YAML frontmatter")
        self.assertIn("Zero Silent Guessing", rules)
        self.assertIn("Editable Mates", rules)

        expected_skills = {
            "cad-drawing-reconstruction",
            "cad-editable-assembly",
            "cad-gb-standards-and-verify",
        }
        found_skills = set()
        for skill_md in (PLUGIN_DIR / "skills").glob("*/SKILL.md"):
            folder = skill_md.parent.name
            found_skills.add(folder)
            text = skill_md.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"), f"{skill_md} must begin with YAML frontmatter")
            fm = text.split("---", 2)[1]
            self.assertIn(f"name: {folder}", fm)
            self.assertIn("description:", fm)
        self.assertEqual(found_skills, expected_skills)

    def test_installer_doctor_and_all_four_targets_in_tempdir(self):
        doctor = installer.run_doctor()
        self.assertTrue(doctor["ok"])
        self.assertEqual(len(doctor["skills"]), 3)

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ws = base / "my_cad_project"
            ws.mkdir()

            # 1. Antigravity (dry-run writes nothing, real install writes complete bundle)
            agy_dir = base / "agy_plugin"
            dry = installer.install_antigravity(
                profile="full", python_exe=sys.executable, workspace_dir=str(ws), dest=agy_dir, dry_run=True
            )
            self.assertTrue(dry["dry_run"])
            self.assertFalse(agy_dir.exists())

            real = installer.install_antigravity(
                profile="full", python_exe=sys.executable, workspace_dir=str(ws), dest=agy_dir, dry_run=False
            )
            self.assertTrue((agy_dir / "plugin.json").is_file())
            self.assertTrue((agy_dir / "assets" / "logo.png").is_file())
            self.assertTrue((agy_dir / "rules" / "AGENTS.md").is_file())
            self.assertTrue((agy_dir / "skills" / "cad-drawing-reconstruction" / "SKILL.md").is_file())
            mcp = json.loads((agy_dir / "mcp_config.json").read_text(encoding="utf-8"))
            self.assertIn("aimr-cad-plugin", mcp["mcpServers"])
            entry = mcp["mcpServers"]["aimr-cad-plugin"]
            self.assertEqual(entry["env"]["AIMR_USER_WORKSPACE"], str(ws.resolve()))
            self.assertIn("--profile", entry["args"])
            self.assertIn("full", entry["args"])
            self.assertGreaterEqual(len(real["files_written"]), 8)

            # 2. Codex (including safe idempotent config.toml auto-merge + backup)
            codex_home = base / "codex_home"
            codex_dir = codex_home / "skills"
            codex_cfg = codex_home / "config.toml"
            codex_home.mkdir()
            codex_cfg.write_text('# User Codex config\nmodel = "gpt-5"\n\n[mcp_servers."other"]\ncommand = "echo"\n', encoding="utf-8")
            codex_res = installer.install_codex(
                profile="solidworks",
                python_exe=sys.executable,
                workspace_dir=str(ws),
                dest=codex_dir,
                dry_run=False,
                write_codex_config=True,
                codex_config_path=codex_cfg,
            )
            self.assertTrue((codex_dir / "cad-drawing-reconstruction" / "SKILL.md").is_file())
            self.assertTrue((codex_dir / "aimr-cad-mcp-snippet.toml").is_file())
            self.assertIn('mcp_servers."aimr-solidworks-agent"', codex_res["codex_config_toml_snippet"])
            self.assertTrue(codex_res["codex_config"]["updated"])
            self.assertTrue((codex_home / "config.toml.bak").is_file())
            import tomllib
            parsed_cfg = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
            self.assertEqual(parsed_cfg["model"], "gpt-5")
            self.assertIn("other", parsed_cfg["mcp_servers"])
            self.assertIn("aimr-solidworks-agent", parsed_cfg["mcp_servers"])
            # Re-running must be idempotent (replaces existing block without duplicating headers)
            codex_res2 = installer.install_codex(
                profile="solidworks",
                python_exe=sys.executable,
                workspace_dir=str(ws),
                dest=codex_dir,
                dry_run=False,
                write_codex_config=True,
                codex_config_path=codex_cfg,
            )
            self.assertTrue(codex_res2["codex_config"]["replaced_existing"])
            self.assertEqual(codex_cfg.read_text(encoding="utf-8").count('[mcp_servers."aimr-solidworks-agent"]'), 1)
            # Negative control: broken TOML must be refused rather than silently overwritten
            bad_cfg = base / "bad_config.toml"
            bad_cfg.write_text("model = [unclosed\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                installer.install_codex(
                    profile="full",
                    python_exe=sys.executable,
                    workspace_dir=str(ws),
                    dest=codex_dir,
                    dry_run=False,
                    write_codex_config=True,
                    codex_config_path=bad_cfg,
                )

            # 3. Claude Code
            claude_res = installer.install_claude(
                profile="open", python_exe=sys.executable, workspace_dir=str(ws), dest=ws, dry_run=False
            )
            self.assertEqual(claude_res["server_name"], "ai-modeling-robot")
            c_mcp = json.loads((ws / ".mcp.json").read_text(encoding="utf-8"))
            self.assertIn("ai-modeling-robot", c_mcp["mcpServers"])

            # 4. Cursor
            cur_dir = base / "cursor_ws"
            cur_dir.mkdir()
            installer.install_cursor(
                profile="full", python_exe=sys.executable, workspace_dir=str(cur_dir), dest=cur_dir, dry_run=False
            )
            self.assertTrue((cur_dir / ".cursor" / "mcp.json").is_file())
            self.assertTrue((cur_dir / ".cursor" / "rules" / "aimr-cad.mdc").is_file())

    def test_installer_cli_print_and_check(self):
        proc_chk = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(INSTALLER), "--check", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=True,
        )
        data_chk = json.loads(proc_chk.stdout)
        self.assertTrue(data_chk["ok"])

        proc_pr = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(INSTALLER), "--target", "print", "--profile", "full"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=True,
        )
        data_pr = json.loads(proc_pr.stdout)
        self.assertEqual(data_pr["server_name"], "aimr-cad-plugin")
        self.assertIn("aimr-cad-plugin", data_pr["mcp_json"]["mcpServers"])

    def test_plugin_files_have_no_personal_paths_or_secrets(self):
        scan_files = [
            *PLUGIN_DIR.rglob("*"),
            *CLAUDE_DIR.rglob("*"),
            INSTALLER,
            ROOT / "install.ps1",
            ROOT / "install.sh",
            ROOT / "requirements-plugin.txt",
            ROOT / ".github" / "workflows" / "plugin-ci.yml",
            ROOT / "docs" / "SolidWorks Agent 插件.md",
            ROOT / "README.md",
            ROOT / "CHANGELOG.md",
        ]
        for path in scan_files:
            if not path.is_file() or path.suffix.lower() in {".png", ".jpg", ".ico", ".webp"}:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for pat in FORBIDDEN_LEAK_PATTERNS:
                match = pat.search(text)
                self.assertIsNone(match, f"Sensitive or personal path leak in {path}: {match.group(0) if match else ''}")

    def test_one_line_bootstrap_installers_ascii_and_syntax(self):
        ps1 = ROOT / "install.ps1"
        sh = ROOT / "install.sh"
        self.assertTrue(ps1.is_file(), "install.ps1 missing")
        self.assertTrue(sh.is_file(), "install.sh missing")

        # Keep both bootstrap installers strictly ASCII (PowerShell 5.1 UTF-8 safety + portable POSIX sh)
        ps1_bytes = ps1.read_bytes()
        sh_bytes = sh.read_bytes()
        ps1_bytes.decode("ascii")
        sh_bytes.decode("ascii")
        # Shell script must strictly use LF endings for macOS/Linux curl | bash
        self.assertNotIn(b"\r\n", sh_bytes, "install.sh must use LF line endings only")
        self.assertIn(b"sumengxx/aimr-cad", ps1_bytes)
        self.assertIn(b"sumengxx/aimr-cad", sh_bytes)
        # PowerShell 5.1 `irm ... | iex` rejects top-level [ValidateSet(...)] / [CmdletBinding()]
        self.assertNotIn(b"[ValidateSet(", ps1_bytes)
        self.assertNotIn(b"[CmdletBinding(", ps1_bytes)

        if sys.platform == "win32":
            # Verify PowerShell AST parses with zero syntax errors
            cmd = [
                "powershell",
                "-NoProfile",
                "-Command",
                (
                    f"$t=$null; $e=$null; "
                    f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$t, [ref]$e); "
                    f"if ($e.Count -gt 0) {{ $e | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}"
                ),
            ]
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=20)
        else:
            subprocess.run(["bash", "-n", str(sh)], check=True, capture_output=True, text=True, timeout=20)


if __name__ == "__main__":
    unittest.main()
