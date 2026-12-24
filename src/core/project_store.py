# -*- coding: utf-8 -*-
"""Local SQLite Project Archive, Output Artifact Indexer & Sanitized Diagnostic Exporter (v4.0-M2).

Provides three core desktop-software pillars using Python's built-in `sqlite3` (zero extra deps):
  1. Project Archive CRUD (`projects` + `artifacts` tables in WAL mode) for organizing CAD
     designs, STEP/DXF/PDF drawings, and factory release packages by project & manufacturing process.
  2. Automatic Output Artifact Indexer (`sync_output_artifacts` + `list_artifacts`) powering
     visual dropdown file pickers across 3D Viewer, DFM Audit, GB A3 Drawings, and 6-Folder
     Release Packager — eliminating manual path typing.
  3. 1-Click Sanitized Support Diagnostic Bundle Exporter (`export_diagnostic_bundle`) that
     collects system info, storage layout, zero-COM doctor report, DB statistics, and recent
     logs while rigorously redacting API keys, Bearer tokens, passwords, emails, and Windows
     usernames before zipping.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
import sys
import threading
from typing import Any, Iterator
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

try:
    from core import app_paths, workbench_version
except ImportError:
    from src.core import app_paths, workbench_version


PROJECT_ROOT = Path(__file__).resolve().parents[2]

_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_ARTIFACT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_DIAG_ID_RE = re.compile(r"^DIAG_[A-Za-z0-9_-]{4,64}$")

ALLOWED_PROCESS_TYPES = (
    "cnc_machining",
    "sheet_metal",
    "turning",
    "injection_molding",
    "3d_printing",
    "assembly",
)

_EXT_TO_KIND: dict[str, str] = {
    ".step": "step",
    ".stp": "step",
    ".dxf": "dxf",
    ".pdf": "pdf_drawing",
    ".sldprt": "sldprt",
    ".sldasm": "sldprt",
    ".zip": "release_zip",
}

_SKIP_INDEX_DIRS = {
    "_checkpoints",
    "history",
    "software_v01_runtime",
    "p1_runtime",
    "__pycache__",
    "diagnostics",
    ".git",
    "preview",
    "logs",
    "node_modules",
    "_auto_drawings",
}

_NON_SCAN_TOP_DIRS = {
    "release_packages",
    "production_drawings",
    "diagnostics",
    "occ_builds",
    "logs",
    "preview",
    "history",
    "software_v01_runtime",
    "p1_runtime",
}

# Strict credential & privacy redaction patterns for diagnostic export
_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{12,}"), "Bearer [REDACTED_TOKEN]"),
    (re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{12,}"), "Basic [REDACTED_TOKEN]"),
    (
        re.compile(
            r"(?i)\b([A-Z0-9_]*(?:API_KEY|SECRET_KEY|ACCESS_KEY|AUTH_TOKEN|ACCESS_TOKEN|REFRESH_TOKEN|PASSWORD|PASSWD|PRIVATE_KEY))\s*([:=])\s*['\"]?([^\s'\",;}{]{6,})['\"]?"
        ),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?i)([A-Z]:\\Users\\)([^\\/\r\n\"']+)"), r"\1[REDACTED_USER]"),
    (re.compile(r"(?i)([A-Z]:/Users/)([^\\/\r\n\"']+)"), r"\1[REDACTED_USER]"),
    (re.compile(r"(/home/|/Users/)([^/\r\n\"']+)"), r"\1[REDACTED_USER]"),
)

_SENSITIVE_JSON_KEYS = {
    "api_key",
    "apikey",
    "secret",
    "secret_key",
    "password",
    "passwd",
    "authorization",
    "access_token",
    "refresh_token",
    "private_key",
    "bearer",
    "token",
}

# Final safety gate verified before sealing any diagnostic bundle
_DIAG_LEAK_GUARD = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"(?i)\bBearer\s+(?!\[REDACTED_TOKEN\])[A-Za-z0-9._-]{16,}"),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _resolve_db_path(project_root: Path | str | None = None, db_path: Path | str | None = None) -> Path:
    if db_path is not None:
        p = Path(db_path).resolve()
    else:
        p = app_paths.get_db_path(project_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


_DB_INIT_LOCK = threading.Lock()
_INITIALIZED_DB_KEYS: set[str] = set()


@contextmanager
def _connect(db_file: Path) -> Iterator[sqlite3.Connection]:
    key = str(db_file.resolve())
    if key not in _INITIALIZED_DB_KEYS or not db_file.exists():
        with _DB_INIT_LOCK:
            if key not in _INITIALIZED_DB_KEYS or not db_file.exists():
                init_conn = sqlite3.connect(str(db_file), timeout=15.0)
                try:
                    init_conn.execute("PRAGMA busy_timeout=15000;")
                    init_conn.execute("PRAGMA journal_mode=WAL;")
                    init_conn.execute("PRAGMA foreign_keys=ON;")
                    _init_schema(init_conn)
                    init_conn.commit()
                    _INITIALIZED_DB_KEYS.add(key)
                finally:
                    init_conn.close()

    conn = sqlite3.connect(str(db_file), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=15000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS projects (
            project_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            tags_json TEXT NOT NULL DEFAULT '[]',
            process_type TEXT NOT NULL DEFAULT 'cnc_machining',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS design_versions (
            project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE RESTRICT,
            version INTEGER NOT NULL CHECK(version > 0),
            created_at TEXT NOT NULL,
            payload TEXT NOT NULL,
            digest TEXT NOT NULL,
            step BLOB,
            PRIMARY KEY(project_id,version)
        );

        CREATE TABLE IF NOT EXISTS artifacts (
            artifact_id TEXT PRIMARY KEY,
            project_id TEXT NULL REFERENCES projects(project_id) ON DELETE SET NULL,
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            rel_path TEXT NOT NULL UNIQUE,
            abs_path TEXT NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL DEFAULT '',
            meta_json TEXT NOT NULL DEFAULT '{}',
            mtime_epoch REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_artifacts_kind ON artifacts(kind);
        CREATE INDEX IF NOT EXISTS idx_artifacts_project ON artifacts(project_id);
        CREATE INDEX IF NOT EXISTS idx_artifacts_mtime ON artifacts(mtime_epoch DESC);
        """
    )
    conn.execute(
        "INSERT OR IGNORE INTO schema_meta(key, value) VALUES('schema_version', '1')"
    )


