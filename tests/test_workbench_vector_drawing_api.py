"""API regression tests for offline vector planning and visual augmentation."""
import io
from pathlib import Path
import unittest
from unittest.mock import patch

import run_web
from fastapi.testclient import TestClient
from PIL import Image

from core import llm_client, occ_acceptance, occ_builder, part_intake, part_task, schema
from drawing.production_drawing import render_production_drawing_pdf
from tests.test_workbench_vector_drawing_parser import _source_instruction, _test_directory, _unscaled_plate
from tests.test_workbench_vector_drawing_pipeline import _blueprint, _packed, _plate_dxf, _raster_pdf


class VectorDrawingApiTests(unittest.TestCase):
    endpoint = "/api/workbench/drawing-reads"
    headers = {"X-AIMR-Drawing": "1"}

    @classmethod
    def setUpClass(cls):
        cls.root = cls.enterClassContext(_test_directory())
        instruction = _source_instruction(False)
        built = occ_builder.build_part_occ(instruction, project_root=cls.root, out_dir=cls.root / "source")
        drawing = render_production_drawing_pdf(
            part_name=instruction["name"], drawing_no="M3-120", material="Q235B", step_path=built["step"],
            instruction=instruction, export_dxf=True, render_png_preview=False,
            out_dir=cls.root / "drawings", project_root=cls.root)
        cls.files = {kind: Path(drawing[f"{kind}_path"]).read_bytes() for kind in ("dxf", "pdf")}

    def setUp(self):
        scratch = self.enterContext(_test_directory())
        self.store = part_task.TaskStore(scratch / "tasks")
        self.enterContext(patch.object(run_web, "_TASKS", self.store))
        self.client = self.enterContext(TestClient(
            run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000)))
        self.settings = self.enterContext(patch.object(run_web._AI_SETTINGS, "load", return_value=None))
        self.enterContext(patch.object(llm_client, "_load_credentials", return_value=(None, None, None)))
        self.vision = self.enterContext(patch.object(
            part_intake, "complete_vision_json", side_effect=AssertionError("unexpected vision request")))
        self.text = self.enterContext(patch.object(
            part_intake, "complete_text_json", side_effect=AssertionError("unexpected text request")))

    def upload(self, name, data):
        response = self.client.post(self.endpoint + "/prepare", json={"drawing": _packed(name, data)},
                                    headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def vector_plan(self, record, **kw):
        return self.client.post(f"{self.endpoint}/{record['read_id']}/vector-plan", headers=self.headers, **kw)

    def test_upload_vector_formats_and_preview_jpeg(self):
        for kind, data in self.files.items():
            with self.subTest(kind=kind):
                record = self.upload(f"plate.{kind}", data)
                summary = record["vector_summary"]
                self.assertEqual(summary["source_kind"], kind)
                self.assertTrue(summary["can_reconstruct_offline"])
                self.assertEqual(summary["circle_count"], 4)
                self.assertEqual(summary["hole_count"], 4)
                saved = self.client.get(f"{self.endpoint}/{record['read_id']}", headers=self.headers)
                self.assertEqual(saved.json()["vector_summary"], summary)
                preview = self.client.get(f"{self.endpoint}/{record['read_id']}/preview/1", headers=self.headers)
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview.headers["content-type"], "image/jpeg")
                with Image.open(io.BytesIO(preview.content)) as image:
                    image.verify()
                    self.assertEqual(image.format, "JPEG")
        self.vision.assert_not_called()

    def test_vector_plan_has_no_key_and_produces_accepted_step(self):
        for kind, data in self.files.items():
            with self.subTest(kind=kind):
                record = self.upload(f"plate.{kind}", data)
                # Exercise the optional body on the PDF and the empty-body path on DXF.
                response = self.vector_plan(record, **({"json": {"page": 1, "part_name": "API plate"}}
                                                        if kind == "pdf" else {}))
                self.assertEqual(response.status_code, 200, response.text)
                plan = response.json()
                self.assertTrue(plan["ok"])
                self.assertTrue(plan["vector_offline_used"])
                self.assertTrue(plan["l1_ok"])
                self.assertEqual(plan["llm_calls"], 0)
                self.assertEqual(plan["blueprint"]["overall_bbox_mm"], [120, 80, 16])
                schema.validate_instruction(plan["instruction"])
                built = occ_builder.build_part_occ(
                    plan["instruction"], geometry_requirements=plan["geometry_requirements"],
                    project_root=self.root, out_dir=self.root / f"api_{kind}")
                acceptance = occ_acceptance.evaluate_step_acceptance(
                    built["step"], instruction=plan["instruction"], requirements=plan["geometry_requirements"])
                self.assertEqual(acceptance["status"], "PASS", acceptance["failures"])
        self.vision.assert_not_called()
        self.text.assert_not_called()
        self.settings.assert_not_called()

    def test_llm_vector_fast_path_never_reads_model_settings(self):
        record = self.upload("plate.dxf", self.files["dxf"])
        for headers in ({}, {"X-AIMR-AI-Settings": "1"}):
            with self.subTest(headers=headers):
                response = self.client.post("/api/llm", headers=headers, json={
                    "text": "请严格按原图建模。", "read_id": record["read_id"],
                })
                self.assertEqual(response.status_code, 200, response.text)
                plan = response.json()
                self.assertEqual(plan["effective_model"], "vector_offline_deterministic")
                self.assertTrue(plan["vector_offline_used"])
                self.assertTrue(plan["vector_augmented"])
                self.assertEqual(plan["llm_calls"], 0)
                self.assertFalse(plan["failover_used"])
                self.assertEqual(plan["geometry_requirements"]["expected_total_holes"], 4)
        disabled = self.client.post("/api/llm", json={
            "text": "", "read_id": record["read_id"], "allow_offline_vector": False,
        })
        self.assertEqual(disabled.status_code, 400, disabled.text)
        self.assertIn("已关闭离线矢量重建", disabled.json()["detail"])
        self.settings.assert_not_called()
        self.vision.assert_not_called()

    def test_vector_guards_raster_downgrade_and_origin(self):
        missing = self.upload("missing.dxf", _unscaled_plate().encode("utf-8"))
        raster = self.upload("scan.pdf", _raster_pdf())
        for record in (missing, raster):
            with self.subTest(record=record["read_id"]):
                response = self.vector_plan(record)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertFalse(response.json()["vector_offline_used"])
                self.assertTrue(response.json()["reason"])
        self.assertTrue(any("thickness" in item for item in self.vector_plan(missing).json()["missing_dimensions"]))
        image = io.BytesIO()
        Image.new("RGB", (96, 64), "white").save(image, "PNG")
        bitmap = self.upload("scan.png", image.getvalue())
        self.assertIn("位图图片", self.vector_plan(bitmap).json()["reason"])
        response = self.client.post("/api/llm", json={"read_id": bitmap["read_id"], "text": "按图建模"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("未配置 AI 密钥", response.json()["detail"])
        conflict = self.upload("conflict.dxf", _plate_dxf(front_width=110))
        response = self.client.post("/api/llm", json={"read_id": conflict["read_id"], "text": ""})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("跨视图尺寸或比例冲突", response.json()["detail"])
        self.assertIn("110", response.json()["detail"])
        denied = self.client.post(f"{self.endpoint}/{missing['read_id']}/vector-plan",
                                  headers={**self.headers, "Origin": "https://foreign.invalid"})
        self.assertEqual(denied.status_code, 403)
        self.vision.assert_not_called()
        self.text.assert_not_called()

    def test_llm_hybrid_passes_original_geometry_to_both_visual_stages(self):
        record = self.upload("complex.dxf", _plate_dxf(extra_line=True))
        self.vision.side_effect = [_blueprint(), _source_instruction(False)]
        response = self.client.post("/api/llm", headers={"Authorization": "Bearer mock-vision"}, json={
            "text": "按原图建模", "read_id": record["read_id"], "page": 1,
            "provider": "deepseek", "model": "vision-fixture", "fast_mode": True,
        })
        self.assertEqual(response.status_code, 200, response.text)
        plan = response.json()
        self.assertTrue(plan["vector_augmented"])
        self.assertFalse(plan["vector_offline_used"])
        self.assertEqual(plan["llm_calls"], 2)
        self.assertEqual(self.vision.call_count, 2)
        self.text.assert_not_called()
        for call in self.vision.call_args_list:
            prompt = call.args[4][0]["text"]
            self.assertIn("矢量图纸原生提取几何与标注", prompt)
            self.assertIn("模型中心 (18, 16)", prompt)


if __name__ == "__main__":
    unittest.main()
