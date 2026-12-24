"""Zero-COM environment doctor for AI Modeling Robot Workbench."""

from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import socket
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

CORE_MODULES = (
    ("fastapi", "FastAPI Web 框架"),
    ("uvicorn", "Uvicorn 本地服务"),
    ("pydantic", "Pydantic 数据校验"),
    ("PIL", "Pillow 图像处理"),
    ("pymupdf", "PyMuPDF 工程图 PDF 渲染"),
    ("numpy", "NumPy 数值与几何计算"),
    ("matplotlib", "Matplotlib 零 COM 四视图渲染"),
    ("jsonschema", "JSON Schema 校验"),
)


def _add_local_runtimes(root: Path) -> None:
    import site
    for rel in (Path("site-packages"), Path("output/software_v01_runtime"), Path("output/p1_runtime/pywin32")):
        cand = root / rel
        if cand.is_dir():
            site.addsitedir(str(cand))


def _check_port(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.25)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def run_doctor(project_root: Path | None = None, *, port: int = 8621) -> dict[str, Any]:
    """Run zero-COM readiness checks and return a structured report."""
    root = Path(project_root or ROOT).resolve()
    _add_local_runtimes(root)
    checks: list[dict[str, Any]] = []

    py_ok = sys.version_info >= (3, 11)
    checks.append({
        "id": "python",
        "label": "Python 运行版本",
        "status": "pass" if py_ok else "fail",
        "detail": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro} ({sys.executable})",
    })

    missing_mods: list[str] = []
    for mod_name, desc in CORE_MODULES:
        try:
            importlib.import_module(mod_name)
        except Exception:
            missing_mods.append(f"{mod_name}({desc})")
    checks.append({
        "id": "python_packages",
        "label": "核心 Python 依赖",
        "status": "pass" if not missing_mods else "fail",
        "detail": "全部已就绪" if not missing_mods else "缺失：" + "、".join(missing_mods),
    })

    # SolidWorks typelib & gen_py check (zero COM)
    from bridge import sw_session
    tlb = Path(sw_session.discover_sw_tlb())
    tlb_ok = tlb.is_file()

    win32_ok = False
    if os.name == "nt":
        try:
            importlib.import_module("win32com.client")
            win32_ok = True
        except Exception:
            win32_ok = False
        checks.append({
            "id": "pywin32",
            "label": "pywin32 COM 桥接",
            "status": "pass" if win32_ok else ("fail" if tlb_ok else "warn"),
            "detail": (
                "win32com.client 可用"
                if win32_ok
                else (
                    "缺少 pywin32，请运行 install_workbench.bat"
                    if tlb_ok
                    else "未安装 pywin32（纯开源 OpenCASCADE 模式不受影响；如需连接 SolidWorks 请安装 pywin32）"
                )
            ),
        })

    checks.append({
        "id": "solidworks_tlb",
        "label": "SolidWorks 类型库 (sldworks.tlb)",
        "status": "pass" if tlb_ok else "warn",
        "detail": str(tlb) if tlb_ok else f"未找到 {tlb}（离线/读图模式仍可用；连接 SolidWorks 需本机已装 SolidWorks 或设 AIMR_SW_TLB）",
    })

    gen_dir = root / "gen_py"
    marker = sw_session._find_tlb_marker(gen_dir) if gen_dir.is_dir() else None
    checks.append({
        "id": "gen_py_cache",
        "label": "SolidWorks 早期绑定缓存 (gen_py)",
        "status": "pass" if marker else "warn",
        "detail": marker.name if marker else "尚未预生成（首次连接 SolidWorks 或运行 install_workbench.bat 时将自动生成）",
    })

    # Workbench files & guards (zero COM)
    from core import native_session_guard, workbench_version
    guards = native_session_guard.pending_guards(root)
    checks.append({
        "id": "native_guards",
        "label": "SolidWorks 双守卫状态",
        "status": "pass" if not guards else "warn",
        "detail": "无待复核守卫" if not guards else f"存在 {len(guards)} 个待复核守卫：{', '.join(guards)}",
    })

    web_ok = (root / "run_web.py").is_file() and (root / "web" / "workbench" / "assembly-builder.js").is_file()
    checks.append({
        "id": "workbench_files",
        "label": "工作台核心文件与源码指纹",
        "status": "pass" if web_ok else "fail",
        "detail": workbench_version.code_fingerprint(root)[:12] if web_ok else "缺少 run_web.py 或前端资源",
    })

    listening = _check_port(port)
    checks.append({
        "id": "workbench_port",
        "label": f"本机端口 127.0.0.1:{port}",
        "status": "pass",
        "detail": "工作台服务正在运行" if listening else "端口空闲，可随时启动工作台",
    })

    # Independent lightweight 3D FEA engine & disk budget check (zero COM)
    from core import workbench_fea_engine
    fea_rt = workbench_fea_engine.check_fea_runtime()
    checks.append({
        "id": "independent_fea",
        "label": "独立 3D 有限元引擎 (Gmsh+SciPy) & 磁盘守卫",
        "status": "pass" if fea_rt["available"] else "warn",
        "detail": (
            f"gmsh {fea_rt['gmsh_version']} + scipy {fea_rt['scipy_version']} 就绪，剩余磁盘 {fea_rt['disk_free_gb']} GB"
            if fea_rt["available"]
            else f"gmsh={fea_rt['gmsh_available']}, scipy={fea_rt['scipy_available']}, 剩余磁盘={fea_rt['disk_free_gb']} GB（建议 ≥{fea_rt['min_free_disk_gb']} GB）"
        ),
    })

    has_fail = any(c["status"] == "fail" for c in checks)
    has_warn = any(c["status"] == "warn" for c in checks)
    return {
        "ok": not has_fail,
        "summary": "全部关键检查通过" if not has_fail and not has_warn else (
            "核心环境就绪（含提示项）" if not has_fail else "存在环境阻塞项，请按提示修复"
        ),
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="机设 AI 工作台零 COM 环境自检工具")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出自检结果")
    parser.add_argument("--port", type=int, default=8621, help="工作台端口（默认 8621）")
    args = parser.parse_args(argv)
    report = run_doctor(port=args.port)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        icons = {"pass": "[PASS]", "warn": "[WARN]", "fail": "[FAIL]"}
        print(f"=== 机设 AI 工作台环境自检：{report['summary']} ===")
        for item in report["checks"]:
            print(f"  {icons[item['status']]} {item['label']}: {item['detail']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
