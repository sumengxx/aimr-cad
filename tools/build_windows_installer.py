# -*- coding: utf-8 -*-
"""Zero-Python Windows Installer & Standalone Bundle Builder (v4.4 Stage A).

Builds a verified, secret-gated Windows staging tree + optional embedded Python 3.13
runtime (`python-embed/` + preconfigured `._pth` + `sitecustomize.py` + ABI-locked
offline `site-packages/`), optionally runs a stripped-PATH zero-Python isolated
end-to-end verification (`--verify-standalone`), and produces:
  - `AIMR_Setup_v<ver>_win64.exe` via Inno Setup 6 (`ISCC.exe`) when `--mode inno|auto`,
  - `AIMR_Standalone_v<ver>_win64.zip` (zero-Python extract-and-run ZIP) via `--mode standalone-zip`
    or `--also-standalone-zip`, and/or
  - `AIMR_InstallerKit_v<ver>_win64.zip` when `ISCC.exe` is unavailable or `--mode portable-bundle`.

Usage:
  py -3.13 tools/build_windows_installer.py --check
  py -3.13 tools/build_windows_installer.py --prepare-runtime --verify-standalone --also-standalone-zip
  py -3.13 tools/build_windows_installer.py --mode inno --embed-python build_rt/python-embed.zip --wheelhouse build_rt/wheels --verify-standalone
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core.update_checker import APP_VERSION  # noqa: E402

ISS_PATH = ROOT / "installer" / "AIMR_Setup.iss"
DEFAULT_EMBED_PYTHON_VERSION = "3.13.6"
DEFAULT_REQUIREMENTS_FILE = "requirements-workbench.txt"
_PTH_MINOR_RE = re.compile(r"^python(\d)(\d+)\._pth$", re.IGNORECASE)
_CP_TAG_RE = re.compile(r"-cp(\d)(\d+)-", re.IGNORECASE)


def _load_package_release():
    path = ROOT / "tools" / "package_release.py"
    spec = importlib.util.spec_from_file_location("_aimr_pkg_rel", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 tools/package_release.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def discover_iscc_compiler() -> Path | None:
    """Locate Inno Setup 6 command-line compiler (`ISCC.exe`), including per-user installs."""
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    candidates = [
        os.environ.get("AIMR_ISCC_PATH", "").strip().strip('"'),
        str(Path(local_app) / "Programs" / "Inno Setup 6" / "ISCC.exe") if local_app else "",
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
        shutil.which("ISCC") or "",
        shutil.which("iscc") or "",
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return Path(cand).resolve()
    return None


def render_desktop_cmd_wrapper() -> str:
    """Generate zero-Python-aware Windows launcher CMD script for installed & portable builds."""
    return (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "setlocal\r\n"
        'set "APP_DIR=%~dp0"\r\n'
        'if "%APP_DIR:~-1%"=="\\" set "APP_DIR=%APP_DIR:~0,-1%"\r\n'
        'if exist "%APP_DIR%\\python-embed\\python.exe" (\r\n'
        '  "%APP_DIR%\\python-embed\\python.exe" -B -X utf8 "%APP_DIR%\\tools\\desktop_shell.py" %*\r\n'
        "  exit /b %errorlevel%\r\n"
        ")\r\n"
        'if exist "%APP_DIR%\\.venv\\Scripts\\python.exe" (\r\n'
        '  "%APP_DIR%\\.venv\\Scripts\\python.exe" -B -X utf8 "%APP_DIR%\\tools\\desktop_shell.py" %*\r\n'
        "  exit /b %errorlevel%\r\n"
        ")\r\n"
        "where py >nul 2>&1\r\n"
        "if %errorlevel%==0 (\r\n"
        '  py -3 -B -X utf8 "%APP_DIR%\\tools\\desktop_shell.py" %*\r\n'
        "  exit /b %errorlevel%\r\n"
        ")\r\n"
        'python -B -X utf8 "%APP_DIR%\\tools\\desktop_shell.py" %*\r\n'
        "exit /b %errorlevel%\r\n"
    )


def render_desktop_vbs_wrapper() -> str:
    """Generate zero-console VBScript launcher used by Start Menu / Desktop shortcuts."""
    return (
        'Set fso = CreateObject("Scripting.FileSystemObject")\r\n'
        'Set sh = CreateObject("WScript.Shell")\r\n'
        'appDir = fso.GetParentFolderName(WScript.ScriptFullName)\r\n'
        'pywEmbed = appDir & "\\python-embed\\pythonw.exe"\r\n'
        'pywVenv = appDir & "\\.venv\\Scripts\\pythonw.exe"\r\n'
        'scriptPath = appDir & "\\tools\\desktop_shell.pyw"\r\n'
        'If fso.FileExists(pywEmbed) Then\r\n'
        '  cmd = Chr(34) & pywEmbed & Chr(34) & " -B -X utf8 " & Chr(34) & scriptPath & Chr(34)\r\n'
        'ElseIf fso.FileExists(pywVenv) Then\r\n'
        '  cmd = Chr(34) & pywVenv & Chr(34) & " -B -X utf8 " & Chr(34) & scriptPath & Chr(34)\r\n'
        'Else\r\n'
        '  cmd = "pyw -3 -B -X utf8 " & Chr(34) & scriptPath & Chr(34)\r\n'
        'End If\r\n'
        'sh.CurrentDirectory = appDir\r\n'
        'sh.Run cmd, 0, False\r\n'
    )


def render_embedded_sitecustomize() -> str:
    """Generate `python-embed/sitecustomize.py` so every embedded entry processes `.pth` and Windows DLL dirs."""
    return (
        '"""Auto-wire AIMR embedded site-packages (.pth files and native Windows DLL search paths)."""\n'
        "from __future__ import annotations\n\n"
        "import os\n"
        "from pathlib import Path\n"
        "import site\n\n"
        "_EMBED_DIR = Path(__file__).resolve().parent\n"
        "_APP_ROOT = _EMBED_DIR.parent\n"
        "_SITE_PKG = _APP_ROOT / 'site-packages'\n"
        "_DLL_HANDLES = []\n\n"
        "if _SITE_PKG.is_dir():\n"
        "    site.addsitedir(str(_SITE_PKG))\n"
        "    if os.name == 'nt' and hasattr(os, 'add_dll_directory'):\n"
        "        _candidates = [\n"
        "            _SITE_PKG / 'pywin32_system32',\n"
        "            _SITE_PKG / 'lib',\n"
        "            _SITE_PKG / 'pymupdf',\n"
        "            _SITE_PKG / 'gmsh',\n"
        "            *sorted(_SITE_PKG.glob('*.libs')),\n"
        "        ]\n"
        "        _seen = set()\n"
        "        for _dll_dir in _candidates:\n"
        "            if _dll_dir.is_dir():\n"
        "                _key = str(_dll_dir.resolve())\n"
        "                if _key not in _seen:\n"
        "                    _seen.add(_key)\n"
        "                    try:\n"
        "                        _DLL_HANDLES.append(os.add_dll_directory(_key))\n"
        "                    except OSError:\n"
        "                        pass\n"
    )


def configure_embedded_python_pth(embed_dir: Path) -> Path:
    """Enable `import site` and wire `..`, `../src`, `../site-packages` inside Python embeddable `._pth`."""
    pth_files = sorted(embed_dir.glob("python*._pth"))
    if not pth_files:
        pth_path = embed_dir / "python313._pth"
        lines = ["python313.zip", "."]
    else:
        pth_path = pth_files[0]
        raw_lines = pth_path.read_text(encoding="utf-8", errors="replace").splitlines()
        lines = [
            ln for ln in raw_lines
            if ln.strip() and not ln.strip().startswith("#import site") and ln.strip() != "import site"
        ]

    for extra in ("..", "../src", "../site-packages"):
        if extra not in lines:
            lines.append(extra)
    lines.append("import site")
    pth_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return pth_path


def write_embedded_sitecustomize(embed_dir: Path) -> Path:
    """Write `sitecustomize.py` into `python-embed/` so `import site` auto-loads `.pth` & DLL directories."""
    sc_path = Path(embed_dir) / "sitecustomize.py"
    sc_path.write_text(render_embedded_sitecustomize(), encoding="utf-8")
    return sc_path


def detect_embed_python_minor(embed_dir: Path) -> str:
    """Infer embedded Python `major.minor` (e.g. `'3.13'`) from `pythonXYZ._pth`."""
    for pth in sorted(Path(embed_dir).glob("python*._pth")):
        m = _PTH_MINOR_RE.match(pth.name)
        if m:
            return f"{m.group(1)}.{m.group(2)}"
    return "3.13"


def validate_wheelhouse_abi(wheel_files: list[Path], target_minor: str) -> list[str]:
    """Return any wheel filenames whose CPython ABI tag conflicts with `target_minor` (e.g. `3.13`)."""
    expected_tag = target_minor.replace(".", "")
    mismatches: list[str] = []
    for whl in wheel_files:
        name = whl.name
        if "-abi3-" in name.lower():
            continue
        m = _CP_TAG_RE.search(name)
        if m:
            found_tag = f"{m.group(1)}{m.group(2)}"
            if found_tag != expected_tag:
                mismatches.append(f"{name} (cp{found_tag} != cp{expected_tag})")
    return mismatches


def ensure_embed_python_zip(cache_dir: Path, version: str = DEFAULT_EMBED_PYTHON_VERSION) -> Path:
    """Download and verify official Windows Embeddable Python 64-bit ZIP into `cache_dir`."""
    ver = str(version or DEFAULT_EMBED_PYTHON_VERSION).strip()
    cache = Path(cache_dir).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f"python-{ver}-embed-amd64.zip"

    if target.is_file() and target.stat().st_size > 1_000_000:
        try:
            with ZipFile(target, "r") as zf:
                names = set(zf.namelist())
                if "python.exe" in names and any(n.endswith("._pth") for n in names):
                    return target
        except BadZipFile:
            target.unlink(missing_ok=True)

    url = f"https://www.python.org/ftp/python/{ver}/python-{ver}-embed-amd64.zip"
    tmp_file = target.with_suffix(".zip.part")
    req = Request(url, headers={"User-Agent": f"AIMR-Builder/{APP_VERSION}"})
    with urlopen(req, timeout=120) as resp, tmp_file.open("wb") as out:
        shutil.copyfileobj(resp, out, length=1 << 16)
    with ZipFile(tmp_file, "r") as zf:
        names = set(zf.namelist())
        if "python.exe" not in names or not any(n.endswith("._pth") for n in names):
            tmp_file.unlink(missing_ok=True)
            raise RuntimeError(f"下载的嵌入式 Python 包结构异常：{url}")
    tmp_file.replace(target)
    return target


def ensure_wheelhouse(
    project_root: Path,
    wheelhouse_dir: Path,
    *,
    requirements_file: str = DEFAULT_REQUIREMENTS_FILE,
    python_version: str = "3.13",
) -> dict[str, Any]:
    """Download ABI-locked Windows x64 binary wheels for `requirements_file` into `wheelhouse_dir`."""
    root = Path(project_root).resolve()
    req_path = (root / requirements_file).resolve()
    if not req_path.is_file():
        raise FileNotFoundError(f"依赖清单不存在：{req_path}")
    wh = Path(wheelhouse_dir).resolve()
    wh.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--only-binary=:all:",
        "--platform",
        "win_amd64",
        "--python-version",
        str(python_version),
        "--dest",
        str(wh),
        "-r",
        str(req_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if res.returncode != 0:
        raise RuntimeError(f"离线 wheelhouse 下载失败：\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")

    wheels = sorted(wh.glob("*.whl"))
    abi_errors = validate_wheelhouse_abi(wheels, python_version)
    if abi_errors:
        raise RuntimeError("wheelhouse 存在跨版本 Python ABI 冲突：\n" + "\n".join(abi_errors))
    total_bytes = sum(w.stat().st_size for w in wheels)
    return {
        "wheelhouse_dir": str(wh),
        "python_version": str(python_version),
        "wheel_count": len(wheels),
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
    }


def _resolve_pip_target_python(target_minor: str) -> list[str]:
    """Prefer a Python interpreter matching `target_minor` when unpacking wheels."""
    cur_minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    if cur_minor == target_minor:
        return [sys.executable]
    if os.name == "nt" and shutil.which("py"):
        probe = subprocess.run(
            ["py", f"-{target_minor}", "-c", "import sys; print(sys.executable)"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            return [probe.stdout.strip()]
    return [sys.executable]


def _sync_wheel_data_dlls(wheel_files: list[Path], site_pkg: Path) -> list[str]:
    """Ensure DLLs stored under wheel `*.data/data/lib/` (e.g. `gmsh-4.15.dll`) land in `site-packages/lib/`.

    `pip install --target` does not place wheel `data/lib/*.dll` entries into `<target>/lib/`
    where `gmsh.py` searches, causing `import gmsh` to fail in zero-Python bundles.
    """
    lib_dir = site_pkg / "lib"
    extracted: list[str] = []
    for whl in wheel_files:
        with ZipFile(whl, "r") as zf:
            for member in zf.namelist():
                norm = member.replace("\\", "/")
                if ".data/data/lib/" in norm and norm.lower().endswith(".dll"):
                    lib_dir.mkdir(parents=True, exist_ok=True)
                    dll_name = Path(norm).name
                    dest = lib_dir / dll_name
                    with zf.open(member, "r") as src, dest.open("wb") as dst:
                        shutil.copyfileobj(src, dst, length=1 << 16)
                    extracted.append(dll_name)
    return extracted


def prepare_embedded_runtime(
    stage_dir: Path,
    embed_python_source: Path,
    *,
    wheelhouse_dir: Path | None = None,
) -> dict[str, Any]:
    """Copy/extract a Windows Embeddable Python distribution and optional offline wheels into `stage_dir`."""
    src = Path(embed_python_source).resolve()
    if not src.exists():
        raise FileNotFoundError(f"嵌入式 Python 源路径不存在：{src}")
    embed_dest = stage_dir / "python-embed"
    embed_dest.mkdir(parents=True, exist_ok=True)

    if src.is_file() and src.suffix.lower() == ".zip":
        with ZipFile(src, "r") as zf:
            zf.extractall(embed_dest)
    elif src.is_dir():
        shutil.copytree(src, embed_dest, dirs_exist_ok=True)
    else:
        raise ValueError(f"嵌入式 Python 源必须是 .zip 或目录：{src}")

    pth_file = configure_embedded_python_pth(embed_dest)
    sc_file = write_embedded_sitecustomize(embed_dest)
    target_minor = detect_embed_python_minor(embed_dest)

    wheels_installed = 0
    if wheelhouse_dir is not None:
        wh = Path(wheelhouse_dir).resolve()
        if not wh.is_dir():
            raise FileNotFoundError(f"离线 wheelhouse 目录不存在：{wh}")
        site_pkg = stage_dir / "site-packages"
        site_pkg.mkdir(parents=True, exist_ok=True)
        wheel_files = sorted(wh.glob("*.whl"))
        abi_errors = validate_wheelhouse_abi(wheel_files, target_minor)
        if abi_errors:
            raise RuntimeError("离线 wheelhouse ABI 与嵌入式 Python 不匹配：\n" + "\n".join(abi_errors))
        if wheel_files:
            py_cmd = _resolve_pip_target_python(target_minor)
            cmd = [
                *py_cmd,
                "-m",
                "pip",
                "install",
                "--no-index",
                "--find-links",
                str(wh),
                "--target",
                str(site_pkg),
                "--no-deps",
                "--only-binary=:all:",
                "--no-compile",
                *[str(w) for w in wheel_files],
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
            if res.returncode != 0:
                raise RuntimeError(f"离线 wheel 安装失败：\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            wheels_installed = len(wheel_files)
            synced_dlls = _sync_wheel_data_dlls(wheel_files, site_pkg)
        else:
            synced_dlls = []
    else:
        synced_dlls = []

    return {
        "embedded_python": True,
        "embed_python_minor": target_minor,
        "embed_dir": "python-embed",
        "pth_file": pth_file.name,
        "sitecustomize_file": sc_file.name,
        "wheels_installed": wheels_installed,
        "synced_data_dlls": synced_dlls,
    }


def summarize_stage_sizes(stage_dir: Path) -> dict[str, Any]:
    """Compute transparent size breakdown for staged app files, embedded Python, and site-packages."""
    stage = Path(stage_dir).resolve()

    def _dir_bytes(path: Path) -> int:
        if not path.exists():
            return 0
        if path.is_file():
            return path.stat().st_size
        return sum(fp.stat().st_size for fp in path.rglob("*") if fp.is_file())

    embed_bytes = _dir_bytes(stage / "python-embed")
    site_bytes = _dir_bytes(stage / "site-packages")
    total_bytes = _dir_bytes(stage)
    app_bytes = max(0, total_bytes - embed_bytes - site_bytes)

    top_packages: list[dict[str, Any]] = []
    sp = stage / "site-packages"
    if sp.is_dir():
        grouped: dict[str, int] = {}
        for child in sp.iterdir():
            key = child.name
            if key.endswith(".dist-info") or key.endswith(".data"):
                continue
            grouped[key] = grouped.get(key, 0) + _dir_bytes(child)
        for name, sz in sorted(grouped.items(), key=lambda kv: kv[1], reverse=True)[:15]:
            top_packages.append({"name": name, "mb": round(sz / (1024 * 1024), 2), "bytes": sz})

    return {
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "app_bytes": app_bytes,
        "app_mb": round(app_bytes / (1024 * 1024), 2),
        "embed_python_bytes": embed_bytes,
        "embed_python_mb": round(embed_bytes / (1024 * 1024), 2),
        "site_packages_bytes": site_bytes,
        "site_packages_mb": round(site_bytes / (1024 * 1024), 2),
        "top_site_packages": top_packages,
    }


def build_isolated_zero_python_env(stage_dir: Path, data_dir: Path) -> dict[str, str]:
    """Construct a strict Windows environment with NO host Python on PATH or PYTHON* variables."""
    sys_root = os.environ.get("SystemRoot", r"C:\Windows")
    stripped_path = os.pathsep.join([
        str(Path(sys_root) / "System32"),
        str(Path(sys_root)),
        str(Path(sys_root) / "System32" / "Wbem"),
    ])
    env: dict[str, str] = {
        "SystemRoot": sys_root,
        "SYSTEMDRIVE": os.environ.get("SystemDrive", "C:"),
        "COMSPEC": os.environ.get("COMSPEC", str(Path(sys_root) / "System32" / "cmd.exe")),
        "WINDIR": sys_root,
        "PATH": stripped_path,
        "TEMP": str(data_dir / "tmp"),
        "TMP": str(data_dir / "tmp"),
        "LOCALAPPDATA": str(data_dir / "localappdata"),
        "APPDATA": str(data_dir / "appdata"),
        "USERPROFILE": str(data_dir / "profile"),
        "HOME": str(data_dir / "profile"),
        "AIMR_OFFLINE": "1",
        "AIMR_DATA_DIR": str(data_dir / "aimr_data"),
        "PYTHONUTF8": "1",
        "MPLCONFIGDIR": str(data_dir / "mplconfig"),
    }
    for key in ("TEMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "AIMR_DATA_DIR", "MPLCONFIGDIR"):
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    return env


def verify_standalone_stage(stage_dir: Path, *, timeout: int = 180) -> dict[str, Any]:
    """Run a strict stripped-PATH, zero-host-Python end-to-end verification against `stage_dir`."""
    stage = Path(stage_dir).resolve()
    embed_py = stage / "python-embed" / "python.exe"
    if not embed_py.is_file():
        raise RuntimeError(f"独立验证失败：缺少嵌入式解释器 {embed_py}")
    manifest_path = stage / "INSTALLER_STAGE_MANIFEST.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"独立验证失败：缺少 {manifest_path}")
    manifest_raw = manifest_path.read_text(encoding="utf-8")
    pkg = _load_package_release()
    m_priv = pkg.PERSONAL_PATH_RE.search(manifest_raw)
    if m_priv:
        raise RuntimeError(f"INSTALLER_STAGE_MANIFEST.json 泄漏了构建机个人路径：{m_priv.group(0)}")
    stage_manifest = json.loads(manifest_raw)

    with tempfile.TemporaryDirectory(prefix="aimr_zero_py_verify_") as tmp:
        data_root = Path(tmp)
        env = build_isolated_zero_python_env(stage, data_root)

        # 1. Verify AIMR_Desktop.cmd --check launches purely via python-embed\python.exe under stripped PATH
        cmd_res = subprocess.run(
            [env["COMSPEC"], "/c", str(stage / "AIMR_Desktop.cmd"), "--check"],
            cwd=str(stage),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        if cmd_res.returncode != 0:
            raise RuntimeError(
                f"零 Python 环境下 AIMR_Desktop.cmd --check 失败 (rc={cmd_res.returncode}):\n"
                f"STDOUT:\n{cmd_res.stdout}\nSTDERR:\n{cmd_res.stderr}"
            )
        desktop_check = json.loads(cmd_res.stdout.strip())
        if not desktop_check.get("ok"):
            raise RuntimeError(f"AIMR_Desktop.cmd --check 返回 ok=False: {desktop_check}")

        # 2. Verify full embedded Python isolation, native DLL imports, HTTP app, 24-pc valve, GB A3 PDF, intake STEP
        probe = r"""
