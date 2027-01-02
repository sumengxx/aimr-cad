#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cross-Agent Installer & Environment Doctor for AIMR Mechanical CAD Plugin (`aimr-cad`).

Zero third-party dependencies (Python 3.10+ stdlib only). Supports:
  - Antigravity : ~/.gemini/config/plugins/aimr-cad/ (plugin.json + mcp_config.json + skills + rules + logo)
  - DeepSeek DSH: ~/.dsh/skills/cad-* + safe idempotent ~/.dsh/cordis.patch.yml (@deepseek-ai/dsh-mcp-client)
  - Codex       : ~/.codex/skills/cad-* + ready-to-paste ~/.codex/config.toml MCP block
  - Claude Code : project .mcp.json + plugin/marketplace instructions
  - Cursor      : .cursor/mcp.json + .cursor/rules/aimr-cad.mdc
  - Print-only  : JSON + TOML + DSH Cordis YAML snippets with resolved local paths

Safety guarantees:
  - Never modifies Antigravity's ~/.gemini/config/config.json or any secrets/.env file.
  - Never writes personal paths back into the AIMR source repository.
  - Supports --dry-run and --dest for isolated testing and CI verification.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tomllib
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SRC = REPO_ROOT / "plugin"
CLAUDE_PLUGIN_SRC = REPO_ROOT / ".claude-plugin"
MCP_SERVER_SCRIPT = REPO_ROOT / "tools" / "mcp_server.py"

VALID_PROFILES = ("full", "open", "solidworks")
PROFILE_SERVER_NAMES = {
    "full": "aimr-cad-plugin",
    "open": "ai-modeling-robot",
    "solidworks": "aimr-solidworks-agent",
}

CORE_MODULES = (
    ("pydantic", "Schema & contract validation"),
    ("jsonschema", "JSON Schema validation"),
    ("PIL", "Drawing zoom-crop & image inspection (Pillow)"),
    ("fitz", "Vector & raster PDF drawing reader (PyMuPDF)"),
    ("numpy", "Geometry & numerical kernel"),
    ("matplotlib", "GB/T A3 vector PDF drawings & plots"),
    ("gmsh", "OpenCASCADE 3D B-rep CAD & C3D10 meshing"),
    ("scipy", "3D C3D10 FEA, GCS kinematics & SIMP topology"),
)


def get_plugin_version() -> str:
    manifest = PLUGIN_SRC / "plugin.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            ver = str(data.get("version") or "").strip()
            if ver:
                return ver
        except Exception:
            pass
    return "0.0.0"


def _detect_existing_workspace_from_mcp_json(path: Path, server_name: str) -> str | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        entry = (data.get("mcpServers") or {}).get(server_name) or {}
        ws = (entry.get("env") or {}).get("AIMR_USER_WORKSPACE")
        if isinstance(ws, str) and ws.strip():
            return ws.strip()
    except Exception:
        return None
    return None


def _detect_existing_workspace_from_codex_toml(path: Path, server_name: str) -> str | None:
    if not path.is_file():
        return None
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        entry = (data.get("mcp_servers") or {}).get(server_name) or {}
        ws = (entry.get("env") or {}).get("AIMR_USER_WORKSPACE")
        if isinstance(ws, str) and ws.strip():
            return ws.strip()
    except Exception:
        return None
    return None


