# -*- coding: utf-8 -*-
"""v4.6.0 P0 Engineering Upgrades Comprehensive Verification Suite (Zero COM / Zero Cloud Quota).

Covers:
  1. External .STEP/.STP drag-and-drop/upload importer (`step_importer.py` + `/api/workbench/import-step`),
     strict ISO-10303-21 & security guards, and direct offline DFM + A3 Drawing chaining.
  2. Local free LLM discovery (`model_adapters.discover_local_llm_models` for Ollama /api/tags &
     LM Studio /v1/models, `lmstudio` provider, loopback-only SSRF guard, `/api/workbench/ai-local-models`).
  3. Authentic OpenCASCADE A-A cross-section slicing (`extract_step_section_a_a`) with mathematical
     area verification & zero-bleed clipped 45-deg GB hatching + layered AutoCAD DXF R12 exporter
     (`dxf_drawing.py`) & zero-overlap A3 PDF layout.
  4. Multi-part GB A3 Assembly Drawing (`render_assembly_drawing_pdf` + `/api/workbench/assembly-drawing`)
     with numbered balloon callouts, GB/T 10609.2 BOM table, editable CAD DXF, and 6-folder factory
     release package integration + ZIP verification.
"""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

import run_web
from fastapi.testclient import TestClient

from core import factory_release_pack, model_adapters, occ_assembly, occ_builder, step_importer
from drawing import dxf_drawing, production_drawing


class _FakeHttpResp:
    def __init__(self, payload: dict):
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeLocalOpener:
    def __init__(self, routes: dict[str, dict | Exception]):
        self.routes = routes
        self.requested_urls: list[str] = []

    def open(self, req, timeout=1.5):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        self.requested_urls.append(url)
        val = self.routes.get(url)
        if isinstance(val, Exception):
            raise val
        if val is None:
            raise ConnectionRefusedError(f"refused: {url}")
        return _FakeHttpResp(val)


def _build_section_test_block(work_root: Path) -> Path:
    """Build 100x60x20 mm block with Ø10 through + Ø18x6 counterbore at (30,30) & Ø12 depth 12 blind hole at (70,30)."""
    instr = {
        "version": "2.0",
        "name": "P0_Section_Test_Block",
        "unit": "mm",
        "features": [
            {
                "id": "F1",
                "op": "extrude",
                "plane": "front",
                "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60},
                "depth": 20,
            },
            {
                "id": "H1",
                "op": "hole",
                "on": "F1.top",
                "type": "counterbore",
                "diameter": 10,
                "cb_diameter": 18,
                "cb_depth": 6,
                "through": True,
                "positions": [[30, 30]],
            },
            {
                "id": "H2",
                "op": "hole",
                "on": "F1.top",
                "type": "simple",
                "diameter": 12,
                "depth": 12,
                "through": False,
                "positions": [[70, 30]],
            },
        ],
    }
    res = occ_builder.build_part_occ(instr, project_root=work_root)
    return Path(res["step"])


