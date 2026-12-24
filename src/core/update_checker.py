# -*- coding: utf-8 -*-
"""Privacy-Safe, Offline-Tolerant GitHub Releases Update Checker (v4.0-M4).

Design guarantees:
  - Strictly opt-in / on-demand (never blocks app boot or calls network on import).
  - Respects `AIMR_OFFLINE=1` and `AIMR_DISABLE_UPDATE_CHECK=1` (zero network calls).
  - Zero user telemetry (no machine ID, no username, no CAD info, no API keys sent).
  - Never auto-downloads or executes remote binaries; only returns verified `https://github.com/...` URLs.
  - Local TTL cache in `<tasks_root>/update_check_cache.json` prevents redundant API requests.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

try:
    from core import app_paths
except ImportError:
    from src.core import app_paths


APP_VERSION = "4.8.0"
DEFAULT_GITHUB_REPO = "aimr-cad/ai-modeling-robot"
ENV_GITHUB_REPO = "AIMR_GITHUB_REPO"
ENV_OFFLINE = "AIMR_OFFLINE"
ENV_DISABLE_UPDATES = "AIMR_DISABLE_UPDATE_CHECK"
DEFAULT_CACHE_TTL_S = 6 * 3600

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_SEMVER_RE = re.compile(
    r"^[vV]?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
_ALNUM_TOKEN_RE = re.compile(r"(\d+|[A-Za-z]+)")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _natural_prerelease_key(pre: str) -> tuple[tuple[int, int | str], ...]:
    tokens: list[tuple[int, int | str]] = []
    for part in pre.split("."):
        for seg in _ALNUM_TOKEN_RE.findall(part):
            if seg.isdigit():
                tokens.append((0, int(seg)))
            else:
                tokens.append((1, seg.lower()))
    return tuple(tokens)


def parse_semver(version: str) -> tuple[int, int, int, int, tuple[tuple[int, int | str], ...]]:
    """Parse SemVer 2.0.0 strings including pre-release milestones (e.g. `v4.0.0-m4`)."""
    raw = str(version or "").strip()
    m = _SEMVER_RE.match(raw)
    if not m:
        raise ValueError(f"非标准语义版本号：{version!r}")
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre = m.group(4)
    if not pre:
        return (major, minor, patch, 1, ())
    return (major, minor, patch, 0, _natural_prerelease_key(pre))


def compare_versions(current: str, candidate: str) -> int:
    """Compare two SemVer strings. Returns -1 if current < candidate, 0 if equal, +1 if current > candidate."""
    a = parse_semver(current)
    b = parse_semver(candidate)
    if a < b:
        return -1
    if a > b:
        return 1
    return 0


def is_update_check_disabled() -> bool:
    """Return True if offline mode or update-check opt-out env flags are enabled."""
    for name in (ENV_OFFLINE, ENV_DISABLE_UPDATES):
        val = str(os.environ.get(name, "")).strip().lower()
        if val in ("1", "true", "yes", "on"):
            return True
    return False


def resolve_github_repo(repo: str | None = None) -> str:
    """Resolve and strictly validate `owner/repo` slug."""
    raw = str(repo or os.environ.get(ENV_GITHUB_REPO) or DEFAULT_GITHUB_REPO).strip()
    if not _REPO_RE.match(raw):
        raise ValueError(f"非法的 GitHub 仓库标识：{raw!r}（格式须为 owner/repo）")
    return raw


def _safe_github_url(url: str | None, repo: str) -> str:
    fallback = f"https://github.com/{repo}/releases"
    raw = str(url or "").strip()
    if raw.startswith("https://github.com/"):
        return raw
    return fallback


def _cache_path(project_root: Path | str | None = None) -> Path:
    return app_paths.get_tasks_root(project_root, create=True) / "update_check_cache.json"


def _default_github_fetch(url: str, timeout_s: float, current_version: str) -> dict[str, Any]:
    req = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"AIMR-Workbench/{current_version}",
        },
        method="GET",
    )
    with urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw)


def check_for_updates(
    *,
    current_version: str = APP_VERSION,
    repo: str | None = None,
    force_refresh: bool = False,
    cache_ttl_s: int = DEFAULT_CACHE_TTL_S,
    timeout_s: float = 4.0,
    fetcher: Callable[[str, float], dict[str, Any]] | None = None,
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    """Check GitHub Releases for a newer public release without ever auto-downloading binaries."""
    slug = resolve_github_repo(repo)
    releases_url = f"https://github.com/{slug}/releases"

    if is_update_check_disabled():
        return {
            "ok": True,
            "status": "disabled_offline",
            "message": "已启用离线/隐私模式，未发起外部版本检查请求。",
            "current_version": current_version,
            "latest_version": None,
            "update_available": False,
            "repo": slug,
            "release_url": releases_url,
            "release_notes": "",
            "published_at": None,
            "from_cache": False,
            "network_called": False,
            "checked_at": _utc_now(),
        }

    cache_file = _cache_path(project_root)
    now_epoch = time.time()
    if not force_refresh and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("repo") == slug
                and cached.get("current_version") == current_version
                and (now_epoch - float(cached.get("cached_epoch") or 0.0)) < float(cache_ttl_s)
            ):
                out = dict(cached)
                out["from_cache"] = True
                out["network_called"] = False
                return out
        except Exception:
            pass

    api_url = f"https://api.github.com/repos/{slug}/releases/latest"
    try:
        if fetcher is not None:
            payload = fetcher(api_url, timeout_s)
        else:
            payload = _default_github_fetch(api_url, timeout_s, current_version)
    except HTTPError as exc:
        status = "no_release_yet" if exc.code == 404 else "offline_or_unreachable"
        msg = (
            "该 GitHub 仓库暂未发布正式 Release（本地版本可正常使用）。"
            if exc.code == 404
            else f"GitHub API 暂时不可用（HTTP {exc.code}），已保持离线安全模式。"
        )
        return {
            "ok": True,
            "status": status,
            "message": msg,
            "current_version": current_version,
            "latest_version": None,
            "update_available": False,
            "repo": slug,
            "release_url": releases_url,
            "release_notes": "",
            "published_at": None,
            "from_cache": False,
            "network_called": True,
            "checked_at": _utc_now(),
        }
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            "ok": True,
            "status": "offline_or_unreachable",
            "message": f"当前处于离线环境或无法访问 GitHub（{type(exc).__name__}），不影响本机全部建模功能。",
            "current_version": current_version,
            "latest_version": None,
            "update_available": False,
            "repo": slug,
            "release_url": releases_url,
            "release_notes": "",
            "published_at": None,
            "from_cache": False,
            "network_called": True,
            "checked_at": _utc_now(),
        }

    tag = str(payload.get("tag_name") or "").strip()
    latest_ver = tag.lstrip("vV") if tag else None
    rel_url = _safe_github_url(payload.get("html_url"), slug)
    notes = str(payload.get("body") or "").strip()[:1200]
    published_at = payload.get("published_at")

    update_avail = False
    status = "up_to_date"
    msg = f"当前已是最新版本 v{current_version}。"
    if latest_ver:
        try:
            cmp_res = compare_versions(current_version, latest_ver)
            if cmp_res < 0:
                update_avail = True
                status = "update_available"
                msg = f"发现新版本 v{latest_ver}（当前 v{current_version}），可点击前往 GitHub Releases 自行下载升级。"
            elif cmp_res > 0:
                status = "ahead_of_release"
                msg = f"当前开发/预览版本 v{current_version} 领先于最新公开版 v{latest_ver}。"
        except ValueError:
            status = "unknown_remote_version"
            msg = f"远端标签 {tag!r} 非标准语义版本，请访问发布页手动查看。"

    result = {
        "ok": True,
        "status": status,
        "message": msg,
        "current_version": current_version,
        "latest_version": latest_ver,
        "latest_tag": tag,
        "update_available": update_avail,
        "repo": slug,
        "release_url": rel_url,
        "release_notes": notes,
        "published_at": published_at,
        "from_cache": False,
        "network_called": True,
        "checked_at": _utc_now(),
        "cached_epoch": now_epoch,
    }
    try:
        tmp = cache_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(cache_file)
    except OSError:
        pass
    return result