def _detect_existing_workspace_from_dsh_yaml(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        txt = path.read_text(encoding="utf-8")
        m = re.search(r"AIMR_USER_WORKSPACE:\s*'((?:[^']|'')+)'", txt)
        if m:
            return m.group(1).replace("''", "'").strip()
    except Exception:
        return None
    return None


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _detect_solidworks_pids() -> list[int]:
    if os.name != "nt":
        return []
    ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not ps.is_file():
        return []
    cmd = [
        str(ps),
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        "ConvertTo-Json -Compress -InputObject @(Get-Process -Name SLDWORKS -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = (proc.stdout or "").strip()
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, int):
            return [data]
        if isinstance(data, list):
            return [int(x) for x in data if isinstance(x, (int, str)) and str(x).isdigit()]
    except Exception:
        return []
    return []


def build_mcp_server_entry(
    *,
    profile: str = "full",
    python_exe: str | None = None,
    workspace_dir: str | None = None,
    resolved: bool = True,
) -> tuple[str, dict[str, Any]]:
    if profile not in VALID_PROFILES:
        raise ValueError(f"Unsupported profile: {profile!r} (choose from {VALID_PROFILES})")
    server_name = PROFILE_SERVER_NAMES[profile]
    cmd = str(Path(python_exe).resolve()) if (python_exe and resolved) else (sys.executable if resolved else "python")
    script = str(MCP_SERVER_SCRIPT.resolve()) if resolved else "<AIMR_ROOT>/tools/mcp_server.py"
    args = ["-B", "-X", "utf8", script, "--profile", profile]
    env: dict[str, str] = {"PYTHONUTF8": "1", "AIMR_OFFLINE": "1"}
    if workspace_dir:
        ws = str(Path(workspace_dir).expanduser().resolve())
        args.extend(["--workspace-dir", ws])
        env["AIMR_USER_WORKSPACE"] = ws
    entry = {"command": cmd, "args": args, "env": env}
    return server_name, entry


def format_codex_toml(server_name: str, entry: dict[str, Any]) -> str:
    def _toml_str(val: str) -> str:
        return json.dumps(str(val), ensure_ascii=False)

    args_toml = ", ".join(_toml_str(a) for a in entry["args"])
    lines = [
        f'[mcp_servers."{server_name}"]',
        f'command = {_toml_str(entry["command"])}',
        f"args = [{args_toml}]",
        "",
        f'[mcp_servers."{server_name}".env]',
    ]
    for k, v in entry.get("env", {}).items():
        lines.append(f"{k} = {_toml_str(v)}")
    return "\n".join(lines) + "\n"


_DSH_BEGIN_MARKER = "# >>> aimr-cad-mcp >>>"
_DSH_END_MARKER = "# <<< aimr-cad-mcp <<<"


def format_dsh_cordis_patch_yaml(server_name: str, entry: dict[str, Any]) -> str:
    """Format a DeepSeek Harness (DSH) cordis.patch.yml stdio MCP block for @deepseek-ai/dsh-mcp-client."""
    def _yaml_sq(val: str) -> str:
        return "'" + str(val).replace("'", "''") + "'"

    dsh_srv = re.sub(r"[^a-zA-Z0-9_]+", "_", server_name).strip("_") or "aimr_cad"
    lines = [
        _DSH_BEGIN_MARKER,
        "- insert:",
        "    - id: aimr-cad-mcp",
        "      name: '@deepseek-ai/dsh-mcp-client'",
        "      config:",
        f"        serverName: {dsh_srv}",
        "        transport: stdio",
        f"        command: {_yaml_sq(entry['command'])}",
        "        args:",
    ]
    for a in entry.get("args", []):
        lines.append(f"          - {_yaml_sq(a)}")
    env_map = entry.get("env") or {}
    if env_map:
        lines.append("        env:")
        for k, v in env_map.items():
            lines.append(f"          {k}: {_yaml_sq(v)}")
    lines.append(_DSH_END_MARKER)
    return "\n".join(lines) + "\n"


def _merge_dsh_cordis_patch_yaml(
    path: Path,
    yaml_snippet: str,
    *,
    dry_run: bool,
) -> dict[str, Any]:
    """Safely and idempotently merge the managed aimr-cad-mcp block into a DSH cordis.patch.yml file."""
    existing_text = ""
    if path.is_file():
        existing_text = path.read_text(encoding="utf-8")

    block_re = re.compile(
        rf"{re.escape(_DSH_BEGIN_MARKER)}[\s\S]*?{re.escape(_DSH_END_MARKER)}\n?",
        re.MULTILINE,
    )
    replaced = bool(block_re.search(existing_text))
    cleaned = block_re.sub("", existing_text).rstrip()
    merged = (cleaned + "\n\n" + yaml_snippet.strip() + "\n") if cleaned else (yaml_snippet.strip() + "\n")

    backup_path: str | None = None
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and existing_text.strip():
            bak = path.with_suffix(path.suffix + ".bak")
            shutil.copy2(path, bak)
            backup_path = str(bak)
        path.write_text(merged, encoding="utf-8")

    return {
        "config_path": str(path),
        "updated": True,
        "replaced_existing": replaced,
        "backup_path": backup_path,
    }


def run_doctor() -> dict[str, Any]:
    bundle_checks = {
        "plugin_json": (PLUGIN_SRC / "plugin.json").is_file(),
        "mcp_config_json": (PLUGIN_SRC / "mcp_config.json").is_file(),
        "rules_agents_md": (PLUGIN_SRC / "rules" / "AGENTS.md").is_file(),
        "logo_png": (PLUGIN_SRC / "assets" / "logo.png").is_file(),
        "claude_plugin_json": (CLAUDE_PLUGIN_SRC / "plugin.json").is_file(),
        "mcp_server_py": MCP_SERVER_SCRIPT.is_file(),
    }
    skills_dir = PLUGIN_SRC / "skills"
    skills = sorted(p.parent.name for p in skills_dir.glob("*/SKILL.md")) if skills_dir.is_dir() else []

    modules = {name: _has_module(name) for name, _ in CORE_MODULES}
    missing_core = [name for name, ok in modules.items() if not ok]
    has_win32com = _has_module("win32com") if os.name == "nt" else False
    pywin32_source = "site-packages" if has_win32com else "missing"
    if os.name == "nt" and not has_win32com:
        local_pywin32 = REPO_ROOT / "output" / "p1_runtime" / "pywin32"
        if (local_pywin32 / "win32com").is_dir() or (local_pywin32 / "win32").is_dir():
            has_win32com = True
            pywin32_source = "output/p1_runtime/pywin32"
    sw_pids = _detect_solidworks_pids()

    ready_open = all(bundle_checks.values()) and len(skills) >= 3 and not missing_core
    ready_solidworks = (os.name == "nt") and has_win32com and modules.get("PIL", False)
    recommended_profile = "full" if (ready_open and ready_solidworks) else ("open" if ready_open else "solidworks")

    return {
        "ok": all(bundle_checks.values()) and len(skills) >= 3,
        "plugin_version": get_plugin_version(),
        "platform": platform.system(),
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "repo_root": str(REPO_ROOT),
        "bundle_checks": bundle_checks,
        "skills": skills,
        "modules": modules,
        "missing_core_modules": missing_core,
        "solidworks_com_ready": ready_solidworks,
        "pywin32_source": pywin32_source,
        "solidworks_live_pids": sw_pids,
        "ready_open_profile": ready_open,
        "recommended_profile": recommended_profile,
    }


def _copy_tree_files(src_dir: Path, dst_dir: Path, *, dry_run: bool) -> list[str]:
    copied: list[str] = []
    for item in sorted(src_dir.rglob("*")):
        if item.is_dir():
            continue
        rel = item.relative_to(src_dir)
        target = dst_dir / rel
        copied.append(str(target))
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
    return copied


def _write_json_file(path: Path, payload: dict[str, Any], *, dry_run: bool) -> str:
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return str(path)


def _merge_mcp_json(path: Path, server_name: str, entry: dict[str, Any], *, dry_run: bool) -> str:
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    if not isinstance(existing, dict):
        existing = {}
    servers = existing.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    servers[server_name] = entry
    existing["mcpServers"] = servers
    return _write_json_file(path, existing, dry_run=dry_run)


def _merge_codex_config_toml(
    path: Path,
    server_name: str,
    toml_snippet: str,
    *,
    dry_run: bool,
) -> dict[str, Any]:
    """Safely and idempotently merge `[mcp_servers."<server_name>"]` (+ `.env`) into Codex config.toml.

    Preserves unrelated tables and user comments, validates TOML syntax with stdlib `tomllib`
    before and after merging, and creates a `.bak` backup when updating an existing file.
    """
    existing_text = ""
    if path.is_file():
        existing_text = path.read_text(encoding="utf-8")
        if existing_text.strip():
            try:
                tomllib.loads(existing_text)
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"Refusing to modify invalid TOML file {path}: {exc}") from exc

    # Strip any prior [mcp_servers."<server_name>"] or [mcp_servers.<server_name>] (+ .env) blocks
    esc = re.escape(server_name)
    target_hdr_re = re.compile(
        rf'^\s*\[\s*mcp_servers\.(?:"{esc}"|{esc})(?:\.env)?\s*\]\s*(?:#.*)?$'
    )
    any_hdr_re = re.compile(r"^\s*\[.+\]\s*(?:#.*)?$")

    kept_lines: list[str] = []
    skipping = False
    replaced = False
    for line in existing_text.splitlines():
        if target_hdr_re.match(line):
            skipping = True
            replaced = True
            continue
        if skipping and any_hdr_re.match(line):
            skipping = False
        if not skipping:
            kept_lines.append(line)

    prefix = "\n".join(kept_lines).rstrip()
    merged = (prefix + "\n\n" + toml_snippet.strip() + "\n") if prefix else (toml_snippet.strip() + "\n")

    # Verify merged TOML parses cleanly before touching disk
    parsed = tomllib.loads(merged)
    if server_name not in (parsed.get("mcp_servers") or {}):
        raise RuntimeError(f"Merged Codex TOML missing mcp_servers.{server_name}")

    backup_path: str | None = None
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and existing_text.strip():
            bak = path.with_suffix(path.suffix + ".bak")
            shutil.copy2(path, bak)
            backup_path = str(bak)
        path.write_text(merged, encoding="utf-8")

    return {
        "config_path": str(path),
        "updated": True,
        "replaced_existing": replaced,
        "backup_path": backup_path,
    }