from hashlib import sha256
from http.client import HTTPConnection
import importlib
import importlib.metadata as _ilm
import json
from pathlib import Path
import sys
import time

t0 = time.perf_counter()
stage = Path(sys.argv[1]).resolve()
exe_path = Path(sys.executable).resolve()
if not exe_path.is_relative_to(stage / "python-embed"):
    raise RuntimeError(f"sys.executable 逃逸出嵌入式目录: {exe_path}")

leaked_paths = []
for raw in sys.path:
    if not raw:
        continue
    p = Path(raw).resolve()
    if not p.is_relative_to(stage):
        leaked_paths.append(str(p))
if leaked_paths:
    raise RuntimeError(f"sys.path 检测到宿主机路径泄漏: {leaked_paths}")

required_modules = [
    "fastapi", "uvicorn", "pydantic", "PIL", "pymupdf", "numpy",
    "matplotlib", "jsonschema", "gmsh", "scipy", "openai", "dotenv", "win32com.client",
]
imported = {}
for name in required_modules:
    mod = importlib.import_module(name)
    dist_name = {"PIL": "pillow", "dotenv": "python-dotenv", "win32com.client": "pywin32"}.get(name, name)
    try:
        imported[name] = _ilm.version(dist_name)
    except Exception:
        imported[name] = getattr(mod, "__version__", "ok")

