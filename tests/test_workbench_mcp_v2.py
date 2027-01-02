# -*- coding: utf-8 -*-
"""Comprehensive test suite for AIMR Pure Open-Source CAD + CAE MCP v2 Server."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import mcp_server as mcp  # noqa: E402


def _plate_instruction(name: str = "MCP_Test_Plate") -> dict:
    return {
        "version": "2.0",
        "unit": "mm",
        "name": name,
        "manufacturing": {"material": "6061-T6"},
        "features": [
            {
                "id": "BODY",
                "op": "extrude",
                "plane": "front",
                "profile": {"type": "rect", "x": -60, "y": -40, "w": 120, "h": 80},
                "depth": 16,
            },
            {
                "id": "MOUNT",
                "op": "hole",
                "plane": "front",
                "start_offset": 16,
                "diameter": 10,
                "through": True,
                "positions": [[-45, -25], [45, -25], [45, 25], [-45, 25]],
            },
        ],
    }


def _call_tool(name: str, arguments: dict) -> tuple[dict, dict]:
    resp = mcp.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        project_root=ROOT,
    )
    assert resp is not None and "result" in resp, resp
    res = resp["result"]
    text = res["content"][0]["text"]
    payload = json.loads(text)
    return res, payload


class TestMcpV2Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.run_tag = f"_mcp_v2_test_{uuid4().hex[:8]}"
        cls.test_out_dir = ROOT / "output" / cls.run_tag
        cls.test_out_dir.mkdir(parents=True, exist_ok=True)
        cls.extra_cleanup_paths: list[Path] = []

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.test_out_dir, ignore_errors=True)
        for p in cls.extra_cleanup_paths:
            try:
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                elif p.is_file():
                    p.unlink(missing_ok=True)
            except OSError:
                pass

    def test_01_protocol_handshake_resources_prompts(self) -> None:
        init_r = mcp.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init_r is not None
        self.assertEqual(init_r["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(init_r["result"]["serverInfo"]["name"], "ai-modeling-robot")
        self.assertEqual(init_r["result"]["serverInfo"]["version"], "2.0.0")
        caps = init_r["result"]["capabilities"]
        self.assertIn("tools", caps)
        self.assertIn("resources", caps)
        self.assertIn("prompts", caps)

        self.assertIsNone(mcp.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        ping_r = mcp.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(ping_r["result"], {})

        tools_r = mcp.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        tools = tools_r["result"]["tools"]
        names = {t["name"] for t in tools}
        self.assertEqual(len(tools), 34)
        self.assertTrue(
            {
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
                "occ_slice_section",
                "check_instruction",
                "build_part",
                "edit_model",
                "ask_gb",
            }.issubset(names)
        )
        for t in tools:
            self.assertIn("description", t)
            self.assertEqual(t["inputSchema"].get("type"), "object")

        # Resources
        res_list = mcp.handle_message({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
        uris = [r["uri"] for r in res_list["result"]["resources"]]
        self.assertEqual(len(uris), 5)
        for uri in uris:
            rr = mcp.handle_message({"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": uri}})
            self.assertIn("result", rr)
            contents = rr["result"]["contents"]
            self.assertEqual(contents[0]["uri"], uri)
            parsed = json.loads(contents[0]["text"])
            self.assertTrue(parsed)
        bad_uri = mcp.handle_message({"jsonrpc": "2.0", "id": 6, "method": "resources/read", "params": {"uri": "aimr://nope"}})
        self.assertEqual(bad_uri["error"]["code"], -32602)

        # Prompts
        p_list = mcp.handle_message({"jsonrpc": "2.0", "id": 7, "method": "prompts/list"})
        p_names = [p["name"] for p in p_list["result"]["prompts"]]
        self.assertEqual(set(p_names), {"design_and_verify_part", "drawing_to_verified_cad", "assemble_and_check_clash"})
        for pname in p_names:
            pr = mcp.handle_message(
                {"jsonrpc": "2.0", "id": 8, "method": "prompts/get", "params": {"name": pname, "arguments": {"requirement": "测试零件", "file_path": "output/a.dxf", "assembly_goal": "支架装配"}}}
            )
            self.assertIn("messages", pr["result"])
            self.assertTrue(pr["result"]["messages"][0]["content"]["text"])
        bad_p = mcp.handle_message({"jsonrpc": "2.0", "id": 9, "method": "prompts/get", "params": {"name": "unknown_prompt"}})
        self.assertEqual(bad_p["error"]["code"], -32602)

        # Unknown method & invalid frame
        unk_m = mcp.handle_message({"jsonrpc": "2.0", "id": 10, "method": "foo/bar"})
        self.assertEqual(unk_m["error"]["code"], -32601)
        bad_f = mcp.handle_message("not-a-dict")  # type: ignore[arg-type]
        self.assertEqual(bad_f["error"]["code"], -32600)

    def test_02_part_build_accept_dfm_drawing_vector_release(self) -> None:
        instr = _plate_instruction("MCP_E2E_Plate")

        # 1. Validate & autofix
        res, val = _call_tool("occ_validate_and_autofix", {"instruction": instr})
        self.assertFalse(res.get("isError", False))
        self.assertTrue(val["schema_ok"])
        self.assertTrue(val["compliance_ok"])
        self.assertEqual(val["sw_solver_calls"], 0)

        # 2. Build 3D STEP/STL with built-in acceptance
        res, built = _call_tool(
            "occ_build_part",
            {
                "instruction": instr,
                "out_dir": f"{self.run_tag}/part_e2e",
                "requirements_text": "120x80x16 mm plate with four through holes D=10 mm",
            },
        )
        self.assertFalse(res.get("isError", False))
        self.assertTrue(built["ok"])
        self.assertEqual(built["sw_solver_calls"], 0)
        self.assertNotIn("vertices", built)
        step_path = Path(built["step_path"])
        self.assertTrue(step_path.is_file())
        self.assertTrue(Path(built["stl_path"]).is_file())
        self.assertTrue(built["acceptance"]["passed"])

        # 3. Independent B-rep measure & acceptance (measure-only, PASS, intentional FAIL)
        _, m_only = _call_tool("occ_measure_and_accept_step", {"step_path": str(step_path)})
        self.assertTrue(m_only["ok"])
        dims = sorted(m_only["measured"]["dims_mm"])
        self.assertAlmostEqual(dims[0], 16.0, delta=0.2)
        self.assertAlmostEqual(dims[1], 80.0, delta=0.2)
        self.assertAlmostEqual(dims[2], 120.0, delta=0.2)

        _, acc_pass = _call_tool(
            "occ_measure_and_accept_step",
            {"step_path": str(step_path), "instruction": instr},
        )
        self.assertTrue(acc_pass["ok"])
        self.assertTrue(acc_pass["acceptance"]["passed"])

        _, acc_fail = _call_tool(
            "occ_measure_and_accept_step",
            {"step_path": str(step_path), "requirements_text": "200x100x20 mm plate with 6 holes D=12 mm"},
        )
        self.assertFalse(acc_fail["ok"])
        self.assertFalse(acc_fail["acceptance"]["passed"])
        self.assertTrue(acc_fail["feedback"])

        # 4. DFM Audit (both B-rep + instruction)
        _, dfm = _call_tool(
            "dfm_audit_part",
            {"step_path": str(step_path), "instruction": instr, "process": "cnc_milling", "material": "6061-T6"},
        )
        self.assertTrue(dfm["ok"])
        self.assertEqual(dfm["sw_solver_calls"], 0)
        self.assertIn("brep_dfm", dfm)
        self.assertIn("instruction_dfm", dfm)

        # 5. GB/T 14689 A3 PDF + 8-layer AutoCAD DXF drawing
        _, drw = _call_tool(
            "render_gb_drawing",
            {
                "mode": "part",
                "part_name": "MCP_E2E_Plate",
                "step_path": str(step_path),
                "instruction": instr,
                "material": "6061-T6",
                "material_source": "user_explicit",
                "export_dxf": True,
                "render_png_preview": False,
                "out_dir": f"{self.run_tag}/drawings_e2e",
            },
        )
        self.assertTrue(drw["ok"])
        self.assertEqual(drw["sw_solver_calls"], 0)
        pdf_path = Path(drw["pdf_path"])
        dxf_path = Path(drw["dxf_path"])
        self.assertTrue(pdf_path.is_file())
        self.assertTrue(dxf_path.is_file())
        self.assertEqual(drw["layout"]["overlap_count"], 0)
        self.assertTrue(drw["dxf_verification"]["ok"])

        # 6. Vector Drawing Reader (file_path AND content_base64 round-trip on exported DXF!)
        _, v_file = _call_tool("vector_read_drawing", {"file_path": str(dxf_path), "reconstruct": True})
        self.assertTrue(v_file["ok"])
        self.assertTrue(v_file["is_vector_drawing"])
        self.assertTrue(v_file["has_vector_geometry"])
        self.assertGreaterEqual(v_file["counts"]["views"], 1)
        self.assertGreaterEqual(v_file["counts"]["holes"], 4)
        self.assertTrue(v_file["planner_text"])
        self.assertTrue(v_file["reconstructed"]["can_reconstruct_offline"])

        b64_dxf = base64.b64encode(dxf_path.read_bytes()).decode("ascii")
        _, v_b64 = _call_tool(
            "vector_read_drawing",
            {"content_base64": b64_dxf, "filename": "MCP_E2E_Plate.dxf", "reconstruct": True},
        )
        self.assertTrue(v_b64["ok"])
        self.assertEqual(v_b64["counts"], v_file["counts"])

        # 7. Factory Release Package + Cryptographic Verification
        _, rel = _call_tool(
            "build_factory_release_pack",
            {
                "project_name": f"MCP_Pack_{self.run_tag}",
                "artifact_paths": [str(step_path), str(dxf_path), str(pdf_path)],
                "auto_generate_drawings": False,
                "include_drawing_dxf": False,
            },
        )
        self.assertTrue(rel["ok"])
        self.assertEqual(rel["sw_solver_calls"], 0)
        self.assertTrue(rel["verification"]["ok"])
        zip_p = Path(rel["zip_path"])
        self.assertTrue(zip_p.is_file())
        self.extra_cleanup_paths.append(zip_p.parent)

    def test_03_cots_import_assembly_clash_and_drawing(self) -> None:
        # 1. COTS standard hardware + build 3D STEP
        _, cots = _call_tool(
            "generate_cots_standard_part",
            {"family": "hex_nut", "spec": "M10", "build_step": True, "out_dir": f"{self.run_tag}/cots"},
        )
        self.assertTrue(cots["ok"])
        self.assertEqual(cots["sw_solver_calls"], 0)
        nut_step = Path(cots["build"]["step_path"])
        self.assertTrue(nut_step.is_file())

        # 2. Import external STEP via raw step_text
        step_txt = nut_step.read_text(encoding="utf-8", errors="ignore")
        _, imp = _call_tool(
            "import_external_step",
            {"filename": "imported_m10_nut.step", "step_text": step_txt},
        )
        self.assertTrue(imp["ok"])
        self.assertEqual(imp["sw_solver_calls"], 0)
        imp_path = Path(imp["step_path"])
        self.assertTrue(imp_path.is_file())
        self.extra_cleanup_paths.append(imp_path.parent)

        # 3. Clean assembly + colliding assembly clash check
        block_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "AsmBlock",
            "features": [
                {
                    "id": "B",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "rect", "x": -20, "y": -20, "w": 40, "h": 40},
                    "depth": 10,
                }
            ],
        }
        _, blk = _call_tool("occ_build_part", {"instruction": block_instr, "out_dir": f"{self.run_tag}/asm_parts"})
        blk_step = blk["step_path"]

        _, clean_asm = _call_tool(
            "occ_assemble_and_check_clash",
            {
                "assembly_name": "MCP_Clean_Asm",
                "parts": [
                    {"name": "Lower", "step_path": blk_step, "pos_mm": [0, 0, 0]},
                    {"name": "Upper", "step_path": blk_step, "pos_mm": [0, 0, 10]},
                ],
                "out_dir": f"{self.run_tag}/asm_clean",
            },
        )
        self.assertTrue(clean_asm["ok"])
        self.assertTrue(clean_asm["interference_free"])
        self.assertEqual(clean_asm["clash_overlay_count"], 0)
        self.assertTrue(Path(clean_asm["step_path"]).is_file())

        _, clash_asm = _call_tool(
            "occ_assemble_and_check_clash",
            {
                "assembly_name": "MCP_Clash_Asm",
                "parts": [
                    {"name": "Lower", "step_path": blk_step, "pos_mm": [0, 0, 0]},
                    {"name": "Upper", "step_path": blk_step, "pos_mm": [0, 0, 5]},
                ],
                "out_dir": f"{self.run_tag}/asm_clash",
            },
        )
        self.assertFalse(clash_asm["interference_free"])
        self.assertGreaterEqual(len(clash_asm["interferences"]), 1)
        self.assertGreater(clash_asm["interferences"][0]["volume_mm3"], 100.0)

        # 4. GB Assembly Drawing PDF + DXF
        _, asm_drw = _call_tool(
            "render_gb_drawing",
            {
                "mode": "assembly",
                "part_name": "MCP_Clean_Asm",
                "step_path": clean_asm["step_path"],
                "parts": clean_asm["parts"],
                "export_dxf": True,
                "render_png_preview": False,
                "out_dir": f"{self.run_tag}/asm_drawing",
            },
        )
        self.assertTrue(asm_drw["ok"])
        self.assertEqual(asm_drw["mode"], "assembly")
        self.assertTrue(Path(asm_drw["pdf_path"]).is_file())
        self.assertTrue(Path(asm_drw["dxf_path"]).is_file())

    def test_04_run_fea_c3d10_cantilever_beam(self) -> None:
        beam_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "MCP_Cantilever_Beam",
            "features": [
                {
                    "id": "BEAM",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "rect", "x": 0, "y": -10, "w": 100, "h": 20},
                    "depth": 20,
                }
            ],
        }
        _, built = _call_tool("occ_build_part", {"instruction": beam_instr, "out_dir": f"{self.run_tag}/fea_beam"})
        beam_step = built["step_path"]

        res, fea = _call_tool(
            "run_fea_c3d10",
            {
                "step_path": beam_step,
                "fixed_face": "x_min",
                "load_face": "x_max",
                "load_vector_n": [0, 0, -500],
                "material": "45钢",
                "n_modes": 2,
            },
        )
        self.assertFalse(res.get("isError", False), fea)
        self.assertTrue(fea["ok"])
        self.assertEqual(fea["sw_solver_calls"], 0)
        self.assertEqual(fea["material"]["material_id"], "45_QT")

        r = fea["results"]
        # Analytical Euler-Bernoulli cantilever deflection ~ 0.0595 mm (plus 3D shear/clamping)
        self.assertGreater(r["max_displacement_mm"], 0.04)
        self.assertLess(r["max_displacement_mm"], 0.095)
        self.assertGreater(r["engineering_vm_mpa"], 10.0)
        self.assertLess(r["equilibrium_rel_err"], 1e-4)
        self.assertGreater(fea["safety_factor"], 1.5)
        self.assertTrue(fea["strength_pass"])

        # Modal frequency check: analytical 1st bending mode ~ 1670 Hz
        modal = r["modal_analysis"]
        self.assertIsNotNone(modal)
        self.assertEqual(len(modal["modes"]), 2)
        self.assertGreater(modal["first_natural_freq_hz"], 1100.0)
        self.assertLess(modal["first_natural_freq_hz"], 2300.0)

        # Invalid BC: fixed_face == load_face must return isError=True
        err_res, err_payload = _call_tool(
            "run_fea_c3d10",
            {"step_path": beam_step, "fixed_face": "x_min", "load_face": "x_min"},
        )
        self.assertTrue(err_res.get("isError"))
        self.assertFalse(err_payload["ok"])

    def test_05_security_sandbox_and_live_stdio_framing(self) -> None:
        # 1. Reject path traversal & sensitive files on read tools
        for bad_path in ("../../Windows/System32/drivers/etc/hosts", ".env", "../.env", "settings.bin", "src/core/mcp_cad_engine.py"):
            res, payload = _call_tool("occ_measure_and_accept_step", {"step_path": bad_path})
            self.assertTrue(res.get("isError"), f"Should reject read path: {bad_path}")
            self.assertFalse(payload["ok"])

            res_v, payload_v = _call_tool("vector_read_drawing", {"file_path": bad_path})
            self.assertTrue(res_v.get("isError"), f"Should reject vector path: {bad_path}")
            self.assertFalse(payload_v["ok"])

        # 2. Reject writing outside output/
        for bad_out in ("deliverables", "../src", str(ROOT / "deliverables")):
            res, payload = _call_tool(
                "occ_build_part",
                {"instruction": _plate_instruction("Blocked"), "out_dir": bad_out},
            )
            self.assertTrue(res.get("isError"), f"Should reject write out_dir: {bad_out}")
            self.assertFalse(payload["ok"])

        # 3. Verify --print-config outputs valid portable JSON with zero personal paths
        cfg_proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "tools" / "mcp_server.py"), "--print-config"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        cfg = json.loads(cfg_proc.stdout)
        self.assertIn("ai-modeling-robot", cfg["mcpServers"])
        self.assertNotIn("C:\\Users\\", cfg_proc.stdout)
        self.assertNotIn("C:/Users/", cfg_proc.stdout)

        # 4. Real subprocess stdio framing test: Gmsh/OCC C++ logs MUST NOT leak into stdout!
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(ROOT / "tools" / "mcp_server.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        try:
            assert proc.stdin is not None and proc.stdout is not None
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "occ_build_part",
                        "arguments": {
                            "instruction": _plate_instruction("Stdio_Clean_Plate"),
                            "out_dir": f"{self.run_tag}/stdio_clean",
                        },
                    },
                },
            ]
            for idx, req in enumerate(requests):
                prefix = "\ufeff" if idx == 0 else ""  # Verify Windows PowerShell/.NET UTF-8 BOM tolerance
                proc.stdin.write(prefix + json.dumps(req, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            proc.stdin.close()

            raw_stdout = proc.stdout.read()
            proc.wait(timeout=30)
            lines = [ln for ln in raw_stdout.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 2, f"Expected exactly 2 clean JSON-RPC frames on stdout, got: {raw_stdout!r}")
            frames = [json.loads(ln) for ln in lines]
            self.assertEqual(frames[0]["id"], 1)
            self.assertEqual(frames[1]["id"], 2)
            built = json.loads(frames[1]["result"]["content"][0]["text"])
            self.assertTrue(built["ok"])
            self.assertTrue(Path(built["step_path"]).is_file())
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream and not stream.closed:
                        stream.close()
                except Exception:
                    pass
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
