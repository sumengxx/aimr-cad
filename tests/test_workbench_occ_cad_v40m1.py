# -*- coding: utf-8 -*-
"""Comprehensive tests for v4.0-M1 Pure Open-Source OpenCASCADE 3D CAD Kernel & 3D Preview API."""

from __future__ import annotations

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

from core import cots_standard_parts as cots, factory_release_pack as frp, occ_builder as occb
from validation import dfm_audit
import run_web


class TestOpenCascadeCadV40M1(unittest.TestCase):
    """Verify zero-SolidWorks OpenCASCADE 3D modeling, DXF flat patterns, full E2E closure, and REST APIs."""

    def test_01_shaft_with_gb6403_5_undercut_matches_sw2024_benchmark(self):
        with tempfile.TemporaryDirectory() as td:
            rep = occb.build_part_occ({
                "version": "2.0",
                "unit": "mm",
                "name": "OCC_Shaft_45_30211",
                "manufacturing": {"material": "45", "drawing_no": "OCC-SH01"},
                "features": [
                    {"id": "J1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 50,
                     "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 27.5}},
                    {"id": "S1", "op": "extrude", "plane": "front", "start_offset": 50, "depth": 70,
                     "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 34.0}},
                    {"id": "UC1", "op": "shaft_undercut", "shaft_axis": "z", "shaft_diameter": 55.0,
                     "shoulder_diameter": 68.0, "z_shoulder": 50.0, "journal_side": "negative",
                     "form": "F", "bearing_code": "30211"},
                ],
            }, project_root=Path(td))
            self.assertTrue(rep["ok"])
            self.assertFalse(rep["solidworks_required"])
            self.assertEqual(rep["bodies"], 1)
            self.assertEqual(rep["dims_mm"], [68.0, 68.0, 120.0])
            mp = rep["manufacturing"]["mass_properties"]
            # Must match live SolidWorks 2024 benchmark (372,593.16 mm^3 / 2.92486 kg) within 0.05%!
            self.assertAlmostEqual(mp["volume_mm3"], 372593.16, delta=50.0)
            self.assertAlmostEqual(mp["mass_kg"], 2.92486, places=3)
            self.assertTrue(Path(rep["step"]).is_file())
            self.assertTrue(Path(rep["stl"]).is_file())
            self.assertGreater(rep["mesh_summary"]["triangle_count"], 100)
            self.assertGreater(rep["mesh_summary"]["edge_segment_count"], 20)

    def test_02_bent_sheet_metal_and_1to1_flat_dxf(self):
        with tempfile.TemporaryDirectory() as td:
            rep = occb.build_part_occ({
                "version": "2.0",
                "unit": "mm",
                "name": "OCC_SM_Bracket_Q235",
                "manufacturing": {"material": "Q235", "drawing_no": "OCC-SM01"},
                "features": [
                    {
                        "id": "SM1", "op": "sheet_metal_base", "plane": "front",
                        "bend_points": [[0, 40], [0, 0], [60, 0]], "width": 50,
                        "thickness": 2, "bend_radius": 2, "k_factor": 0.42, "export_flat_dxf": True,
                    },
                ],
            }, project_root=Path(td))
            self.assertEqual(rep["bodies"], 1)
            self.assertEqual(rep["dims_mm"], [62.0, 42.0, 50.0])
            self.assertAlmostEqual(rep["sheet_metal_flat_blank"]["flat_blank_length_mm"], 100.461, places=2)
            dxf = Path(rep["flat_dxf"])
            self.assertTrue(dxf.is_file())
            txt = dxf.read_text(encoding="utf-8")
            self.assertIn("OUTER_CONTOUR", txt)
            self.assertIn("BEND_LINES", txt)
            self.assertIn("100.4610", txt)

    def test_03_cots_hardware_builds_watertight_solids(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for fam, sp, kw in (
                ("socket_head_cap_screw", "M8", {"length_mm": 25}),
                ("hex_bolt", "M10", {"length_mm": 35}),
                ("parallel_key", "8x7", {"length_mm": 36, "key_form": "A"}),
                ("rolling_bearing", "30211", {}),
            ):
                part = cots.generate_cots_part(fam, sp, **kw)
                rep = occb.build_part_occ(part["instruction_v2"], project_root=root)
                self.assertEqual(rep["bodies"], 1, f"{fam}/{sp} should produce 1 watertight solid")
                self.assertGreater(rep["step_bytes"], 500)

    def test_04_cnc_plate_counterbore_circular_pattern_fillet_and_v1(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Schema v2: counterbore + vertical corner fillets
            r_v2 = occb.build_part_occ({
                "version": "2.0", "unit": "mm", "name": "CNC_Plate",
                "manufacturing": {"material": "6061"},
                "features": [
                    {"id": "B1", "op": "extrude", "plane": "front", "depth": 14,
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}},
                    {"id": "H1", "op": "hole", "on": "B1.top", "type": "counterbore",
                     "diameter": 6.6, "cb_diameter": 11.0, "cb_depth": 6.4, "through": True,
                     "positions": [[15, 15], [85, 15], [15, 45], [85, 45]]},
                    {"id": "F1", "op": "fillet", "radius": 5.0, "target": "B1.vertical_corners"},
                ],
            }, project_root=root)
            self.assertEqual(r_v2["dims_mm"], [100.0, 60.0, 14.0])
            self.assertEqual(r_v2["bodies"], 1)
            self.assertEqual(r_v2["warnings"], [])

            # Schema v2: flange with circular hole pattern
            r_pat = occb.build_part_occ({
                "version": "2.0", "unit": "mm", "name": "Circular_Flange",
                "features": [
                    {"id": "D1", "op": "extrude", "plane": "front", "depth": 12,
                     "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 50}},
                    {"id": "H1", "op": "hole", "on": "D1.top", "diameter": 9.0, "through": True, "positions": [[36, 0]]},
                    {"id": "P1", "op": "pattern", "type": "circular", "source": ["H1"], "count": 6, "angle": 360, "center": [0, 0]},
                ],
            }, project_root=root)
            self.assertEqual(r_pat["bodies"], 1)
            self.assertEqual(r_pat["dims_mm"], [100.0, 100.0, 12.0])

            # Legacy Schema v1 support
            r_v1 = occb.build_part_occ({
                "version": "1.0",
                "name": "Legacy_Plate_V1",
                "unit": "mm",
                "base_feature": {
                    "plane": "front",
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 50},
                    "depth": 10,
                    "holes": [{"pos": [20, 25], "diameter_mm": 8.0}, {"pos": [60, 25], "diameter_mm": 8.0}],
                },
            }, project_root=root)
            self.assertEqual(r_v1["dims_mm"], [80.0, 50.0, 10.0])
            self.assertEqual(r_v1["bodies"], 1)

    def test_05_zero_solidworks_full_e2e_occ_dfm_drawing_release_zip(self):
        """Prove 100% SolidWorks-free end-to-end factory pipeline: OCC -> DFM -> GB A3 PDF -> 6-Folder ZIP."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            occ_rep = occb.build_part_occ({
                "version": "2.0", "unit": "mm", "name": "OSS_L_Bracket_Q235",
                "manufacturing": {"material": "Q235", "drawing_no": "OSS-SM-01", "process": "激光下料 + 数控折弯"},
                "features": [
                    {"id": "SM1", "op": "sheet_metal_base", "plane": "front",
                     "bend_points": [[0, 40], [0, 0], [60, 0]], "width": 50,
                     "thickness": 2, "bend_radius": 2, "k_factor": 0.42, "export_flat_dxf": True},
                ],
            }, project_root=root)
            # DFM B-rep audit on OCC-generated STEP
            dfm = dfm_audit.audit_step_brep_dfm(occ_rep["step"], process="sheet_metal", material="Q235")
            self.assertEqual(dfm["fail_count"], 0)
            self.assertEqual(dfm["sw_solver_calls"], 0)

            # Pack into factory release ZIP with auto-generated GB A3 PDF drawing!
            rel = frp.build_factory_release_package(
                project_name="OSS_Bracket_Release",
                scan_dir=occ_rep["relative_build_dir"],
                fastener_kits=[{"spec": "M6", "grip_mm": 6.0, "qty_sets": 2}],
                auto_generate_drawings=True,
                project_root=root,
            )
            self.assertEqual(rel["folder_counts"]["02_Neutral_STEP"], 1)
            self.assertEqual(rel["folder_counts"]["03_Laser_DXF"], 1)
            self.assertEqual(rel["folder_counts"]["04_Drawings_PDF"], 1)
            with zipfile.ZipFile(rel["zip_path"]) as zf:
                names = set(zf.namelist())
                self.assertIn("02_Neutral_STEP/OSS_L_Bracket_Q235.step", names)
                self.assertIn("03_Laser_DXF/OSS_L_Bracket_Q235_flat.dxf", names)
                self.assertIn("04_Drawings_PDF/OSS-SM-01.pdf", names)

    def test_06_rest_occ_build_download_and_preview_step(self):
        client = TestClient(run_web.app)
        created_dir: Path | None = None
        try:
            r_bad = client.post("/api/workbench/occ-build", json={"instruction": {"version": "2.0"}})
            self.assertEqual(r_bad.status_code, 400)

            r_ok = client.post("/api/workbench/occ-build", json={
                "instruction": {
                    "version": "2.0", "unit": "mm", "name": "Rest_Occ_Block",
                    "manufacturing": {"material": "6061"},
                    "features": [
                        {"id": "B1", "op": "extrude", "plane": "front", "depth": 15,
                         "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}},
                    ],
                },
            })
            self.assertEqual(r_ok.status_code, 200)
            body = r_ok.json()
            bid = body["build_id"]
            created_dir = Path(body["step"]).parent
            self.assertEqual(body["dims_mm"], [60.0, 40.0, 15.0])

            r_step = client.get(f"/api/workbench/occ-builds/{bid}/file/step")
            self.assertEqual(r_step.status_code, 200)
            self.assertIn(b"ISO-10303-21", r_step.content)

            r_stl = client.get(f"/api/workbench/occ-builds/{bid}/file/stl")
            self.assertEqual(r_stl.status_code, 200)
            self.assertGreater(len(r_stl.content), 200)

            r_mesh = client.get(f"/api/workbench/occ-builds/{bid}/file/mesh")
            self.assertEqual(r_mesh.status_code, 200)
            self.assertGreater(r_mesh.json()["triangle_count"], 10)

            r_prev = client.post("/api/workbench/preview-step", json={"step_path": body["relative_step_path"]})
            self.assertEqual(r_prev.status_code, 200)
            self.assertEqual(r_prev.json()["bbox_mm"], [60.0, 40.0, 15.0])

            # Security & error checks
            self.assertEqual(client.post("/api/workbench/preview-step", json={"step_path": "../../Windows/win.ini"}).status_code, 400)
            self.assertEqual(client.get("/api/workbench/occ-builds/bad!id/file/step").status_code, 400)
            self.assertEqual(client.get("/api/workbench/occ-builds/OCC_NO_EXIST_99/file/step").status_code, 404)
        finally:
            if created_dir and created_dir.is_dir():
                shutil.rmtree(created_dir, ignore_errors=True)

    def test_07_index_html_exposes_v40m1_occ_and_3d_viewer(self):
        client = TestClient(run_web.app)
        html = client.get("/").text
        self.assertIn("/workbench-static/viewer-3d.js", html)
        self.assertIn('id="occBuildBtn"', html)
        self.assertIn('id="occViewerCanvas"', html)
        self.assertIn('id="occPreviewStepBtn"', html)


if __name__ == "__main__":
    unittest.main()