class TestV46P0Upgrades(unittest.TestCase):
    def test_1_local_llm_discovery_ollama_lmstudio_and_ssrf_guard(self):
        # 1. Provider catalog includes zero-key lmstudio alongside ollama
        cat = model_adapters.get_provider_catalog_public()
        by_id = {p["id"]: p for p in cat}
        self.assertIn("lmstudio", by_id)
        self.assertFalse(by_id["lmstudio"]["requires_api_key"])
        self.assertTrue(by_id["lmstudio"]["allows_custom_base_url"])
        self.assertFalse(model_adapters.provider_requires_key("lmstudio"))

        # Validate credentials without API key works for lmstudio, while remote host is rejected
        tok, ep = model_adapters.validate_provider_credentials("lmstudio", "qwen2.5-vl-7b-instruct", None)
        self.assertTrue(tok)
        self.assertEqual(ep, "http://127.0.0.1:1234/v1/chat/completions")
        with self.assertRaises(ValueError):
            model_adapters.normalize_and_validate_base_url("lmstudio", "http://192.168.1.99:1234/v1")

        # 2. Discovery merges Ollama (/api/tags) + LM Studio (/v1/models) and prefers vision model
        opener = _FakeLocalOpener({
            "http://127.0.0.1:11434/api/tags": {
                "models": [
                    {"name": "qwen2.5-coder:14b", "size": 9 * (1024 ** 3), "details": {"parameter_size": "14B", "family": "qwen2"}},
                    {"name": "qwen2.5vl:7b", "size": 6 * (1024 ** 3), "details": {"parameter_size": "7B", "family": "qwen2vl"}},
                ]
            },
            "http://127.0.0.1:1234/v1/models": {
                "data": [
                    {"id": "deepseek-r1-distill-qwen-7b"},
                ]
            },
        })
        found = model_adapters.discover_local_llm_models(opener=opener)
        self.assertTrue(found["ok"])
        self.assertEqual(found["found_count"], 3)
        self.assertEqual(found["recommended"]["provider"], "ollama")
        self.assertEqual(found["recommended"]["id"], "qwen2.5vl:7b")
        self.assertTrue(found["recommended"]["vision"])

        # 3. Discovery degrades cleanly when nothing is running
        empty = model_adapters.discover_local_llm_models(opener=_FakeLocalOpener({}))
        self.assertTrue(empty["ok"])
        self.assertEqual(empty["found_count"], 0)
        self.assertIsNone(empty["recommended"])
        self.assertIn("本地解析", empty["offline_guidance"])

        # 4. SSRF guard rejects non-loopback discovery URLs
        with self.assertRaises(ValueError):
            model_adapters.discover_local_llm_models(ollama_base_url="http://169.254.169.254:11434", opener=opener)
        with self.assertRaises(ValueError):
            model_adapters.discover_local_llm_models(lmstudio_base_url="https://evil.example.com", opener=opener)

        # 5. FastAPI endpoint GET /api/workbench/ai-local-models works with loopback header
        client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 5061))
        with patch.object(model_adapters, "discover_local_llm_models", return_value=found):
            resp = client.get("/api/workbench/ai-local-models", headers={"X-AIMR-AI-Settings": "1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["found_count"], 3)

    def test_2_external_step_importer_security_and_offline_pipeline(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v46_imp_") as td:
            td_p = Path(td)
            src_step = _build_section_test_block(td_p)
            raw_bytes = src_step.read_bytes()

            # Security & validation negative cases
            for bad_name, bad_data in (
                ("evil.exe", raw_bytes),
                ("empty.step", b""),
                ("spoof.step", b"not a valid step payload"),
                ("truncated.step", raw_bytes[:200]),
            ):
                with self.assertRaises(ValueError):
                    step_importer.import_external_step_bytes(bad_name, bad_data, project_root=td_p)

            # Valid import via module + path traversal sanitization
            rec = step_importer.import_external_step_bytes("../../Customer_Valve_Block.stp", raw_bytes, project_root=td_p)
            self.assertEqual(rec["sw_solver_calls"], 0)
            self.assertEqual(rec["part_name"], "Customer_Valve_Block")
            self.assertTrue(rec["step_rel_path"].startswith("output/imported_steps/IMP_"))
            self.assertGreater(rec["mesh"]["triangle_count"], 0)
            self.assertEqual(rec["geometry_summary"]["body_count"], 1)
            self.assertGreaterEqual(rec["geometry_summary"]["hole_count"], 2)
            self.assertEqual(step_importer.get_imported_step_path(rec["import_id"], project_root=td_p), Path(rec["step_path"]))

            # End-to-end FastAPI binary + JSON base64 upload + download + downstream DFM & A3 drawing
            with patch.object(run_web, "PROJECT_ROOT", td_p):
                client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 5062))
                r_bin = client.post(
                    "/api/workbench/import-step?filename=CustomerBlock.step",
                    content=raw_bytes,
                    headers={"Content-Type": "application/octet-stream"},
                )
                self.assertEqual(r_bin.status_code, 200, r_bin.text)
                b_json = r_bin.json()
                self.assertTrue(b_json["step_rel_path"].startswith("output/imported_steps/IMP_"))

                r_dl = client.get(b_json["download_url"])
                self.assertEqual(r_dl.status_code, 200)
                self.assertTrue(r_dl.content.lstrip().startswith(b"ISO-10303-21;"))

                r_b64 = client.post(
                    "/api/workbench/import-step",
                    json={"filename": "BlockB64.stp", "content_base64": base64.b64encode(raw_bytes).decode("ascii")},
                )
                self.assertEqual(r_b64.status_code, 200, r_b64.text)

                # Chain directly into offline B-rep DFM audit
                r_dfm = client.post("/api/workbench/dfm-audit", json={"step_path": b_json["step_rel_path"], "process": "cnc_machining"})
                self.assertEqual(r_dfm.status_code, 200, r_dfm.text)
                self.assertIn("score", r_dfm.json())

                # Chain directly into A3 PDF + A-A section + layered CAD DXF
                r_drw = client.post(
                    "/api/workbench/production-drawing",
                    json={
                        "part_name": "CustomerBlock",
                        "drawing_no": "CUST-01",
                        "step_path": b_json["step_rel_path"],
                        "include_section_view": True,
                        "export_dxf": True,
                    },
                )
                self.assertEqual(r_drw.status_code, 200, r_drw.text)
                dj = r_drw.json()
                self.assertTrue(dj["section_view"]["enabled"])
                self.assertTrue(dj["dxf_verification"]["ok"])
                r_dxf_dl = client.get(dj["dxf_download_url"])
                self.assertEqual(r_dxf_dl.status_code, 200)
                self.assertIn(b"SECTION_HATCH", r_dxf_dl.content)

    def test_3_real_occ_section_a_a_exact_area_zero_bleed_hatch_and_dxf(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v46_sec_") as td:
            td_p = Path(td)
            stp = _build_section_test_block(td_p)

            # Theoretical solid area at Y=30:
            # 100*20 (2000) - through Ø10*14 (140) - CB Ø18*6 (108) - blind Ø12*12 (144) = 1608.0 mm^2
            sec = production_drawing.extract_step_section_a_a(stp, section_plane="xz", offset_mm=30.0)
            self.assertTrue(sec["enabled"])
            self.assertAlmostEqual(sec["section_area_mm2"], 1608.0, delta=0.5)
            self.assertEqual(sec["face_count"], 2)
            self.assertGreater(sec["hatch_count"], 20)

            # Mathematical proof: ZERO hatch segment midpoints bleed into air voids!
            for u1, v1, u2, v2 in sec["hatch_segments"]:
                um, vm = 0.5 * (u1 + u2), 0.5 * (v1 + v2)
                in_through = (25.2 < um < 34.8) and (0.2 < vm < 13.8)
                in_cb = (21.2 < um < 38.8) and (14.2 < vm < 19.8)
                in_blind = (64.2 < um < 75.8) and (8.2 < vm < 19.8)
                self.assertFalse(in_through or in_cb or in_blind, f"Hatch bled into void at ({um:.2f}, {vm:.2f})")

            # Full A3 PDF + layered DXF generation keeps overlap_count == 0
            rec = production_drawing.render_production_drawing_pdf(
                part_name="Section_Test_Block",
                drawing_no="SEC-A3-01",
                step_path=stp,
                material="45 钢",
                material_source="user_explicit",
                supply_condition="正火态",
                supply_condition_source="user_explicit",
                heat_treatment="调质 220-250HBW",
                heat_treatment_source="user_explicit",
                surface_finish="发黑",
                surface_finish_source="user_explicit",
                general_tolerance="GB/T 1804-m",
                general_tolerance_source="user_explicit",
                confirmed_by="QA_V46",
                include_section_view=True,
                export_dxf=True,
                render_png_preview=False,
                project_root=td_p,
            )
            self.assertEqual(rec["sw_solver_calls"], 0)
            self.assertEqual(rec["layout"]["overlap_count"], 0)
            self.assertTrue(rec["section_view"]["enabled"])
            self.assertGreater(rec["section_view"]["hatch_count"], 20)
            self.assertTrue(Path(rec["pdf_path"]).read_bytes().startswith(b"%PDF-"))

            dxf_p = Path(rec["dxf_path"])
            self.assertTrue(dxf_p.is_file())
            ver = dxf_drawing.verify_dxf_drawing(dxf_p)
            self.assertTrue(ver["ok"], ver)
            self.assertEqual(ver["non_finite_coords"], 0)
            for lyr in ("BORDER", "OUTLINE", "CENTER", "SECTION_CUT", "SECTION_HATCH", "DIM", "GDT", "TEXT"):
                self.assertIn(lyr, ver["declared_layers"])
                self.assertGreater(ver["layer_entity_counts"].get(lyr, 0), 0, f"Empty DXF layer: {lyr}")

    def test_4_assembly_drawing_pdf_dxf_and_release_package_integration(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v46_asm_") as td:
            td_p = Path(td)
            asm = occ_assembly.build_demo_assembly("shaft_bearing_flange", project_root=td_p, check_interference=True)
            asm_id = asm["assembly_id"]

            # 1. Direct API assembly drawing generation (PDF + editable layered DXF + balloons + BOM)
            with patch.object(run_web, "PROJECT_ROOT", td_p):
                client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 5063))
                resp = client.post(
                    "/api/workbench/assembly-drawing",
                    json={"assembly_id": asm_id, "assembly_name": asm["assembly_name"], "export_dxf": True},
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                ad = resp.json()
                self.assertEqual(ad["drawing_kind"], "assembly")
                self.assertEqual(ad["sw_solver_calls"], 0)
                self.assertGreaterEqual(ad["bom_row_count"], 3)
                self.assertEqual(ad["balloon_count"], ad["bom_row_count"])
                self.assertTrue(ad["dxf_verification"]["ok"])

                r_pdf = client.get(ad["download_url"])
                self.assertEqual(r_pdf.status_code, 200)
                self.assertTrue(r_pdf.content.startswith(b"%PDF-"))
                r_dxf = client.get(ad["dxf_download_url"])
                self.assertEqual(r_dxf.status_code, 200)
                self.assertIn(b"ASSEMBLY BOM", r_dxf.content)

            # 2. Factory 6-folder release package with DXF + Assembly Drawing enabled passes ZIP integrity audit
            stp = _build_section_test_block(td_p)
            rel = factory_release_pack.build_factory_release_package(
                project_name="V46_Assembly_Release",
                custom_parts=[{
                    "drawing_no": "V46-P01",
                    "name": "P0_Section_Test_Block",
                    "material": "45 钢",
                    "material_source": "user_explicit",
                    "supply_condition": "正火态",
                    "supply_condition_source": "user_explicit",
                    "heat_treatment": "调质",
                    "heat_treatment_source": "user_explicit",
                    "surface_finish": "发黑",
                    "surface_finish_source": "user_explicit",
                    "general_tolerance": "GB/T 1804-m",
                    "general_tolerance_source": "user_explicit",
                    "confirmed_by": "QA_V46",
                    "step_path": str(stp),
                }],
                cots_items=[{"family": "socket_head_cap_screw", "spec": "M8", "length_mm": 25, "qty": 4}],
                auto_generate_drawings=True,
                include_drawing_dxf=True,
                include_assembly_drawing=True,
                project_root=td_p,
            )
            self.assertTrue(rel["zip_integrity_verified"], rel.get("verification"))
            with zipfile.ZipFile(rel["zip_path"], "r") as zf:
                drw_files = sorted(n for n in zf.namelist() if n.startswith("04_Drawings_PDF/"))
            # Part PDF + Part DXF + Assembly PDF + Assembly DXF = 4 drawing files
            self.assertEqual(len(drw_files), 4, drw_files)
            self.assertTrue(any(n.endswith("_ASM.pdf") for n in drw_files))
            self.assertTrue(any(n.endswith("_ASM.dxf") for n in drw_files))


if __name__ == "__main__":
    unittest.main()
