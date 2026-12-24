"""Reproducible portable release packager with strict allowlist, secret-leak gate, and clean-room boot test."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core.update_checker import APP_VERSION  # noqa: E402

TOP_LEVEL_FILES = (
    "LICENSE",
    "README.md",
    "README_WORKBENCH.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CHANGELOG.md",
    "run_web.py",
    "run_build.py",
    "env_check.py",
    "requirements-workbench.txt",
    ".env.example",
    "install_workbench.bat",
    "启动工作台.bat",
    "启动桌面版.bat",
    "assets/hero_anime.jpg",
)

TOOLS_FILES = (
    "tools/open_workbench.pyw",
    "tools/desktop_shell.py",
    "tools/desktop_shell.pyw",
    "tools/build_windows_installer.py",
    "tools/install_workbench.py",
    "tools/workbench_doctor.py",
    "tools/make_preview.py",
    "tools/mcp_server.py",
)

ALLOWED_DIR_EXTS: dict[str, set[str] | None] = {
    "src": {".py", ".json", ".yaml", ".yml", ".txt", ".md"},
    "web": None,  # all web assets (js/css/json/png/svg/html/ico)
    "examples": {".json", ".md"},
    "assets": {".ico", ".png", ".svg", ".slddrt", ".prtdot", ".asmdot", ".drwdot", ".json", ".txt"},
    "config": {".json", ".yaml", ".yml", ".txt"},
    "installer": {".iss", ".txt", ".md", ".cmd", ".vbs"},
}

FORBIDDEN_PARTS = {
    ".git", ".aimr_tasks", ".venv", "__pycache__", "gen_py", "output", "deliverables",
    "logs", "tmp", ".graphflow", ".zwork", ".agents", "node_modules",
}
FORBIDDEN_SUFFIXES = {
    ".pyc", ".pyo", ".pyd", ".bin", ".key", ".pem", ".pfx", ".p12",
    ".sldprt", ".sldasm", ".slddrw", ".stl", ".step", ".stp", ".pdf", ".zip", ".log", ".lock",
}
SECRET_REGEXES = (
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{24,}"),
)
PERSONAL_PATH_RE = re.compile(
    r"(?i)[A-Z]:[/\\]Users[/\\](?!\[REDACTED_USER\]|YourName|username|user|<|Public|Default|runneradmin)[^/\\\r\n\"'<>`\[\]{}()\s]{2,}"
)
TEXT_SCAN_EXTS = {".py", ".pyw", ".js", ".cjs", ".json", ".yaml", ".yml", ".txt", ".md", ".bat", ".ps1", ".css", ".html", ".iss"}


def _sha256_bytes(data: bytes) -> str:
    return sha256(data).hexdigest()


def is_forbidden_relpath(rel_posix: str) -> str | None:
    parts = [p for p in rel_posix.split("/") if p]
    if not parts:
        return "empty_path"
    for part in parts[:-1]:
        if part in FORBIDDEN_PARTS or part.startswith("tmp"):
            return f"forbidden_dir:{part}"
    name = parts[-1]
    lower = name.casefold()
    if lower == ".env" or (lower.startswith(".env.") and lower != ".env.example"):
        return f"forbidden_env:{name}"
    if lower == "settings.bin":
        return "forbidden_secret_store"
    ext = Path(name).suffix.casefold()
    if ext in FORBIDDEN_SUFFIXES:
        return f"forbidden_ext:{ext}"
    return None


def collect_release_files(project_root: Path) -> list[tuple[str, Path]]:
    """Collect sorted (rel_posix, abs_path) entries strictly from the release allowlist."""
    root = Path(project_root).resolve()
    collected: dict[str, Path] = {}

    for rel in (*TOP_LEVEL_FILES, *TOOLS_FILES):
        p = (root / rel).resolve()
        if p.is_file() and p.is_relative_to(root):
            collected[p.relative_to(root).as_posix()] = p

    for folder, allowed_exts in ALLOWED_DIR_EXTS.items():
        base = (root / folder).resolve()
        if not base.is_dir() or not base.is_relative_to(root):
            continue
        for dirpath, subdirs, filenames in os.walk(base, followlinks=False):
            subdirs[:] = sorted(
                d for d in subdirs
                if d not in FORBIDDEN_PARTS and not d.startswith(".")
            )
            cur = Path(dirpath)
            for fname in sorted(filenames):
                fp = (cur / fname).resolve()
                if not fp.is_file() or not fp.is_relative_to(root):
                    continue
                rel = fp.relative_to(root).as_posix()
                if is_forbidden_relpath(rel):
                    continue
                if allowed_exts is not None and fp.suffix.casefold() not in allowed_exts:
                    continue
                # Skip internal dev-machine fixtures under examples/ containing personal user paths
                if folder == "examples" and fp.suffix.casefold() == ".json" and fp.stat().st_size <= 2 * 1024 * 1024:
                    txt_probe = fp.read_text(encoding="utf-8", errors="ignore")
                    if PERSONAL_PATH_RE.search(txt_probe):
                        continue
                collected[rel] = fp

    return sorted(collected.items(), key=lambda item: item[0])


def audit_release_entries(entries: list[tuple[str, Path]]) -> list[str]:
    """Verify zero forbidden files and zero accidental embedded API credentials."""
    issues: list[str] = []
    for rel, path in entries:
        reason = is_forbidden_relpath(rel)
        if reason:
            issues.append(f"{rel}: {reason}")
            continue
        if path.suffix.casefold() in TEXT_SCAN_EXTS and path.stat().st_size <= 2 * 1024 * 1024:
            text = path.read_text(encoding="utf-8", errors="ignore")
            for rx in SECRET_REGEXES:
                for m in rx.finditer(text):
                    snippet = m.group(0)
                    # Ignore obvious placeholders in docs/examples
                    if any(tok in snippet.lower() for tok in ("xxxx", "example", "placeholder", "your_", "fixture", "test-secret")):
                        continue
                    issues.append(f"{rel}: potential secret pattern matched ({snippet[:10]}...)")
                    break
            m_priv = PERSONAL_PATH_RE.search(text)
            if m_priv:
                issues.append(f"{rel}: personal user profile path leaked ({m_priv.group(0)[:24]}...)")
    return issues


def build_release_zip(
    project_root: Path,
    out_zip: Path,
    *,
    version: str = APP_VERSION,
) -> dict[str, Any]:
    """Package a clean, verified portable workbench release ZIP."""
    root = Path(project_root).resolve()
    entries = collect_release_files(root)
    if not entries:
        raise RuntimeError("未收集到任何可打包的工作台文件。")
    issues = audit_release_entries(entries)
    if issues:
        raise RuntimeError("发布安全门禁拦截：\n" + "\n".join(issues))

    from core import workbench_version
    code_fp = workbench_version.code_fingerprint(root)
    built_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    manifest_files: list[dict[str, Any]] = []
    total_bytes = 0
    out_zip = Path(out_zip).resolve()
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = out_zip.with_suffix(".zip.tmp")
    if tmp_zip.exists():
        tmp_zip.unlink()

    with ZipFile(tmp_zip, "w", compression=ZIP_DEFLATED, compresslevel=6) as zf:
        for rel, path in entries:
            data = path.read_bytes()
            zf.writestr(rel, data)
            total_bytes += len(data)
            manifest_files.append({"path": rel, "bytes": len(data), "sha256": _sha256_bytes(data)})

        manifest = {
            "product": "AI Modeling Robot Workbench",
            "version": version,
            "built_at": built_at,
            "code_fingerprint": code_fp,
            "file_count": len(manifest_files),
            "total_uncompressed_bytes": total_bytes,
            "files": manifest_files,
        }
        zf.writestr("RELEASE_MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")

    tmp_zip.replace(out_zip)
    zip_sha = _sha256_bytes(out_zip.read_bytes())
    return {
        "zip_path": str(out_zip),
        "zip_bytes": out_zip.stat().st_size,
        "zip_sha256": zip_sha,
        "version": version,
        "built_at": built_at,
        "code_fingerprint": code_fp,
        "file_count": len(manifest_files),
        "total_uncompressed_bytes": total_bytes,
    }


def verify_release_zip(zip_path: Path, *, verify_boot: bool = False) -> dict[str, Any]:
    """Extract release ZIP into a clean temp dir, verify SHA-256s, secret gate, and optional FastAPI boot."""
    zp = Path(zip_path).resolve()
    with tempfile.TemporaryDirectory(prefix="aimr_release_verify_") as tmp:
        stage = Path(tmp)
        with ZipFile(zp, "r") as zf:
            names = zf.namelist()
            if "RELEASE_MANIFEST.json" not in names:
                raise RuntimeError("发布包缺少 RELEASE_MANIFEST.json")
            zf.extractall(stage)

        manifest = json.loads((stage / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
        manifest_map = {row["path"]: row for row in manifest["files"]}
        extracted_files = [
            p.relative_to(stage).as_posix()
            for p in stage.rglob("*") if p.is_file() and p.name != "RELEASE_MANIFEST.json"
        ]
        if set(extracted_files) != set(manifest_map):
            raise RuntimeError("解压文件列表与 RELEASE_MANIFEST.json 不一致")

        for rel, row in manifest_map.items():
            reason = is_forbidden_relpath(rel)
            if reason:
                raise RuntimeError(f"发布包中发现禁止文件：{rel} ({reason})")
            actual = _sha256_bytes((stage / rel).read_bytes())
            if actual != row["sha256"]:
                raise RuntimeError(f"发布包文件 SHA-256 不匹配：{rel}")

        from core import workbench_version
        if workbench_version.code_fingerprint(stage) != manifest["code_fingerprint"]:
            raise RuntimeError("解压后的工作台代码指纹与发布清单不一致")

        boot_report = None
        if verify_boot:
            env = dict(os.environ, AIMR_OFFLINE="1", AIMR_DATA_DIR=str(stage / ".verify-data"))
            extra_paths = [
                str(ROOT / "output" / "software_v01_runtime"),
                str(ROOT / "output" / "p1_runtime" / "pywin32"),
            ]
            existing_extra = [p for p in extra_paths if Path(p).is_dir()]
            probe = """
