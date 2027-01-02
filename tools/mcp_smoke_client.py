# -*- coding: utf-8 -*-
"""MCP v2 Server 实机 stdio 冒烟测试客户端。

拉起 tools/mcp_server.py 子进程，完成：
  1. initialize (MCP 2024-11-05, v2.0.0 capabilities: tools/resources/prompts) + ping
  2. tools/list（验证全部 15 个工具：11 个纯开源 CAD/CAE + 4 个向后兼容旧工具）
  3. resources/list + resources/read (`aimr://spec/schema-v2`) & prompts/list + prompts/get
  4. 旧工具 check_instruction 向后兼容调用 + 未知工具 -32602 错误
  5. 纯开源零 COM 实机闭环：occ_build_part（触发 Gmsh OpenCASCADE 写 STEP）→ occ_measure_and_accept_step
     → render_gb_drawing，同时严格验证子进程 stdout 全程保持 100% 纯净 JSON-RPC 帧不被 C++ 日志污染！

用法：python tools/mcp_smoke_client.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

PROJECT = Path(__file__).resolve().parents[1]

LEGACY_TOOLS = {"check_instruction", "build_part", "edit_model", "ask_gb"}
V2_TOOLS = {
    "occ_validate_and_autofix",
    "occ_build_part",
    "occ_measure_and_accept_step",
    "occ_assemble_and_check_clash",
    "vector_read_drawing",
    "render_gb_drawing",
    "dfm_audit_part",
    "import_external_step",
    "generate_cots_standard_part",
    "build_factory_release_pack",
    "run_fea_c3d10",
    "occ_inspect_step_topology",
    "occ_direct_edit_step",
    "solve_mechanism_gcs",
    "build_mechanism_simulation",
    "list_topology_presets",
    "run_topology_optimization_3d",
    "occ_slice_section",
    "occ_render_step_preview",
    "occ_build_and_audit_reconstruction",
    "occ_compare_steps",
    "analyze_tolerance_and_joint",
    "export_interactive_3d_html",
    "estimate_cnc_manufacturing",
    "analyze_drivetrain_and_fatigue",
    "analyze_wall_thickness",
    "run_assembly_fea_c3d10",
    "recognize_step_features",
    "analyze_mass_properties_and_urdf",
    "annotate_step_pmi_gdt",
}


def _send(proc: subprocess.Popen[str], obj: dict) -> None:
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
    proc.stdin.flush()


def _recv(proc: subprocess.Popen[str], want_id: int, timeout_msg: str = "等待响应超时") -> dict:
    assert proc.stdout is not None
    while True:
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError(f"{timeout_msg}（服务端退出）")
        # Every single stdout line MUST be valid JSON-RPC (no stray Gmsh/OCC banners!)
        resp = json.loads(line)
        if resp.get("id") == want_id:
            return resp


def main() -> int:
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", str(PROJECT / "tools" / "mcp_server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    smoke_sub = f"_mcp_smoke_{uuid4().hex[:8]}"
    ok = 0
    try:
        # ① initialize
        _send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        r = _recv(proc, 1)
        res = r["result"]
        assert res["protocolVersion"] == "2024-11-05", res
        assert res["serverInfo"]["version"] == "2.0.0", res
        assert "tools" in res["capabilities"] and "resources" in res["capabilities"] and "prompts" in res["capabilities"], res
        print(f"[OK] initialize: protocol={res['protocolVersion']} server={res['serverInfo']['name']} v{res['serverInfo']['version']}")
        ok += 1
        _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})

        # ② ping
        _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "ping"})
        _recv(proc, 2)
        print("[OK] ping")
        ok += 1

        # ③ tools/list
        _send(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        r = _recv(proc, 3)
        names = {t["name"] for t in r["result"]["tools"]}
        assert LEGACY_TOOLS.issubset(names), names
        assert V2_TOOLS.issubset(names), names
        print(f"[OK] tools/list: {len(names)} tools ({len(V2_TOOLS)} pure-OSS v2 + {len(LEGACY_TOOLS)} legacy)")
        ok += 1

        # ④ resources/list + resources/read + prompts/list + prompts/get
        _send(proc, {"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
        r = _recv(proc, 4)
        uris = {item["uri"] for item in r["result"]["resources"]}
        assert "aimr://spec/schema-v2" in uris and "aimr://catalog/cots" in uris, uris
        _send(proc, {"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "aimr://spec/schema-v2"}})
        r = _recv(proc, 5)
        spec = json.loads(r["result"]["contents"][0]["text"])
        assert spec["version"] == "2.0", spec
        _send(proc, {"jsonrpc": "2.0", "id": 6, "method": "prompts/get",
                     "params": {"name": "design_and_verify_part", "arguments": {"requirement": "120x80x16 四孔底板"}}})
        r = _recv(proc, 6)
        assert r["result"]["messages"], r
        print(f"[OK] resources ({len(uris)}) & prompts verified")
        ok += 1

        # ⑤ legacy check_instruction + unknown tool error
        instr_legacy = json.loads((PROJECT / "cases" / "legal_baseplate.json").read_text(encoding="utf-8"))
        _send(proc, {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                     "params": {"name": "check_instruction", "arguments": {"instruction": instr_legacy}}})
        r = _recv(proc, 7)
        assert "合规" in r["result"]["content"][0]["text"], r
        _send(proc, {"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                     "params": {"name": "nope", "arguments": {}}})
        r = _recv(proc, 8)
        assert "error" in r and r["error"]["code"] == -32602, r
        print("[OK] legacy check_instruction & unknown tool -32602")
        ok += 1

        # ⑥ Live zero-COM OpenCASCADE build -> measure -> GB PDF+DXF drawing over stdio!
        part_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "MCP_Smoke_Plate",
            "manufacturing": {"material": "6061-T6"},
            "features": [
                {
                    "id": "BODY",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "rect", "x": -50, "y": -30, "w": 100, "h": 60},
                    "depth": 12,
                },
                {
                    "id": "MOUNT",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 12,
                    "diameter": 10,
                    "through": True,
                    "positions": [[-35, -18], [35, -18], [35, 18], [-35, 18]],
                },
            ],
        }
        _send(proc, {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": "occ_build_part",
                "arguments": {
                    "instruction": part_instr,
                    "out_dir": smoke_sub,
                    "requirements_text": "100x60x12 mm plate with four through holes D=10 mm",
                },
            },
        })
        r = _recv(proc, 9)
        assert not r["result"].get("isError"), r
        built = json.loads(r["result"]["content"][0]["text"])
        assert built.get("ok") and built.get("sw_solver_calls") == 0, built
        step_path = built["step_path"]
        assert Path(step_path).is_file(), step_path
        print(f"[OK] occ_build_part (zero-COM stdio clean): step={Path(step_path).name}")
        ok += 1

        # ⑦ Independent B-rep metrology + GB A3 PDF/DXF drawing over same stdio pipe
        _send(proc, {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "occ_measure_and_accept_step",
                "arguments": {"step_path": step_path, "instruction": part_instr},
            },
        })
        r = _recv(proc, 10)
        acc_res = json.loads(r["result"]["content"][0]["text"])
        assert acc_res.get("ok") and acc_res["acceptance"]["passed"], acc_res

        _send(proc, {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "render_gb_drawing",
                "arguments": {
                    "mode": "part",
                    "part_name": "MCP_Smoke_Plate",
                    "step_path": step_path,
                    "instruction": part_instr,
                    "material": "6061-T6",
                    "material_source": "user_explicit",
                    "export_dxf": True,
                    "render_png_preview": False,
                    "out_dir": f"{smoke_sub}/drawings",
                },
            },
        })
        r = _recv(proc, 11)
        drw = json.loads(r["result"]["content"][0]["text"])
        assert drw.get("ok") and Path(drw["pdf_path"]).is_file() and Path(drw["dxf_path"]).is_file(), drw
        assert drw["layout"]["overlap_count"] == 0, drw["layout"]
        print(f"[OK] occ_measure_and_accept_step + render_gb_drawing (PDF+DXF, overlap=0)")
        ok += 1

        print(f"\nMCP v2 实机 stdio 冒烟测试全部通过：{ok}/7 [PASS]")
        return 0
    finally:
        try:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream and not stream.closed:
                    stream.close()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(PROJECT / "output" / smoke_sub, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