def _normalize_tags(tags: Any) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw = [t.strip() for t in re.split(r"[,，;；]+", tags) if t.strip()]
    elif isinstance(tags, (list, tuple, set)):
        raw = [str(t).strip() for t in tags if str(t).strip()]
    else:
        return []
    seen: set[str] = set()
    clean: list[str] = []
    for t in raw:
        item = t[:32]
        low = item.casefold()
        if low not in seen:
            seen.add(low)
            clean.append(item)
        if len(clean) >= 12:
            break
    return clean


def _row_to_project(row: sqlite3.Row, artifact_count: int | None = None) -> dict[str, Any]:
    try:
        tags = json.loads(row["tags_json"] or "[]")
        if not isinstance(tags, list):
            tags = []
    except Exception:
        tags = []
    out = {
        "project_id": row["project_id"],
        "name": row["name"],
        "description": row["description"],
        "tags": tags,
        "process_type": row["process_type"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if artifact_count is not None:
        out["artifact_count"] = int(artifact_count)
    elif "artifact_count" in row.keys():
        out["artifact_count"] = int(row["artifact_count"] or 0)
    return out


def _row_to_artifact(row: sqlite3.Row) -> dict[str, Any]:
    try:
        meta = json.loads(row["meta_json"] or "{}")
        if not isinstance(meta, dict):
            meta = {}
    except Exception:
        meta = {}
    rel_path = row["rel_path"]
    kind = row["kind"]
    size_bytes = int(row["size_bytes"] or 0)
    size_kb = round(size_bytes / 1024.0, 1) if size_bytes else 0.0
    label = f"{row['name']} ({rel_path})" if kind == "scan_dir" else f"{row['name']} · {size_kb} KB [{rel_path}]"
    return {
        "artifact_id": row["artifact_id"],
        "project_id": row["project_id"],
        "kind": kind,
        "name": row["name"],
        "rel_path": rel_path,
        "abs_path": row["abs_path"],
        "size_bytes": size_bytes,
        "sha256": row["sha256"],
        "meta": meta,
        "mtime_epoch": float(row["mtime_epoch"] or 0.0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "label": label,
    }


# ===========================================================================
# 1. Project CRUD
# ===========================================================================
def create_project(
    name: str,
    *,
    description: str = "",
    tags: list[str] | str | None = None,
    process_type: str = "cnc_machining",
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Create a new local engineering project record in SQLite."""
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("项目名称不能为空")
    clean_name = clean_name[:120]
    clean_desc = str(description or "").strip()[:1000]
    clean_tags = _normalize_tags(tags)
    proc = str(process_type or "cnc_machining").strip().lower()
    if proc not in ALLOWED_PROCESS_TYPES:
        proc = "cnc_machining"

    now = _utc_now()
    pid = f"PRJ_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    db_file = _resolve_db_path(project_root, db_path)
    with _connect(db_file) as conn:
        conn.execute(
            """
            INSERT INTO projects(project_id, name, description, tags_json, process_type, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (pid, clean_name, clean_desc, json.dumps(clean_tags, ensure_ascii=False), proc, now, now),
        )
        row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
    return _row_to_project(row, artifact_count=0)


def list_projects(
    *,
    query: str = "",
    tag: str = "",
    status: str | None = "active",
    limit: int = 100,
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """List projects sorted by latest update with optional text/tag/status filters."""
    db_file = _resolve_db_path(project_root, db_path)
    q = str(query or "").strip().casefold()
    tag_f = str(tag or "").strip().casefold()
    lim = max(1, min(500, int(limit or 100)))

    sql = """
        SELECT p.*, COUNT(a.artifact_id) AS artifact_count
        FROM projects p
        LEFT JOIN artifacts a ON a.project_id = p.project_id
    """
    params: list[Any] = []
    if status and status != "all":
        sql += " WHERE p.status = ?"
        params.append(status)
    sql += " GROUP BY p.project_id ORDER BY p.updated_at DESC LIMIT ?"
    params.append(lim * 2 if (q or tag_f) else lim)

    with _connect(db_file) as conn:
        rows = conn.execute(sql, params).fetchall()

    results: list[dict[str, Any]] = []
    for row in rows:
        item = _row_to_project(row)
        if q:
            hay = " ".join([
                item["name"],
                item["description"],
                item["process_type"],
                " ".join(item["tags"]),
            ]).casefold()
            if q not in hay:
                continue
        if tag_f and not any(t.casefold() == tag_f for t in item["tags"]):
            continue
        results.append(item)
        if len(results) >= lim:
            break
    return results


def get_project(
    project_id: str,
    *,
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Fetch a single project and its linked artifacts."""
    pid = str(project_id or "").strip()
    if not _PROJECT_ID_RE.match(pid):
        raise ValueError(f"非法项目编号：{project_id!r}")
    db_file = _resolve_db_path(project_root, db_path)
    with _connect(db_file) as conn:
        row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
        if row is None:
            raise FileNotFoundError(f"未找到项目：{pid}")
        art_rows = conn.execute(
            "SELECT * FROM artifacts WHERE project_id = ? ORDER BY mtime_epoch DESC, updated_at DESC",
            (pid,),
        ).fetchall()
    arts = [_row_to_artifact(r) for r in art_rows]
    proj = _row_to_project(row, artifact_count=len(arts))
    proj["artifacts"] = arts
    return proj


def update_project(
    project_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    tags: list[str] | str | None = None,
    process_type: str | None = None,
    status: str | None = None,
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Update project metadata fields."""
    pid = str(project_id or "").strip()
    if not _PROJECT_ID_RE.match(pid):
        raise ValueError(f"非法项目编号：{project_id!r}")
    db_file = _resolve_db_path(project_root, db_path)
    with _connect(db_file) as conn:
        row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
        if row is None:
            raise FileNotFoundError(f"未找到项目：{pid}")
        new_name = row["name"] if name is None else str(name).strip()[:120]
        if not new_name:
            raise ValueError("项目名称不能为空")
        new_desc = row["description"] if description is None else str(description).strip()[:1000]
        new_tags_json = (
            row["tags_json"]
            if tags is None
            else json.dumps(_normalize_tags(tags), ensure_ascii=False)
        )
        new_proc = row["process_type"]
        if process_type is not None:
            cand = str(process_type).strip().lower()
            if cand in ALLOWED_PROCESS_TYPES:
                new_proc = cand
        new_status = row["status"]
        if status is not None:
            st = str(status).strip().lower()
            if st in ("active", "archived"):
                new_status = st
        now = _utc_now()
        conn.execute(
            """
            UPDATE projects
            SET name = ?, description = ?, tags_json = ?, process_type = ?, status = ?, updated_at = ?
            WHERE project_id = ?
            """,
            (new_name, new_desc, new_tags_json, new_proc, new_status, now, pid),
        )
        updated = conn.execute(
            """
            SELECT p.*, COUNT(a.artifact_id) AS artifact_count
            FROM projects p
            LEFT JOIN artifacts a ON a.project_id = p.project_id
            WHERE p.project_id = ?
            GROUP BY p.project_id
            """,
            (pid,),
        ).fetchone()
    return _row_to_project(updated)


def delete_project(
    project_id: str,
    *,
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Delete a project archive entry (linked CAD files on disk are NEVER deleted)."""
    pid = str(project_id or "").strip()
    if not _PROJECT_ID_RE.match(pid):
        raise ValueError(f"非法项目编号：{project_id!r}")
    db_file = _resolve_db_path(project_root, db_path)
    with _connect(db_file) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM design_versions WHERE project_id=? LIMIT 1", (pid,)).fetchone():
            conn.execute("UPDATE projects SET status='archived', updated_at=? WHERE project_id=?", (_utc_now(), pid))
            return {"deleted": False, "archived": True, "project_id": pid}
        cur = conn.execute("DELETE FROM projects WHERE project_id = ?", (pid,))
        if cur.rowcount == 0:
            raise FileNotFoundError(f"未找到项目：{pid}")
    return {"deleted": True, "project_id": pid}


def _version_payload(data: dict) -> tuple[str, str]:
    # Hash the exact editable definition. Never persist settings or provider headers.
    if sanitize_json_obj(data)[1]:
        raise ValueError("版本包含疑似凭据或敏感信息，请移除后再保存。")
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    encoded = raw.encode("utf-8")
    if len(encoded) > 2 * 1024 * 1024:
        raise ValueError("特征树和版本说明合计超过 2 MiB。")
    return raw, sha256(encoded).hexdigest()


def save_design_version(project_id: str, instruction: dict, *, parent: int | None = None,
                        note: str = "", requirements_text: str = "", build: dict | None = None,
                        project_root: Path | None = None) -> dict:
    """Append an immutable version. Only the internal OCC result can supply a STEP file."""
    if not _PROJECT_ID_RE.fullmatch(project_id):
        raise ValueError("项目编号无效。")
    step = None
    summary = {"name": str(instruction.get("name") or "未命名零件"), "note": note.strip()[:160],
               "status": "DRAFT", "features": len(instruction.get("features") or [])}
    if build is not None:
        result = build.get("build") or build
        bid = result["build_id"]
        directory = (app_paths.get_output_root(project_root) / "occ_builds").resolve()
        path = Path(result["step"]).resolve(strict=True)
        if (not re.fullmatch(r"OCC_[a-zA-Z0-9_]+", bid) or path.parent != directory / bid
                or path.suffix.lower() != ".step"):
            raise ValueError("建模结果与项目输出目录不匹配。")
        if not 0 < path.stat().st_size <= 64 * 1024 * 1024:
            raise ValueError("STEP 为空或超过单版本 64 MiB 上限，请另存草稿。")
        step = path.read_bytes()
        digest = sha256(step).hexdigest()
        if digest != result.get("step_sha256"):
            raise ValueError("STEP 与原始建模回执不一致。")
        acc = build.get("acceptance") or result.get("acceptance") or {}
        status = acc.get("status") or "NOT_VERIFIED"
        if build.get("accepted") is False or result.get("accepted") is False or acc.get("passed") is False:
            status = "FAIL"
        elif acc.get("review_items") or status in ("PASS_WITH_REVIEW", "REVIEW_REQUIRED"):
            status = "REVIEW_REQUIRED"
        elif status != "PASS" or acc.get("passed") is not True:
            status = "NOT_VERIFIED"
        mass = (result.get("manufacturing") or {}).get("mass_properties") or {}
        summary.update(status=status, build_id=bid, step_sha256=digest, step_bytes=len(step),
                       volume_mm3=mass.get("volume_mm3"), dims_mm=result.get("dims_mm"))
    raw, checksum = _version_payload({"instruction": instruction, "requirements_text": requirements_text,
                                       "summary": summary, "parent": parent})
    with _connect(_resolve_db_path(project_root)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM projects WHERE project_id=?", (project_id,)).fetchone()
        if not row:
            raise FileNotFoundError("项目不存在。")
        if row["status"] != "active":
            raise ValueError("此项目已归档，请先恢复项目或选择其他项目。")
        if parent is not None and not conn.execute(
            "SELECT 1 FROM design_versions WHERE project_id=? AND version=?", (project_id, parent)
        ).fetchone():
            raise ValueError("父版本不属于当前项目。")
        number = conn.execute(
            "SELECT COALESCE(MAX(version),0)+1 FROM design_versions WHERE project_id=?", (project_id,)
        ).fetchone()[0]
        now = _utc_now()
        conn.execute("""INSERT INTO design_versions(project_id,version,created_at,payload,digest,step)
                        VALUES (?,?,?,?,?,?)""", (project_id, number, now, raw, checksum, step))
        conn.execute("UPDATE projects SET updated_at=? WHERE project_id=?", (now, project_id))
    return dict(summary, project_id=project_id, version=number, parent=parent, created_at=now, digest=checksum)


def _decode_version(row: sqlite3.Row, *, detail: bool = False) -> dict:
    if sha256(row["payload"].encode("utf-8")).hexdigest() != row["digest"]:
        raise ValueError(f"V{row['version']} 的版本校验失败，无法使用。")
    data = json.loads(row["payload"])
    item = dict(data["summary"], project_id=row["project_id"], version=row["version"],
                created_at=row["created_at"], digest=row["digest"], parent=data["parent"])
    if detail:
        item.update(instruction=data["instruction"], requirements_text=data["requirements_text"])
    return item


def list_design_versions(project_id: str, *, before: int | None = None, project_root: Path | None = None) -> list:
    with _connect(_resolve_db_path(project_root)) as conn:
        rows = conn.execute("""SELECT project_id,version,created_at,payload,digest FROM design_versions
            WHERE project_id=? AND (? IS NULL OR version < ?) ORDER BY version DESC LIMIT 50""",
            (project_id, before, before))
        items = []
        for row in rows:
            try:
                items.append(_decode_version(row))
            except ValueError:
                items.append({"version": row["version"], "name": "版本校验失败", "status": "DAMAGED"})
        return items


def read_design_version(project_id: str, version: int, *, download: bool = False,
                        project_root: Path | None = None) -> dict | bytes:
    with _connect(_resolve_db_path(project_root)) as conn:
        columns = "project_id,version,created_at,payload,digest" + (",step" if download else "")
        row = conn.execute(f"SELECT {columns} FROM design_versions WHERE project_id=? AND version=?",
                           (project_id, version)).fetchone()
        if row is None:
            raise FileNotFoundError("当前项目中没有这个版本。")
        item = _decode_version(row, detail=True)
        if not download:
            return item
        if not row["step"]:
            raise FileNotFoundError("该草稿没有 STEP 文件。")
        if sha256(row["step"]).hexdigest() != item["step_sha256"]:
            raise ValueError("STEP 文件校验失败。")
        return row["step"]


def assign_artifact_to_project(
    artifact_id: str,
    project_id: str | None,
    *,
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Attach (or detach when project_id is None) an indexed artifact to a project."""
    aid = str(artifact_id or "").strip()
    if not _ARTIFACT_ID_RE.match(aid):
        raise ValueError(f"非法产物编号：{artifact_id!r}")
    pid = str(project_id).strip() if project_id else None
    if pid is not None and not _PROJECT_ID_RE.match(pid):
        raise ValueError(f"非法项目编号：{project_id!r}")
    db_file = _resolve_db_path(project_root, db_path)
    now = _utc_now()
    with _connect(db_file) as conn:
        if pid is not None:
            prow = conn.execute("SELECT 1 FROM projects WHERE project_id = ?", (pid,)).fetchone()
            if prow is None:
                raise FileNotFoundError(f"未找到项目：{pid}")
        cur = conn.execute(
            "UPDATE artifacts SET project_id = ?, updated_at = ? WHERE artifact_id = ?",
            (pid, now, aid),
        )
        if cur.rowcount == 0:
            raise FileNotFoundError(f"未找到产物：{aid}")
        if pid is not None:
            conn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (now, pid))
        row = conn.execute("SELECT * FROM artifacts WHERE artifact_id = ?", (aid,)).fetchone()
    return _row_to_artifact(row)


# ===========================================================================
# 2. Output Artifact Registration & Fast Directory Indexer
# ===========================================================================
def _compute_rel_under_output(resolved: Path, project_root: Path | str | None) -> str:
    roots = app_paths.allowed_artifact_roots(project_root)
    for base in roots:
        if resolved.is_relative_to(base):
            rel = resolved.relative_to(base).as_posix()
            if not rel or rel == ".":
                raise ValueError("不能将根目录本身注册为单个产物")
            return rel
    raise ValueError(f"路径越界（仅允许索引 output/ 或 deliverables/ 目录内产物）：{resolved}")


def register_artifact(
    path: Path | str,
    *,
    kind: str | None = None,
    name: str | None = None,
    project_id: str | None = None,
    meta: dict[str, Any] | None = None,
    compute_hash: bool = True,
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Register or update a CAD/drawing/package/directory artifact inside SQLite."""
    p = Path(path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"产物不存在：{p}")
    rel_path = _compute_rel_under_output(p, project_root)
    is_dir = p.is_dir()
    resolved_kind = kind or ("scan_dir" if is_dir else _EXT_TO_KIND.get(p.suffix.lower(), "other"))
    resolved_name = str(name or p.name).strip()[:160]
    st = p.stat()
    size_bytes = 0 if is_dir else int(st.st_size)
    mtime_epoch = float(st.st_mtime)
    now = _utc_now()
    meta_str = json.dumps(meta or {}, ensure_ascii=False)

    db_file = _resolve_db_path(project_root, db_path)
    with _connect(db_file) as conn:
        existing = conn.execute("SELECT * FROM artifacts WHERE rel_path = ?", (rel_path,)).fetchone()
        if project_id is not None:
            pid_clean = str(project_id).strip()
            if pid_clean and not _PROJECT_ID_RE.match(pid_clean):
                raise ValueError(f"非法项目编号：{project_id!r}")
            if pid_clean:
                prow = conn.execute("SELECT 1 FROM projects WHERE project_id = ?", (pid_clean,)).fetchone()
                if prow is None:
                    pid_clean = None
        else:
            pid_clean = existing["project_id"] if existing else None

        digest = ""
        if not is_dir and compute_hash:
            if (
                existing is not None
                and existing["sha256"]
                and abs(float(existing["mtime_epoch"]) - mtime_epoch) < 1e-3
                and int(existing["size_bytes"]) == size_bytes
            ):
                digest = str(existing["sha256"])
            else:
                digest = _sha256_file(p)
        elif existing is not None:
            digest = str(existing["sha256"] or "")

        if existing is not None:
            aid = existing["artifact_id"]
            conn.execute(
                """
                UPDATE artifacts
                SET project_id = ?, kind = ?, name = ?, abs_path = ?, size_bytes = ?,
                    sha256 = ?, meta_json = ?, mtime_epoch = ?, updated_at = ?
                WHERE artifact_id = ?
                """,
                (pid_clean, resolved_kind, resolved_name, str(p), size_bytes, digest, meta_str, mtime_epoch, now, aid),
            )
        else:
            aid = f"ART_{uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO artifacts(
                    artifact_id, project_id, kind, name, rel_path, abs_path,
                    size_bytes, sha256, meta_json, mtime_epoch, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (aid, pid_clean, resolved_kind, resolved_name, rel_path, str(p), size_bytes, digest, meta_str, mtime_epoch, now, now),
            )
        if pid_clean:
            conn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (now, pid_clean))
        row = conn.execute("SELECT * FROM artifacts WHERE artifact_id = ?", (aid,)).fetchone()
    return _row_to_artifact(row)


def sync_output_artifacts(
    *,
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
    max_files: int = 800,
    max_per_kind: int = 200,
) -> dict[str, Any]:
    """Scan `<output_root>` (and `<app_root>/output` if separated) and sync SQLite index.

    Uses newest-first per-kind quota so hundreds of archived `.sldprt` files never starve
    recent `.step`, `_flat.dxf`, `.pdf`, `occ_builds`, or `release_packages` entries.
    """
    app_root = app_paths.get_app_root(project_root)
    data_out = app_paths.get_output_root(app_root)
    app_out = (app_root / "output").resolve()
    scan_roots: list[Path] = []
    for cand in (data_out, app_out):
        if cand.is_dir() and cand not in scan_roots:
            scan_roots.append(cand)

    db_file = _resolve_db_path(app_root, db_path)
    discovered_rel: set[str] = set()
    scan_dir_candidates: dict[str, tuple[Path, int, float]] = {}
    upserted = 0
    now = _utc_now()

    # Phase 1: Fast filesystem walk (stat-only) grouped by kind, skipping internal `_...` dirs
    candidates_by_kind: dict[str, list[tuple[float, str, Path, str, int, tuple[str, ...]]]] = {}
    for out_base in scan_roots:
        for dirpath, subdirs, filenames in os.walk(out_base, followlinks=False):
            subdirs[:] = sorted(
                d for d in subdirs
                if d not in _SKIP_INDEX_DIRS
                and not d.startswith(".")
                and not d.startswith("_")
                and not d.startswith("tmp")
            )
            cur = Path(dirpath)
            rel_dir = cur.relative_to(out_base)
            rel_parts = rel_dir.parts

            for fname in filenames:
                fp = cur / fname
                ext = fp.suffix.lower()
                kind = _EXT_TO_KIND.get(ext)
                if not kind:
                    continue
                if kind == "release_zip" and "release_packages" not in rel_parts:
                    continue
                try:
                    st = fp.stat()
                except OSError:
                    continue
                rel_posix = fp.relative_to(out_base).as_posix()
                mt = float(st.st_mtime)
                candidates_by_kind.setdefault(kind, []).append(
                    (mt, rel_posix, fp.resolve(), fp.name, int(st.st_size), rel_parts)
                )

                if kind in ("step", "dxf", "sldprt", "pdf_drawing") and rel_parts:
                    top_name = rel_parts[0]
                    if top_name == "occ_builds" and len(rel_parts) >= 2:
                        cand_dir = out_base / "occ_builds" / rel_parts[1]
                        cand_rel = f"occ_builds/{rel_parts[1]}"
                        prev_c = scan_dir_candidates.get(cand_rel)
                        cnt = (prev_c[1] + 1) if prev_c else 1
                        cmt = max(prev_c[2], mt) if prev_c else mt
                        scan_dir_candidates[cand_rel] = (cand_dir.resolve(), cnt, cmt)
                    elif top_name not in _NON_SCAN_TOP_DIRS and not top_name.startswith("_"):
                        cand_dir = out_base / top_name
                        cand_rel = top_name
                        prev_c = scan_dir_candidates.get(cand_rel)
                        cnt = (prev_c[1] + 1) if prev_c else 1
                        cmt = max(prev_c[2], mt) if prev_c else mt
                        scan_dir_candidates[cand_rel] = (cand_dir.resolve(), cnt, cmt)

    # Phase 2: Select newest items per kind (bounded by max_per_kind and total max_files)
    selected_entries: list[tuple[str, float, str, Path, str, int, tuple[str, ...]]] = []
    kind_order = ("step", "dxf", "pdf_drawing", "release_zip", "sldprt")
    for k in kind_order:
        rows_k = candidates_by_kind.get(k, [])
        rows_k.sort(key=lambda x: x[0], reverse=True)
        for item in rows_k[:max_per_kind]:
            selected_entries.append((k, *item))
    if len(selected_entries) > max_files:
        selected_entries = selected_entries[:max_files]
    indexed_files = len(selected_entries)

    with _connect(db_file) as conn:
        existing_rows = {
            r["rel_path"]: r
            for r in conn.execute("SELECT artifact_id, rel_path, kind, abs_path, mtime_epoch, size_bytes, sha256, project_id, meta_json FROM artifacts").fetchall()
        }

        def _hydrate_release_meta(fp: Path, base_meta: dict[str, Any], prev_row: Any) -> dict[str, Any]:
            merged: dict[str, Any] = {}
            if prev_row is not None and prev_row["meta_json"]:
                try:
                    prev_m = json.loads(prev_row["meta_json"])
                    if isinstance(prev_m, dict):
                        merged.update(prev_m)
                except Exception:
                    pass
            merged.update(base_meta)
            merged["disk_exists"] = True
            if not merged.get("package_id"):
                sc_p = fp.parent / "RELEASE_MANIFEST.json"
                if sc_p.is_file():
                    try:
                        sc = json.loads(sc_p.read_text(encoding="utf-8"))
                        tr = sc.get("traceability") if isinstance(sc.get("traceability"), dict) else {}
                        merged.setdefault("package_id", sc.get("package_id") or fp.parent.name)
                        if tr.get("version") is not None:
                            merged.setdefault("version", tr.get("version"))
                        if sc.get("revision"):
                            merged.setdefault("revision", sc.get("revision"))
                        if sc.get("readiness_status"):
                            merged.setdefault("readiness_status", sc.get("readiness_status"))
                        if sc.get("readiness_label"):
                            merged.setdefault("readiness_label", sc.get("readiness_label"))
                        merged.setdefault("zip_integrity_verified", bool(sc.get("zip_integrity_verified", True)))
                        merged.setdefault("drawing_count", len(sc.get("generated_drawings") or []))
                    except Exception:
                        pass
            return merged

        def _upsert_row(rel: str, fp: Path, kind: str, name: str, size_b: int, mtime: float, meta_obj: dict[str, Any]) -> None:
            nonlocal upserted
            discovered_rel.add(rel)
            prev = existing_rows.get(rel)
            if (
                prev is not None
                and abs(float(prev["mtime_epoch"]) - mtime) < 1e-3
                and int(prev["size_bytes"]) == size_b
            ):
                return
            aid = prev["artifact_id"] if prev is not None else f"ART_{uuid4().hex[:12]}"
            pid = prev["project_id"] if prev is not None else None
            # R9.5: Never overwrite historical release_zip SHA/metadata during sync!
            # Keep original recorded sha256/size_bytes on existing release_zip rows so tampering is detected!
            if kind == "release_zip":
                merged_meta = _hydrate_release_meta(fp, meta_obj, prev)
                if prev is not None and prev["sha256"]:
                    conn.execute(
                        "UPDATE artifacts SET meta_json = ?, updated_at = ? WHERE artifact_id = ?",
                        (json.dumps(merged_meta, ensure_ascii=False), now, aid),
                    )
                    upserted += 1
                    return
                meta_obj = merged_meta
            digest = ""
            if fp.is_file() and size_b <= 5 * 1024 * 1024:
                try:
                    digest = _sha256_file(fp)
                except OSError:
                    digest = ""
            meta_json = json.dumps(meta_obj, ensure_ascii=False)
            if prev is not None:
                conn.execute(
                    """
                    UPDATE artifacts
                    SET kind = ?, name = ?, abs_path = ?, size_bytes = ?, sha256 = ?,
                        meta_json = ?, mtime_epoch = ?, updated_at = ?
                    WHERE artifact_id = ?
                    """,
                    (kind, name, str(fp), size_b, digest, meta_json, mtime, now, aid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO artifacts(
                        artifact_id, project_id, kind, name, rel_path, abs_path,
                        size_bytes, sha256, meta_json, mtime_epoch, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (aid, pid, kind, name, rel, str(fp), size_b, digest, meta_json, mtime, now, now),
                )
            upserted += 1

        for kind, mt, rel_posix, fp, fname, size_b, rel_parts in selected_entries:
            parent_rel = "/".join(rel_parts) if rel_parts else ""
            _upsert_row(
                rel_posix,
                fp,
                kind,
                fname,
                size_b,
                mt,
                {"ext": fp.suffix.lower(), "parent_dir": parent_rel},
            )

        sorted_dirs = sorted(scan_dir_candidates.items(), key=lambda kv: kv[1][2], reverse=True)[:max_per_kind]
        for rel_d, (abs_d, fcount, mt) in sorted_dirs:
            _upsert_row(
                rel_d,
                abs_d,
                "scan_dir",
                f"{abs_d.name} ({fcount} 个交付件)",
                0,
                mt,
                {"file_count": fcount},
            )

        # Prune stale non-delivery entries whose backing paths were deleted from disk.
        # R9.5: NEVER silently delete historical `release_zip` delivery records — mark them MISSING_ON_DISK instead!
        stale_ids: list[str] = []
        for rel, r in existing_rows.items():
            if rel in discovered_rel:
                continue
            if Path(str(r["abs_path"])).exists():
                continue
            if r["kind"] == "release_zip":
                try:
                    old_meta = json.loads(r["meta_json"]) if r["meta_json"] else {}
                    if not isinstance(old_meta, dict):
                        old_meta = {}
                except Exception:
                    old_meta = {}
                old_meta["disk_exists"] = False
                old_meta["zip_integrity_verified"] = False
                old_meta["live_status"] = "MISSING_ON_DISK"
                conn.execute(
                    "UPDATE artifacts SET meta_json = ?, updated_at = ? WHERE artifact_id = ?",
                    (json.dumps(old_meta, ensure_ascii=False), now, r["artifact_id"]),
                )
            else:
                stale_ids.append(r["artifact_id"])
        for aid in stale_ids:
            conn.execute("DELETE FROM artifacts WHERE artifact_id = ?", (aid,))

        counts_rows = conn.execute("SELECT kind, COUNT(*) AS cnt FROM artifacts GROUP BY kind").fetchall()
        counts = {r["kind"]: int(r["cnt"]) for r in counts_rows}
        total = sum(counts.values())

    return {
        "ok": True,
        "synced_at": now,
        "scanned_files": indexed_files,
        "upserted": upserted,
        "pruned": len(stale_ids),
        "total_artifacts": total,
        "counts_by_kind": counts,
    }


def list_artifacts(
    *,
    kind: str | None = None,
    project_id: str | None = None,
    query: str = "",
    limit: int = 150,
    auto_sync_if_empty: bool = True,
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Query indexed artifacts (filtered by kind/project/search) for visual dropdown pickers."""
    db_file = _resolve_db_path(project_root, db_path)
    with _connect(db_file) as conn:
        total_cnt = int(conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0])

    if total_cnt == 0 and auto_sync_if_empty:
        sync_output_artifacts(project_root=project_root, db_path=db_file)

    lim = max(1, min(500, int(limit or 150)))
    clauses: list[str] = []
    params: list[Any] = []
    if kind and kind != "all":
        clauses.append("kind = ?")
        params.append(str(kind).strip())
    if project_id:
        clauses.append("project_id = ?")
        params.append(str(project_id).strip())

    sql = "SELECT * FROM artifacts"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY mtime_epoch DESC, updated_at DESC LIMIT ?"
    q = str(query or "").strip().casefold()
    params.append(lim * 2 if q else lim)

    with _connect(db_file) as conn:
        rows = conn.execute(sql, params).fetchall()

    out: list[dict[str, Any]] = []
    for row in rows:
        item = _row_to_artifact(row)
        if q and q not in f"{item['name']} {item['rel_path']} {item['kind']}".casefold():
            continue
        out.append(item)
        if len(out) >= lim:
            break
    return out


def get_db_stats(
    *,
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Return lightweight database health & row counts (safe for diagnostics)."""
    db_file = _resolve_db_path(project_root, db_path)
    with _connect(db_file) as conn:
        p_cnt = int(conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0])
        a_rows = conn.execute("SELECT kind, COUNT(*) AS cnt FROM artifacts GROUP BY kind").fetchall()
        counts = {r["kind"]: int(r["cnt"]) for r in a_rows}
    return {
        "db_file": db_file.name,
        "db_bytes": db_file.stat().st_size if db_file.is_file() else 0,
        "project_count": p_cnt,
        "artifact_total": sum(counts.values()),
        "artifacts_by_kind": counts,
    }


# ===========================================================================
# 3. Strictly Sanitized 1-Click Support Diagnostic Bundle Exporter
# ===========================================================================
def sanitize_text_for_diagnostics(text: str) -> tuple[str, int]:
    """Redact API keys, Bearer/Basic tokens, passwords, emails, and OS usernames."""
    out = str(text or "")
    total_hits = 0
    for pattern, repl in _REDACT_PATTERNS:
        out, n = pattern.subn(repl, out)
        total_hits += n
    return out, total_hits


def sanitize_json_obj(obj: Any) -> tuple[Any, int]:
    """Recursively sanitize any JSON-compatible object before diagnostic export."""
    if isinstance(obj, str):
        return sanitize_text_for_diagnostics(obj)
    if isinstance(obj, list):
        total = 0
        out_list = []
        for item in obj:
            s_item, n = sanitize_json_obj(item)
            out_list.append(s_item)
            total += n
        return out_list, total
    if isinstance(obj, dict):
        total = 0
        out_dict: dict[str, Any] = {}
        for k, v in obj.items():
            k_str = str(k)
            k_low = k_str.casefold()
            if k_low in _SENSITIVE_JSON_KEYS or k_low.endswith(("_api_key", "_secret", "_password", "_token")):
                out_dict[k_str] = "[REDACTED]"
                total += 1
            else:
                s_val, n = sanitize_json_obj(v)
                out_dict[k_str] = s_val
                total += n
        return out_dict, total
    return obj, 0


def _run_zero_com_doctor_safe(app_root: Path) -> dict[str, Any]:
    doctor_py = app_root / "tools" / "workbench_doctor.py"
    if not doctor_py.is_file():
        return {"ok": False, "summary": "workbench_doctor.py 不存在", "checks": []}
    try:
        spec = importlib.util.spec_from_file_location("_aimr_diag_doctor", doctor_py)
        if spec is None or spec.loader is None:
            raise RuntimeError("无法加载 workbench_doctor")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.run_doctor(project_root=app_root)
    except Exception as exc:
        return {"ok": False, "summary": f"自检执行异常：{type(exc).__name__}: {exc}", "checks": []}


def export_diagnostic_bundle(
    *,
    project_root: Path | str | None = None,
    db_path: Path | str | None = None,
    extra_log_paths: list[Path | str] | None = None,
    max_log_bytes: int = 65536,
) -> dict[str, Any]:
    """Create a strictly sanitized diagnostic ZIP for GitHub Issues / support troubleshooting."""
    app_root = app_paths.get_app_root(project_root)
    diag_root = app_paths.get_diagnostics_root(app_root, create=True)
    out_root = app_paths.get_output_root(app_root)
    diag_id = f"DIAG_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    zip_name = f"AIMR_{diag_id}_Sanitized.zip"
    zip_path = (diag_root / zip_name).resolve()

    total_redactions = 0

    raw_sys_info = {
        "product": "AI Modeling Robot Workbench",
        "diagnostic_id": diag_id,
        "exported_at": _utc_now(),
        "sw_solver_calls": 0,
        "os": platform.platform(),
        "os_name": os.name,
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "cpu_count": os.cpu_count(),
        "code_fingerprint": workbench_version.code_fingerprint(app_root)[:12],
    }
    sys_info, n1 = sanitize_json_obj(raw_sys_info)
    total_redactions += n1

    storage_layout, n2 = sanitize_json_obj(app_paths.describe_storage_layout(app_root))
    total_redactions += n2

    doctor_rep, n3 = sanitize_json_obj(_run_zero_com_doctor_safe(app_root))
    total_redactions += n3

    db_stats, n4 = sanitize_json_obj(get_db_stats(project_root=app_root, db_path=db_path))
    total_redactions += n4

    # Gather recent logs (tail capped by max_log_bytes, strictly sanitized)
    log_candidates: list[Path] = [
        out_root / "workbench-launch.log",
        app_root / "output" / "workbench-launch.log",
    ]
    logs_dir = app_paths.get_logs_root(app_root)
    if logs_dir.is_dir():
        log_candidates.extend(sorted(logs_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:4])
    for ep in (extra_log_paths or []):
        log_candidates.append(Path(ep))

    seen_logs: set[Path] = set()
    log_chunks: list[str] = []
    included_log_count = 0
    for lp in log_candidates:
        try:
            rp = lp.resolve()
        except OSError:
            continue
        if rp in seen_logs or not rp.is_file():
            continue
        seen_logs.add(rp)
        try:
            raw_bytes = rp.read_bytes()
            if len(raw_bytes) > max_log_bytes:
                raw_bytes = raw_bytes[-max_log_bytes:]
            raw_text = raw_bytes.decode("utf-8", errors="replace")
            clean_text, n_red = sanitize_text_for_diagnostics(raw_text)
            total_redactions += n_red
            clean_name, _ = sanitize_text_for_diagnostics(rp.name)
            log_chunks.append(f"===== LOG: {clean_name} (tail <= {max_log_bytes} B) =====\n{clean_text}\n")
            included_log_count += 1
        except OSError:
            continue

    recent_logs_text = "\n".join(log_chunks) if log_chunks else "(暂无可收集的近期工作台运行日志)\n"

    readme_text = (
        "AI Modeling Robot (AIMR) 脱敏诊断包\n"
        f"编号：{diag_id}\n"
        f"导出时间：{sys_info['exported_at']}\n"
        "安全说明：\n"
        "  1. 本压缩包仅包含运行环境自检、存储布局、项目库统计与脱敏日志，绝不包含 .env、settings.bin 或客户 CAD 文件。\n"
        "  2. 导出前已自动对 API Key、Bearer/Basic 令牌、密码字段、邮箱与本机用户名执行正则脱敏，并通过防泄漏门禁校验。\n"
        f"  3. 本次共执行 {total_redactions} 处隐私/密钥自动脱敏替换。\n"
    )

    entries: dict[str, str] = {
        "README_DIAGNOSTIC.txt": readme_text,
        "system_info.json": json.dumps(sys_info, ensure_ascii=False, indent=2) + "\n",
        "storage_layout.json": json.dumps(storage_layout, ensure_ascii=False, indent=2) + "\n",
        "doctor_report.json": json.dumps(doctor_rep, ensure_ascii=False, indent=2) + "\n",
        "project_db_stats.json": json.dumps(db_stats, ensure_ascii=False, indent=2) + "\n",
        "recent_logs_sanitized.txt": recent_logs_text,
    }

    # Final leak-guard gate before writing archive
    for arc_name, content in entries.items():
        for rx in _DIAG_LEAK_GUARD:
            if rx.search(content):
                raise RuntimeError(f"诊断包防泄漏门禁拦截：在 {arc_name} 中检测到未脱敏令牌")

    with ZipFile(zip_path, "w", compression=ZIP_DEFLATED, compresslevel=6) as zf:
        for arc_name, content in entries.items():
            zf.writestr(arc_name, content.encode("utf-8"))

    return {
        "ok": True,
        "diagnostic_id": diag_id,
        "zip_filename": zip_name,
        "zip_path": str(zip_path),
        "zip_bytes": zip_path.stat().st_size,
        "zip_sha256": _sha256_file(zip_path),
        "redactions_applied": total_redactions,
        "included_log_files": included_log_count,
        "included_entries": sorted(entries.keys()),
        "download_url": f"/api/workbench/diagnostics/{diag_id}/download",
        "sw_solver_calls": 0,
    }


def get_diagnostic_bundle_zip(diag_id: str, *, project_root: Path | str | None = None) -> Path:
    """Safely locate an exported sanitized diagnostic ZIP by strict diagnostic ID."""
    did = str(diag_id or "").strip()
    if not _DIAG_ID_RE.match(did):
        raise ValueError(f"非法诊断包编号：{diag_id!r}")
    base = app_paths.get_diagnostics_root(project_root)
    if not base.is_dir():
        raise FileNotFoundError(f"未找到诊断包：{did}")
    matches = sorted(base.glob(f"AIMR_{did}_*.zip"))
    if not matches:
        raise FileNotFoundError(f"未找到诊断包：{did}")
    target = matches[0].resolve()
    if not target.is_relative_to(base.resolve()):
        raise ValueError("诊断包路径越界")
    return target