import json
import site
import sys
from http.client import HTTPConnection
for dep in sys.argv[1:]:
    site.addsitedir(dep)  # Process pywin32.pth in developer dependency directories.
from tools import desktop_shell

server = desktop_shell.EmbeddedWorkbenchServer(port=desktop_shell.find_free_port(0))
def request(path, data=None):
    conn = HTTPConnection(server.host, server.port, timeout=8)
    try:
        headers = {'Content-Type': 'application/json'}
        if path.endswith('/doctor'):
            headers['X-AIMR-AI-Settings'] = '1'
        conn.request('GET' if data is None else 'POST', path, json.dumps(data) if data else None, headers)
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f'{path} HTTP {response.status}')
        return response.read()
    finally:
        conn.close()

try:
    server.start()
    if '自由零件工坊' not in request('/').decode('utf-8'):
        raise RuntimeError('首页缺少建模工坊')
    runtime = json.loads(request('/api/workbench/runtime'))
    request('/workbench-static/viewer-3d.js')
    request('/api/workbench/standard-parts/catalog')
    doctor = json.loads(request('/api/workbench/doctor'))
    draft = json.loads(request('/api/workbench/intake', {'text': '做一块安装板，长120，宽70，横向孔距96，纵向孔距48。'}))
    path = '/api/part-tasks/' + draft['task_id']
    for key in ('thickness', 'bolt_d'):
        if draft['question']['field'] != key:
            raise RuntimeError('缺失尺寸追问异常')
        draft = json.loads(request(path + '/answer', {'field': key, 'answer': '8 mm'}))
    task = json.loads(request(path + '/confirm', {'parameters': draft['parsed']}))
    built = json.loads(request(path + '/occ-build', {'version': task['plan_version']}))
    from hashlib import sha256
    if (not built['accepted'] or built['dims_mm'] != [120, 70, 8]
            or built['source_task']['plan_sha256'] != task['plan_sha256']
            or sha256(request(built['urls']['step'])).hexdigest() != built['step_sha256']):
        raise RuntimeError('安装板实测或下载校验失败')