def install_antigravity(
    *,
    profile: str,
    python_exe: str | None,
    workspace_dir: str | None,
    dest: Path | None,
    dry_run: bool,
) -> dict[str, Any]:
    target_root = (dest or (Path.home() / ".gemini" / "config" / "plugins" / "aimr-cad")).expanduser().resolve()
    server_name, entry = build_mcp_server_entry(
        profile=profile, python_exe=python_exe, workspace_dir=workspace_dir, resolved=True
    )
    actions: list[str] = []
    for sub in ("plugin.json", "README.md", "assets", "rules", "skills"):
        src = PLUGIN_SRC / sub
        dst = target_root / sub
        if src.is_file():
            actions.append(str(dst))
            if not dry_run:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        elif src.is_dir():
            actions.extend(_copy_tree_files(src, dst, dry_run=dry_run))
    mcp_path = _write_json_file(target_root / "mcp_config.json", {"mcpServers": {server_name: entry}}, dry_run=dry_run)
    actions.append(mcp_path)
    return {
        "target": "antigravity",
        "dry_run": dry_run,
        "install_dir": str(target_root),
        "server_name": server_name,
        "profile": profile,
        "files_written": actions,
        "note": "Restart or reload Antigravity Customizations to activate [aimr-cad](customization://aimr-cad). Does not modify ~/.gemini/config/config.json.",
    }


