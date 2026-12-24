import io
import json
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_web
from fastapi.testclient import TestClient

from core import drawing_planner, instruction_autofix, part_intake, stl_views
from core.workbench_ai_settings import Profile


MARKER = {"X-AIMR-AI-Settings": "1"}


def _box_triangles(dx: float = 10.0, dy: float = 20.0, dz: float = 30.0):
    v = [
        (0.0, 0.0, 0.0), (dx, 0.0, 0.0), (dx, dy, 0.0), (0.0, dy, 0.0),
        (0.0, 0.0, dz), (dx, 0.0, dz), (dx, dy, dz), (0.0, dy, dz),
    ]
    faces = [
        (0, 2, 1), (0, 3, 2),
        (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4),
        (2, 3, 7), (2, 7, 6),
        (0, 4, 7), (0, 7, 3),
        (1, 2, 6), (1, 6, 5),
    ]
    return [(v[a], v[b], v[c]) for a, b, c in faces]


def _write_binary_stl(path: Path, tris) -> None:
    buf = bytearray(b"binary-stl-fixture".ljust(80, b" "))
    buf += struct.pack("<I", len(tris))
    for a, b, c in tris:
        buf += struct.pack("<3f", 0.0, 0.0, 0.0)
        for pt in (a, b, c):
            buf += struct.pack("<3f", *pt)
        buf += struct.pack("<H", 0)
    path.write_bytes(bytes(buf))


