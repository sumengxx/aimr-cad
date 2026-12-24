"""Regression coverage for vector upload and drawing-planner routing."""
from base64 import b64encode
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops
import pymupdf

from tests.test_workbench_vector_drawing_parser import _source_instruction, _test_directory

from core import drawing_planner, occ_acceptance, occ_builder, part_intake, part_task, workbench_drawings
from drawing.dxf_drawing import DxfDrawingWriter
from drawing.production_drawing import render_production_drawing_pdf


def _packed(name, data):
    return {"name": name, "content": b64encode(data).decode("ascii")}


def _plate_dxf(*, front_width=120, extra_line=False, front_hole=False):
    writer = DxfDrawingWriter()
    writer.add_rect(30, 40, 120, 80, "OUTLINE")
    writer.add_rect(30, 155, front_width, 16, "OUTLINE")
    writer.add_rect(176, 155, 80, 16, "OUTLINE")
    for x, y in ((48, 56), (132, 56), (48, 104), (132, 104)):
        writer.add_circle(x, y, 5)
    writer.add_text(32, 127, "4×Ø10 通孔", layer="DIM")
    if extra_line:
        writer.add_line(57, 70, 65, 79, "OUTLINE")
    if front_hole:
        writer.add_circle(65, 163, 3)
    return writer.to_dxf_string().encode("utf-8")


def _blueprint():
    return {"part_name": "Fixture plate", "unit": "mm", "overall_bbox_mm": [120, 80, 16],
            "dimensions_read": ["120 mm", "80 mm", "16 mm"], "features_plan": []}


def _raster_pdf():
    out = BytesIO()
    Image.new("RGB", (100, 80), "white").save(out, "JPEG")
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_image(page.rect, stream=out.getvalue())
        return doc.tobytes()


