# -*- coding: utf-8 -*-
"""AIMR v4.2.0 Regression Suite — 7 Feed-Check-Valve Battle-Tested Upgrades (Zero SolidWorks COM).

Directly verifies every single real-world issue caught during the 24-instance Feed Check Valve test:
  #1 Analytic `occ.addCircle` torus revolve + disjoint-bbox fuse guard (zero C++ crash / zero torus deletion)
  #2 Multi-crop view grouping (`boxes: [...]`), automatic 2x Lanczos upscaling & BOM COTS shortcut detection
  #3 Additive `op: "pattern"` (6 spokes / 4 wings) + arbitrary plane-normal circular pattern (`+X` side flange)
  #4 `revolve` registers `states[fid]` so `"on": "REV1.top"` works cleanly
  #5 Thread-aware Boolean clash classification (`CLEARANCE_OK` + `18` classified `thread_engagements`, 0 structural)
  #6 Layered coaxial exploded views (`explode_mm` & preserved `explode_dir` weights — no forced unit normalization)
  #7 `z=` seam fillet targeting (safe `removeVolume=False`) + `mate_to` axial alignment + `feed_check_valve` preset
"""

from __future__ import annotations

from base64 import b64encode
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import site
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

import run_web  # noqa: E402
from core import drawing_requirements, occ_assembly, occ_builder, part_task, workbench_drawings, workflow_runner as workflow  # noqa: E402


class OccV42KernelAndAssemblyUpgradesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aimr_v42_occ_test_")
        self._old_data_dir = os.environ.get("AIMR_DATA_DIR")
        os.environ["AIMR_DATA_DIR"] = self._tmp.name

    def tearDown(self):
        if self._old_data_dir is None:
            os.environ.pop("AIMR_DATA_DIR", None)
        else:
            os.environ["AIMR_DATA_DIR"] = self._old_data_dir
        self._tmp.cleanup()

    def test_01_analytic_circle_torus_disjoint_hub_and_additive_6spoke_pattern(self):
        # Exact Hand Wheel topology that previously segfaulted on disjoint hub & erased torus on spoke fuse!
        hw = {
            "version": "2.0", "unit": "mm", "name": "V42_Test_HandWheel",
            "manufacturing": {"material": "HT200"},
            "features": [
                {"id": "RIM", "op": "revolve", "plane": "right", "axis": {"from": [0, 0], "to": [-10, 0]}, "angle": 360,
                 "profile": {"type": "circle", "cx": -12.0, "cy": 70.0, "r": 13.0}},
                {"id": "HUB", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 24.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 13.0}},
                {"id": "SPK1", "op": "extrude", "plane": "front", "start_offset": 6.0, "depth": 12.0,
                 "profile": {"type": "rect", "x": 10.0, "y": -4.0, "w": 62.0, "h": 8.0}},
                {"id": "SPK_PAT", "op": "pattern", "type": "circular", "source": ["SPK1"], "count": 6, "angle": 360, "center": [0, 0]},
                {"id": "BORE", "op": "hole", "on": "HUB.top", "positions": [[0, 0]], "diameter": 12.2, "through": True},
            ],
        }
        rep = occ_builder.build_part_occ(hw, project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["engine"], "opencascade_gmsh_v4.2")
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertAlmostEqual(rep["dims_mm"][0], 166.0, delta=0.5)
        self.assertAlmostEqual(rep["dims_mm"][2], 26.0, delta=0.2)
        vol = rep["manufacturing"]["mass_properties"]["volume_mm3"]
        # Torus (233515 mm³) + Hub + 6 spokes - bore ≈ 269,164 mm³
        self.assertGreater(vol, 255000.0)
        self.assertLess(vol, 285000.0)

    def test_02_revolve_face_host_x_axis_side_pattern_and_z_fillet(self):
        instr = {
            "version": "2.0", "unit": "mm", "name": "V42_RevolveHost_XPat_ZFillet",
            "features": [
                {"id": "REV1", "op": "revolve", "plane": "right", "axis": {"from": [0, 0], "to": [-10, 0]}, "angle": 360,
                 "profile": {"type": "polygon", "points": [[0, 20], [0, 50], [-12, 50], [-12, 30], [-50, 30], [-50, 20]]}},
                {"id": "TH1", "op": "hole", "on": "REV1.top", "positions": [[25, 0]], "diameter": 6.0, "depth": 10.0},
                {"id": "TH_PAT", "op": "pattern", "type": "circular", "source": ["TH1"], "count": 4, "angle": 360, "center": [0, 0]},
                {"id": "SIDE", "op": "extrude", "plane": "right", "start_offset": 28.0, "depth": 20.0,
                 "profile": {"type": "circle", "cx": -34.0, "cy": 0.0, "r": 14.0}},
                {"id": "SH1", "op": "hole", "plane": "right", "start_offset": 50.0, "positions": [[-34.0 + 9.0, 0.0]], "diameter": 4.0, "depth": 25.0},
                {"id": "SH_PAT", "op": "pattern", "type": "circular", "source": ["SH1"], "count": 4, "angle": 360, "center": [-34.0, 0.0]},
                {"id": "FIL1", "op": "fillet", "target": "REV1.z=12", "radius": 2.0},
            ],
        }
        rep = occ_builder.build_part_occ(instr, project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertTrue(any("FIL1:fillet(" in op for op in rep["built_ops"]))
        self.assertTrue(any("SH_PAT:pattern(circularx4)" in op for op in rep["built_ops"]))

    def test_03_feed_check_valve_24pcs_clearance_ok_18_threads_and_layered_explode(self):
        rep = occ_assembly.build_demo_assembly("feed_check_valve", project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["engine"], "opencascade_assembly_v4.2")
        self.assertEqual(rep["sw_solver_calls"], 0)
        self.assertEqual(rep["part_count"], 24)
        self.assertTrue(rep["interference_free"])
        self.assertEqual(rep["interference_status"], "CLEARANCE_OK")
        self.assertEqual(rep["interferences"], [])
        self.assertEqual(rep["thread_engagement_count"], 18)
        self.assertEqual(len(rep["thread_engagements"]), 18)
        self.assertAlmostEqual(rep["bbox_mm"][0], 264.0, delta=0.5)
        self.assertAlmostEqual(rep["bbox_mm"][1], 206.0, delta=0.5)
        self.assertAlmostEqual(rep["bbox_mm"][2], 385.0, delta=0.5)

        mesh = json.loads(Path(rep["mesh_json"]).read_text(encoding="utf-8"))
        self.assertEqual(mesh["thread_engagement_count"], 18)
        exp_by_id = {p["id"]: p["explode_vector"][2] for p in mesh["parts"]}
        # Verify strictly layered coaxial separation (body < seat < valve < cover < gland < spindle < hand_wheel < top nut)
        chain = ["body", "valve_seat", "valve", "cover", "gland", "spindle", "hand_wheel", "nut_m10_top"]
        zs = [exp_by_id[k] for k in chain]
        for a, b in zip(zs[:-1], zs[1:]):
            self.assertLess(a, b, f"Explode Z layers must strictly increase: {list(zip(chain, zs))}")


class MultiCropGroupingAndCotsTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / "output" / ("v42-multicrop-fixture-" + uuid4().hex)
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.enterContext(patch.object(workflow, "ROOT", self.root))
        self.enterContext(patch.object(drawing_requirements, "ROOT", self.root))
        self.store = part_task.TaskStore(self.root / "tasks")
        self.enterContext(patch.object(run_web, "_TASKS", self.store))
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)

    def test_01_cots_shortcut_recognizes_bom_fasteners_and_bearings(self):
        n16 = workbench_drawings.detect_cots_shortcut("Hexagon Nut ISO 4034 - M16 - C", "6")
        self.assertIsNotNone(n16)
        self.assertEqual(n16["family"], "hex_nut")
        self.assertEqual(n16["spec"], "M16")

        brg = workbench_drawings.detect_cots_shortcut("SKF Deep Groove Bearing 6208", "2")
        self.assertIsNotNone(brg)
        self.assertEqual(brg["family"], "rolling_bearing")
        self.assertEqual(brg["spec"], "6208")

        self.assertIsNone(workbench_drawings.detect_cots_shortcut("1.Body Valve Cast Iron", "1"))

    def test_02_multi_crop_group_stitches_3_scattered_views_with_2x_upscaling(self):
        # Build a 1200x800 multi-part sheet with 3 scattered views of an L-shaped part + 1 standard nut
        img = Image.new("RGB", (1200, 800), "white")
        draw = ImageDraw.Draw(img)
        draw.rectangle((20, 20, 320, 260), fill=(210, 245, 250), outline=(0, 120, 140), width=4)   # View 1: Top
        draw.rectangle((20, 300, 320, 740), fill=(210, 245, 250), outline=(0, 120, 140), width=4)  # View 2: Sec A-A
        draw.rectangle((360, 300, 620, 700), fill=(210, 245, 250), outline=(0, 120, 140), width=4) # View 3: Right
        draw.rectangle((700, 100, 960, 360), fill=(240, 240, 240), outline=(60, 60, 60), width=4)  # Nut M16
        buf = BytesIO()
        img.save(buf, format="PNG")

        up = self.client.post(
            "/api/workbench/drawing-reads/prepare",
            headers={"X-AIMR-Drawing": "1"},
            json={"drawing": {"name": "valve_sheet.png", "content": b64encode(buf.getvalue()).decode("ascii")}},
        )
        self.assertEqual(up.status_code, 200)
        read_id = up.json()["read_id"]

        res = self.client.post(
            f"/api/workbench/drawing-reads/{read_id}/crop-batch",
            headers={"X-AIMR-Drawing": "1"},
            json={
                "page": 1,
                "auto_upscale": True,
                "items": [
                    {
                        "part_number": "1",
                        "name": "1.Body",
                        "quantity": 1,
                        "boxes": [
                            {"x": 0.01, "y": 0.02, "w": 0.26, "h": 0.31},
                            {"x": 0.01, "y": 0.37, "w": 0.26, "h": 0.56},
                            {"x": 0.29, "y": 0.37, "w": 0.23, "h": 0.52},
                        ],
                    },
                    {
                        "part_number": "6",
                        "name": "Hexagon Nut ISO 4034 - M16 - C",
                        "quantity": 6,
                        "x": 0.58, "y": 0.12, "w": 0.23, "h": 0.34,
                    },
                ],
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        items = res.json()["items"]
        self.assertEqual(len(items), 2)

        body_item, nut_item = items[0], items[1]
        self.assertEqual(body_item["view_count"], 3)
        self.assertEqual(body_item["upscale_factor"], 2.0)
        self.assertIsNone(body_item["cots_shortcut"])
        # 2x upscaled 2-column composite of 3 tiles should be > 1000 px wide & tall
        self.assertGreater(body_item["output_size_px"][0], 1000)
        self.assertGreater(body_item["output_size_px"][1], 1000)

        self.assertEqual(nut_item["view_count"], 1)
        self.assertEqual(nut_item["upscale_factor"], 2.0)
        self.assertIsNotNone(nut_item["cots_shortcut"])
        self.assertEqual(nut_item["cots_shortcut"]["family"], "hex_nut")
        self.assertEqual(nut_item["cots_shortcut"]["spec"], "M16")

        # Verify homepage exposes new v4.2 controls
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("occLoadValveAsmBtn", home.text)
        self.assertIn("多框同件合组", home.text)


if __name__ == "__main__":
    unittest.main()
