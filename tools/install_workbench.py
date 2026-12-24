"""One-click installer & desktop shortcut setup for AI Modeling Robot Workbench."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
VENV_DIR = ROOT / ".venv"
SHORTCUT_NAME = "机设 AI 工作台.lnk"
DEFAULT_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"


def _venv_python() -> Path:
    return VENV_DIR / "Scripts" / "python.exe"


def _venv_pythonw() -> Path:
    pw = VENV_DIR / "Scripts" / "pythonw.exe"
    return pw if pw.is_file() else _venv_python()


def _system_pythonw() -> Path:
    exe = Path(sys.executable)
    pw = exe.with_name("pythonw.exe")
    return pw if pw.is_file() else exe


def ensure_venv(*, use_venv: bool = True) -> Path:
    if not use_venv:
        return Path(sys.executable)
    py = _venv_python()
    if not py.is_file():
        print(f"[1/4] 正在创建独立运行环境 {VENV_DIR} ...", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)], check=True)
    else:
        print(f"[1/4] 复用已有运行环境 {VENV_DIR}", flush=True)
    return py


def install_requirements(py_exe: Path, *, mirror: str | None = None) -> None:
    req = ROOT / "requirements-workbench.txt"
    if not req.is_file():
        req = ROOT / "requirements.txt"
    print(f"[2/4] 正在安装工作台依赖 ({req.name}) ...", flush=True)
    cmd = [str(py_exe), "-m", "pip", "install", "--upgrade", "pip"]
    subprocess.run(cmd, check=False)
    base_cmd = [str(py_exe), "-m", "pip", "install", "-r", str(req)]
    if mirror:
        subprocess.run(base_cmd + ["-i", mirror], check=True)
        return
    res = subprocess.run(base_cmd, check=False)
    if res.returncode != 0:
        print(f"    · 默认源安装失败，自动切换镜像 {DEFAULT_MIRROR} 重试...", flush=True)
        subprocess.run(base_cmd + ["-i", DEFAULT_MIRROR], check=True)


def prepare_solidworks_typelib(py_exe: Path) -> None:
    print("[3/4] 正在检测本机 SolidWorks 类型库并预生成 gen_py 缓存...", flush=True)
    code = (
        "import sys; sys.path.insert(0, 'src'); "
        "from bridge import sw_session; "
        "tlb = sw_session.discover_sw_tlb(); "
        "import os; "
        "print('    · sldworks.tlb:', tlb, 'exists=' + str(os.path.isfile(tlb))); "
        "(sw_session.sw_module(), print('    · gen_py 缓存就绪')) if os.path.isfile(tlb) else print('    · 未检测到 SolidWorks，跳过 gen_py（离线与 AI 规划模式不受影响）')"
    )
    subprocess.run([str(py_exe), "-B", "-X", "utf8", "-c", code], cwd=str(ROOT), check=False)


def _desktop_dir() -> Path:
    if os.name == "nt":
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "[Environment]::GetFolderPath('Desktop')"],
            capture_output=True, text=True, check=False,
        )
        p = res.stdout.strip()
        if p and Path(p).is_dir():
            return Path(p)
    return Path.home() / "Desktop"


def create_desktop_shortcut(*, use_venv: bool = True, desktop_dir: Path | None = None) -> Path:
    desk = Path(desktop_dir) if desktop_dir else _desktop_dir()
    lnk = desk / SHORTCUT_NAME
    target = _venv_pythonw() if use_venv and _venv_pythonw().is_file() else _system_pythonw()
    desktop_launcher = ROOT / "tools" / "desktop_shell.pyw"
    launcher = desktop_launcher if desktop_launcher.is_file() else (ROOT / "tools" / "open_workbench.pyw")
    icon_path = ROOT / "assets" / "workbench.ico"
    icon_str = f"{icon_path},0" if icon_path.is_file() else f"{target},0"
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:AIMR_LNK); "
        "$s.TargetPath = $env:AIMR_TARGET; "
        "$s.Arguments = '-B -X utf8 \"' + $env:AIMR_LAUNCHER + '\"'; "
        "$s.WorkingDirectory = $env:AIMR_ROOT; "
        "$s.Description = '机设 AI · 开源机械工程建模工作台 (AIMR v4.0)'; "
        "$s.IconLocation = $env:AIMR_ICON; "
        "$s.Save()"
    )
    env = {
        **os.environ,
        "AIMR_LNK": str(lnk),
        "AIMR_TARGET": str(target),
        "AIMR_LAUNCHER": str(launcher),
        "AIMR_ROOT": str(ROOT),
        "AIMR_ICON": icon_str,
    }
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, check=True)
    # Notify Windows Explorer to refresh desktop icon cache immediately
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
        except Exception:
            pass
    return lnk


def remove_desktop_shortcut(*, desktop_dir: Path | None = None) -> bool:
    desk = Path(desktop_dir) if desktop_dir else _desktop_dir()
    lnk = desk / SHORTCUT_NAME
    if lnk.is_file():
        lnk.unlink()
        return True
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="机设 AI 工作台一键安装与桌面快捷方式工具")
    parser.add_argument("--no-venv", action="store_true", help="直接安装到当前 Python，不创建 .venv")
    parser.add_argument("--skip-deps", action="store_true", help="跳过 pip 依赖安装")
    parser.add_argument("--skip-shortcut", action="store_true", help="不创建桌面快捷方式")
    parser.add_argument("--shortcut-only", action="store_true", help="仅创建或更新桌面快捷方式并退出")
    parser.add_argument("--uninstall-shortcut", action="store_true", help="移除桌面快捷方式并退出")
    parser.add_argument("--mirror", default=None, help="指定 PyPI 镜像 URL")
    args = parser.parse_args(argv)

    if args.uninstall_shortcut:
        removed = remove_desktop_shortcut()
        print("已移除桌面快捷方式。" if removed else "桌面未发现快捷方式。")
        return 0

    if args.shortcut_only:
        lnk = create_desktop_shortcut(use_venv=not args.no_venv)
        print(f"已创建/更新桌面快捷方式：{lnk}")
        return 0

    use_venv = not args.no_venv
    py_exe = ensure_venv(use_venv=use_venv)
    if not args.skip_deps:
        install_requirements(py_exe, mirror=args.mirror)
    prepare_solidworks_typelib(py_exe)
    if not args.skip_shortcut and os.name == "nt":
        lnk = create_desktop_shortcut(use_venv=use_venv)
        print(f"[4/4] 已创建桌面快捷方式：{lnk}", flush=True)
    else:
        print("[4/4] 已跳过创建桌面快捷方式。", flush=True)

    print("\n正在运行环境自检...", flush=True)
    res = subprocess.run([str(py_exe), "-B", "-X", "utf8", str(ROOT / "tools" / "workbench_doctor.py")], cwd=str(ROOT))
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main())
