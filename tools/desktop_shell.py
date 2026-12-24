# -*- coding: utf-8 -*-
"""Native Windows Desktop Shell for AI Modeling Robot Workbench (v4.0-M3).

Launches the local FastAPI + OpenCASCADE workbench inside a standalone desktop window
with automatic free-port selection, instant splash screen, and graceful server shutdown
when the desktop window closes (zero orphan background processes).

3-Tier Automatic Desktop Backend Selection:
  1. `webview`  — PyWebView + Windows Edge WebView2 (true embedded Win32 native window)
  2. `edge_app` — Isolated Edge / Chrome `--app=` standalone chromeless desktop window
                  (zero extra pip packages needed on Windows 10/11!)
  3. `browser`  — Standard OS default browser fallback

Usage:
  py -3.13 tools/desktop_shell.py               # Auto-detect best native desktop window
  py -3.13 tools/desktop_shell.py --check       # Dry-run JSON probe (no GUI)
  py -3.13 tools/desktop_shell.py --mode webview|edge_app|browser --port 0
"""

from __future__ import annotations

import argparse
import base64
import csv
from html import escape
from http.client import HTTPConnection, HTTPException
import importlib.util
import json
import os
from pathlib import Path
import shutil
import site
import socket
import subprocess
import sys
import threading
import time
from typing import Any
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
if Path(sys.executable).resolve().parent == ROOT / "python-embed" and (ROOT / "site-packages").is_dir():
    # The embedded interpreter's ._pth adds paths but does not process pywin32.pth.
    site.addsitedir(str(ROOT / "site-packages"))
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import app_paths, native_session_guard, workbench_version  # noqa: E402

WINDOW_TITLE = "机设 AI · 开源机械工程建模工作台 (AIMR)"
DEFAULT_PORT = 8621
DEFAULT_WIDTH = 1380
DEFAULT_HEIGHT = 860
MIN_WIDTH = 1024
MIN_HEIGHT = 680


def probe_runtime(port: int) -> dict[str, Any] | None:
    """Probe loopback directly. Never follow redirects or trust a PID as authority to stop a process."""
    conn = HTTPConnection("127.0.0.1", port, timeout=0.7)
    try:
        conn.request("GET", "/api/workbench/runtime")
        response = conn.getresponse()
        if response.status == 200:
            data = json.loads(response.read(8192))
            if isinstance(data, dict) and data.get("workspace_id") and data.get("code_fingerprint"):
                return data
    except (OSError, HTTPException, ValueError):
        pass
    finally:
        conn.close()
    return None


def reuse_workbench(port: int) -> bool:
    """Open the matching local workspace, or leave a foreign listener untouched."""
    runtime = probe_runtime(port)
    if not runtime or runtime["workspace_id"] != workbench_version.workspace_id(ROOT, app_paths.get_tasks_root(ROOT)):
        return False
    if runtime["code_fingerprint"] != workbench_version.code_fingerprint(ROOT):
        busy = runtime.get("busy") or runtime.get("guards_pending") or native_session_guard.pending_guards(ROOT)
        advice = "请等待任务完成并检查守卫，" if busy else ""
        raise RuntimeError(f"工作台正在运行旧版代码。{advice}请关闭原工作台后重新启动。")
    webbrowser.open(f"http://127.0.0.1:{port}/")
    return True