# Direct OpenCASCADE B-rep kernel check inside isolated runtime
import gmsh
gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 0)
try:
    gmsh.model.add("zero_py_box")
    tag = gmsh.model.occ.addBox(0, 0, 0, 10, 20, 30)
    gmsh.model.occ.synchronize()
    box_vol = float(gmsh.model.occ.getMass(3, tag))
finally:
    gmsh.finalize()
if abs(box_vol - 6000.0) > 1e-3:
    raise RuntimeError(f"OpenCASCADE 盒体体积异常: {box_vol}")

from tools import desktop_shell
server = desktop_shell.EmbeddedWorkbenchServer(port=desktop_shell.find_free_port(0))

def request(path, data=None, *, timeout=90):
    conn = HTTPConnection(server.host, server.port, timeout=timeout)
    try:
        headers = {"Content-Type": "application/json"}
        if path.endswith("/doctor") or path.endswith("/ai-protocol/normalize"):
            headers["X-AIMR-AI-Settings"] = "1"
        body = json.dumps(data) if data is not None else None
        conn.request("GET" if data is None else "POST", path, body, headers)
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status != 200:
            raise RuntimeError(f"{path} HTTP {resp.status}: {raw[:400]!r}")
        return raw
    finally:
        conn.close()

try:
    server.start(timeout=25.0)
    home_html = request("/").decode("utf-8")
    if "自由零件工坊" not in home_html or "theme-anime.css" not in home_html:
        raise RuntimeError("首页关键标记或晴空主题缺失")
    viewer_js = request("/workbench-static/viewer-3d.js")
    if len(viewer_js) < 5000:
        raise RuntimeError("viewer-3d.js 内容异常过短")

    runtime = json.loads(request("/api/workbench/runtime"))
    doctor = json.loads(request("/api/workbench/doctor"))
    if not doctor.get("ok"):
        raise RuntimeError(f"doctor 自检未通过: {doctor}")
    check_map = {c["id"]: c["status"] for c in doctor["checks"]}
    if check_map.get("independent_fea") != "pass":
        raise RuntimeError(f"Gmsh+SciPy 引擎未就绪: {check_map}")
    if check_map.get("pywin32") != "pass":
        raise RuntimeError(f"pywin32 未在嵌入式运行时就绪: {check_map}")

    # 1. Built-in 1-click Demo -> OpenCASCADE STEP + DFM + GB A3 PDF drawing
    demos = json.loads(request("/api/workbench/demos"))["demos"]
    first_demo_id = demos[0].get("demo_id") or demos[0].get("id")
    demo_res = json.loads(request(f"/api/workbench/demos/{first_demo_id}/launch", {"generate_drawing": True, "run_dfm": True}))
    drw = demo_res.get("drawing") or {}
    pdf_path_str = drw.get("pdf_path") or drw.get("pdf") or ""
    pdf_path = Path(pdf_path_str) if pdf_path_str else None
    if not pdf_path or not pdf_path.is_file():
        raise RuntimeError(f"内置示例未生成 GB A3 PDF: {drw}")
    pdf_bytes = pdf_path.read_bytes()
    if not pdf_bytes.startswith(b"%PDF-") or len(pdf_bytes) < 2048:
        raise RuntimeError(f"生成的 GB A3 PDF 头或大小异常: len={len(pdf_bytes)}")

    # 2. 24-piece Feed Check Valve pure-OpenCASCADE assembly + thread-aware clash check
    valve = json.loads(request("/api/workbench/occ-assembly/build", {
        "demo_preset": "feed_check_valve",
        "check_interference": True,
        "auto_classify_threads": True,
    }))
    structural_clashes = len(valve.get("interferences") or [])
    thread_engagements = int(valve.get("thread_engagement_count", len(valve.get("thread_engagements") or [])))
    if valve.get("part_count", 0) < 20 or structural_clashes != 0 or valve.get("interference_status") != "CLEARANCE_OK":
        raise RuntimeError(
            f"24件截止止回阀装配校验失败: part_count={valve.get('part_count')}, "
            f"status={valve.get('interference_status')}, clashes={structural_clashes}"
        )
    asm_id = valve["assembly_id"]
    asm_step = request(f"/api/workbench/occ-assembly/{asm_id}/file/step")
    asm_mesh = json.loads(request(f"/api/workbench/occ-assembly/{asm_id}/file/mesh"))
    if len(asm_step) < 5000 or not asm_mesh.get("parts"):
        raise RuntimeError("阀体装配 STEP 或 3D 网格下载异常")
    motion_sweeps = valve.get("motion_sweeps") or []
    if (valve.get("overall_status") != "CLEARANCE_OK" or valve.get("motion_status") != "CLEARANCE_OK"
            or len(motion_sweeps) != 1 or len(motion_sweeps[0].get("stations", [])) != 5
            or not motion_sweeps[0].get("all_clear")
            or any(asm_mesh.get(k) != valve[k] for k in ("overall_status", "motion_status", "motion_sweeps"))):
        raise RuntimeError("阀体综合检查、5 工位行程检查或视窗回执一致性检查未通过")

    # 2b. Verify v4.4 Stage B unified AI protocol endpoint & Stage C parametric macros catalog
    proto_ok = json.loads(request("/api/workbench/ai-protocol/normalize", {
        "raw_output": '<think>{"draft":1}</think>```json\n{"version":2,"unit":"mm","name":"Smoke_Plate","features":[{"op":"boss_extrude","plane":"front","start_offset":0,"profile":{"type":"rect","x":0,"y":0,"w":80,"h":50},"depth":"8 mm"}]}\n```',
        "provider": "deepseek",
        "model": "deepseek-r1",
    }))
    if not proto_ok.get("ok") or proto_ok.get("stage") != "SPEC_CONFIRM":
        raise RuntimeError(f"v4.4 AI 统一协议探针失败: {proto_ok}")
    pending = json.loads(request("/api/workbench/ai-protocol/normalize", {
        "raw_output": {"unit": "inch", "missing_dimensions": ["板厚"], "instruction": proto_ok["instruction"]},
    }))
    codes = {b["code"] for b in pending.get("clarify_blockers", [])}
    if (pending.get("status") != "clarify_required" or pending["spec_card"]["ready_to_build"] is not False
            or not {"unit_conflict", "missing_dimensions"}.issubset(codes)):
        raise RuntimeError("外层单位冲突或缺失尺寸未拦截")
    macros_list = json.loads(request("/api/workbench/macros")).get("macros") or []
    if len(macros_list) < 4:
        raise RuntimeError(f"v4.4 参数化宏模板数量异常: {len(macros_list)}")

    # 3. Text intake -> clarify -> confirm -> OCC STEP build -> SHA-256 download check
    draft = json.loads(request("/api/workbench/intake", {"text": "做一块安装板，长120，宽70，横向孔距96，纵向孔距48。"}))
    tpath = "/api/part-tasks/" + draft["task_id"]
    for key in ("thickness", "bolt_d"):
        if draft["question"]["field"] != key:
            raise RuntimeError(f"追问字段异常: expected {key}, got {draft['question']}")
        draft = json.loads(request(tpath + "/answer", {"field": key, "answer": "8 mm"}))
    task = json.loads(request(tpath + "/confirm", {"parameters": draft["parsed"]}))
    built = json.loads(request(tpath + "/occ-build", {"version": task["plan_version"]}))
    step_bytes = request(built["urls"]["step"])
    if (
        not built.get("accepted")
        or built.get("dims_mm") != [120, 70, 8]
        or sha256(step_bytes).hexdigest() != built.get("step_sha256")
    ):
        raise RuntimeError(f"文字建模安装板校验失败: {built}")
