# -*- coding: utf-8 -*-
"""Comprehensive offline & REST tests for v3.8.0 COTS GB Standard Parts & Factory Release Packager."""

from __future__ import annotations

import json
import os
import shutil
import site
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
_RT = PROJECT_ROOT / "output" / "software_v01_runtime"
if _RT.is_dir():
    site.addsitedir(str(_RT))

from fastapi.testclient import TestClient

from core import compiler, cots_standard_parts as cots, factory_release_pack as frp, schema
import run_web


def _write_demo_step_box(path: Path) -> None:
    """Create a real valid 3D STEP solid (80x50x12 mm block) in memory via Gmsh OpenCASCADE."""
    import gmsh  # type: ignore

    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("v38_demo_box")
        gmsh.model.occ.addBox(0, 0, 0, 80, 50, 12)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()


class TestCotsAndFactoryReleaseV38(unittest.TestCase):
    """Test all 7 GB COTS families, fastener kit matching, 6-folder ZIP release, and REST APIs."""

    def test_01_cots_catalog_and_all_7_families_compile(self):
        cat = cots.get_cots_catalog()
        self.assertEqual(cat["engine_version"], "3.8.0")
        self.assertGreaterEqual(len(cat["families"]), 12)

        cases = [
            ("socket_head_cap_screw", "M8", {"length_mm": 25}),
            ("hex_bolt", "M10", {"length_mm": 35}),
            ("hex_nut", "M10", {}),
            ("flat_washer", "M10", {}),
            ("parallel_key", "8x7", {"length_mm": 36, "key_form": "A"}),
            ("parallel_key", "16x10", {"length_mm": 63, "key_form": "B"}),
            ("parallel_key", "", {"shaft_d_mm": 55.0, "length_mm": 63, "key_form": "A"}),
            ("rolling_bearing", "30211", {}),
            ("rolling_bearing", "6206", {}),
            ("shaft_circlip", "30", {}),
        ]
        for fam, spec, kw in cases:
            part = cots.generate_cots_part(fam, spec, **kw)
            self.assertTrue(part["is_purchased"])
            self.assertGreater(part["unit_mass_kg"], 0.0)
            self.assertTrue(part["sku"])
            norm = schema.validate_instruction(part["instruction_v2"])
            plan = compiler.compile_plan(norm)
            errs = [x for x in plan["issues"] if x["severity"] == "error"]
            self.assertEqual(errs, [], f"{fam}/{spec} failed compile: {errs}")

    def test_02_cots_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            cots.generate_cots_part("unknown_family", "M8")
        with self.assertRaises(ValueError):
            cots.generate_cots_part("socket_head_cap_screw", "M99")
        with self.assertRaises(ValueError):
            cots.generate_cots_part("hex_bolt", "M10", length_mm=5.0)
        with self.assertRaises(ValueError):
            cots.generate_cots_part("parallel_key", "99x99")
        with self.assertRaises(ValueError):
            cots.generate_cots_part("rolling_bearing", "99999")
        with self.assertRaises(ValueError):
            cots.generate_cots_part("shaft_circlip", "999")

    def test_03_fastener_kit_matching(self):
        kit = cots.match_fastener_kit("M8", grip_mm=16.0, bolt_family="socket_head_cap_screw", include_nut=True, washer_count=2, qty_sets=4)
        self.assertEqual(kit["selected_bolt_length_mm"], 30.0)
        self.assertEqual(len(kit["bom_items"]), 3)
        self.assertEqual(kit["bom_items"][0]["qty"], 4)
        self.assertEqual(kit["bom_items"][1]["qty"], 4)
        self.assertEqual(kit["bom_items"][2]["qty"], 8)
        self.assertGreater(kit["total_mass_kg"], 0.08)

        blind = cots.match_fastener_kit("M10", grip_mm=12.0, bolt_family="hex_bolt", include_nut=False, washer_count=1, qty_sets=2)
        self.assertEqual(len(blind["bom_items"]), 2)
        self.assertEqual(blind["selected_bolt_length_mm"], 30.0)

    def test_04_factory_release_pack_full_6_folders_and_ebom(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"AIMR_DATA_DIR": td}):
            root = Path(td)
            run_dir = root / "output" / "demo_bracket" / "runs" / "run_001"
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "MountingPlate.SLDPRT").write_bytes(b"FAKE-SLDPRT-HEADER")
            _write_demo_step_box(run_dir / "MountingPlate.step")
            (run_dir / "MountingPlate_flat.dxf").write_text("0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
            (run_dir / "MountingPlate.pdf").write_bytes(b"%PDF-1.4\n%DEMO\n")
            (run_dir / "build_report.json").write_text(json.dumps({
                "name": "MountingPlate",
                "manufacturing": {
                    "material": {"gb_grade": "45 钢 (GB/T 699)", "input": "45"},
                    "mass_properties": {"mass_kg": 0.3768},
                },
            }), encoding="utf-8")
            (run_dir / "instruction.json").write_text(json.dumps({
                "name": "MountingPlate",
                "manufacturing": {
                    "drawing_no": "AIMR-P01-01",
                    "material": "45",
                    "heat_treatment": "调质 HB230",
                    "surface_finish": "发黑防锈",
                    "general_tolerance": "GB/T 1804-m",
                    "process": "CNC 铣削 + 激光下料",
                },
            }), encoding="utf-8")

            manifest = frp.build_factory_release_package(
                project_name="Demo_Drive_Unit",
                revision="Rev.B",
                scan_dir="demo_bracket",
                cots_items=[{"family": "rolling_bearing", "spec": "6206", "qty": 2}],
                fastener_kits=[{"spec": "M8", "grip_mm": 16.0, "qty_sets": 4}],
                project_root=root,
            )
            self.assertEqual(manifest["readiness_status"], "READY_FOR_MANUFACTURING")
            fc = manifest["folder_counts"]
            self.assertEqual(fc["01_Native_CAD"], 1)
            self.assertEqual(fc["02_Neutral_STEP"], 1)
            self.assertEqual(fc["03_Laser_DXF"], 1)
            self.assertEqual(fc["04_Drawings_PDF"], 1)
            self.assertEqual(manifest["dfm_summary"]["scanned_step_count"], 1)
            self.assertEqual(manifest["dfm_summary"]["sw_solver_calls"], 0)
            self.assertEqual(manifest["bom_summary"]["custom_part_types"], 1)
            self.assertEqual(manifest["bom_summary"]["cots_part_types"], 4)

            zp = Path(manifest["zip_path"])
            self.assertTrue(zp.is_file())
            with zipfile.ZipFile(zp) as zf:
                names = set(zf.namelist())
                self.assertIn("01_Native_CAD/MountingPlate.SLDPRT", names)
                self.assertIn("02_Neutral_STEP/MountingPlate.step", names)
                self.assertIn("03_Laser_DXF/MountingPlate_flat.dxf", names)
                self.assertIn("04_Drawings_PDF/MountingPlate.pdf", names)
                self.assertIn("05_BOM_ERP/EBOM_MBOM_Demo_Drive_Unit.csv", names)
                self.assertIn("05_BOM_ERP/EBOM_MBOM_Demo_Drive_Unit.json", names)
                self.assertIn("06_DFM_Receipt/DFM_AUDIT_SUMMARY.json", names)
                self.assertIn("06_DFM_Receipt/RELEASE_MANIFEST.json", names)
                self.assertIn("06_DFM_Receipt/README_工厂下发说明.txt", names)

                csv_raw = zf.read("05_BOM_ERP/EBOM_MBOM_Demo_Drive_Unit.csv")
                self.assertTrue(csv_raw.startswith(b"\xef\xbb\xbf"), "CSV must include UTF-8 BOM for Chinese Excel")
                csv_text = csv_raw.decode("utf-8-sig")
                self.assertIn("AIMR-P01-01", csv_text)
                self.assertIn("45 钢 (GB/T 699)", csv_text)
                self.assertIn("GB/T 276 6206", csv_text)
                self.assertIn("GB/T 70.1-M8×30-12.9", csv_text)

            # Listing & secure lookup
            pkgs = frp.list_release_packages(project_root=root)
            self.assertEqual(len(pkgs), 1)
            self.assertEqual(pkgs[0]["package_id"], manifest["package_id"])
            self.assertEqual(frp.get_release_package_zip(manifest["package_id"], project_root=root), zp)

    def test_05_release_pack_blocks_path_traversal_and_bad_id(self):
        with self.assertRaises(ValueError):
            frp.resolve_safe_artifact("../../Windows/System32/cmd.exe")
        with self.assertRaises(ValueError):
            frp.resolve_safe_artifact(r"C:\Windows\win.ini")
        with self.assertRaises(ValueError):
            frp.get_release_package_zip("../evil")

    def test_06_release_pack_missing_artifacts_status(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"AIMR_DATA_DIR": td}):
            root = Path(td)
            res = frp.build_factory_release_package(
                project_name="Empty_Custom_Test",
                custom_parts=[{"name": "OnlySpecPart", "material": "Q235", "qty": 1}],
                project_root=root,
            )
            self.assertEqual(res["readiness_status"], "MISSING_ARTIFACTS")
            self.assertTrue(len(res["missing_checklist"]) >= 2)

    def test_07_rest_cots_endpoints(self):
        client = TestClient(run_web.app)

        r_cat = client.get("/api/workbench/cots-catalog")
        self.assertEqual(r_cat.status_code, 200)
        self.assertEqual(r_cat.json()["engine_version"], "3.8.0")

        r_part = client.post("/api/workbench/cots-part", json={
            "family": "socket_head_cap_screw", "spec": "M8", "length_mm": 25,
        })
        self.assertEqual(r_part.status_code, 200)
        self.assertEqual(r_part.json()["sku"], "GB/T 70.1-M8×25-12.9")
        self.assertIn("instruction_v2", r_part.json())

        r_bad = client.post("/api/workbench/cots-part", json={"family": "hex_bolt", "spec": "M99"})
        self.assertEqual(r_bad.status_code, 400)

        r_kit = client.post("/api/workbench/cots-fastener-kit", json={
            "spec": "M10", "grip_mm": 20.0, "qty_sets": 6,
        })
        self.assertEqual(r_kit.status_code, 200)
        self.assertEqual(r_kit.json()["selected_bolt_length_mm"], 40.0)
        self.assertEqual(len(r_kit.json()["bom_items"]), 3)

    def test_08_rest_release_package_lifecycle_and_security(self):
        client = TestClient(run_web.app)
        created_dir: Path | None = None
        try:
            # Reject traversal cleanly
            r_trav = client.post("/api/workbench/release-package", json={
                "project_name": "Bad", "scan_dir": "../../Windows",
            })
            self.assertEqual(r_trav.status_code, 400)

            # Valid pure-COTS release package (zero external artifact assumptions, cleans up right after)
            r_ok = client.post("/api/workbench/release-package", json={
                "project_name": "UnitTest_COTS_Kit",
                "revision": "Rev.A",
                "cots_items": [
                    {"family": "rolling_bearing", "spec": "30211", "qty": 2},
                    {"family": "parallel_key", "spec": "16x10", "length_mm": 63, "qty": 1},
                ],
                "fastener_kits": [{"spec": "M8", "grip_mm": 14.0, "qty_sets": 4}],
            })
            self.assertEqual(r_ok.status_code, 200)
            body = r_ok.json()
            pid = body["package_id"]
            created_dir = Path(body["zip_path"]).parent
            self.assertEqual(body["readiness_status"], "READY_FOR_MANUFACTURING")
            self.assertEqual(body["bom_summary"]["cots_part_types"], 5)

            r_list = client.get("/api/workbench/release-packages")
            self.assertEqual(r_list.status_code, 200)
            self.assertTrue(any(p["package_id"] == pid for p in r_list.json()["packages"]))

            r_dl = client.get(f"/api/workbench/release-packages/{pid}/download")
            self.assertEqual(r_dl.status_code, 200)
            self.assertGreater(len(r_dl.content), 400)
            self.assertTrue(r_dl.content.startswith(b"PK"))

            self.assertEqual(client.get("/api/workbench/release-packages/REL_NOT_EXIST_9999/download").status_code, 404)
            self.assertEqual(client.get("/api/workbench/release-packages/bad!id/download").status_code, 400)
        finally:
            if created_dir and created_dir.is_dir():
                shutil.rmtree(created_dir, ignore_errors=True)

    def test_09_index_html_exposes_v38_cots_and_release_panel(self):
        client = TestClient(run_web.app)
        html = client.get("/").text
        self.assertIn("/workbench-static/release-pack.js", html)
        self.assertIn('id="cotsFamilySelect"', html)
        self.assertIn('id="relBuildZipBtn"', html)


if __name__ == "__main__":
    unittest.main()