def ensure_stdio_for_gui() -> None:
    """Redirect `sys.stdout`/`sys.stderr` when running under consoleless `pythonw.exe` (where they are None).

    Prevents Uvicorn's `sys.stdout.isatty()` crash and captures desktop launch logs cleanly.
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    stream = None
    try:
        log_dir = app_paths.get_logs_root(ROOT, create=True)
        log_file = log_dir / "desktop-shell.log"
        stream = log_file.open("a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        try:
            stream = open(os.devnull, "w", encoding="utf-8")
        except OSError:
            import io
            stream = io.StringIO()
    if sys.stdout is None:
        sys.stdout = stream  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = stream  # type: ignore[assignment]


def is_port_free(port: int, host: str = "127.0.0.1") -> bool:
    """Return True if `host:port` is currently unbound and available."""
    if port <= 0 or port > 65535:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def find_free_port(preferred: int = DEFAULT_PORT, host: str = "127.0.0.1") -> int:
    """Return `preferred` when available, else ask the OS for an ephemeral free port."""
    if preferred > 0 and is_port_free(preferred, host=host):
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def discover_chromium_app_binary() -> tuple[str | None, str | None]:
    """Locate Microsoft Edge or Google Chrome executable for zero-dep `--app` desktop mode."""
    edge_candidates = [
        os.environ.get("AIMR_EDGE_PATH", "").strip(),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("msedge") or "",
        shutil.which("microsoft-edge") or "",
    ]
    for cand in edge_candidates:
        if cand and Path(cand).is_file():
            return str(Path(cand).resolve()), "Microsoft Edge App"

    chrome_candidates = [
        os.environ.get("AIMR_CHROME_PATH", "").strip(),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        shutil.which("chrome") or "",
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
    ]
    for cand in chrome_candidates:
        if cand and Path(cand).is_file():
            return str(Path(cand).resolve()), "Google Chrome App"

    return None, None


def detect_desktop_backend(preferred_mode: str = "auto") -> dict[str, Any]:
    """Select the best available desktop shell backend without opening any GUI."""
    mode = str(preferred_mode or "auto").strip().lower()
    pywebview_ok = importlib.util.find_spec("webview") is not None
    chromium_exe, chromium_name = discover_chromium_app_binary()
    webview2_runtime = Path(r"C:\Program Files (x86)\Microsoft\EdgeWebView\Application").is_dir() if os.name == "nt" else False

    if mode == "webview":
        if pywebview_ok:
            selected = "webview"
            label = "PyWebView 原生窗口 (Edge WebView2)"
        else:
            selected = "edge_app" if chromium_exe else "browser"
            label = f"PyWebView 未安装，已平滑回退至 {chromium_name or '系统默认浏览器'}"
    elif mode in ("edge_app", "edge-app", "app"):
        if chromium_exe:
            selected = "edge_app"
            label = f"{chromium_name} 独立桌面窗口"
        else:
            selected = "browser"
            label = "系统默认浏览器（未检测到 Edge/Chrome）"
    elif mode == "browser":
        selected = "browser"
        label = "系统默认浏览器模式"
    else:
        if pywebview_ok:
            selected = "webview"
            label = "PyWebView 原生窗口 (Edge WebView2)"
        elif chromium_exe:
            selected = "edge_app"
            label = f"{chromium_name} 独立桌面窗口（零额外依赖）"
        else:
            selected = "browser"
            label = "系统默认浏览器模式"

    return {
        "requested_mode": mode,
        "selected_backend": selected,
        "backend_label": label,
        "pywebview_available": pywebview_ok,
        "webview2_runtime_detected": webview2_runtime,
        "chromium_binary": chromium_exe,
        "chromium_name": chromium_name,
    }


def detect_single_solidworks_pid() -> str | None:
    """Detect a single running SolidWorks instance on Windows (zero COM)."""
    if os.name != "nt":
        return None
    try:
        proc = subprocess.run(
            ["tasklist.exe", "/FI", "IMAGENAME eq SLDWORKS.exe", "/FO", "CSV", "/NH"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=3,
        )
        pids = [
            row[1]
            for row in csv.reader(proc.stdout.splitlines())
            if len(row) > 1 and row[0].casefold() == "sldworks.exe" and row[1].isdecimal()
        ]
        return pids[0] if proc.returncode == 0 and len(pids) == 1 else None
    except Exception:
        return None


def _splash_icon_data_uri() -> str:
    mark = ROOT / "web" / "workbench" / "mark.png"
    if not mark.is_file():
        return ""
    try:
        b64 = base64.b64encode(mark.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{b64}"
    except OSError:
        return ""


def build_splash_html(target_url: str, backend_label: str) -> str:
    """Return a zero-CDN self-contained desktop splash screen shown during server startup."""
    icon_uri = _splash_icon_data_uri()
    logo_html = (
        f'<img src="{icon_uri}" alt="" width="46" height="46">'
        if icon_uri
        else ""
    )
    try:
        hero = base64.b64encode((ROOT / "assets" / "hero_anime.jpg").read_bytes()).decode("ascii")
    except OSError:
        hero = ""
    hero_html = f'<img src="data:image/jpeg;base64,{hero}" alt="">' if hero else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{WINDOW_TITLE}</title>
<style>
  body {{
    box-sizing: border-box; margin: 0; min-height: 100vh; padding: 18px;
    display: grid; place-items: center;
    background: linear-gradient(155deg, #d8efff, #f4faff 55%, #fff6e5);
    color: #173754; font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
  }}
  .card {{
    width: min(100%, 510px); overflow: hidden; border-radius: 16px;
    background: rgba(255, 255, 255, .88); border: 1.5px solid rgba(30, 58, 95, .2);
    box-shadow: 0 14px 36px rgba(37, 99, 235, .12);
  }}
  .hero {{
    height: clamp(110px, 27vh, 205px);
    background: linear-gradient(155deg, #8dcbfa 0%, #eaf7ff 65%, #fff4db 100%);
    border-bottom: 1px solid #b9d7ee;
  }}
  .hero img {{ width: 100%; height: 100%; object-fit: cover; object-position: center 66%; display: block; }}
  .content {{ padding: 20px clamp(14px, 4vw, 30px) 24px; }}
  .heading {{ display: flex; align-items: center; gap: 12px; }}
  .heading img {{
    flex: none; border: 1px solid #c1d9ee; border-radius: 11px;
    box-shadow: 0 5px 14px rgba(37, 99, 235, .1);
  }}
  h1 {{ margin: 0; font-size: clamp(17px, 4vw, 22px); line-height: 1.3; }}
  p {{ margin: 8px 0 0; font-size: 13px; color: #385979; overflow-wrap: anywhere; }}
  .status {{ margin-top: 14px; font-weight: 650; }}
  .bar {{
    margin: 10px 0 14px; height: 6px; border-radius: 999px;
    background: #dbeeff; overflow: hidden;
  }}
  .bar > span {{
    display: block; width: 42%; height: 100%; border-radius: 999px;
    background: linear-gradient(90deg, #2465d2, #6cc9f9 82%, #f6d695);
    animation: slide 1.2s ease-in-out infinite;
  }}
  @keyframes slide {{
    0% {{ transform: translateX(-110%); }}
    100% {{ transform: translateX(260%); }}
  }}
  @media (prefers-reduced-motion: reduce) {{ .bar > span {{ animation: none; }} }}
  code {{ color: #174984; font-size: 12px; }}
</style>
</head>
<body>
  <main class="card">
    <div class="hero" aria-hidden="true">{hero_html}</div>
    <div class="content">
      <div class="heading">{logo_html}<h1>机设 AI · 开源工程建模工作台</h1></div>
      <p class="status" role="status">正在启动本地 OpenCASCADE 3D 内核、DFM 与工程图服务…</p>
      <div class="bar" aria-hidden="true"><span></span></div>
      <p>窗口引擎：{escape(backend_label)}</p>
      <p>本地工作台 <code>{escape(target_url)}</code></p>
    </div>
  </main>
</body>
</html>"""


