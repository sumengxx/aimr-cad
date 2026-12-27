# -*- coding: utf-8 -*-
"""Unified App-Root vs User-Data-Root Path Resolver (v4.0-M2).

Separates immutable installation files (code, templates, static web assets) from
mutable user data (SQLite project archive, `.aimr_tasks/`, generated 3D CAD/STEP/DXF/PDF,
factory release ZIPs, logs, and diagnostic bundles):

Resolution order for `data_root`:
  1. Explicit environment override: `AIMR_DATA_DIR`
  2. Writable portable / developer workspace (`app_root`), unless it resides inside a
     protected OS install directory (e.g. `Program Files`, `Windows`) or frozen app bundle
     without `AIMR_PORTABLE=1`
  3. Per-user OS application data directory:
       - Windows: `%LOCALAPPDATA%\\AIMR`
       - macOS:   `~/Library/Application Support/AIMR`
       - Linux:   `$XDG_DATA_HOME/aimr` or `~/.local/share/aimr`

Zero external dependencies; 100% backward-compatible with dev/portable workspaces.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_DATA_DIR = "AIMR_DATA_DIR"
ENV_USER_WORKSPACE = "AIMR_USER_WORKSPACE"
ENV_PORTABLE = "AIMR_PORTABLE"
DEFAULT_APP_NAME = "AIMR"


def get_user_workspace(project_root: Path | str | None = None) -> Path | None:
    """Return the authorized external user CAD workspace (`--workspace-dir` / `AIMR_USER_WORKSPACE`), if safe."""
    ws: Path | None = None
    try:
        try:
            from core import reconstruction as _recon
        except ImportError:
            from src.core import reconstruction as _recon
        ctx_ws = _recon.user_workspace()
        if ctx_ws is not None:
            ws = Path(ctx_ws).expanduser().resolve()
    except Exception:
        ws = None
    if ws is None:
        raw = os.environ.get(ENV_USER_WORKSPACE, "").strip()
        if not raw:
            return None
        try:
            ws = Path(raw).expanduser().resolve()
        except OSError:
            return None
    # Reject filesystem root or protected OS system directories as a blanket sandbox root
    if ws.parent == ws or is_protected_install_dir(ws):
        return None
    app_root = get_app_root(project_root)
    if ws == app_root:
        return None
    # Reject pointing directly at protected repository source/git internals
    for protected_sub in ("src", ".git", "deliverables", "tests"):
        ps = (app_root / protected_sub).resolve()
        if ws == ps or ws.is_relative_to(ps):
            return None
    return ws


def get_app_root(project_root: Path | str | None = None) -> Path:
    """Return the resolved application installation/source root."""
    return Path(project_root or PROJECT_ROOT).resolve()


def get_default_user_data_dir(app_name: str = DEFAULT_APP_NAME) -> Path:
    """Return the standard OS per-user writable data directory."""
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            return (Path(local_app) / app_name).resolve()
        return (Path.home() / "AppData" / "Local" / app_name).resolve()
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support" / app_name).resolve()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg:
        return (Path(xdg) / app_name.lower()).resolve()
    return (Path.home() / ".local" / "share" / app_name.lower()).resolve()


def is_protected_install_dir(path: Path) -> bool:
    """Detect OS-protected program installation locations where writing user data should be avoided."""
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    if getattr(sys, "frozen", False) and os.environ.get(ENV_PORTABLE, "").strip() != "1":
        return True
    if os.name == "nt":
        parts_lower = [p.lower() for p in resolved.parts]
        protected_markers = {
            "program files",
            "program files (x86)",
            "programdata",
            "windows",
        }
        if any(part in protected_markers for part in parts_lower[:3]):
            return True
    else:
        posix = resolved.as_posix()
        if posix.startswith(("/usr/", "/opt/", "/Applications/")):
            return True
    return False


def is_dir_writable(path: Path) -> bool:
    """Probe whether `path` currently permits creating and removing a tiny temporary file."""
    try:
        if not path.exists() or not path.is_dir():
            return False
        fd, probe = tempfile.mkstemp(prefix=".aimr_write_probe_", dir=str(path))
        try:
            os.close(fd)
        finally:
            try:
                Path(probe).unlink(missing_ok=True)
            except OSError:
                pass
        return True
    except OSError:
        return False


def resolve_data_root_info(
    project_root: Path | str | None = None,
    *,
    force_readonly_app: bool = False,
    respect_env: bool = True,
) -> dict[str, Any]:
    """Resolve `data_root` and explain which storage mode was selected."""
    app_root = get_app_root(project_root)
    env_raw = os.environ.get(ENV_DATA_DIR, "").strip() if respect_env else ""
    if env_raw:
        data_root = Path(env_raw).expanduser().resolve()
        return {
            "mode": "env_override",
            "reason": f"环境变量 {ENV_DATA_DIR} 已指定独立用户数据目录",
            "app_root": app_root,
            "data_root": data_root,
            "is_separated": data_root != app_root,
            "env_override_active": True,
        }

    protected = is_protected_install_dir(app_root)
    writable = False if (force_readonly_app or protected) else is_dir_writable(app_root)
    if writable:
        return {
            "mode": "portable_workspace",
            "reason": "便携/开发工作区模式：程序目录可写，数据与产物保存在当前工作区内",
            "app_root": app_root,
            "data_root": app_root,
            "is_separated": False,
            "env_override_active": False,
        }

    user_dir = get_default_user_data_dir()
    reason = (
        "检测到只读/受保护安装目录，自动将用户数据与模型产物分离至本机用户目录"
        if (protected or force_readonly_app)
        else "程序目录不可写，自动切换至本机用户数据目录"
    )
    return {
        "mode": "user_appdata",
        "reason": reason,
        "app_root": app_root,
        "data_root": user_dir,
        "is_separated": user_dir != app_root,
        "env_override_active": False,
    }


def get_data_root(
    project_root: Path | str | None = None,
    *,
    force_readonly_app: bool = False,
    respect_env: bool = True,
    create: bool = False,
) -> Path:
    """Return the resolved mutable user data root."""
    info = resolve_data_root_info(
        project_root,
        force_readonly_app=force_readonly_app,
        respect_env=respect_env,
    )
    data_root: Path = info["data_root"]
    if create:
        data_root.mkdir(parents=True, exist_ok=True)
    return data_root


def get_output_root(
    project_root: Path | str | None = None,
    *,
    create: bool = False,
    force_readonly_app: bool = False,
) -> Path:
    """Return `<data_root>/output`."""
    out = (get_data_root(project_root, force_readonly_app=force_readonly_app) / "output").resolve()
    if create:
        out.mkdir(parents=True, exist_ok=True)
    return out


def get_tasks_root(
    project_root: Path | str | None = None,
    *,
    create: bool = False,
    force_readonly_app: bool = False,
) -> Path:
    """Return `<data_root>/.aimr_tasks`."""
    tasks = (get_data_root(project_root, force_readonly_app=force_readonly_app) / ".aimr_tasks").resolve()
    if create:
        tasks.mkdir(parents=True, exist_ok=True)
    return tasks


def get_db_path(project_root: Path | str | None = None) -> Path:
    """Return SQLite project database path under `<data_root>/output`."""
    return (get_output_root(project_root) / "aimr_projects.sqlite3").resolve()


def get_diagnostics_root(project_root: Path | str | None = None, *, create: bool = False) -> Path:
    """Return `<data_root>/output/diagnostics`."""
    diag = (get_output_root(project_root) / "diagnostics").resolve()
    if create:
        diag.mkdir(parents=True, exist_ok=True)
    return diag


def get_logs_root(project_root: Path | str | None = None, *, create: bool = False) -> Path:
    """Return `<data_root>/output/logs`."""
    logs = (get_output_root(project_root) / "logs").resolve()
    if create:
        logs.mkdir(parents=True, exist_ok=True)
    return logs


def allowed_artifact_roots(project_root: Path | str | None = None) -> tuple[Path, ...]:
    """Return deduplicated allowed artifact root directories (strict sandbox boundary)."""
    app_root = get_app_root(project_root)
    data_out = get_output_root(app_root)
    candidates = [
        data_out,
        (app_root / "output").resolve(),
        (app_root / "deliverables").resolve(),
    ]
    user_ws = get_user_workspace(app_root)
    if user_ws is not None:
        candidates.append(user_ws)
    seen: set[Path] = set()
    ordered: list[Path] = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            ordered.append(c)
    return tuple(ordered)


def describe_storage_layout(project_root: Path | str | None = None) -> dict[str, Any]:
    """Return a clean, JSON-serializable overview of active app & data directories."""
    info = resolve_data_root_info(project_root)
    app_root: Path = info["app_root"]
    data_root: Path = info["data_root"]
    out_root = (data_root / "output").resolve()
    tasks_root = (data_root / ".aimr_tasks").resolve()
    db_path = (out_root / "aimr_projects.sqlite3").resolve()
    diag_root = (out_root / "diagnostics").resolve()

    disk_target = data_root if data_root.exists() else data_root.parent
    disk_free_gb = None
    try:
        usage = shutil.disk_usage(str(disk_target if disk_target.exists() else app_root))
        disk_free_gb = round(usage.free / (1024 ** 3), 2)
    except OSError:
        disk_free_gb = None

    return {
        "mode": info["mode"],
        "reason": info["reason"],
        "is_separated": bool(info["is_separated"]),
        "env_override_active": bool(info["env_override_active"]),
        "env_var_name": ENV_DATA_DIR,
        "app_root": str(app_root),
        "data_root": str(data_root),
        "output_root": str(out_root),
        "tasks_root": str(tasks_root),
        "db_path": str(db_path),
        "diagnostics_root": str(diag_root),
        "disk_free_gb": disk_free_gb,
    }
