# -*- coding: utf-8 -*-
"""Plugin v1.5.0 Zero-COM Cross-Platform Regression Tests:
  1. `occ_render_step_preview`: Z-buffer 3D multi-view + cutaway section rendering (single & multi-body),
     binary glTF 2.0 (`.glb`) structural validation, and millimeter 3MF (`.3mf`) OPC/XML validation.
  2. `occ_build_and_audit_reconstruction`: Full anti-guess drawing_audit preflight + OpenCASCADE build
     + independent read-only STEP reopen metrology (envelope, cylinder, volume, body_count, surface_count,
     exact 3D B-rep ray_group intervals) + 3D preview PNG, plus negative controls (underconstrained block
     and mismatched hole/ray rejection).
  3. Installer `--upgrade` (preserving existing `AIMR_USER_WORKSPACE` across Antigravity & Codex) and
     `--version` / doctor `plugin_version`, plus ASCII/LF integrity of `install.ps1` & `install.sh`.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from core import mcp_cad_engine as mcp_open  # noqa: E402
import install_agent_plugin as installer  # noqa: E402


def _call_tool(name: str, arguments: dict) -> tuple[dict, bool]:
    res = mcp_open.dispatch_tool(name, arguments, project_root=ROOT)
    is_err = bool(res.get("isError"))
    payload = json.loads(res["content"][0]["text"])
    return payload, is_err


class TestV150PreviewAuditAndUpgrade(unittest.TestCase):
    def test_1_occ_render_step_preview_single_and_multibody_cutaway_glb_3mf(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v150_prev_") as tmp_ws:
            old_ws = os.environ.get("AIMR_USER_WORKSPACE")
            os.environ["AIMR_USER_WORKSPACE"] = tmp_ws
            try:
                # 1a. Build a stepped flanged bushing with central bore + bolt circle
                part_res, is_err = _call_tool(
                    "occ_build_part",
                    {
                        "out_dir": tmp_ws,
                        "instruction": {
                            "version": "2.0",
                            "name": "FlangedBushingV150",
                            "unit": "mm",
                            "features": [
                                {"id": "flange", "op": "extrude", "plane": "front", "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 36.0}, "depth": 10.0},
                                {"id": "boss", "op": "extrude", "on": "flange.top", "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 20.0}, "depth": 22.0},
                                {"id": "bore", "op": "hole", "on": "boss.top", "positions": [[0.0, 0.0]], "diameter": 16.0, "through": True},
                                {"id": "bolts", "op": "hole", "on": "flange.top", "positions": [[27.0, 0.0], [-27.0, 0.0], [0.0, 27.0], [0.0, -27.0]], "diameter": 6.5, "through": True},
                            ],
                        },
                    },
                )
                self.assertFalse(is_err, part_res)
                step_path = part_res["step_path"]

                prev, p_err = _call_tool(
                    "occ_render_step_preview",
                    {
                        "step_path": step_path,
                        "out_dir": tmp_ws,
                        "output_name": "bushing_studio",
                        "section_plane": "y",
                        "section_offset_mm": 0.0,
                        "views": ["iso", "section_iso", "front", "top"],
                        "export_glb": True,
                        "export_3mf": True,
                        "title": "Flanged Bushing v1.5.0 Test",
                    },
                )
                self.assertFalse(p_err, prev)
                self.assertTrue(prev["ok"])
                self.assertEqual(prev["sw_solver_calls"], 0)
                self.assertEqual(prev["body_count"], 1)
                self.assertEqual(prev["views"], ["iso", "section_iso", "front", "top"])
                self.assertEqual(prev["section"]["axis"], "y")

                # Verify PNG image integrity and non-blank content
                png_p = Path(prev["preview_png"])
                self.assertTrue(png_p.is_file())
                with Image.open(png_p) as im:
                    self.assertGreater(im.width, 1000)
                    self.assertGreater(im.height, 800)
                    extrema = im.convert("RGB").getextrema()
                    self.assertTrue(any(hi - lo > 40 for lo, hi in extrema), "Rendered PNG looks blank")

                # Verify binary glTF 2.0 (.glb) header & JSON structure
                glb_p = Path(prev["glb_path"])
                self.assertTrue(glb_p.is_file())
                raw_glb = glb_p.read_bytes()
                magic, gltf_ver, total_len = struct.unpack_from("<4sII", raw_glb, 0)
                self.assertEqual(magic, b"glTF")
                self.assertEqual(gltf_ver, 2)
                self.assertEqual(total_len, len(raw_glb))
                c0_len, c0_type = struct.unpack_from("<II", raw_glb, 12)
                self.assertEqual(c0_type, 0x4E4F534A)
                gltf_doc = json.loads(raw_glb[20:20 + c0_len].decode("utf-8"))
                self.assertEqual(gltf_doc["asset"]["version"], "2.0")
                self.assertEqual(len(gltf_doc["meshes"]), 1)
                self.assertEqual(gltf_doc["nodes"][-1]["scale"], [0.001, 0.001, 0.001])

                # Verify 3MF OPC ZIP & valid millimeter XML mesh
                mf_p = Path(prev["threemf_path"])
                self.assertTrue(mf_p.is_file())
                with zipfile.ZipFile(mf_p, "r") as zf:
                    names = set(zf.namelist())
                    self.assertIn("[Content_Types].xml", names)
                    self.assertIn("_rels/.rels", names)
                    self.assertIn("3D/3dmodel.model", names)
                    root_xml = ET.fromstring(zf.read("3D/3dmodel.model"))
                    self.assertEqual(root_xml.attrib.get("unit"), "millimeter")
                    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
                    verts = root_xml.findall(".//m:vertex", ns)
                    tris = root_xml.findall(".//m:triangle", ns)
                    self.assertGreater(len(verts), 20)
                    self.assertGreater(len(tris), 40)

                # 1b. Multi-body assembly cutaway preview (2 bodies with alternating hatch)
                pin_res, _ = _call_tool(
                    "occ_build_part",
                    {
                        "out_dir": tmp_ws,
                        "instruction": {
                            "version": "2.0",
                            "name": "MatingPinV150",
                            "unit": "mm",
                            "features": [
                                {"id": "shaft", "op": "extrude", "plane": "front", "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 7.8}, "depth": 40.0},
                            ],
                        },
                    },
                )
                asm_res, a_err = _call_tool(
                    "occ_assemble_and_check_clash",
                    {
                        "assembly_name": "BushingPinAsmV150",
                        "out_dir": str(Path(tmp_ws) / "asm"),
                        "parts": [
                            {"id": "bushing", "name": "FlangedBushing", "step_path": step_path, "pos_mm": [0.0, 0.0, 0.0]},
                            {"id": "pin", "name": "MatingPin", "step_path": pin_res["step_path"], "pos_mm": [0.0, 0.0, -4.0]},
                        ],
                    },
                )
                self.assertFalse(a_err, asm_res)
                asm_prev, ap_err = _call_tool(
                    "occ_render_step_preview",
                    {
                        "step_path": asm_res["step_path"],
                        "out_dir": str(Path(tmp_ws) / "asm"),
                        "section_plane": "y",
                        "section_offset_mm": 0.0,
                        "views": ["iso", "section_iso", "section_front"],
                        "part_names": ["FlangedBushing", "MatingPin"],
                        "export_glb": True,
                    },
                )
                self.assertFalse(ap_err, asm_prev)
                self.assertEqual(asm_prev["body_count"], 2)
                self.assertTrue(Path(asm_prev["preview_png"]).is_file())
            finally:
                if old_ws is None:
                    os.environ.pop("AIMR_USER_WORKSPACE", None)
                else:
                    os.environ["AIMR_USER_WORKSPACE"] = old_ws

    def test_2_occ_build_and_audit_reconstruction_pass_block_and_ray_fail(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v150_audit_") as tmp_ws:
            old_ws = os.environ.get("AIMR_USER_WORKSPACE")
            os.environ["AIMR_USER_WORKSPACE"] = tmp_ws
            try:
                # Create a dummy source drawing inside authorized workspace and hash it
                ws_dir = Path(tmp_ws)
                drawing_p = ws_dir / "bracket_drawing.png"
                Image.new("RGB", (64, 48), "white").save(drawing_p)
                drawing_sha = hashlib.sha256(drawing_p.read_bytes()).hexdigest()
                sources = [{"id": "S1", "path": "@workspace/bracket_drawing.png", "sha256": drawing_sha}]

                # Plate 80 x 40 x 12 mm centered at X in [0, 80], Y in [0, 40], Z in [0, 12],
                # with 2 through holes Ø10 at (20, 20) and (60, 20) (margin=20, pitch=40 => overall_x=80)
                exact_vol = 80.0 * 40.0 * 12.0 - 2.0 * math.pi * (5.0**2) * 12.0
                audit_doc = {
                    "version": 1,
                    "id": "plate_audit_v150",
                    "scope": "complete_part",
                    "sources": sources,
                    "views": [{"id": "FRONT", "label": "Front + Top", "reviewed": True}],
                    "dimensions": [
                        {"id": "margin_x", "kind": "given", "value_mm": 20.0, "unit": "mm", "view": "FRONT", "evidence": "20 from edge"},
                        {"id": "hole_pitch", "kind": "given", "value_mm": 40.0, "unit": "mm", "view": "FRONT", "evidence": "40 pitch"},
                        {"id": "overall_x", "kind": "unknown", "unit": "mm", "view": "FRONT", "evidence": "derived total width"},
                        {"id": "overall_y", "kind": "given", "value_mm": 40.0, "unit": "mm", "view": "FRONT", "evidence": "40 height"},
                        {"id": "plate_t", "kind": "given", "value_mm": 12.0, "unit": "mm", "view": "FRONT", "evidence": "12 thickness"},
                        {"id": "hole_d", "kind": "given", "value_mm": 10.0, "unit": "mm", "view": "FRONT", "evidence": "2x dia 10"},
                    ],
                    "equations": [
                        {
                            "id": "eq_width",
                            "coefficients": {"overall_x": 1, "margin_x": -2, "hole_pitch": -1},
                            "constant_mm": 0,
                            "view": "FRONT",
                            "evidence": "symmetric margins + hole pitch",
                        }
                    ],
                    "requirements": [
                        {
                            "id": "REQ_PLATE",
                            "view": "FRONT",
                            "evidence": "base plate envelope + volume + single solid",
                            "dimensions": ["overall_x", "overall_y", "plate_t"],
                            "feature_ids": ["BASE"],
                            "check_ids": ["ENV_X", "ENV_Y", "ENV_Z", "BODIES", "VOL"],
                            "check_bindings": [
                                {"check_id": "ENV_X", "field": ["value_mm"], "expression": "overall_x"},
                                {"check_id": "ENV_Y", "field": ["value_mm"], "expression": "overall_y"},
                                {"check_id": "ENV_Z", "field": ["value_mm"], "expression": "plate_t"},
                            ],
                        },
                        {
                            "id": "REQ_HOLES",
                            "view": "FRONT",
                            "evidence": "2x dia 10 through holes verified by cylinder + B-rep ray section",
                            "dimensions": ["hole_d", "margin_x", "hole_pitch"],
                            "feature_ids": ["HOLES"],
                            "check_ids": ["CYL_L", "CYL_R", "RAY_HOLES"],
                            "check_bindings": [
                                {"check_id": "CYL_L", "field": ["radius_mm"], "expression": "hole_d / 2"},
                                {"check_id": "CYL_R", "field": ["radius_mm"], "expression": "hole_d / 2"},
                            ],
                        },
                    ],
                }
                instruction = {
                    "version": "2.0",
                    "name": "AuditedPlateV150",
                    "unit": "mm",
                    "features": [
                        {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": 80.0, "h": 40.0}, "depth": 12.0},
                        {"id": "HOLES", "op": "hole", "on": "BASE.top", "positions": [[20.0, 20.0], [60.0, 20.0]], "diameter": 10.0, "through": True},
                    ],
                }
                requirements = {
                    "id": "plate_req_v150",
                    "version": 1,
                    "part": "AuditedPlateV150",
                    "revision": "A",
                    "sources": sources,
                    "checks": [
                        {"id": "ENV_X", "label": "Overall X", "source_view": "FRONT", "critical": True, "metric": "envelope", "axis": "x", "value_mm": 80.0, "tolerance_mm": 0.05},
                        {"id": "ENV_Y", "label": "Overall Y", "source_view": "FRONT", "critical": True, "metric": "envelope", "axis": "y", "value_mm": 40.0, "tolerance_mm": 0.05},
                        {"id": "ENV_Z", "label": "Thickness Z", "source_view": "FRONT", "critical": True, "metric": "envelope", "axis": "z", "value_mm": 12.0, "tolerance_mm": 0.05},
                        {"id": "BODIES", "label": "Single Body", "source_view": "FRONT", "critical": True, "metric": "body_count", "count": 1},
                        {"id": "VOL", "label": "Exact Volume", "source_view": "FRONT", "critical": True, "metric": "volume", "value_mm3": round(exact_vol, 3), "tolerance_mm3": 5.0},
                        {"id": "CYL_L", "label": "Left Hole Ø10", "source_view": "FRONT", "critical": True, "metric": "cylinder", "axis": [0, 0, 1], "center_mm": [20.0, 20.0, 6.0], "radius_mm": 5.0, "tolerance_mm": 0.05},
                        {"id": "CYL_R", "label": "Right Hole Ø10", "source_view": "FRONT", "critical": True, "metric": "cylinder", "axis": [0, 0, 1], "center_mm": [60.0, 20.0, 6.0], "radius_mm": 5.0, "tolerance_mm": 0.05},
                        {
                            "id": "RAY_HOLES",
                            "label": "X-ray through both holes at Y=20, Z=6",
                            "source_view": "FRONT",
                            "critical": True,
                            "metric": "ray_group",
                            "tolerance_mm": 0.05,
                            "probes": [
                                {
                                    "origin_mm": [-20.0, 20.0, 6.0],
                                    "direction": [1.0, 0.0, 0.0],
                                    # Solid intervals from X=-20: [0..15] -> [20..35], [25..55] -> [45..75], [65..80] -> [85..100]
                                    "expected_material_mm": [[20.0, 35.0], [45.0, 75.0], [85.0, 100.0]],
                                }
                            ],
                        },
                    ],
                }

                # 2a. Positive control: full closure + independent B-rep + ray verification PASS!
                res_ok, is_err = _call_tool(
                    "occ_build_and_audit_reconstruction",
                    {
                        "drawing_audit": audit_doc,
                        "instruction": instruction,
                        "requirements": requirements,
                        "out_dir": str(ws_dir / "pass_run"),
                        "render_preview": True,
                        "section_plane": "y",
                        "section_offset_mm": 20.0,
                    },
                )
                self.assertFalse(is_err, res_ok)
                self.assertTrue(res_ok["ok"], res_ok)
                self.assertEqual(res_ok["status"], "passed")
                self.assertTrue(res_ok["geometry_verified"])
                self.assertEqual(res_ok["critical_checks_passed"], 8)
                self.assertEqual(res_ok["critical_checks_total"], 8)
                self.assertEqual(res_ok["sw_solver_calls"], 0)
                self.assertTrue(Path(res_ok["step_path"]).is_file())
                self.assertTrue(Path(res_ok["preview_png"]).is_file())

                # 2b. Negative control: remove width equation -> MUST block BEFORE building CAD!
                bad_audit = json.loads(json.dumps(audit_doc))
                bad_audit["equations"] = []
                res_blk, blk_err = _call_tool(
                    "occ_build_and_audit_reconstruction",
                    {
                        "drawing_audit": bad_audit,
                        "instruction": instruction,
                        "requirements": requirements,
                        "out_dir": str(ws_dir / "blocked_run"),
                        "render_preview": False,
                    },
                )
                self.assertFalse(blk_err)
                self.assertFalse(res_blk["ok"])
                self.assertEqual(res_blk["status"], "blocked_preflight")
                self.assertFalse(res_blk["geometry_verified"])
                self.assertFalse(list((ws_dir / "blocked_run").glob("*.step")))

                # 2c. Negative control: wrong hole diameter in built instruction (Ø14 instead of Ø10) -> ray + cylinder FAIL!
                bad_instr = json.loads(json.dumps(instruction))
                bad_instr["features"][1]["diameter"] = 14.0
                res_fail, fail_err = _call_tool(
                    "occ_build_and_audit_reconstruction",
                    {
                        "drawing_audit": audit_doc,
                        "instruction": bad_instr,
                        "requirements": requirements,
                        "out_dir": str(ws_dir / "mismatch_run"),
                        "render_preview": False,
                    },
                )
                self.assertFalse(fail_err)
                self.assertFalse(res_fail["ok"])
                self.assertEqual(res_fail["status"], "needs_review")
                self.assertFalse(res_fail["geometry_verified"])
                by_id = {c["id"]: c["status"] for c in res_fail["drawing_requirements"]["checks"]}
                self.assertEqual(by_id["CYL_L"], "failed")
                self.assertEqual(by_id["RAY_HOLES"], "failed")
                self.assertEqual(by_id["VOL"], "failed")
            finally:
                if old_ws is None:
                    os.environ.pop("AIMR_USER_WORKSPACE", None)
                else:
                    os.environ["AIMR_USER_WORKSPACE"] = old_ws

    def test_3_installer_upgrade_preserves_workspace_and_version_flag(self):
        expected_ver = json.loads((ROOT / "plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
        self.assertEqual(installer.get_plugin_version(), expected_ver)

        # CLI --version & --check --json expose plugin_version
        p_ver = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ROOT / "tools" / "install_agent_plugin.py"), "--version", "--json"],
            capture_output=True, text=True, encoding="utf-8", check=True, timeout=20,
        )
        self.assertEqual(json.loads(p_ver.stdout)["version"], expected_ver)

        p_chk = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ROOT / "tools" / "install_agent_plugin.py"), "--check", "--json"],
            capture_output=True, text=True, encoding="utf-8", check=True, timeout=20,
        )
        self.assertEqual(json.loads(p_chk.stdout)["plugin_version"], expected_ver)

        with tempfile.TemporaryDirectory(prefix="aimr_v150_upg_") as td:
            base = Path(td)
            ws = (base / "custom_cad_ws").resolve()
            ws.mkdir()

            # 3a. Antigravity: initial install with workspace -> upgrade WITHOUT --workspace-dir preserves ws!
            agy_dir = base / "agy_plugin"
            subprocess.run(
                [
                    sys.executable, "-B", "-X", "utf8", str(ROOT / "tools" / "install_agent_plugin.py"),
                    "--target", "antigravity", "--profile", "full",
                    "--workspace-dir", str(ws), "--dest", str(agy_dir),
                ],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=20,
            )
            upg_out = subprocess.run(
                [
                    sys.executable, "-B", "-X", "utf8", str(ROOT / "tools" / "install_agent_plugin.py"),
                    "--target", "antigravity", "--profile", "full",
                    "--upgrade", "--dest", str(agy_dir),
                ],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=20,
            )
            upg_json = json.loads(upg_out.stdout)
            self.assertTrue(upg_json["upgraded"])
            self.assertEqual(upg_json["preserved_workspace_dir"], str(ws))
            mcp_after = json.loads((agy_dir / "mcp_config.json").read_text(encoding="utf-8"))
            self.assertEqual(mcp_after["mcpServers"]["aimr-cad-plugin"]["env"]["AIMR_USER_WORKSPACE"], str(ws))

            # 3b. Codex: initial install with workspace -> upgrade WITHOUT --workspace-dir preserves ws in config.toml!
            codex_skills = base / "codex_skills"
            codex_cfg = base / "codex_config.toml"
            subprocess.run(
                [
                    sys.executable, "-B", "-X", "utf8", str(ROOT / "tools" / "install_agent_plugin.py"),
                    "--target", "codex", "--profile", "full",
                    "--workspace-dir", str(ws), "--dest", str(codex_skills),
                    "--write-codex-config", "--codex-config", str(codex_cfg),
                ],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=20,
            )
            upg_codex = subprocess.run(
                [
                    sys.executable, "-B", "-X", "utf8", str(ROOT / "tools" / "install_agent_plugin.py"),
                    "--target", "codex", "--profile", "full",
                    "--upgrade", "--dest", str(codex_skills),
                    "--write-codex-config", "--codex-config", str(codex_cfg),
                ],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=20,
            )
            upg_cjson = json.loads(upg_codex.stdout)
            self.assertEqual(upg_cjson["preserved_workspace_dir"], str(ws))

        # 3c. Verify bootstrap scripts expose --upgrade / -Upgrade while staying strictly ASCII (and LF for .sh)
        ps1_bytes = (ROOT / "install.ps1").read_bytes()
        sh_bytes = (ROOT / "install.sh").read_bytes()
        ps1_bytes.decode("ascii")
        sh_bytes.decode("ascii")
        self.assertNotIn(b"\r\n", sh_bytes)
        self.assertIn(b"[switch]$Upgrade", ps1_bytes)
        self.assertIn(b"AIMR_UPGRADE", ps1_bytes)
        self.assertIn(b"--upgrade", sh_bytes)
        self.assertIn(b"AIMR_UPGRADE", sh_bytes)


if __name__ == "__main__":
    unittest.main()