class EmbeddedWorkbenchServer:
    """In-process threaded Uvicorn server with deterministic readiness wait & clean shutdown."""

    def __init__(self, *, host: str = "127.0.0.1", port: int = DEFAULT_PORT):
        self.host = host
        self.port = int(port)
        self.url = f"http://{self.host}:{self.port}/"
        self._server = None
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None

    def start(self, timeout: float = 18.0) -> None:
        ensure_stdio_for_gui()
        os.environ["AIMR_WEB_PORT"] = str(self.port)
        if not os.environ.get("AIMR_NATIVE_PID"):
            sw_pid = detect_single_solidworks_pid()
            if sw_pid:
                os.environ["AIMR_NATIVE_PID"] = sw_pid

        import uvicorn
        import run_web

        config = uvicorn.Config(
            run_web.app,
            host=self.host,
            port=self.port,
            log_level="warning",
            log_config=None,
            use_colors=False,
            access_log=False,
        )
        server = uvicorn.Server(config)
        # Never install signal handlers from a non-main thread
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._server = server

        def _serve() -> None:
            try:
                server.run()
            except BaseException as exc:  # noqa: BLE001
                self._error = exc

        self._thread = threading.Thread(target=_serve, name="aimr-uvicorn", daemon=True)
        self._thread.start()

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._error is not None:
                raise RuntimeError(f"内置工作台服务启动失败：{self._error}") from self._error
            if not self._thread.is_alive():
                raise RuntimeError("本地服务已退出，请检查是否已打开同一数据目录的工作台。")
            if server.started:
                runtime = probe_runtime(self.port)
                if runtime and runtime.get("pid") == os.getpid() and runtime["code_fingerprint"] == run_web._SERVER_CODE_FINGERPRINT:
                    return
            time.sleep(0.15)
        self.stop()
        raise TimeoutError(f"等待本地工作台服务就绪超时 ({timeout}s): {self.url}")

    def stop(self, timeout: float = 5.0) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)