def _write_ascii_stl(path: Path, tris) -> None:
    lines = ["solid box"]
    for a, b, c in tris:
        lines.append("  facet normal 0 0 0")
        lines.append("    outer loop")
        for pt in (a, b, c):
            lines.append(f"      vertex {pt[0]} {pt[1]} {pt[2]}")
        lines.append("    endloop")
        lines.append("  endfacet")
    lines.append("endsolid box")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class AutofixAndAuditTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)
        self.profile = Profile("discovery", "fixture-vlm", "test-secret")

    def test_autofix_normalizes_schema_and_heals_multiplane_and_start_offset_cuts(self):
        broken = {
            "version": "2.0",
            "name": "斜顶开槽双耳阶梯支座_89",
            "unit": "mm",
            "features": [
                {
                    "id": "F1", "op": "extrude", "plane": "front",
                    "sketch": {"type": "rect", "x1": 0, "y1": 0, "x2": 130, "y2": 20},
                    "depth": 80,
                },
                {
                    "id": "F2", "op": "extrude", "plane": "front",
                    "sketch": {
                        "type": "path",
                        "segments": [
                            {"kind": "line", "from": [10, 20], "to": [10, 85]},
                            {"kind": "line", "to": [60, 85]},
                            {"kind": "line", "to": [100, 20]},
                        ],
                    },
                    "depth": 80,
                },
                {
                    # Front cut with start_offset > 0 and no `on` — must become from_plane=True, reverse=True
                    "id": "C1", "op": "cut", "plane": "front", "start_offset": 20,
                    "sketch": {"type": "rect", "x": 10, "y": 40, "w": 90, "h": 45},
                    "depth": 40,
                },
                {
                    # Top cut without `on` — must become from_plane=True, cy flipped to +40, reverse=True
                    "id": "H1", "op": "cut", "plane": "top",
                    "sketch": {"type": "circle", "cx": 115, "cy": -40, "r": 10},
                    "through_all": True,
                },
                {
                    # Legacy hole alias normalization
                    "id": "H1", "op": "hole", "on": "F1.front",
                    "diameter_mm": 10, "pos": [65, 10], "through_all": True,
                },
            ],
        }
        res = instruction_autofix.autofix_instruction(broken)
        self.assertTrue(res["l1_ok"], res)
        self.assertTrue(res["compliance_ok"], res)
        self.assertGreaterEqual(len(res["fixes"]), 5)

        feats = {f["id"]: f for f in res["instruction"]["features"]}
        self.assertEqual(feats["F1"]["profile"], {"type": "rect", "x": 0.0, "y": 0.0, "w": 130.0, "h": 20.0})
        self.assertEqual(feats["F2"]["profile"]["start"], [10, 20])
        self.assertEqual(feats["F2"]["profile"]["segments"][-1]["to"], [10, 20])
        self.assertTrue(feats["C1"]["from_plane"])
        self.assertTrue(feats["C1"]["reverse"])
        self.assertTrue(feats["H1"]["from_plane"])
        self.assertEqual(feats["H1"]["profile"]["cy"], 40.0)
        self.assertTrue(feats["H1"]["reverse"])
        # Duplicate H1 renamed
        renamed = [f for f in res["instruction"]["features"] if f["op"] == "hole"][0]
        self.assertNotEqual(renamed["id"], "H1")
        self.assertEqual(renamed["diameter"], 10)
        self.assertEqual(renamed["positions"], [[65, 10]])
        self.assertTrue(renamed["through"])

    def test_autofix_converts_top_plane_hole_without_on_to_datum_circle_cuts(self):
        plan = {
            "version": "2.0", "name": "top_hole_fix", "unit": "mm",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 130, "h": 20}, "depth": 80},
                {"id": "H1", "op": "hole", "plane": "top", "diameter": 20,
                 "positions": [[115, 20], [115, 60]], "through": True},
            ],
        }
        res = instruction_autofix.autofix_instruction(plan)
        self.assertTrue(res["l1_ok"], res)
        cuts = [f for f in res["instruction"]["features"] if f["op"] == "cut"]
        self.assertEqual(len(cuts), 2)
        self.assertTrue(all(c.get("from_plane") and c.get("reverse") for c in cuts))
        self.assertEqual([c["profile"]["cy"] for c in cuts], [20.0, 60.0])

    def test_autofix_endpoint_requires_local_header_and_returns_healed_plan(self):
        payload = {
            "instruction": {
                "version": "2.0", "name": "test_fix", "unit": "mm",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front",
                     "sketch": {"type": "rect", "x1": 0, "y1": 0, "x2": 60, "y2": 40}, "depth": 20},
                ],
            }
        }
        blocked = self.client.post("/api/workbench/feature-tree/autofix", json=payload)
        self.assertEqual(blocked.status_code, 403)
        ok = self.client.post("/api/workbench/feature-tree/autofix", headers=MARKER, json=payload)
        self.assertEqual(ok.status_code, 200, ok.text)
        data = ok.json()
        self.assertTrue(data["l1_ok"])
        self.assertEqual(data["instruction"]["features"][0]["profile"], {"type": "rect", "x": 0.0, "y": 0.0, "w": 60.0, "h": 40.0})

    def test_api_llm_runs_autofix_and_one_l1_self_repair_pass_when_needed(self):
        # First draft has a non-standard fillet radius (3.7 mm) so compliance_ok=False
        bad_draft = {
            "version": "2.0", "name": "bad_fillet", "unit": "mm",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}, "depth": 20},
                {"id": "R1", "op": "fillet", "target": "F1.top", "radius": 3.7},
            ],
        }
        good_draft = {
            "version": "2.0", "name": "bad_fillet", "unit": "mm",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}, "depth": 20},
                {"id": "R1", "op": "fillet", "target": "F1.top", "radius": 4.0},
            ],
        }
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
            patch.object(part_intake, "complete_text_json", side_effect=[bad_draft, good_draft]) as complete,
        ):
            r = self.client.post("/api/llm", headers=MARKER, json={"text": "60x40x20 块，顶面圆角 R4"})
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertEqual(complete.call_count, 2)
            # Second call passes temperature=0 and uses SYSTEM_PROMPT_V2
            self.assertEqual(complete.call_args_list[0].kwargs.get("temperature"), 0)
            self.assertEqual(complete.call_args_list[1].kwargs.get("temperature"), 0)
            self.assertTrue(data["auto_repaired"])
            self.assertTrue(data["compliance_ok"])
            self.assertTrue(data["l1_ok"])
            self.assertEqual(data["instruction"]["features"][1]["radius"], 4.0)

    def test_stl_views_loads_binary_and_ascii_and_renders_png(self):
        tris = _box_triangles(10.0, 20.0, 30.0)
        with tempfile.TemporaryDirectory() as tmp:
            bin_stl = Path(tmp) / "box_bin.stl"
            asc_stl = Path(tmp) / "box_asc.stl"
            out_png = Path(tmp) / "views_sheet.png"
            _write_binary_stl(bin_stl, tris)
            _write_ascii_stl(asc_stl, tris)

            arr_bin = stl_views.load_stl_triangles(bin_stl)
            arr_asc = stl_views.load_stl_triangles(asc_stl)
            self.assertEqual(arr_bin.shape, (12, 3, 3))
            self.assertEqual(arr_asc.shape, (12, 3, 3))

            meta = stl_views.render_four_view_sheet(bin_stl, out_png, title="测试箱体")
            self.assertTrue(out_png.is_file())
            self.assertEqual(out_png.read_bytes()[:4], b"\x89PNG")
            self.assertEqual(meta["dims_mm"], [10.0, 20.0, 30.0])
            self.assertEqual(meta["triangles"], 12)

    def test_visual_audit_endpoint_security_boundary_and_mocked_vlm(self):
        # 1. Missing marker header -> 403
        r_no_hdr = self.client.post("/api/workbench/visual-audit", json={"stl": "/output/nonexistent.stl"})
        self.assertEqual(r_no_hdr.status_code, 403)

        # 2. Path outside output/ -> 400
        r_outside = self.client.post(
            "/api/workbench/visual-audit", headers=MARKER, json={"stl": "C:/Windows/win.ini"},
        )
        self.assertEqual(r_outside.status_code, 400)

        # 3. Valid STL inside output/ with mocked Vision AI
        tmp_dir = Path(run_web.PROJECT_ROOT) / "output" / "_test_visual_audit_tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            stl_path = tmp_dir / "sample.stl"
            _write_binary_stl(stl_path, _box_triangles(130.0, 85.0, 80.0))
            fake_vlm = {
                "verdict": "mismatch",
                "confidence": 0.92,
                "summary": "顶部缺少贯穿直槽特征",
                "discrepancies": ["主视图顶部应有一道深 45mm 的槽口，当前渲染模型顶部为实心"],
                "repair_instruction": "在顶面补切一道宽 40mm 深 45mm 的通槽",
            }
            with (
                patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
                patch.object(part_intake, "complete_vision_json", return_value=fake_vlm) as vlm,
            ):
                r = self.client.post("/api/workbench/visual-audit", headers=MARKER, json={
                    "stl": "/output/_test_visual_audit_tmp/sample.stl",
                    "instruction": {"version": "2.0", "name": "sample", "unit": "mm", "features": []},
                    "notes": "核对顶部槽口",
                })
                self.assertEqual(r.status_code, 200, r.text)
                data = r.json()
                self.assertEqual(data["verdict"], "mismatch")
                self.assertIn("views_sheet.png", data["views_url"])
                self.assertTrue((tmp_dir / "views_sheet.png").is_file())
                self.assertEqual(vlm.call_count, 1)
                self.assertEqual(vlm.call_args.kwargs.get("temperature"), 0)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        # 4. HTML exposes visual audit controls
        html = self.client.get("/").text
        self.assertIn('id="advancedAuditRow"', html)
        self.assertIn('id="advancedVisualAudit"', html)

    def test_api_llm_uses_multimodal_vision_when_read_id_is_attached(self):
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (240, 240, 240)).save(buf, format="PNG")
        sample_png = buf.getvalue()
        blueprint = {
            "part_name": "测试底板",
            "part_type": "prismatic",
            "unit": "mm",
            "dimensions_read": ["80", "40", "12"],
            "view_chains": [
                {"axis": "X", "view": "主视图", "segments": [80], "rule": "direct"},
                {"axis": "Y", "view": "主视图", "segments": [40], "rule": "direct"},
                {"axis": "Z", "view": "右视图", "segments": [12], "rule": "direct"},
            ],
            "overall_bbox_mm": [80, 40, 12],
            "features_plan": [],
        }
        valid_plan = {
            "version": "2.0", "name": "drawing_driven", "unit": "mm",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 40}, "depth": 12},
            ],
        }
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
            patch.object(run_web.workbench_drawings, "preview_page", return_value=sample_png),
            patch.object(part_intake, "complete_vision_json", side_effect=[blueprint, valid_plan]) as vision,
            patch.object(part_intake, "complete_text_json") as text_only,
        ):
            r = self.client.post("/api/llm", headers=MARKER, json={
                "text": "按原图建模 80x40x12", "read_id": "fake-read-id", "page": 1,
            })
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertEqual(vision.call_count, 2)
            text_only.assert_not_called()
            self.assertEqual(data["expected_dims_mm"], [80.0, 40.0, 12.0])
            self.assertEqual(data["blueprint"]["overall_bbox_sorted_mm"], [12.0, 40.0, 80.0])
            content_parts = vision.call_args.args[4]
            self.assertEqual(content_parts[0]["type"], "text")
            self.assertEqual(content_parts[1]["type"], "image_url")
            self.assertTrue(content_parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_autofix_heals_arc_drift_collinear_revolve_major_arc_and_axis_mismatch(self):
        # 1. Revolved profile with backtracking closing overlap, zero-length seg, and wrong axis="y"
        revolve_broken = {
            "version": "2.0", "name": "revolve_heal", "unit": "mm",
            "features": [
                {
                    "id": "F1", "op": "revolve", "plane": "front", "axis": "y", "angle": 360, "merge": False,
                    "profile": {
                        "type": "path",
                        "start": [10, 12],
                        "segments": [
                            {"type": "line", "to": [10, 10]},
                            {"type": "line", "to": [10, 10]},  # zero-length
                            {"type": "line", "to": [50, 10]},
                            {"type": "line", "to": [50, 0]},
                            {"type": "line", "to": [10, 0]},
                            # open back to [10, 12] -> overlaps [10,12]->[10,10]!
                        ],
                    },
                },
            ],
        }
        res1 = instruction_autofix.autofix_instruction(revolve_broken)
        self.assertTrue(res1["l1_ok"], res1)
        self.assertEqual(res1["instruction"]["features"][0]["axis"], "x")
        self.assertEqual(sorted(res1["expected_dims_mm"]), [20.0, 20.0, 40.0])
        self.assertTrue(res1["feature_spans"])

        # 2. Slight arc center drift + flipped major (>180 deg) arc causing self-intersection
        arc_broken = {
            "version": "2.0", "name": "arc_heal", "unit": "mm",
            "features": [
                {
                    "id": "F1", "op": "extrude", "plane": "front", "depth": 15, "merge": False,
                    "profile": {
                        "type": "path",
                        "start": [0, 0],
                        "segments": [
                            {"type": "line", "to": [0, 10]},
                            {"type": "line", "to": [40, 10]},
                            {"type": "line", "to": [40, 40]},
                            {"type": "line", "to": [20, 40]},
                            {"type": "line", "to": [20, 20]},
                            # Slightly drifted center & wrong clockwise=True (270 deg major arc)
                            {"type": "arc", "to": [0, 40], "center": [-0.3, 19.9], "clockwise": True},
                            {"type": "line", "to": [0, 0]},
                        ],
                    },
                },
                {"id": "R1", "op": "fillet", "target": "F1.vertical_corners", "radius": 18},
            ],
        }
        res2 = instruction_autofix.autofix_instruction(arc_broken)
        self.assertTrue(res2["l1_ok"], res2)
        self.assertFalse(res2["compliance_ok"])
        self.assertTrue(any("结构轮廓圆弧" in h for h in res2["actionable_hints"]))

    def test_blueprint_normalization_and_smart_drawing_crop(self):
        from PIL import Image, ImageDraw
        # Synthetic framed engineering sheet with generous blank margins + title block
        img = Image.new("RGB", (600, 800), "white")
        draw = ImageDraw.Draw(img)
        draw.rectangle([15, 15, 585, 785], outline="black", width=3)  # outer frame
        draw.rectangle([15, 700, 585, 785], outline="black", width=2)  # title block
        draw.rectangle([150, 220, 450, 520], outline="black", width=4)  # drawing view
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        url = drawing_planner.prepare_drawing_image(buf.getvalue(), max_side=1200, min_side=800)
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))

        # Chain sum reconciliation should promote forgotten sum without shrinking to local depth
        bp = drawing_planner.normalize_blueprint({
            "overall_bbox_mm": [50, 30, 40],
            "view_chains": [
                {"axis": "X", "segments": [20, 35], "rule": "chain_sum"},
                {"axis": "Y", "segments": [30], "rule": "direct"},
                {"axis": "Y", "segments": [4], "rule": "direct"},  # local slot depth must not overwrite 30
                {"axis": "Z", "segments": [50, 32], "rule": "flat_trimmed_thickness"},
            ],
        })
        self.assertEqual(bp["overall_bbox_mm"], [55.0, 30.0, 32.0])
        self.assertEqual(bp["overall_bbox_sorted_mm"], [30.0, 32.0, 55.0])

    def test_feature_tree_repair_uses_multimodal_drawing_and_views_when_attached(self):
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (120, 120), (245, 245, 245)).save(buf, format="PNG")
        sample_png = buf.getvalue()
        tmp_dir = Path(run_web.PROJECT_ROOT) / "output" / "_test_mm_repair_tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            stl_path = tmp_dir / "part.stl"
            _write_binary_stl(stl_path, _box_triangles(50.0, 40.0, 20.0))
            orig_instr = {
                "version": "2.0", "name": "repair_part", "unit": "mm",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front",
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 50, "h": 40}, "depth": 20},
                ],
            }
            fixed_instr = {
                "version": "2.0", "name": "repair_part", "unit": "mm",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front",
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 50, "h": 40}, "depth": 20},
                    {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 10,
                     "positions": [[25, 20]], "through": True},
                ],
            }
            with (
                patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
                patch.object(run_web.workbench_drawings, "preview_page", return_value=sample_png),
                patch.object(part_intake, "complete_vision_json", return_value=fixed_instr) as vision,
                patch.object(part_intake, "complete_text_json") as text_only,
            ):
                r = self.client.post("/api/workbench/feature-tree/repair", headers=MARKER, json={
                    "instruction": orig_instr,
                    "stage": "visual_audit",
                    "step": "视觉 AI 对照原图自检",
                    "message": "缺少中心 Ø10 通孔",
                    "detail": {"discrepancies": ["中心缺少 Ø10 通孔"]},
                    "read_id": "fake-read-id",
                    "page": 1,
                    "stl": "/output/_test_mm_repair_tmp/part.stl",
                })
                self.assertEqual(r.status_code, 200, r.text)
                data = r.json()
                self.assertTrue(data["used_vision"])
                self.assertTrue(data["compliance_ok"])
                self.assertTrue(data["l1_ok"])
                self.assertEqual(len(data["instruction"]["features"]), 2)
                self.assertEqual(vision.call_count, 1)
                text_only.assert_not_called()
                parts = vision.call_args.args[4]
                img_parts = [p for p in parts if p.get("type") == "image_url"]
                # Both original drawing + rendered 4-view sheet attached!
                self.assertEqual(len(img_parts), 2)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_autofix_heals_cusp_270_arcs_and_preserves_internal_boss_after_cut(self):
        from core import compiler, schema as schema_mod
        # Rounded U-shell with accidental clockwise=True (270 deg Pac-Man cusps!) + cavity cut + internal boss
        plan = {
            "version": "2.0", "name": "shell_cusp_fix", "unit": "mm",
            "features": [
                {
                    "id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 15, "merge": False,
                    "profile": {
                        "type": "path", "start": [25, 0],
                        "segments": [
                            {"type": "line", "to": [25, 30]},
                            {"type": "line", "to": [8, 30]},
                            {"type": "arc", "to": [0, 22], "center": [8, 22], "clockwise": True},  # 270 deg cusp!
                            {"type": "line", "to": [0, 8]},
                            {"type": "arc", "to": [8, 0], "center": [8, 8], "clockwise": True},    # 270 deg cusp!
                            {"type": "line", "to": [25, 0]},
                        ],
                    },
                },
                {
                    "id": "F2", "op": "cut", "plane": "front", "from_plane": True, "start_offset": 1, "depth": 14, "reverse": True,
                    "profile": {"type": "rect", "x": 1, "y": 1, "w": 24, "h": 28},
                },
                {
                    "id": "F3", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 15, "merge": True,
                    "profile": {"type": "circle", "cx": 13, "cy": 15, "r": 6},
                },
            ],
        }
        res = instruction_autofix.autofix_instruction(plan)
        self.assertTrue(res["l1_ok"], res)
        self.assertTrue(res["compliance_ok"], res)
        f1_segs = res["instruction"]["features"][0]["profile"]["segments"]
        # Both 270 deg cusps flipped to smooth G1-tangent 90 deg corners (clockwise=False)!
        self.assertFalse(f1_segs[2]["clockwise"])
        self.assertFalse(f1_segs[4]["clockwise"])
        # Internal boss F3 got after=["F2"] so feature_layering executes F1 -> F2 -> F3!
        f3 = res["instruction"]["features"][2]
        self.assertIn("F2", f3.get("after") or [])
        compiled = compiler.compile_plan(schema_mod.validate_instruction(res["instruction"]))
        self.assertEqual(compiled["order"], ["F1", "F2", "F3"])

    def test_autofix_flags_buried_internal_blind_surface_cut(self):
        plan = {
            "version": "2.0", "name": "buried_keyway", "unit": "mm",
            "features": [
                {
                    "id": "F1", "op": "revolve", "plane": "front", "axis": "x", "angle": 360, "merge": False,
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 15},
                },
                {
                    # Starts at y=0 and cuts to y=+3.5 -> completely buried inside [-15, +15]!
                    "id": "F2", "op": "cut", "plane": "top", "from_plane": True,
                    "start_offset": 0, "reverse": True, "depth": 3.5,
                    "profile": {"type": "rect", "x": 38, "y": -3, "w": 24, "h": 6},
                },
            ],
        }
        res = instruction_autofix.autofix_instruction(plan)
        self.assertTrue(res["l1_ok"], res)
        self.assertTrue(any("完全埋藏在实体" in h and "start_offset 设为 15" in h for h in res["actionable_hints"]), res)

    def test_api_llm_fast_mode_single_shot_and_fallback_plus_ui_controls(self):
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (80, 80), (245, 245, 245)).save(buf, format="PNG")
        sample_png = buf.getvalue()
        valid_plan = {
            "version": "2.0", "name": "fast_plate", "unit": "mm",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 50, "h": 40}, "depth": 10},
            ],
        }
        bad_fillet_plan = {
            "version": "2.0", "name": "bad_fast", "unit": "mm",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 50, "h": 40}, "depth": 10},
                {"id": "R1", "op": "fillet", "target": "F1.vertical_corners", "radius": 19},
            ],
        }
        blueprint = {
            "part_name": "回退零件", "part_type": "prismatic", "unit": "mm",
            "dimensions_read": ["50", "40", "10"],
            "view_chains": [
                {"axis": "X", "segments": [50], "rule": "direct"},
                {"axis": "Y", "segments": [40], "rule": "direct"},
                {"axis": "Z", "segments": [10], "rule": "direct"},
            ],
            "overall_bbox_mm": [50, 40, 10], "features_plan": [],
        }

        # 1. Fast mode succeeds in 1 call (saves Stage-1 blueprint + repair calls)
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
            patch.object(run_web.workbench_drawings, "preview_page", return_value=sample_png),
            patch.object(part_intake, "complete_vision_json", return_value=valid_plan) as vision,
        ):
            r = self.client.post("/api/llm", headers=MARKER, json={
                "text": "按原图建模", "read_id": "fake-read-id", "page": 1, "fast_mode": True,
            })
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertEqual(vision.call_count, 1)
            self.assertTrue(data["fast_mode_hit"])
            self.assertTrue(data["l1_ok"])
            self.assertTrue(data["compliance_ok"])

        # 2. Fast mode falls back seamlessly to Stage 1 Blueprint + Stage 2 when 1-shot fails GB compliance
        with (
            patch.object(run_web._AI_SETTINGS, "load", return_value=self.profile),
            patch.object(run_web.workbench_drawings, "preview_page", return_value=sample_png),
            patch.object(part_intake, "complete_vision_json", side_effect=[bad_fillet_plan, blueprint, valid_plan]) as vision2,
        ):
            r2 = self.client.post("/api/llm", headers=MARKER, json={
                "text": "按原图建模", "read_id": "fake-read-id", "page": 1, "fast_mode": True,
            })
            self.assertEqual(r2.status_code, 200, r2.text)
            data2 = r2.json()
            self.assertEqual(vision2.call_count, 3)
            self.assertFalse(data2["fast_mode_hit"])
            self.assertTrue(data2["compliance_ok"])

        # 3. Workbench HTML exposes v1.1.x one-click auto closed-loop, direct image upload, inline 4-view card, model presets, and guard fail-fast
        html = self.client.get("/").text
        for dom_id in (
            'id="advancedAutoLoop"', 'id="advancedStopLoop"', 'id="advancedFastMode"',
            'id="advancedMaxLoopRounds"', 'id="advancedViewsCard"', 'id="advancedViewsImg"',
            'id="advancedLoopLog"', 'id="modelPresets"',
            'id="workshopUploadBtn"', 'id="workshopImageInput"', 'id="workshopImageBar"',
            'async function uploadWorkshopDrawing(',
            'function isNonGeometryBuildError(', 'OTHER_PYTHON_WORKER',
        ):
            self.assertIn(dom_id, html)

        # 4. Direct workshop image upload calls /api/workbench/drawing-reads/prepare (zero LLM calls)
        import base64
        prep = self.client.post(
            "/api/workbench/drawing-reads/prepare",
            headers={"X-AIMR-Drawing": "1"},
            json={"drawing": {"name": "workshop_sample.png", "content": base64.b64encode(sample_png).decode("ascii")}},
        )
        self.assertEqual(prep.status_code, 200, prep.text)
        self.assertTrue(prep.json().get("read_id"))

    def test_autofix_detects_revolve_wall_breach_and_allows_valid_hollow_revolve(self):
        from core import drawing_planner

        # Severed valve-body failure: F1 outer wall R=64 / R=40 cut through by F3 R=64 / R=44
        severed = {
            "version": "2.0", "name": "severed_body", "unit": "mm",
            "features": [
                {
                    "id": "F1", "op": "revolve", "plane": "front", "axis": {"kind": "y"}, "angle": 360,
                    "profile": {
                        "type": "path", "start": [0, -92],
                        "segments": [
                            {"type": "line", "to": [103, -92]}, {"type": "line", "to": [103, -76]},
                            {"type": "line", "to": [40, -76]}, {"type": "line", "to": [40, -40]},
                            {"type": "line", "to": [64, -40]}, {"type": "line", "to": [64, 140]},
                            {"type": "line", "to": [76, 140]}, {"type": "line", "to": [76, 160]},
                            {"type": "line", "to": [0, 160]}, {"type": "line", "to": [0, -92]},
                        ],
                    },
                },
                {
                    "id": "F3", "op": "cut_revolve", "plane": "front", "axis": {"kind": "y"},
                    "verification_checks": ["VC1"],
                    "profile": {
                        "type": "path", "start": [0, 160],
                        "segments": [
                            {"type": "line", "to": [54, 160]}, {"type": "line", "to": [54, 140]},
                            {"type": "line", "to": [64, 140]}, {"type": "line", "to": [64, -40]},
                            {"type": "line", "to": [44, -40]}, {"type": "line", "to": [44, -76]},
                            {"type": "line", "to": [0, -76]}, {"type": "line", "to": [0, 160]},
                        ],
                    },
                },
            ],
        }
        bad = instruction_autofix.autofix_instruction(severed)
        self.assertFalse(bad["l1_ok"])
        self.assertTrue(any(i.get("code") == "REVOLVE_CUT_WALL_BREACH" for i in bad["l1_issues"]))
        self.assertTrue(any("切穿外壁" in h for h in bad["actionable_hints"]))
        self.assertTrue(drawing_planner._needs_further_repair(bad, None))

        # Valid thick-walled hollow part (outer R=51/44, bore R=37.5 -> >= 6.5mm wall everywhere)
        valid_hollow = {
            "version": "2.0", "name": "valid_seat", "unit": "mm",
            "features": [
                {
                    "id": "F1", "op": "revolve", "plane": "front", "axis": {"kind": "y"}, "angle": 360,
                    "profile": {
                        "type": "path", "start": [0, 0],
                        "segments": [
                            {"type": "line", "to": [44, 0]}, {"type": "line", "to": [44, 34]},
                            {"type": "line", "to": [51, 34]}, {"type": "line", "to": [51, 40]},
                            {"type": "line", "to": [0, 40]}, {"type": "line", "to": [0, 0]},
                        ],
                    },
                },
                {
                    "id": "F2", "op": "cut_revolve", "plane": "front", "axis": {"kind": "y"},
                    "verification_checks": ["VC1"],
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 37.5, "h": 40},
                },
            ],
        }
        good = instruction_autofix.autofix_instruction(valid_hollow)
        self.assertFalse(any(i.get("code") == "REVOLVE_CUT_WALL_BREACH" for i in good["l1_issues"]))

        # Valid external groove cut_revolve (shaft R=15, groove R=[10, 15] -> 10mm core intact)
        valid_groove = {
            "version": "2.0", "name": "grooved_shaft", "unit": "mm",
            "features": [
                {
                    "id": "F1", "op": "revolve", "plane": "front", "axis": {"kind": "x"}, "angle": 360,
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 15},
                },
                {
                    "id": "F2", "op": "cut_revolve", "plane": "front", "axis": {"kind": "x"},
                    "verification_checks": ["VC1"],
                    "profile": {"type": "rect", "x": 40, "y": 10, "w": 10, "h": 5},
                },
            ],
        }
        good2 = instruction_autofix.autofix_instruction(valid_groove)
        self.assertFalse(any(i.get("code") == "REVOLVE_CUT_WALL_BREACH" for i in good2["l1_issues"]))

        # Hollow vertical sleeve standing on y=0 keeps axis='y' (not flipped to 'x') & decorative cosmetic_thread stripped
        hollow_ring_plus_thread = {
            "version": "2.0", "name": "hollow_ring", "unit": "mm",
            "features": [
                {
                    "id": "F1", "op": "revolve", "plane": "front", "axis": "y", "angle": 360,
                    "profile": {
                        "type": "path", "start": [37.5, 0],
                        "segments": [
                            {"type": "line", "to": [44, 0]}, {"type": "line", "to": [44, 40]},
                            {"type": "line", "to": [51, 40]}, {"type": "line", "to": [51, 46]},
                            {"type": "line", "to": [37.5, 46]}, {"type": "line", "to": [37.5, 0]},
                        ],
                    },
                },
                {"id": "T1", "op": "cosmetic_thread", "target": "F1", "spec": "M25x1.5"},
            ],
        }
        ring_res = instruction_autofix.autofix_instruction(hollow_ring_plus_thread)
        self.assertTrue(ring_res["l1_ok"], ring_res)
        self.assertEqual(ring_res["instruction"]["features"][0]["axis"], "y")
        self.assertEqual(len(ring_res["instruction"]["features"]), 1)
        self.assertEqual(sorted(ring_res["expected_dims_mm"]), [46.0, 102.0, 102.0])

        # Inward-biting 180° semicircular flange ears flipped outward
        lozenge_inward = {
            "version": "2.0", "name": "lozenge_flange", "unit": "mm",
            "features": [
                {
                    "id": "F1", "op": "extrude", "plane": "top", "depth": 13, "merge": False,
                    "profile": {
                        "type": "path", "start": [-38, 13],
                        "segments": [
                            {"type": "arc", "to": [-38, -13], "center": [-38, 0], "clockwise": True},
                            {"type": "line", "to": [-12.5, -21.650635]},
                            {"type": "arc", "to": [12.5, -21.650635], "center": [0, 0], "clockwise": False},
                            {"type": "line", "to": [38, -13]},
                            {"type": "arc", "to": [38, 13], "center": [38, 0], "clockwise": True},
                            {"type": "line", "to": [12.5, 21.650635]},
                            {"type": "arc", "to": [-12.5, 21.650635], "center": [0, 0], "clockwise": False},
                            {"type": "line", "to": [-38, 13]},
                        ],
                    },
                },
            ],
        }
        loz_res = instruction_autofix.autofix_instruction(lozenge_inward)
        self.assertTrue(loz_res["l1_ok"], loz_res)
        self.assertEqual(sorted(loz_res["expected_dims_mm"]), [13.0, 50.0, 102.0])

    def test_drawing_crop_endpoint_creates_lossless_cropped_read_and_exposes_modal(self):
        import base64
        import io
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (400, 200), (240, 244, 248)).save(buf, format="PNG")
        prep = self.client.post(
            "/api/workbench/drawing-reads/prepare",
            headers={"X-AIMR-Drawing": "1"},
            json={"drawing": {"name": "multi_sheet.png", "content": base64.b64encode(buf.getvalue()).decode("ascii")}},
        )
        self.assertEqual(prep.status_code, 200, prep.text)
        src_id = prep.json()["read_id"]

        # Missing header blocked
        no_hdr = self.client.post(
            f"/api/workbench/drawing-reads/{src_id}/crop",
            json={"page": 1, "x": 0.25, "y": 0.1, "w": 0.5, "h": 0.8},
        )
        self.assertEqual(no_hdr.status_code, 403)

        # Too-small crop rejected
        tiny = self.client.post(
            f"/api/workbench/drawing-reads/{src_id}/crop",
            headers={"X-AIMR-Drawing": "1"},
            json={"page": 1, "x": 0.1, "y": 0.1, "w": 0.005, "h": 0.5},
        )
        self.assertEqual(tiny.status_code, 422)

        # Valid lossless crop
        cropped = self.client.post(
            f"/api/workbench/drawing-reads/{src_id}/crop",
            headers={"X-AIMR-Drawing": "1"},
            json={"page": 1, "x": 0.25, "y": 0.1, "w": 0.5, "h": 0.8},
        )
        self.assertEqual(cropped.status_code, 200, cropped.text)
        cdata = cropped.json()
        new_id = cdata["read_id"]
        self.assertNotEqual(new_id, src_id)
        self.assertEqual(cdata["pages"], 1)
        self.assertTrue(str(cdata["drawing"]).endswith("_crop.png"))
        crop_path, _ = run_web.workbench_drawings.original_file(run_web._TASKS, new_id)
        with Image.open(crop_path) as cim:
            self.assertEqual(cim.size, (200, 160))

        # Modal & crop buttons exist in HTML
        html = self.client.get("/").text
        for token in (
            'id="workshopCropDialog"', 'id="featureDrawingCropBtn"',
            'id="featureDrawingRestoreBtn"', 'id="workshopCropBtn"',
            'id="featureDrawingMultiHint"', 'async function openWorkshopCropDialog(',
        ):
            self.assertIn(token, html)


if __name__ == "__main__":
    unittest.main()