def install_codex(
    *,
    profile: str,
    python_exe: str | None,
    workspace_dir: str | None,
    dest: Path | None,
    dry_run: bool,
    write_codex_config: bool = False,
    codex_config_path: Path | None = None,
) -> dict[str, Any]:
    skills_root = (dest or (Path.home() / ".codex" / "skills")).expanduser().resolve()
    server_name, entry = build_mcp_server_entry(
        profile=profile, python_exe=python_exe, workspace_dir=workspace_dir, resolved=True
    )
    actions: list[str] = []
    for skill_dir in sorted((PLUGIN_SRC / "skills").iterdir()):
        if skill_dir.is_dir() and (skill_dir / "SKILL.md").is_file():
            actions.extend(_copy_tree_files(skill_dir, skills_root / skill_dir.name, dry_run=dry_run))
    toml_snippet = format_codex_toml(server_name, entry)
    snippet_path = skills_root / "aimr-cad-mcp-snippet.toml"
    if not dry_run:
        snippet_path.parent.mkdir(parents=True, exist_ok=True)
        snippet_path.write_text(toml_snippet, encoding="utf-8")
    actions.append(str(snippet_path))

    config_merge_info: dict[str, Any] | None = None
    note = (
        "Skills copied to Codex skills directory. Pass --write-codex-config to auto-merge into "
        "~/.codex/config.toml, or append the TOML snippet manually."
    )
    if write_codex_config:
        cfg_target = (
            codex_config_path.expanduser().resolve()
            if codex_config_path is not None
            else ((dest.expanduser().resolve().parent / "config.toml") if dest is not None else (Path.home() / ".codex" / "config.toml").resolve())
        )
        config_merge_info = _merge_codex_config_toml(cfg_target, server_name, toml_snippet, dry_run=dry_run)
        actions.append(str(cfg_target))
        note = f"Skills copied and MCP server safely merged into {cfg_target}. Restart Codex to activate."

    out: dict[str, Any] = {
        "target": "codex",
        "dry_run": dry_run,
        "skills_dir": str(skills_root),
        "server_name": server_name,
        "profile": profile,
        "files_written": actions,
        "codex_config_toml_snippet": toml_snippet,
        "note": note,
    }
    if config_merge_info is not None:
        out["codex_config"] = config_merge_info
    return out