def build_edge_app_command(chromium_binary: str, url: str, profile_dir: Path) -> list[str]:
    """Build command-line arguments for a standalone Edge/Chrome desktop window."""
    return [
        str(chromium_binary),
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        f"--window-size={DEFAULT_WIDTH},{DEFAULT_HEIGHT}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
    ]


def _run_pywebview_shell(server: EmbeddedWorkbenchServer, backend_info: dict[str, Any]) -> int:
    import webview  # type: ignore

    splash = build_splash_html(server.url, backend_info["backend_label"])
    win = webview.create_window(
        WINDOW_TITLE,
        html=splash,
        width=DEFAULT_WIDTH,
        height=DEFAULT_HEIGHT,
        min_size=(MIN_WIDTH, MIN_HEIGHT),
        text_select=True,
    )

    def _boot_and_load() -> None:
        try:
            server.start()
            win.load_url(server.url)
        except Exception as exc:  # noqa: BLE001
            err_html = f"<h2 style='font-family:sans-serif;padding:24px'>工作台启动失败：{exc}</h2>"
            win.load_html(err_html)

    try:
        webview.start(_boot_and_load, gui="edgechromium" if os.name == "nt" else None)
    finally:
        server.stop()
    return 0


def _run_edge_app_shell(server: EmbeddedWorkbenchServer, chromium_binary: str) -> int:
    profile_dir = app_paths.get_tasks_root(ROOT, create=True) / "desktop_webview_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    server.start()
    cmd = build_edge_app_command(chromium_binary, server.url, profile_dir)
    proc = subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        proc.wait()
    except KeyboardInterrupt:
        try:
            proc.terminate()
        except OSError:
            pass
    finally:
        server.stop()
    return 0


def _run_browser_shell(server: EmbeddedWorkbenchServer, *, open_browser: bool = True) -> int:
    server.start()
    if open_browser:
        webbrowser.open(server.url)
    print(f"[AIMR Desktop] 工作台已就绪：{server.url}（按 Ctrl+C 退出）", flush=True)
    try:
        while server._thread is not None and server._thread.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


def run_check_probe(preferred_mode: str = "auto", requested_port: int = DEFAULT_PORT) -> dict[str, Any]:
    """Run a zero-GUI diagnostic probe for desktop shell availability and free-port binding."""
    backend = detect_desktop_backend(preferred_mode)
    port = find_free_port(requested_port)
    storage = app_paths.describe_storage_layout(ROOT)
    return {
        "ok": True,
        "window_title": WINDOW_TITLE,
        "window_size": [DEFAULT_WIDTH, DEFAULT_HEIGHT],
        "resolved_port": port,
        "url": f"http://127.0.0.1:{port}/",
        "backend": backend,
        "storage_mode": storage["mode"],
        "data_root": storage["data_root"],
        "sw_solver_calls": 0,
    }


def main(argv: list[str] | None = None) -> int:
    ensure_stdio_for_gui()
    parser = argparse.ArgumentParser(description="机设 AI 开源工程建模工作台 · 原生桌面窗口启动器")
    parser.add_argument("--mode", default="auto", choices=("auto", "webview", "edge_app", "browser"), help="桌面窗口后端（默认 auto）")
    parser.add_argument("--port", type=int, default=os.environ.get("AIMR_WEB_PORT", str(DEFAULT_PORT)), help="首选本地端口（0 表示自动分配空闲端口）")
    parser.add_argument("--check", action="store_true", help="仅输出桌面环境探测 JSON（不弹出窗口）")
    parser.add_argument("--no-open", action="store_true", help="browser 模式下仅启动服务不自动弹浏览器")
    args = parser.parse_args(argv)

    if args.check:
        print(json.dumps(run_check_probe(args.mode, args.port), ensure_ascii=False, indent=2))
        return 0

    if not args.no_open and 0 < args.port <= 65535 and not is_port_free(args.port) and reuse_workbench(args.port):
        return 0
    backend = detect_desktop_backend(args.mode)
    port = find_free_port(args.port)
    server = EmbeddedWorkbenchServer(port=port)

    selected = backend["selected_backend"]
    if selected == "webview":
        return _run_pywebview_shell(server, backend)
    if selected == "edge_app" and backend.get("chromium_binary"):
        return _run_edge_app_shell(server, backend["chromium_binary"])
    return _run_browser_shell(server, open_browser=not args.no_open)


if __name__ == "__main__":
    raise SystemExit(main())
