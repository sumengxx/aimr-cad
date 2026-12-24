"""Fast deterministic code fingerprint for safe workbench auto-reload detection."""

from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path


def tracked_workbench_files(root: Path) -> list[Path]:
    """Return sorted core workbench files whose edits warrant a safe server restart."""
    base = Path(root).resolve()
    files: list[Path] = []
    run_web = base / "run_web.py"
    if run_web.is_file():
        files.append(run_web)
    for sub, exts in (("src", {".py", ".json"}), ("web/workbench", {".js", ".json", ".css", ".html"})):
        for folder, dirs, names in os.walk(base / sub):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in {"__pycache__", "gen_py", "node_modules"}]
            files.extend(Path(folder) / name for name in names if Path(name).suffix.lower() in exts)
    return sorted(set(files), key=lambda p: p.relative_to(base).as_posix())


def workspace_id(root: Path, tasks: Path) -> str:
    """Distinguish installations and user data directories without returning local paths."""
    paths = [os.path.normcase(str(Path(p).resolve())) for p in (root, tasks)]
    return sha256("\0".join(paths).encode("utf-8")).hexdigest()


def code_fingerprint(root: Path) -> str:
    """Compute a stable SHA-256 over the tracked workbench files."""
    base = Path(root).resolve()
    digest = sha256()
    for path in tracked_workbench_files(base):
        rel = path.relative_to(base).as_posix().encode("utf-8")
        digest.update(rel)
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()