def install_claude(
    *,
    profile: str,
    python_exe: str | None,
    workspace_dir: str | None,
    dest: Path | None,
    dry_run: bool,
) -> dict[str, Any]:
    project_dir = (dest or Path(workspace_dir or Path.cwd())).expanduser().resolve()
    server_name, entry = build_mcp_server_entry(
        profile=profile, python_exe=python_exe, workspace_dir=workspace_dir or str(project_dir), resolved=True
    )
    mcp_path = _merge_mcp_json(project_dir / ".mcp.json", server_name, entry, dry_run=dry_run)
    return {
        "target": "claude",
        "dry_run": dry_run,
        "project_dir": str(project_dir),
        "server_name": server_name,
        "profile": profile,
        "files_written": [mcp_path],
        "note": "Merged MCP server into project .mcp.json. You can also load this repository directly via .claude-plugin/plugin.json.",
    }


def install_cursor(
    *,
    profile: str,
    python_exe: str | None,
    workspace_dir: str | None,
    dest: Path | None,
    dry_run: bool,
) -> dict[str, Any]:
    project_dir = (dest or Path(workspace_dir or Path.cwd())).expanduser().resolve()
    server_name, entry = build_mcp_server_entry(
        profile=profile, python_exe=python_exe, workspace_dir=workspace_dir or str(project_dir), resolved=True
    )
    actions: list[str] = []
    actions.append(_merge_mcp_json(project_dir / ".cursor" / "mcp.json", server_name, entry, dry_run=dry_run))
    rules_src = (PLUGIN_SRC / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    mdc_body = (
        "---\n"
        "description: AIMR Mechanical CAD Engineering Rules (anti-guessing, independent B-rep verification, editable mates)\n"
        "alwaysApply: true\n"
        "---\n\n"
        + rules_src
    )
    mdc_path = project_dir / ".cursor" / "rules" / "aimr-cad.mdc"
    if not dry_run:
        mdc_path.parent.mkdir(parents=True, exist_ok=True)
        mdc_path.write_text(mdc_body, encoding="utf-8")
    actions.append(str(mdc_path))
    return {
        "target": "cursor",
        "dry_run": dry_run,
        "project_dir": str(project_dir),
        "server_name": server_name,
        "profile": profile,
        "files_written": actions,
        "note": "Installed Cursor .cursor/mcp.json and .cursor/rules/aimr-cad.mdc.",
    }


def _resolve_dsh_home(dest: Path | None) -> Path:
    if dest is not None:
        return dest.expanduser().resolve()
    env_home = os.environ.get("DSH_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".dsh").expanduser().resolve()


def install_dsh(
    *,
    profile: str,
    python_exe: str | None,
    workspace_dir: str | None,
    dest: Path | None,
    dry_run: bool,
    write_dsh_config: bool = False,
    dsh_profile: str = "auto",
) -> dict[str, Any]:
    """Install AIMR CAD skills, engineering rules & @deepseek-ai/dsh-mcp-client stdio config for DeepSeek Harness (DSH)."""
    dsh_home = _resolve_dsh_home(dest)
    skills_root = dsh_home / "skills"
    server_name, entry = build_mcp_server_entry(
        profile=profile, python_exe=python_exe, workspace_dir=workspace_dir, resolved=True
    )
    actions: list[str] = []
    for skill_dir in sorted((PLUGIN_SRC / "skills").iterdir()):
        if skill_dir.is_dir() and (skill_dir / "SKILL.md").is_file():
            actions.extend(_copy_tree_files(skill_dir, skills_root / skill_dir.name, dry_run=dry_run))

    # Install 7 Engineering Red Lines alongside skills so DSH loads them cleanly
    rules_src = PLUGIN_SRC / "rules" / "AGENTS.md"
    rules_dst = dsh_home / "AIMR_CAD_RULES.md"
    actions.append(str(rules_dst))
    if not dry_run and rules_src.is_file():
        rules_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(rules_src, rules_dst)

    yaml_snippet = format_dsh_cordis_patch_yaml(server_name, entry)
    snippet_path = dsh_home / "aimr-cad-cordis.patch.yml"
    if not dry_run:
        snippet_path.parent.mkdir(parents=True, exist_ok=True)
        snippet_path.write_text(yaml_snippet, encoding="utf-8")
    actions.append(str(snippet_path))

    merged_configs: list[dict[str, Any]] = []
    note = (
        "Skills copied to DeepSeek Harness (~/.dsh/skills). Pass --write-dsh-config to auto-merge "
        "into cordis.patch.yml, or append aimr-cad-cordis.patch.yml manually."
    )
    if write_dsh_config:
        prof_key = str(dsh_profile or "auto").strip().lower()
        patch_targets: list[Path] = []
        if prof_key == "global":
            patch_targets.append(dsh_home / "cordis.patch.yml")
        elif prof_key in ("desktop", "web"):
            patch_targets.append(dsh_home / "profiles" / prof_key / "cordis.patch.yml")
        else:
            # auto: always update global ~/.dsh/cordis.patch.yml PLUS any existing desktop/web profiles
            patch_targets.append(dsh_home / "cordis.patch.yml")
            for sub_p in ("desktop", "web"):
                pdir = dsh_home / "profiles" / sub_p
                if pdir.is_dir():
                    patch_targets.append(pdir / "cordis.patch.yml")
        for pt in patch_targets:
            merged_configs.append(_merge_dsh_cordis_patch_yaml(pt, yaml_snippet, dry_run=dry_run))
            actions.append(str(pt))
        note = (
            f"Skills copied and @deepseek-ai/dsh-mcp-client safely merged into {len(merged_configs)} "
            "cordis.patch.yml file(s). Restart DeepSeek Harness (dsh / dsh-desktop) to activate."
        )

    out: dict[str, Any] = {
        "target": "dsh",
        "dry_run": dry_run,
        "dsh_home": str(dsh_home),
        "skills_dir": str(skills_root),
        "server_name": server_name,
        "profile": profile,
        "files_written": actions,
        "dsh_cordis_patch_yml": yaml_snippet,
        "note": note,
    }
    if merged_configs:
        out["dsh_configs"] = merged_configs
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install and verify the AIMR Mechanical CAD Agent Plugin (`aimr-cad`).")
    parser.add_argument(
        "--target",
        choices=("antigravity", "dsh", "codex", "claude", "cursor", "print"),
        default="print",
        help="Target AI agent host (default: print resolved snippets without writing).",
    )
    parser.add_argument(
        "--profile",
        choices=VALID_PROFILES,
        default="full",
        help="MCP profile: full (OpenCASCADE + SolidWorks), open (cross-platform zero-COM), solidworks (minimal SW).",
    )
    parser.add_argument("--workspace-dir", default=None, help="Optional user CAD workspace directory authorized for MCP tools.")
    parser.add_argument("--python-exe", default=None, help="Optional explicit Python interpreter path for MCP launch.")
    parser.add_argument("--dest", default=None, help="Optional override install destination directory.")
    parser.add_argument(
        "--write-codex-config",
        action="store_true",
        help="When --target codex, safely validate, back up, and merge the MCP block into ~/.codex/config.toml.",
    )
    parser.add_argument(
        "--codex-config",
        default=None,
        help="Optional explicit path to Codex config.toml when used with --write-codex-config.",
    )
    parser.add_argument(
        "--write-dsh-config",
        action="store_true",
        help="When --target dsh, safely back up and merge the @deepseek-ai/dsh-mcp-client block into cordis.patch.yml.",
    )
    parser.add_argument(
        "--dsh-profile",
        choices=("auto", "global", "desktop", "web"),
        default="auto",
        help="DeepSeek Harness profile target for cordis.patch.yml (default: auto = global + existing desktop/web).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview files to write without touching disk.")
    parser.add_argument("--upgrade", action="store_true", help="Upgrade existing installation while preserving configured workspace_dir.")
    parser.add_argument("--version", action="store_true", help="Print the bundled aimr-cad plugin version and exit.")
    parser.add_argument("--check", action="store_true", help="Run environment & plugin bundle doctor only.")
    parser.add_argument("--json", action="store_true", help="Output structured JSON.")
    args = parser.parse_args(argv)

    if args.version:
        ver = get_plugin_version()
        if args.json:
            print(json.dumps({"name": "aimr-cad", "version": ver}, ensure_ascii=False))
        else:
            print(f"aimr-cad {ver}")
        return 0

    if args.check:
        report = run_doctor()
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(f"=== AIMR Mechanical CAD Agent Plugin Doctor (v{report['plugin_version']}) ===")
            print(f"Platform / Python : {report['platform']} / Python {report['python_version']}")
            print(f"Bundle integrity  : {'OK' if report['ok'] else 'INCOMPLETE'} ({len(report['skills'])} skills: {', '.join(report['skills'])})")
            print(f"OpenCASCADE stack : {'READY' if report['ready_open_profile'] else 'MISSING ' + ', '.join(report['missing_core_modules'])}")
            print(f"SolidWorks COM    : {'READY' if report['solidworks_com_ready'] else 'NOT CONFIGURED'} (live PIDs: {report['solidworks_live_pids']})")
            print(f"Recommended mode  : --profile {report['recommended_profile']}")
        return 0 if report["ok"] else 1

    dest_path = Path(args.dest) if args.dest else None
    effective_ws = args.workspace_dir
    if args.upgrade and not effective_ws:
        srv = PROFILE_SERVER_NAMES[args.profile]
        if args.target == "antigravity":
            cfg_p = (dest_path or (Path.home() / ".gemini" / "config" / "plugins" / "aimr-cad")) / "mcp_config.json"
            effective_ws = _detect_existing_workspace_from_mcp_json(cfg_p, srv)
        elif args.target == "codex":
            cfg_p = Path(args.codex_config) if args.codex_config else (Path.home() / ".codex" / "config.toml")
            effective_ws = _detect_existing_workspace_from_codex_toml(cfg_p, srv)
        elif args.target == "dsh":
            dsh_h = _resolve_dsh_home(dest_path)
            for cand_yml in (
                dsh_h / "cordis.patch.yml",
                dsh_h / "aimr-cad-cordis.patch.yml",
                dsh_h / "profiles" / "desktop" / "cordis.patch.yml",
                dsh_h / "profiles" / "web" / "cordis.patch.yml",
            ):
                effective_ws = _detect_existing_workspace_from_dsh_yaml(cand_yml)
                if effective_ws:
                    break

    if args.target == "print":
        server_name, entry = build_mcp_server_entry(
            profile=args.profile, python_exe=args.python_exe, workspace_dir=effective_ws, resolved=True
        )
        payload = {
            "target": "print",
            "plugin_version": get_plugin_version(),
            "profile": args.profile,
            "server_name": server_name,
            "mcp_json": {"mcpServers": {server_name: entry}},
            "codex_toml": format_codex_toml(server_name, entry),
            "dsh_cordis_patch_yml": format_dsh_cordis_patch_yaml(server_name, entry),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if args.target == "codex":
        res = install_codex(
            profile=args.profile,
            python_exe=args.python_exe,
            workspace_dir=effective_ws,
            dest=dest_path,
            dry_run=bool(args.dry_run),
            write_codex_config=bool(args.write_codex_config),
            codex_config_path=Path(args.codex_config) if args.codex_config else None,
        )
    elif args.target == "dsh":
        res = install_dsh(
            profile=args.profile,
            python_exe=args.python_exe,
            workspace_dir=effective_ws,
            dest=dest_path,
            dry_run=bool(args.dry_run),
            write_dsh_config=bool(args.write_dsh_config),
            dsh_profile=str(args.dsh_profile or "auto"),
        )
    else:
        handlers = {
            "antigravity": install_antigravity,
            "claude": install_claude,
            "cursor": install_cursor,
        }
        res = handlers[args.target](
            profile=args.profile,
            python_exe=args.python_exe,
            workspace_dir=effective_ws,
            dest=dest_path,
            dry_run=bool(args.dry_run),
        )
    res["plugin_version"] = get_plugin_version()
    if args.upgrade:
        res["upgraded"] = True
        res["preserved_workspace_dir"] = effective_ws
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
