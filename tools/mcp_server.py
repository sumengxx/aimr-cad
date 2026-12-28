# -*- coding: utf-8 -*-
"""AI Modeling Robot MCP Server v2.0.0 —— 零依赖 JSON-RPC 2.0 / stdio 工业级纯开源 CAD + CAE 服务。

让任何支持 MCP 的 Agent（Claude Desktop、Cursor、Codex、Windsurf、Antigravity 等）直接调用
AIMR 完整纯开源零 COM（`sw_solver_calls = 0`）机械工程内核：
  - Schema v2 自动修复与国标合规校验 (`occ_validate_and_autofix`)
  - OpenCASCADE 参数化 3D 实体构建 (.STEP/.STL/.mesh.json + 钣金 DXF) (`occ_build_part`)
  - 独立 B-rep 几何量测与自动验收 (`occ_measure_and_accept_step`)
  - 多零件 3D 装配、配合求解、布尔干涉与运动扫掠检测 (`occ_assemble_and_check_clash`)
  - 零 LLM 原生矢量 DXF / PDF 工程图几何读取 (`vector_read_drawing`)
  - GB/T 14689 A3 生产级 2D PDF + 8 图层 AutoCAD DXF 出图 (`render_gb_drawing`)
  - B-rep 与指令可制造性 DFM 审查 (`dfm_audit_part`)
  - 外部 .STEP/.STP 导入与 B-rep 体检 (`import_external_step`)
  - GB/ISO 标准件生成与可选 3D STEP 编译 (`generate_cots_standard_part`)
  - 工厂交付归档 ZIP 打包与 SHA-256 独立验包 (`build_factory_release_pack`)
  - 纯开源 3D 二阶 C3D10 静力学 + 一致质量模态 FEA 求解 (`run_fea_c3d10`)
  - 100% 向后兼容 Wave-3 旧版 4 工具 (`check_instruction`, `build_part`, `edit_model`, `ask_gb`)
  - MCP Resources (`aimr://spec/schema-v2`, `aimr://catalog/...`) 与 Prompts 工程闭环模板

协议与管道安全：
  - MCP 2024-11-05 stdio 传输（newline-delimited JSON-RPC 2.0）。
  - 启动 stdio 循环前将 OS 文件描述符 fd=1（含 OpenCASCADE/Gmsh C++ stdout）重定向到 fd=2 (stderr)，
    仅通过独立复制的协议管道输出纯净 JSON-RPC 帧，彻底杜绝原生 C++ 日志污染协议流。

常用命令：
  打印客户端接入配置：python tools/mcp_server.py --print-config
  打印工具清单：      python tools/mcp_server.py --list-tools
  实机协议自检：      python tools/mcp_smoke_client.py
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from pathlib import Path
from typing import Any

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

class FullProfile:
    MCP_SERVER_NAME = "aimr-cad-plugin"
    MCP_SERVER_VERSION = "1.6.0"

    def __init__(self, open_profile, solidworks_profile):
        self.MCP_PROTOCOL_VERSION = open_profile.MCP_PROTOCOL_VERSION
        if self.MCP_PROTOCOL_VERSION != solidworks_profile.MCP_PROTOCOL_VERSION:
            raise ValueError("MCP profile protocol versions differ")
        self.make_json_result = open_profile.make_json_result
        self._tools = self._merge((open_profile, solidworks_profile), "get_tool_definitions", "name")
        self._resources = self._merge((open_profile, solidworks_profile), "get_resource_definitions", "uri")
        self._prompts = self._merge((open_profile, solidworks_profile), "get_prompt_definitions", "name")

    @staticmethod
    def _merge(profiles, getter, key):
        result = {}
        for profile in profiles:
            for definition in getattr(profile, getter)():
                identifier = definition[key]
                if identifier in result:
                    raise ValueError(f"MCP registration conflict in {getter}: {identifier}")
                result[identifier] = definition, profile
        return result

    def get_tool_definitions(self):
        return [definition for definition, _ in self._tools.values()]

    def get_resource_definitions(self):
        return [definition for definition, _ in self._resources.values()]

    def get_prompt_definitions(self):
        return [definition for definition, _ in self._prompts.values()]

    def has_tool(self, name):
        return name in self._tools

    def dispatch_tool(self, name, args, *, project_root):
        return self._tools[name][1].dispatch_tool(name, args, project_root=project_root)

    def read_resource(self, uri):
        return self._resources[uri][1].read_resource(uri)

    def get_prompt(self, name, arguments=None):
        return self._prompts[name][1].get_prompt(name, arguments)


def handle_message(msg: dict[str, Any], *, project_root: Path | None = None, profile=None) -> dict[str, Any] | None:
    """处理一条 JSON-RPC 2.0 消息；通知类返回 None。独立函数便于离线测试。"""
    if not isinstance(msg, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: 消息体必须是 JSON 对象"},
        }

    if profile is None:
        from core import mcp_cad_engine as profile
    method = msg.get("method")
    mid = msg.get("id")
    root = Path(project_root or PROJECT).resolve()

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": profile.MCP_PROTOCOL_VERSION,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                    "prompts": {"listChanged": False},
                },
                "serverInfo": {"name": profile.MCP_SERVER_NAME, "version": profile.MCP_SERVER_VERSION},
            },
        }

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": profile.get_tool_definitions()}}

    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str) or not profile.has_tool(name):
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "error": {"code": -32602, "message": f"未知工具: {name!r}"},
            }
        try:
            res = profile.dispatch_tool(name, args if isinstance(args, dict) else {}, project_root=root)
            return {"jsonrpc": "2.0", "id": mid, "result": res}
        except Exception as exc:  # noqa: BLE001 —— 工具执行异常按 MCP 规范返回 isError=true
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "result": profile.make_json_result(
                    {"ok": False, "tool": name, "error_type": type(exc).__name__, "error": str(exc)},
                    is_error=True,
                ),
            }

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"resources": profile.get_resource_definitions()}}

    if method == "resources/read":
        params = msg.get("params") or {}
        uri = str(params.get("uri") or "").strip()
        try:
            return {"jsonrpc": "2.0", "id": mid, "result": profile.read_resource(uri)}
        except KeyError as exc:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": str(exc)}}
        except Exception as exc:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"}}

    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"prompts": profile.get_prompt_definitions()}}

    if method == "prompts/get":
        params = msg.get("params") or {}
        name = str(params.get("name") or "").strip()
        args = params.get("arguments") or {}
        try:
            return {"jsonrpc": "2.0", "id": mid, "result": profile.get_prompt(name, args)}
        except KeyError as exc:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": str(exc)}}
        except Exception as exc:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"}}

    if mid is not None:
        return {
            "jsonrpc": "2.0",
            "id": mid,
            "error": {"code": -32601, "message": f"未知方法: {method!r}"},
        }
    return None


def _isolate_protocol_stdout() -> io.TextIOBase:
    """Duplicate real stdout fd for JSON-RPC frames and divert fd=1 (C++/Gmsh/Python print) to stderr."""
    sys.stdout.flush()
    sys.stderr.flush()
    real_out_fd = os.dup(1)
    try:
        os.dup2(2, 1)
    except OSError:
        # Fallback if fd 2 is unavailable in an exotic host environment
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull_fd, 1)
        finally:
            os.close(devnull_fd)
    sys.stdout = sys.stderr
    return os.fdopen(real_out_fd, "w", encoding="utf-8", buffering=1)


def _serve_stdio(*, project_root: Path | None = None, profile) -> int:
    proto_out = _isolate_protocol_stdout()
    root = Path(project_root or PROJECT).resolve()
    try:
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    print(
        f"[mcp_server] {profile.MCP_SERVER_NAME} v{profile.MCP_SERVER_VERSION} 就绪"
        f"（stdio, MCP {profile.MCP_PROTOCOL_VERSION}, {len(profile.get_tool_definitions())} tools）",
        file=sys.stderr,
        flush=True,
    )
    try:
        for line in sys.stdin:
            line = line.lstrip("\ufeff").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                print(f"[mcp_server] 非 JSON 行已忽略: {line[:80]!r}", file=sys.stderr, flush=True)
                continue
            try:
                resp = handle_message(msg, project_root=root, profile=profile)
            except Exception as exc:  # noqa: BLE001
                resp = {
                    "jsonrpc": "2.0",
                    "id": msg.get("id") if isinstance(msg, dict) else None,
                    "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"},
                }
            if resp is not None:
                proto_out.write(json.dumps(resp, ensure_ascii=False) + "\n")
                proto_out.flush()
    finally:
        try:
            proto_out.flush()
            proto_out.close()
        except Exception:  # noqa: BLE001
            pass
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments[:1] == ["--_assembly-worker"]:
        from core import reconstruction, solidworks_agent_mcp
        plan, digest, pid, run_id = arguments[1:]
        with reconstruction.agent_workspace():
            solidworks_agent_mcp._assembly_worker(plan, digest, int(pid), run_id, PROJECT)
        return 0
    if arguments[:1] == ["--_edit-worker"]:
        from core import reconstruction, solidworks_native_edit
        mode, plan, digest, pid, run_id = arguments[1:]
        with reconstruction.agent_workspace():
            solidworks_native_edit.run_edit_worker(mode, plan, digest, int(pid), run_id, PROJECT)
        return 0
    parser = argparse.ArgumentParser(
        description="AIMR Pure Open-Source CAD + CAE MCP v2 Server (JSON-RPC 2.0 / stdio)"
    )
    parser.add_argument(
        "--print-config",
        action="store_true",
        help="打印适用于 Claude Desktop / Cursor / Codex / Antigravity 的 MCP 客户端接入配置片段",
    )
    parser.add_argument(
        "--resolved",
        action="store_true",
        help="配合 --print-config 使用：输出当前本机实际 Python 与 mcp_server.py 绝对路径",
    )
    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="列出所有已注册的 MCP v2 工具、资源与 Prompt 摘要（JSON）",
    )
    parser.add_argument(
        "--project-root",
        default=None,
        help="可选：覆盖 AIMR 项目根目录",
    )
    parser.add_argument("--profile", choices=("open", "solidworks", "full"),
                        help="选择 MCP 工具集（默认 open）")
    parser.add_argument("--solidworks-agent", action="store_true", help="等价于 --profile solidworks")
    parser.add_argument("--workspace-dir", help="授权用户工程目录，默认读取 AIMR_USER_WORKSPACE")
    ns = parser.parse_args(arguments)
    if ns.solidworks_agent and ns.profile not in (None, "solidworks"):
        parser.error("--solidworks-agent conflicts with the selected --profile")
    selected = ns.profile or ("solidworks" if ns.solidworks_agent else "open")
    if selected in ("solidworks", "full"):
        from core import solidworks_agent_mcp
        if ns.project_root and Path(ns.project_root).resolve() != PROJECT:
            parser.error("the SolidWorks kernel requires its own project root")
    if selected in ("open", "full"):
        from core import mcp_cad_engine
    if selected == "full":
        profile = FullProfile(mcp_cad_engine, solidworks_agent_mcp)
    elif selected == "solidworks":
        profile = solidworks_agent_mcp
    else:
        profile = mcp_cad_engine

    workspace = None
    if ns.workspace_dir is not None or os.environ.get("AIMR_USER_WORKSPACE"):
        from core.reconstruction import authorized_workspace
        try:
            workspace = authorized_workspace(ns.workspace_dir)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))

    if ns.print_config:
        command = sys.executable if ns.resolved else "python"
        script = str(Path(__file__).resolve()) if ns.resolved else "<AIMR_ROOT>/tools/mcp_server.py"
        server = {"command": command, "args": ["-X", "utf8", script]}
        if ns.solidworks_agent:
            server["args"].append("--solidworks-agent")
        elif ns.profile is not None:
            server["args"].extend(("--profile", selected))
        if workspace is not None:
            server["args"].extend(("--workspace-dir", str(workspace)))
        cfg = {"mcpServers": {profile.MCP_SERVER_NAME: server}}
        sys.stdout.write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
        return 0

    if ns.list_tools:
        summary = {
            "server": {"name": profile.MCP_SERVER_NAME, "version": profile.MCP_SERVER_VERSION},
            "protocolVersion": profile.MCP_PROTOCOL_VERSION,
            "tool_count": len(profile.get_tool_definitions()),
            "tools": [t["name"] for t in profile.get_tool_definitions()],
            "resources": [r["uri"] for r in profile.get_resource_definitions()],
            "prompts": [p["name"] for p in profile.get_prompt_definitions()],
        }
        if workspace is not None:
            summary["workspace_dir"] = str(workspace)
        sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
        return 0

    root = Path(ns.project_root).resolve() if ns.project_root else PROJECT
    if workspace is None:
        return _serve_stdio(project_root=root, profile=profile)
    from core.reconstruction import agent_workspace
    with agent_workspace(workspace):
        return _serve_stdio(project_root=root, profile=profile)


if __name__ == "__main__":
    sys.exit(main())
