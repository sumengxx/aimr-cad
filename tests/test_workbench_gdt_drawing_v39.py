# -*- coding: utf-8 -*-
"""Comprehensive offline & REST tests for v3.9.0 Shop-Floor Production Drawing & GD&T Engine."""

from __future__ import annotations

import json
import shutil
import site
import sys
import tempfile
import unittest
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

from core import factory_release_pack as frp
from drawing import gdt_engine as gdt, production_drawing as prod_drw
import run_web


def _write_demo_step(path: Path) -> None:
    import gmsh  # type: ignore

    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("v39_step_test")
        gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 50, 27.5)
        gmsh.model.occ.addCylinder(0, 0, 50, 0, 0, 70, 34.0)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()


class TestGdtAndProductionDrawingV39(unittest.TestCase):
    """Verify GB/T 1800.2 fits, 3-2-1 GD&T specs, anti-overlap A3 vector PDF, and 6-folder closure."""

    def test_01_gb1800_exact_limits_and_mating_pairs(self):
        # Ø55 H7/m6 (transition)
        p55 = gdt.evaluate_gb1800_fit_pair(55.0, "H7", "m6")
        self.assertEqual(p55["hole"]["upper_dev_um"], 30.0)
        self.assertEqual(p55["hole"]["lower_dev_um"], 0.0)
        self.assertEqual(p55["shaft"]["upper_dev_um"], 30.0)
        self.assertEqual(p55["shaft"]["lower_dev_um"], 11.0)
        self.assertEqual(p55["fit_type"], "transition")
        self.assertEqual(p55["min_clearance_um"], -30.0)
        self.assertEqual(p55["max_clearance_um"], 19.0)

        # Ø40 H7/g6 (clearance)
        p40 = gdt.evaluate_gb1800_fit_pair(40.0, "H7", "g6")
        self.assertEqual(p40["fit_type"], "clearance")
        self.assertEqual(p40["min_clearance_um"], 9.0)
        self.assertEqual(p40["max_clearance_um"], 50.0)

        # Ø50 H7/p6 (interference)
        p50 = gdt.evaluate_gb1800_fit_pair(50.0, "H7", "p6")
        self.assertEqual(p50["fit_type"], "interference")
        self.assertEqual(p50["max_clearance_um"], -1.0)

        # Symmetric JS7 & k6
        js = gdt.lookup_gb1800_limit(20.0, "JS7")
        self.assertAlmostEqual(js["upper_dev_um"], 10.5, places=1)
        self.assertAlmostEqual(js["lower_dev_um"], -10.5, places=1)

        with self.assertRaises(ValueError):
            gdt.lookup_gb1800_limit(55.0, "Z99")
        with self.assertRaises(ValueError):
            gdt.lookup_gb1800_limit(800.0, "H7")

    def test_02_shop_floor_spec_all_4_archetypes(self):
        for ptype in ("shaft", "sheet_metal", "housing_plate", "gear_hub"):
            spec = gdt.build_shop_floor_drawing_spec(
                part_name=f"Demo_{ptype}",
                part_type=ptype,
                material="45 钢 (GB/T 699)",
                bbox_mm=[68, 68, 120],
            )
            self.assertEqual(spec["part_type"], ptype)
            self.assertTrue(len(spec["datums"]) >= 2)
            self.assertTrue(len(spec["gdt_frames"]) >= 2)
            self.assertTrue(len(spec["tech_notes"]) >= 4)
            self.assertIn("summary_callout", spec["roughness"])

    def test_03_anti_overlap_a3_layout_zero_collisions(self):
        for bb in ([68, 68, 120], [62, 42, 50], [320, 180, 24], [15, 15, 180], [500, 400, 300]):
            lay = gdt.plan_anti_overlap_a3_layout(bb)
            self.assertEqual(lay["overlap_count"], 0, f"Overlap for {bb}: {lay['collisions']}")
            self.assertEqual(lay["paper"], "A3")

    def test_04_render_vector_a3_pdf_from_real_step_and_dxf(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stp = root / "shaft_demo.step"
            _write_demo_step(stp)
            dxf = root / "bracket_flat.dxf"
            dxf.write_text(
                "0\nSECTION\n2\nENTITIES\n"
                "0\nLINE\n10\n0\n20\n0\n11\n100.461\n21\n0\n"
                "0\nLINE\n10\n100.461\n20\n0\n11\n100.461\n21\n50\n"
                "0\nLINE\n10\n100.461\n20\n50\n11\n0\n21\n50\n"
                "0\nLINE\n10\n0\n20\n50\n11\n0\n21\n0\n"
                "0\nLINE\n10\n58.23\n20\n0\n11\n58.23\n21\n50\n"
                "0\nENDSEC\n0\nEOF\n",
                encoding="utf-8",
            )
            r_sh = prod_drw.render_production_drawing_pdf(
                part_name="Stepped_Shaft_45",
                drawing_no="AIMR-T-SH01",
                part_type="shaft",
                material="45 钢 (GB/T 699)",
                mass_kg=2.925,
                step_path=stp,
                out_dir=root / "out_sh",
                render_png_preview=True,
                project_root=root,
            )
            pdf1 = Path(r_sh["pdf_path"])
            self.assertTrue(pdf1.is_file())
            self.assertTrue(pdf1.read_bytes().startswith(b"%PDF-"))
            self.assertGreater(r_sh["step_wireframe_edges"], 0)
            self.assertEqual(r_sh["layout"]["overlap_count"], 0)
            self.assertTrue(Path(r_sh["png_path"]).is_file())

            r_sm = prod_drw.render_production_drawing_pdf(
                part_name="SM_Bracket_Q235",
                drawing_no="AIMR-T-SM01",
                part_type="sheet_metal",
                material="Q235A",
                mass_kg=0.079,
                flat_dxf_path=dxf,
                out_dir=root / "out_sm",
                render_png_preview=False,
                project_root=root,
            )
            self.assertTrue(Path(r_sm["pdf_path"]).read_bytes().startswith(b"%PDF-"))

    def test_05_release_package_auto_drawings_achieves_full_6_folder_ready(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run_dir = root / "output" / "demo_shaft" / "runs" / "r1"
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "DemoShaft.SLDPRT").write_bytes(b"FAKE-SW")
            _write_demo_step(run_dir / "DemoShaft.step")
            (run_dir / "build_report.json").write_text(json.dumps({
                "name": "DemoShaft",
                "manufacturing": {
                    "material": {"gb_grade": "45 钢 (GB/T 699)", "input": "45"},
                    "mass_properties": {"mass_kg": 2.92},
                },
            }), encoding="utf-8")
            (run_dir / "instruction.json").write_text(json.dumps({
                "name": "DemoShaft",
                "manufacturing": {
                    "drawing_no": "AIMR-FULL-01",
                    "material": "45",
                    "heat_treatment": "调质 220~250 HBS",
                    "surface_finish": "防锈油包装",
                    "general_tolerance": "GB/T 1804-m",
                    "process": "数控车削",
                },
            }), encoding="utf-8")

            manifest = frp.build_factory_release_package(
                project_name="Full6FolderTest",
                scan_dir="demo_shaft",
                cots_items=[{"family": "rolling_bearing", "spec": "30211", "qty": 2}],
                auto_generate_drawings=True,
                project_root=root,
            )
            self.assertEqual(manifest["readiness_status"], "READY_FOR_MANUFACTURING")
            self.assertEqual(manifest["folder_counts"]["04_Drawings_PDF"], 1)
            self.assertEqual(len(manifest["generated_drawings"]), 1)
            with zipfile.ZipFile(manifest["zip_path"]) as zf:
                pdfs = [n for n in zf.namelist() if n.startswith("04_Drawings_PDF/") and n.endswith(".pdf")]
                self.assertEqual(len(pdfs), 1)
                self.assertTrue(zf.read(pdfs[0]).startswith(b"%PDF-"))
            # Temp _auto_drawings folder must be cleaned up
            self.assertFalse((Path(manifest["zip_path"]).parent / "_auto_drawings").exists())

    def test_06_rest_gdt_and_production_drawing_endpoints(self):
        client = TestClient(run_web.app)

        r_cat = client.get("/api/workbench/gdt-catalog")
        self.assertEqual(r_cat.status_code, 200)
        self.assertEqual(r_cat.json()["engine_version"], "3.9.0")

        r_fit = client.post("/api/workbench/gdt-fit", json={
            "nominal_mm": 55.0, "hole_fit": "H7", "shaft_fit": "m6",
        })
        self.assertEqual(r_fit.status_code, 200)
        self.assertEqual(r_fit.json()["fit_type"], "transition")

        r_single = client.post("/api/workbench/gdt-fit", json={"nominal_mm": 30.0, "fit_code": "k6"})
        self.assertEqual(r_single.status_code, 200)
        self.assertEqual(r_single.json()["lower_dev_um"], 2.0)

        self.assertEqual(client.post("/api/workbench/gdt-fit", json={"nominal_mm": 30.0}).status_code, 400)

        # Path traversal blocked
        r_trav = client.post("/api/workbench/production-drawing", json={
            "part_name": "Evil", "step_path": "../../Windows/win.ini",
        })
        self.assertEqual(r_trav.status_code, 400)

        # Generate & download real PDF drawing then clean up
        created_dir: Path | None = None
        try:
            r_drw = client.post("/api/workbench/production-drawing", json={
                "part_name": "UnitTest_GearHub",
                "drawing_no": "AIMR-UT-G01",
                "part_type": "gear_hub",
                "material": "40Cr (GB/T 3077)",
            })
            self.assertEqual(r_drw.status_code, 200)
            body = r_drw.json()
            did = body["drawing_id"]
            created_dir = Path(body["pdf_path"]).parent
            self.assertEqual(body["layout"]["overlap_count"], 0)

            r_pdf = client.get(f"/api/workbench/production-drawings/{did}/pdf")
            self.assertEqual(r_pdf.status_code, 200)
            self.assertTrue(r_pdf.content.startswith(b"%PDF-"))

            self.assertEqual(client.get("/api/workbench/production-drawings/DRW_NO_SUCH_999/pdf").status_code, 404)
            self.assertEqual(client.get("/api/workbench/production-drawings/bad!id/pdf").status_code, 400)
        finally:
            if created_dir and created_dir.is_dir():
                shutil.rmtree(created_dir, ignore_errors=True)

    def test_07_index_html_exposes_v39_gdt_and_auto_drawing_controls(self):
        client = TestClient(run_web.app)
        html = client.get("/").text
        self.assertIn("/workbench-static/gdt-drawing.js", html)
        self.assertIn('id="relAutoDrawings"', html)
        self.assertIn('id="gdtCalcFitBtn"', html)
        self.assertIn('id="gdtGenDrwBtn"', html)


if __name__ == "__main__":
    unittest.main()