finally:
    server.stop()
if server._thread.is_alive():
    raise RuntimeError('临时工作台未能关闭')
print(json.dumps({'home_ok': True, 'http_verified': True, 'shutdown_ok': True,
    'confirmed_step_ok': True, 'dependency_source': 'developer_runtime' if len(sys.argv)>1 else 'python_environment',
    'runtime': runtime, 'doctor_summary': doctor['summary'], 'doctor_ok': doctor['ok'],
    'warning_checks': [c['id'] for c in doctor['checks'] if c['status']=='warn'],
    'failed_checks': [c['id'] for c in doctor['checks'] if c['status']=='fail']}, ensure_ascii=False))
"""
            res = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-c", probe, *existing_extra],
                cwd=str(stage),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=50,
            )
            if res.returncode != 0:
                raise RuntimeError(f"发布包干净环境启动验证失败：\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}")
            boot_report = json.loads(res.stdout.strip().splitlines()[-1])
            runtime = boot_report["runtime"]
            if runtime["code_fingerprint"] != manifest["code_fingerprint"] or runtime["version"] != manifest["version"]:
                raise RuntimeError("运行中的代码指纹或版本号与发布清单不一致")
            if not boot_report["doctor_ok"]:
                raise RuntimeError("启动环境自检未通过：" + ", ".join(boot_report["failed_checks"]))

        return {
            "ok": True,
            "verified_files": len(manifest_map),
            "code_fingerprint": manifest["code_fingerprint"],
            "boot_report": boot_report,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建并校验机设 AI 工作台便携发布包")
    parser.add_argument("--version", default=APP_VERSION, help=f"发布版本号（默认 {APP_VERSION}）")
    parser.add_argument("--out", default=None, help="输出 ZIP 路径（默认 deliverables/AIMR_Workbench_v<ver>_Portable_<date>.zip）")
    parser.add_argument("--verify-boot", action="store_true", help="解压至干净临时目录并实测启动 FastAPI")
    args = parser.parse_args(argv)

    stamp = datetime.now().strftime("%Y%m%d")
    out_path = Path(args.out) if args.out else (
        ROOT / "deliverables" / f"AIMR_Workbench_v{args.version}_Portable_{stamp}.zip"
    )
    built = build_release_zip(ROOT, out_path, version=args.version)
    verified = verify_release_zip(out_path, verify_boot=args.verify_boot)
    receipt = {**built, "verification": verified}
    receipt_path = out_path.with_name(out_path.stem + "_RECEIPT.json")
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