finally:
    server.stop()

if server._thread is not None and server._thread.is_alive():
    raise RuntimeError("嵌入式工作台服务未能干净退出")

print(json.dumps({
    "ok": True,
    "elapsed_s": round(time.perf_counter() - t0, 2),
    "isolated_executable": str(exe_path),
    "sys_path_leaks": leaked_paths,
    "imported_modules": imported,
    "gmsh_occ_box_vol_mm3": round(box_vol, 3),
    "runtime": runtime,
    "doctor_ok": doctor["ok"],
    "doctor_checks": check_map,
    "demo_id": first_demo_id,
    "demo_pdf_bytes": len(pdf_bytes),
    "valve_part_count": valve.get("part_count"),
    "valve_interference_status": valve.get("interference_status"),
    "valve_overall_status": valve["overall_status"],
    "valve_motion_status": valve["motion_status"],
    "valve_structural_clashes": structural_clashes,
    "valve_thread_engagements": thread_engagements,
    "valve_motion_sweep_clear": bool(motion_sweeps[0].get("all_clear")),
    "valve_step_bytes": len(asm_step),
    "ai_protocol_stage": proto_ok.get("stage"),
    "ai_blocked_reasons": sorted(codes),
    "macros_count": len(macros_list),
    "intake_dims_mm": built.get("dims_mm"),
    "intake_step_sha256": built.get("step_sha256"),
    "shutdown_ok": True,
}, ensure_ascii=False))
"""
        res = subprocess.run(
            [str(embed_py), "-B", "-X", "utf8", "-c", probe, str(stage)],
            cwd=str(stage),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"零 Python 隔离端到端验机失败 (rc={res.returncode}):\n"
                f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
            )
        report = json.loads(res.stdout.strip().splitlines()[-1])
        rt = report["runtime"]
        if rt.get("code_fingerprint") != stage_manifest.get("code_fingerprint"):
            raise RuntimeError("独立运行时代码指纹与暂存清单不一致")
        if rt.get("version") != stage_manifest.get("version"):
            raise RuntimeError("独立运行时版本号与暂存清单不一致")
        report["desktop_cmd_check"] = desktop_check
        report["stripped_path"] = env["PATH"]
        return report


def _zip_directory(src_dir: Path, out_zip: Path) -> tuple[int, int, str]:
    """Atomically zip `src_dir` into `out_zip`, returning `(file_count, bytes, sha256)`."""
    tmp_zip = out_zip.with_suffix(".zip.tmp")
    if tmp_zip.exists():
        tmp_zip.unlink()
    file_count = 0
    with ZipFile(tmp_zip, "w", compression=ZIP_DEFLATED, compresslevel=6) as zf:
        for fp in sorted(src_dir.rglob("*")):
            if fp.is_file():
                zf.write(fp, fp.relative_to(src_dir).as_posix())
                file_count += 1
    tmp_zip.replace(out_zip)
    return file_count, out_zip.stat().st_size, _sha256_file(out_zip)


def stage_installer_payload(
    project_root: Path,
    stage_dir: Path,
    *,
    version: str,
    embed_python: Path | None = None,
    wheelhouse: Path | None = None,
) -> dict[str, Any]:
    """Stage a strictly audited, secret-free Windows application tree ready for Inno Setup or ZIP."""
    pkg = _load_package_release()
    root = Path(project_root).resolve()
    entries = pkg.collect_release_files(root)
    issues = pkg.audit_release_entries(entries)
    if issues:
        raise RuntimeError("安装包安全门禁拦截：\n" + "\n".join(issues))

    stage = Path(stage_dir).resolve()
    if stage.exists() and any(stage.iterdir()):
        raise ValueError("安装包暂存目录必须为空，以免覆盖现有文件。")
    stage.mkdir(parents=True, exist_ok=True)

    for rel, src_path in entries:
        dest = stage / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dest)

    # Add desktop launcher wrappers for zero-Python & Start Menu shortcuts
    (stage / "AIMR_Desktop.cmd").write_text(render_desktop_cmd_wrapper(), encoding="utf-8")
    (stage / "AIMR_Desktop.vbs").write_text(render_desktop_vbs_wrapper(), encoding="utf-8")

    embed_info: dict[str, Any] = {"embedded_python": False, "wheels_installed": 0}
    if embed_python is not None:
        embed_info = prepare_embedded_runtime(stage, embed_python, wheelhouse_dir=wheelhouse)

    from core import workbench_version
    size_summary = summarize_stage_sizes(stage)
    meta = {
        "product": "AI Modeling Robot Workbench",
        "version": version,
        "staged_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "code_fingerprint": workbench_version.code_fingerprint(root),
        "app_file_count": len(entries) + 2,
        "embedded_runtime": embed_info,
        "size_summary": size_summary,
    }
    (stage / "INSTALLER_STAGE_MANIFEST.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return meta


def build_windows_installer(
    *,
    project_root: Path | None = None,
    version: str = APP_VERSION,
    mode: str = "auto",
    out_dir: Path | None = None,
    embed_python: Path | None = None,
    wheelhouse: Path | None = None,
    prepare_runtime: bool = False,
    embed_python_version: str = DEFAULT_EMBED_PYTHON_VERSION,
    runtime_cache_dir: Path | None = None,
    verify_standalone: bool = False,
    also_standalone_zip: bool = False,
    write_receipt: bool = False,
) -> dict[str, Any]:
    """Build a native Inno Setup `.exe`, standalone zero-Python `.zip`, or portable installer kit ZIP."""
    root = Path(project_root or ROOT).resolve()
    iss_file = root / "installer" / "AIMR_Setup.iss"
    if not iss_file.is_file():
        raise FileNotFoundError(f"缺少 Inno Setup 脚本：{iss_file}")
    target_out = Path(out_dir or (root / "deliverables")).resolve()
    target_out.mkdir(parents=True, exist_ok=True)
    iscc = discover_iscc_compiler()

    runtime_prep_info: dict[str, Any] | None = None
    if prepare_runtime:
        cache_base = Path(runtime_cache_dir or (root / "output" / "installer_runtime_cache")).resolve()
        py_minor = ".".join(str(embed_python_version).split(".")[:2]) or "3.13"
        if embed_python is None:
            embed_python = ensure_embed_python_zip(cache_base, version=embed_python_version)
        if wheelhouse is None:
            wh_dir = cache_base / f"wheels-cp{py_minor.replace('.', '')}-win_amd64"
            wh_meta = ensure_wheelhouse(root, wh_dir, python_version=py_minor)
            wheelhouse = wh_dir
        else:
            wh_meta = {"wheelhouse_dir": str(Path(wheelhouse).resolve()), "cached": True}
        runtime_prep_info = {
            "embed_python_zip": str(Path(embed_python).resolve()),
            "embed_python_sha256": _sha256_file(Path(embed_python)) if Path(embed_python).is_file() else None,
            "wheelhouse": wh_meta,
        }

    with tempfile.TemporaryDirectory(prefix="aimr_win_installer_") as tmp:
        stage = Path(tmp) / "stage"
        stage_meta = stage_installer_payload(
            root,
            stage,
            version=version,
            embed_python=embed_python,
            wheelhouse=wheelhouse,
        )

        standalone_verify_report: dict[str, Any] | None = None
        if verify_standalone:
            standalone_verify_report = verify_standalone_stage(stage)

        use_inno = (mode == "inno") or (mode == "auto" and iscc is not None)
        result: dict[str, Any]
        if use_inno:
            if iscc is None:
                raise RuntimeError("未找到 Inno Setup 6 编译器 (ISCC.exe)；请安装 Inno Setup 6 或使用 --mode standalone-zip / portable-bundle。")
            cmd = [
                str(iscc),
                f"/DMyAppVersion={version}",
                f"/DMySourceDir={stage}",
                f"/DMyOutputDir={target_out}",
                str(iss_file),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
            if res.returncode != 0:
                raise RuntimeError(f"ISCC 编译安装程序失败：\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            exe_path = target_out / f"AIMR_Setup_v{version}_win64.exe"
            if not exe_path.is_file():
                raise RuntimeError(f"ISCC 已退出但未生成预期安装包：{exe_path}")
            result = {
                "ok": True,
                "artifact_kind": "inno_setup_exe",
                "output_path": str(exe_path),
                "output_bytes": exe_path.stat().st_size,
                "output_mb": round(exe_path.stat().st_size / (1024 * 1024), 2),
                "output_sha256": _sha256_file(exe_path),
                "iscc_path": str(iscc),
                "stage": stage_meta,
            }
            if also_standalone_zip:
                sa_zip = target_out / f"AIMR_Standalone_v{version}_win64.zip"
                fc, sz, sha = _zip_directory(stage, sa_zip)
                result["standalone_zip"] = {
                    "output_path": str(sa_zip),
                    "output_bytes": sz,
                    "output_mb": round(sz / (1024 * 1024), 2),
                    "output_sha256": sha,
                    "file_count": fc,
                }
        elif mode == "standalone-zip":
            sa_zip = target_out / f"AIMR_Standalone_v{version}_win64.zip"
            fc, sz, sha = _zip_directory(stage, sa_zip)
            result = {
                "ok": True,
                "artifact_kind": "standalone_zero_python_zip",
                "output_path": str(sa_zip),
                "output_bytes": sz,
                "output_mb": round(sz / (1024 * 1024), 2),
                "output_sha256": sha,
                "file_count": fc,
                "iscc_path": str(iscc) if iscc else None,
                "stage": stage_meta,
            }
        else:
            kit_zip = target_out / f"AIMR_InstallerKit_v{version}_win64.zip"
            fc, sz, sha = _zip_directory(stage, kit_zip)
            result = {
                "ok": True,
                "artifact_kind": "portable_installer_kit_zip",
                "output_path": str(kit_zip),
                "output_bytes": sz,
                "output_mb": round(sz / (1024 * 1024), 2),
                "output_sha256": sha,
                "file_count": fc,
                "iscc_path": str(iscc) if iscc else None,
                "iscc_compile_hint": (
                    f'ISCC.exe /DMyAppVersion={version} /DMySourceDir="<extracted_kit>" '
                    f'/DMyOutputDir="{target_out}" "{iss_file}"'
                ),
                "stage": stage_meta,
            }

        if runtime_prep_info is not None:
            result["runtime_preparation"] = runtime_prep_info
        if standalone_verify_report is not None:
            result["standalone_verification"] = standalone_verify_report

        if write_receipt:
            out_path = Path(result["output_path"])
            receipt_path = out_path.with_name(out_path.stem + "_RECEIPT.json")
            receipt_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            result["receipt_path"] = str(receipt_path)

        return result


def run_check_probe(project_root: Path | None = None, version: str = APP_VERSION) -> dict[str, Any]:
    """Zero-side-effect readiness probe for Windows installer build pipeline."""
    root = Path(project_root or ROOT).resolve()
    pkg = _load_package_release()
    entries = pkg.collect_release_files(root)
    issues = pkg.audit_release_entries(entries)
    iss_file = root / "installer" / "AIMR_Setup.iss"
    iscc = discover_iscc_compiler()
    return {
        "ok": iss_file.is_file() and not issues,
        "version": version,
        "iss_script": str(iss_file),
        "iss_exists": iss_file.is_file(),
        "iscc_found": iscc is not None,
        "iscc_path": str(iscc) if iscc else None,
        "default_output_mode": "inno_setup_exe" if iscc else "portable_installer_kit_zip",
        "audited_file_count": len(entries),
        "security_issues": issues,
        "sw_solver_calls": 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建机设 AI 工作台 Windows 安装程序 / 零 Python 独立分发包")
    parser.add_argument("--version", default=APP_VERSION, help=f"版本号（默认 {APP_VERSION}）")
    parser.add_argument(
        "--mode",
        default="auto",
        choices=("auto", "inno", "portable-bundle", "standalone-zip"),
        help="构建模式（默认 auto）",
    )
    parser.add_argument("--out-dir", default=None, help="输出目录（默认 deliverables/）")
    parser.add_argument("--embed-python", default=None, help="可选：Windows Python Embeddable .zip 或目录路径")
    parser.add_argument("--wheelhouse", default=None, help="可选：离线 .whl 目录路径")
    parser.add_argument("--prepare-runtime", action="store_true", help="自动下载嵌入式 Python 3.13 与 ABI 锁定离线 wheelhouse")
    parser.add_argument("--embed-python-version", default=DEFAULT_EMBED_PYTHON_VERSION, help=f"自动下载的嵌入式 Python 版本（默认 {DEFAULT_EMBED_PYTHON_VERSION}）")
    parser.add_argument("--runtime-cache-dir", default=None, help="嵌入式运行时下载缓存目录（默认 output/installer_runtime_cache）")
    parser.add_argument("--verify-standalone", action="store_true", help="构建前在清空 PATH 的零 Python 隔离环境中跑通端到端验机")
    parser.add_argument("--also-standalone-zip", action="store_true", help="编译 .exe 时同步输出零 Python 免安装独立 ZIP")
    parser.add_argument("--check", action="store_true", help="仅执行零副作用构建环境探测")
    args = parser.parse_args(argv)

    if args.check:
        rep = run_check_probe(ROOT, version=args.version)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["ok"] else 1

    res = build_windows_installer(
        project_root=ROOT,
        version=args.version,
        mode=args.mode,
        out_dir=Path(args.out_dir) if args.out_dir else None,
        embed_python=Path(args.embed_python) if args.embed_python else None,
        wheelhouse=Path(args.wheelhouse) if args.wheelhouse else None,
        prepare_runtime=bool(args.prepare_runtime),
        embed_python_version=args.embed_python_version,
        runtime_cache_dir=Path(args.runtime_cache_dir) if args.runtime_cache_dir else None,
        verify_standalone=bool(args.verify_standalone),
        also_standalone_zip=bool(args.also_standalone_zip),
        write_receipt=True,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