class VectorDrawingPipelineTests(unittest.TestCase):
    provider = {"provider": "deepseek", "model": "vision-fixture", "authorization": ""}

    @classmethod
    def setUpClass(cls):
        cls.scratch = cls.enterClassContext(_test_directory())
        instruction = _source_instruction(False)
        built = occ_builder.build_part_occ(instruction, project_root=cls.scratch, out_dir=cls.scratch / "source")
        drawing = render_production_drawing_pdf(
            part_name=instruction["name"], drawing_no="M2-PLATE", material="Q235B",
            step_path=built["step"], instruction=instruction, export_dxf=True,
            render_png_preview=False, project_root=cls.scratch, out_dir=cls.scratch / "drawing")
        cls.paths = {kind: Path(drawing[f"{kind}_path"]) for kind in ("dxf", "pdf")}
        cls.sw_solver_calls = drawing["sw_solver_calls"]

    def test_native_upload_preview_local_text_and_rejected_fake_dxf(self):
        store = part_task.TaskStore(self.scratch / "tasks")
        for kind, path in self.paths.items():
            with self.subTest(kind=kind):
                prepared = workbench_drawings.prepare(store, _packed(path.name, path.read_bytes()), None)
                read_id = prepared["read_id"]
                summary = workbench_drawings.saved_read(store, read_id)["vector_summary"]
                self.assertEqual(prepared["vector_summary"], summary)
                self.assertEqual(summary["source_kind"], kind)
                self.assertTrue(summary["can_reconstruct_offline"])
                self.assertEqual(summary["unit"], "mm")
                self.assertEqual(summary["circle_count"], 4)
                jpeg = workbench_drawings.preview_page(store, read_id, 1)
                with Image.open(BytesIO(jpeg)) as image:
                    self.assertEqual(image.format, "JPEG")
                    if kind == "dxf":
                        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
                    white = Image.new("RGB", image.size, "white")
                    self.assertIsNotNone(ImageChops.difference(image, white).getbbox())
                reading = workbench_drawings.local_text(store, read_id, [1], "M2-PLATE", None)
                self.assertIn("Ø10", reading["vector_ir_summary"])
                self.assertIn("模型中心", reading["vector_ir_summary"])
                self.assertTrue(reading["vector_offline_plan"]["can_reconstruct_offline"])
                other_part = workbench_drawings.local_text(store, read_id, [1], "OTHER", None)
                self.assertFalse(other_part["vector_offline_plan"]["can_reconstruct_offline"])
                if kind == "dxf":
                    crop = {"x": 0.1, "y": 0.1, "w": 0.4, "h": 0.4}
                    cropped = workbench_drawings.crop_to_new_read(store, read_id, 1, crop)
                    new_file, _ = workbench_drawings.original_file(store, cropped["read_id"])
                    self.assertEqual(new_file.suffix, ".png")
                    self.assertNotEqual(workbench_drawings.preview_page(store, cropped["read_id"], 1), jpeg)
                    scoped = workbench_drawings.local_text(store, read_id, [1], "", {**crop, "page": 1})
                    self.assertFalse(scoped["vector_offline_plan"]["can_reconstruct_offline"])
        with self.assertRaisesRegex(ValueError, "DXF.*二进制"):
            workbench_drawings.prepare(store, _packed("fake.dxf", b"AutoCAD Binary DXF\r\n\x1a\x00"), None)
        with self.assertRaisesRegex(ValueError, "DXF"):
            workbench_drawings.prepare(store, _packed("fake.dxf", b"0\nSECTION\n2\nHEADER\n0\nEOF\n"), None)

    def test_real_vector_sources_bypass_cloud_and_build_accepted_step(self):
        self.assertEqual(self.sw_solver_calls, 0)
        with patch.object(part_intake, "complete_vision_json", side_effect=AssertionError("must not call cloud VLM")) as vlm:
            for kind, path in self.paths.items():
                with self.subTest(kind=kind):
                    direct = drawing_planner.plan_from_vector_drawing(path.read_bytes(), filename=path.name)
                    automatic = drawing_planner.plan_from_drawing(path, user_text="请严格按原图建模。", **self.provider)
                    from_bytes = drawing_planner.plan_from_drawing(path.read_bytes(), **self.provider)
                    from_sidecar = drawing_planner.plan_from_drawing(
                        b"unused preview", vector_source=path, **self.provider)
                    for result in (direct, automatic, from_bytes, from_sidecar):
                        self.assertTrue(result["ok"], result["reason"])
                        self.assertTrue(result["vector_offline_used"])
                        self.assertEqual(result["mode"], "vector_offline_deterministic")
                        self.assertEqual(result["llm_calls"], 0)
                        self.assertEqual(result["blueprint"]["overall_bbox_mm"], [120, 80, 16])
                        self.assertTrue(result["dimension_completeness"]["complete"])
                        self.assertEqual(result["instruction"], direct["instruction"])
                    requirements = automatic["geometry_requirements"]
                    built = occ_builder.build_part_occ(
                        automatic["instruction"], geometry_requirements=requirements,
                        project_root=self.scratch, out_dir=self.scratch / f"reconstructed_{kind}")
                    acceptance = occ_acceptance.evaluate_step_acceptance(
                        built["step"], requirements=requirements, instruction=automatic["instruction"])
                    self.assertEqual(acceptance["status"], "PASS", acceptance["failures"])
            vlm.assert_not_called()

    def test_mixed_mode_injects_full_vector_evidence_in_both_prompts(self):
        for data, kwargs in (
            (_plate_dxf(extra_line=True), {"fast_mode": True}),
            (_plate_dxf(), {"user_text": "新增图上没有的额外孔"}),
            (_plate_dxf(), {"allow_offline_vector": False}),
        ):
            with self.subTest(options=kwargs), patch.object(
                part_intake, "complete_vision_json", side_effect=[_blueprint(), _source_instruction(False)],
            ) as vlm:
                planned = drawing_planner.plan_from_drawing(data, max_repairs=0, **self.provider, **kwargs)
                self.assertEqual(planned["mode"], "vector_augmented_vlm")
                self.assertTrue(planned["vector_augmented"])
                self.assertFalse(planned["vector_offline_used"])
                self.assertTrue(planned["l1_ok"])
                self.assertEqual(vlm.call_count, 2)
                for call in vlm.call_args_list:
                    parts = call.args[4]
                    prompt = parts[0]["text"]
                    self.assertIn("矢量图纸原生提取几何与标注，优先以其精确数值与坐标为准", prompt)
                    self.assertIn("模型中心 (18, 16)", prompt)
                    self.assertIn("4×Ø10 通孔", prompt)
                    self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
                    if kwargs.get("user_text"):
                        self.assertIn(kwargs["user_text"], prompt)

    def test_dimension_conflicts_block_and_raster_pdf_keeps_visual_pipeline(self):
        with patch.object(part_intake, "complete_vision_json", side_effect=AssertionError("must not call cloud VLM")) as vlm:
            for allow_offline in (True, False):
                blocked = drawing_planner.plan_from_drawing(
                    _plate_dxf(front_width=110), allow_offline_vector=allow_offline, **self.provider)
                self.assertFalse(blocked["ok"])
                self.assertEqual(blocked["llm_calls"], 0)
                self.assertEqual(blocked["instruction"]["features"], [])
                self.assertEqual(blocked["l1_issues"][0]["code"], "DRAWING_DIMENSION_CONFLICT")
                self.assertIn("110", " ".join(blocked["blueprint"]["dimension_conflicts"]))
                self.assertIn("120", " ".join(blocked["blueprint"]["dimension_conflicts"]))
            multi_face = drawing_planner.plan_from_drawing(
                _plate_dxf(front_width=110, front_hole=True), **self.provider)
            self.assertEqual(multi_face["mode"], "vector_dimension_conflict")
            self.assertIn("跨视图 X", multi_face["reason"])
            vlm.assert_not_called()
        with patch.object(part_intake, "complete_vision_json",
                          side_effect=[_blueprint(), _source_instruction(False)]) as vlm:
            result = drawing_planner.plan_from_drawing(_raster_pdf(), max_repairs=0, **self.provider)
            self.assertTrue(result["l1_ok"])
            self.assertFalse(result["vector_augmented"])
            self.assertFalse(result["vector_offline_used"])
            self.assertEqual(result["vector_summary"]["mode"], "raster_only")
            self.assertEqual(vlm.call_count, 2)
            for call in vlm.call_args_list:
                self.assertNotIn("矢量图纸原生提取", call.args[4][0]["text"])
                self.assertTrue(call.args[4][1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))


if __name__ == "__main__":
    unittest.main()
