"""Offline unit & API tests for Level 3 closure (v1.8.0):
- Explicit-pitch metric thread specs (M10x1.5 / M16x1.5 / M25x1.5) & top-plane threaded hole autofix
- Revolve inner-bore / stepped-cylinder / shoulder-plane reference face extraction
- Pure-geometry cross-axis coaxial auto-layout (Y-axis revolve into Z-axis bore!) + Vision-AI layout API
"""

from base64 import b64encode
from io import BytesIO
import json
import math
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

import run_web
from assembly.fast_face_selector import dot3
from core import (
    drawing_requirements,
    instruction_autofix,
    part_intake,
    part_task,
    schema,
    workbench_assembly,
    workbench_assembly_layout as layout,
    workflow_runner as workflow,
)
from validation import gb_data


BASE = "http://127.0.0.1:8621"
MARKER = {"X-AIMR-Drawing": "1"}


class Level3ClosureTests(unittest.TestCase):
    def setUp(self):
        self.root = run_web.PROJECT_ROOT / "output" / ("level3-closure-fixture-" + uuid4().hex)
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.enterContext(patch.object(workflow, "ROOT", self.root))
        self.enterContext(patch.object(drawing_requirements, "ROOT", self.root))
        self.store = part_task.TaskStore(self.root / "tasks")
        self.enterContext(patch.object(run_web, "_TASKS", self.store))
        self.client = TestClient(run_web.app, base_url=BASE, client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)

    def _native(self, rel_path: str, instr: dict, content: bytes = b"fixture"):
        p = self.root / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        (p.parent / "instruction.json").write_text(json.dumps(instr, ensure_ascii=False), encoding="utf-8")
        return p

    def test_explicit_pitch_metric_threads_and_top_plane_threaded_hole_autofix(self):
        self.assertEqual(gb_data.tap_drill_diameter("M10x1.5"), (8.5, 1.5))
        self.assertEqual(gb_data.tap_drill_diameter("M10×1.5-6H"), (8.5, 1.5))
        self.assertEqual(gb_data.tap_drill_diameter("M16x1.5"), (14.5, 1.5))
        self.assertEqual(gb_data.tap_drill_diameter("M25x1.5"), (23.5, 1.5))
        self.assertEqual(gb_data.tap_drill_diameter("M99"), (None, None))
        ok10, _, d10 = gb_data.check_hole_spec("M10x1.5")
        self.assertTrue(ok10)
        self.assertEqual(d10, 11.0)
        self.assertFalse(gb_data.check_hole_spec("M99")[0])

        # Revolved cover (axis=y, Y in [0, 40]) + top-plane M10x1.5 threaded holes -> autofix heals cleanly
        cover = {
            "version": "2.0",
            "unit": "mm",
            "name": "测试阀盖",
            "features": [
                {
                    "id": "F1", "op": "revolve", "plane": "front", "axis": "y", "angle_deg": 360,
                    "profile": {"type": "polygon", "points": [[11, 0], [50, 0], [50, 40], [11, 40]]},
                },
                {
                    "id": "H1", "op": "hole", "plane": "top", "start_offset": 40.0,
                    "type": "threaded", "spec": "M10x1.5", "depth": 15.0,
                    "positions": [[-35, 0], [35, 0]],
                },
            ],
        }
        # Direct schema strict validation passes M10x1.5 without raising
        norm = schema.validate_instruction(cover, strict=True)
        self.assertAlmostEqual(norm["features"][1]["diameter"], 8.5, places=3)

        # Autofix converts top-plane threaded hole into top datum cuts with Ø8.5 (r=4.25) & valid cut direction
        res = instruction_autofix.autofix_instruction(cover)
        self.assertTrue(res["l1_ok"], res["l1_issues"])
        self.assertTrue(res["compliance_ok"], res["compliance_text"])
        cuts = [f for f in res["instruction"]["features"] if f["op"] == "cut"]
        self.assertEqual(len(cuts), 2)
        self.assertTrue(all(c["plane"] == "top" and c["from_plane"] and c["profile"]["r"] == 4.25 for c in cuts))

    def test_revolve_extracts_inner_bore_stepped_cylinder_and_shoulder_planes(self):
        seat_instr = {
            "version": "2.0", "unit": "mm", "name": "HollowSeat",
            "features": [{
                "id": "R1", "op": "revolve", "plane": "front", "axis": "y", "angle_deg": 360,
                "profile": {"type": "polygon", "points": [
                    [37.5, 0], [44, 0], [44, 40], [51, 40], [51, 46], [37.5, 46],
                ]},
            }],
        }
        faces = workbench_assembly._extract_reference_faces(seat_instr)
        labels = [f["label"] for f in faces]
        self.assertIn("R1 回转轴外圆 (Ø102)", labels)
        self.assertIn("R1 回转内孔 (Ø75)", labels)
        self.assertIn("R1 回转台阶圆柱 (Ø88)", labels)
        shoulders = [f for f in faces if "台阶端面" in f["label"]]
        self.assertEqual(len(shoulders), 1)
        self.assertEqual(shoulders[0]["axis"], [0.0, -1.0, 0.0])  # faces downward under Ø102 flange!

    def test_cross_axis_geometry_auto_layout_aligns_y_revolve_into_z_bore_and_passes_custom_api(self):
        # Housing extruded along +Z (bore Ø20 at Z in [0, 26], top face Z=26 +Z)
        housing = self._native("output/runs/l3_housing/housing.sldprt", {
            "version": "2.0", "unit": "mm", "name": "Housing",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0,
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 22}, "depth": 26.0},
                {"id": "H1", "op": "hole", "on": {"target": "F1", "kind": "top"},
                 "diameter": 20.0, "positions": [[0, 0]]},
            ],
        }, b"housing bytes")
        # Stepped shaft revolved around +Y (journal Ø19.6 Y in [0, 26], collar Ø36 Y in [26, 36] -> shoulder Y=26 -Y)
        shaft = self._native("output/runs/l3_shaft/shaft.sldprt", {
            "version": "2.0", "unit": "mm", "name": "RevolvedShaft",
            "features": [{
                "id": "R1", "op": "revolve", "plane": "front", "axis": "y", "angle_deg": 360,
                "profile": {"type": "polygon", "points": [
                    [0, 0], [9.8, 0], [9.8, 26], [18, 26], [18, 36], [0, 36],
                ]},
            }],
        }, b"shaft bytes")

        srcs = {r["file"]: r for r in self.client.get("/api/workbench/assembly-sources", headers=MARKER).json()["native_parts"]}
        identity = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
        plan = {
            "scope": "custom",
            "parts": [
                {"number": "P-01", "file": "housing.sldprt", "quantity": 1, "source_page": 1,
                 "path": srcs[housing.name]["path"], "sha256": srcs[housing.name]["sha256"]},
                {"number": "P-02", "file": "shaft.sldprt", "quantity": 1, "source_page": 1,
                 "path": srcs[shaft.name]["path"], "sha256": srcs[shaft.name]["sha256"]},
            ],
            "assembly": {
                "name": "CrossAxisAutoLayout",
                "top_parts": [
                    {"alias": "Housing", "file": "housing.sldprt", "fixed": True, "pose": identity},
                    {"alias": "Shaft", "file": "shaft.sldprt", "fixed": True, "pose": identity},
                ],
                "mates": [], "motion_poses": [], "stackup_checks": [],
            },
        }

        res = self.client.post(
            "/api/workbench/whole-assemblies/auto-layout",
            headers=MARKER,
            json={"plan": plan, "mode": "geometry", "enable_motion": True},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["base_alias"], "Housing")
        self.assertFalse(body["used_vision"])
        self.assertEqual(body["relations"][0]["relation"], "coaxial_seat")

        out_plan = body["plan"]
        shaft_tp = next(tp for tp in out_plan["assembly"]["top_parts"] if tp["alias"] == "Shaft")
        self.assertFalse(shaft_tp["fixed"])
        # Verify cross-axis rotation mapped Shaft local +Y [0,1,0] -> world +Z [0,0,1] (row 1 = [0, 0, 1])!
        shaft_world_y = shaft_tp["pose"][3:6]
        self.assertAlmostEqual(abs(dot3(shaft_world_y, [0, 0, 1])), 1.0, places=6)
        # Verify shoulder (local [0, 26, 0]) sits flush at world Z=26 mm!
        sh_local = {"kind": "plane", "origin_mm": [13.9, 26.0, 0.0], "axis": [0.0, -1.0, 0.0]}
        sh_world = layout.transform_face_world(sh_local, shaft_tp["pose"])
        self.assertAlmostEqual(sh_world["origin_mm"][2], 26.0, places=4)
        self.assertAlmostEqual(dot3(sh_world["axis"], [0, 0, -1]), 1.0, places=6)

        # Verify generated mates (2) and kinematic poses (9) pass backend /custom prepare with HTTP 200!
        self.assertEqual(len(out_plan["assembly"]["mates"]), 2)
        self.assertEqual(len(out_plan["assembly"]["motion_poses"]), 9)
        prep = self.client.post(
            "/api/workbench/whole-assemblies/custom",
            headers=MARKER,
            json={"plan": out_plan, "reviewed": True},
        )
        self.assertEqual(prep.status_code, 200, prep.text)
        self.assertEqual(prep.json()["motion_poses"], 9)

        static = self.client.post("/api/workbench/whole-assemblies/auto-layout", headers=MARKER,
                                  json={"plan": plan, "mode": "geometry", "enable_motion": False})
        self.assertEqual(static.status_code, 200, static.text)
        static_plan = static.json()["plan"]
        assembly = static_plan["assembly"]
        self.assertEqual([item["fixed"] for item in assembly["top_parts"]], [True, False])
        self.assertEqual([mate["type"] for mate in assembly["mates"]], ["concentric", "coincident"])
        self.assertFalse(assembly["motion_poses"])
        static_prep = self.client.post("/api/workbench/whole-assemblies/custom", headers=MARKER,
                                       json={"plan": static_plan, "reviewed": True})
        self.assertEqual(static_prep.status_code, 200, static_prep.text)
        self.assertEqual((static_prep.json()["mates"], static_prep.json()["motion_poses"]), (2, 0))

    def test_layout_without_matching_faces_leaves_child_unfixed_and_requests_a_mate(self):
        pose = list(layout.IDENTITY_TRANSFORM)
        parts = [dict(file="base.sldprt", quantity=1), dict(file="child.sldprt", quantity=1)]
        plan = {"assembly": {"name": "Unresolved", "top_parts": [
            dict(alias="Base", file="base.sldprt", fixed=True, pose=pose),
            dict(alias="Child", file="child.sldprt", fixed=True, pose=pose),
        ]}}
        draft, relations = layout._apply_relations_analytically(
            plan, {"Base": {}, "Child": {}}, "Base", [
                dict(part="Child", target="Base", relation="adjacent_stack", movable=False)])
        self.assertFalse(draft["assembly"]["top_parts"][1]["fixed"])
        self.assertEqual(relations[0]["mates_added"], 0)
        with self.assertRaisesRegex(ValueError, "通过配合连接"):
            workbench_assembly._assembly(draft["assembly"], parts)

    def test_layout_keeps_follower_mate_without_synthesizing_an_independent_motion_target(self):
        names = ("Base", "Shaft", "Cap")
        plan = {"assembly": {"top_parts": [
            dict(alias=name, file=name + ".sldprt", fixed=name == "Base", pose=list(layout.IDENTITY_TRANSFORM))
            for name in names
        ]}}
        faces = [
            dict(kind="cylinder", origin_mm=[0, 0, 0], axis=[0, 0, 1], radius_mm=5),
            dict(kind="plane", origin_mm=[0, 0, 0], axis=[0, 0, 1]),
        ]
        draft, _ = layout._apply_relations_analytically(
            plan, {name: {"reference_faces": faces} for name in names}, "Base", [
                dict(part="Shaft", target="Base", relation="coaxial_insert", movable=True,
                     motion="translate", part_cyl_face=0, target_cyl_face=0),
                dict(part="Cap", target="Shaft", relation="face_mount", part_plane_face=1, target_plane_face=1),
            ])
        self.assertEqual([mate["type"] for mate in draft["assembly"]["mates"]], ["concentric", "coincident"])
        self.assertFalse(draft["assembly"]["motion_poses"])
        self.assertFalse(draft["assembly"]["top_parts"][2]["fixed"])

    def test_vision_auto_layout_endpoint_and_html_controls(self):
        html = self.client.get("/").text
        for eid in ("wholeSpatialBar", "wholeAutoLayoutGeom", "wholeAutoLayoutVision", "wholeAutoLayoutMotion"):
            self.assertEqual(html.count(f' id="{eid}"'), 1, eid)

        # Upload minimal assembly drawing image
        img = Image.new("RGB", (600, 400), "white")
        buf = BytesIO()
        img.save(buf, format="PNG")
        up = self.client.post(
            "/api/workbench/drawing-reads/prepare",
            headers=MARKER,
            json={"drawing": {"name": "asm_section.png", "content": b64encode(buf.getvalue()).decode("ascii")}},
        )
        read_id = up.json()["read_id"]

        part_a = self._native("output/runs/l3v_base/base.sldprt", {
            "version": "2.0", "unit": "mm", "name": "Base",
            "features": [{"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0,
                          "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 25}, "depth": 10.0}],
        }, b"base")
        part_b = self._native("output/runs/l3v_cap/cap.sldprt", {
            "version": "2.0", "unit": "mm", "name": "Cap",
            "features": [{"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0,
                          "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 25}, "depth": 8.0}],
        }, b"cap")
        srcs = {r["file"]: r for r in self.client.get("/api/workbench/assembly-sources", headers=MARKER).json()["native_parts"]}
        identity = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
        plan = {
            "scope": "custom",
            "parts": [
                {"number": "1", "file": "base.sldprt", "quantity": 1, "source_page": 1,
                 "path": srcs[part_a.name]["path"], "sha256": srcs[part_a.name]["sha256"]},
                {"number": "2", "file": "cap.sldprt", "quantity": 1, "source_page": 1,
                 "path": srcs[part_b.name]["path"], "sha256": srcs[part_b.name]["sha256"]},
            ],
            "assembly": {
                "name": "VisionAsm",
                "top_parts": [
                    {"alias": "Base", "file": "base.sldprt", "fixed": True, "pose": identity},
                    {"alias": "Cap", "file": "cap.sldprt", "fixed": True, "pose": identity},
                ],
                "mates": [], "motion_poses": [], "stackup_checks": [],
            },
        }
        mock_rel = {
            "base_alias": "Base",
            "relations": [{
                "part": "Cap", "target": "Base", "relation": "coaxial_seat",
                "part_cyl_face": 2, "target_cyl_face": 2,
                "part_plane_face": 0, "target_plane_face": 1,
                "axial_offset_mm": 0.0, "movable": False, "motion": "fixed", "notes": "端盖同轴贴合在底座顶面",
            }],
        }
        with patch.object(part_intake, "_complete", return_value=mock_rel), \
             patch.object(part_intake, "provider_key", return_value="test-key"):
            res = self.client.post(
                "/api/workbench/whole-assemblies/auto-layout",
                headers={**MARKER, "Authorization": "Bearer test-key"},
                json={"plan": plan, "mode": "vision", "read_id": read_id, "page": 1,
                      "consent": True, "provider": "discovery", "model": "kimi-k3.1-pro"},
            )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertTrue(data["used_vision"])
        cap_tp = next(tp for tp in data["plan"]["assembly"]["top_parts"] if tp["alias"] == "Cap")
        # Cap bottom (Z=0) placed flush on Base top (Z=10 mm = 0.01 m)
        self.assertAlmostEqual(cap_tp["pose"][11], 0.01, places=6)
        self.assertFalse(cap_tp["fixed"])
        self.assertEqual([mate["type"] for mate in data["plan"]["assembly"]["mates"]], ["concentric", "coincident"])
        self.assertFalse(data["plan"]["assembly"]["motion_poses"])


if __name__ == "__main__":
    unittest.main()
