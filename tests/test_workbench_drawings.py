"""Test file intake and the source-bound handoff to the existing native worker."""

from base64 import b64encode
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run_web
from fastapi.testclient import TestClient
from PIL import Image
import pymupdf

from core import part_intake, part_task, workflow_runner
from core.workbench_ai_settings import AISettings


PARAMS = dict(length=120, width=70, thickness=8, pitch_x=96, pitch_y=48, bolt_d=6.5)


def packed(name, data):
    return {"name": name, "content": b64encode(data).decode("ascii")}


def evidence(parameters=PARAMS, **updates):
    return dict(family=part_task.PLATE, unit="mm", blockers=[], fields={
        key: dict(value=value, page=1, view="主视图", mark=f"{value} mm")
        for key, value in parameters.items()
    }) | updates


class DrawingWorkbenchTests(unittest.TestCase):
    endpoint = "/api/workbench/drawing-reads"
    headers = {"X-AIMR-Drawing": "1", "Authorization": "Bearer local-drawing-fixture"}

    def setUp(self):
        scratch = Path(self.enterContext(tempfile.TemporaryDirectory(dir=workflow_runner.ROOT / "output")))
        self.store = part_task.TaskStore(scratch / "tasks")
        self.enterContext(patch.object(run_web, "_TASKS", self.store))
        self.enterContext(patch.object(run_web, "_AI_SETTINGS", AISettings(scratch / "settings.bin")))
        self.client = self.enterContext(TestClient(run_web.app, base_url="http://127.0.0.1:8621"))
        self.complete = self.enterContext(patch.object(part_intake, "_complete", return_value=evidence()))
        with pymupdf.open() as doc:
            page = doc.new_page(width=650, height=450)
            page.insert_text((50, 100), "120 x 70 x 8 mm; 4 HOLES, 6.5 THRU; PITCH 96 x 48")
            self.pdf = doc.tobytes()
        self.payload = {
            "provider": "deepseek", "model": "vision-fixture", "consent": True,
            "drawing": packed("drawing.pdf", self.pdf),
        }

    def read(self, **changes):
        return self.client.post(self.endpoint, json=self.payload | changes, headers=self.headers)

    def confirm(self, record, parameters=PARAMS, reviewed=True):
        return self.client.post(self.endpoint + "/" + record["read_id"] + "/confirm",
                                json={"parameters": parameters, "reviewed": reviewed}, headers=self.headers)

    def test_pdf_and_reference_document_bind_original_files_to_native_plan(self):
        response = self.read(reference=packed("model-notes.txt", b"Original plate reference size: 120 mm"))
        self.assertEqual(response.status_code, 200, response.text)
        read = response.json()
        self.assertEqual(read["reference_kind"], "document")
        self.assertEqual(len(read["dimensions"]), 6)
        _, _, key, _, content = self.complete.call_args.args
        self.assertEqual(key, "local-drawing-fixture")
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertIn("120 mm", content[-1]["text"])
        self.assertEqual(self.confirm(read, reviewed=False).status_code, 422)
        self.assertEqual(self.confirm(read, parameters=PARAMS | {"pitch_x": 119}).status_code, 422)
        response = self.confirm(read)
        self.assertEqual(response.status_code, 200, response.text)
        task = response.json()
        self.assertEqual((task["status"], task["family_source"]), ("confirmed", "drawing_review"))
        self.assertEqual(task["task_id"], self.confirm(read).json()["task_id"])
        folder = self.store.directory(task["task_id"]) / "v1"
        confirmed = workflow_runner.read(folder / "confirmed_input.json")
        self.assertEqual(confirmed["parameters"], PARAMS)
        sources = confirmed["drawing_sources"]
        self.assertEqual(len(sources), 3)
        self.assertEqual((workflow_runner.ROOT / sources[0]["path"]).read_bytes(), self.pdf)
        self.assertEqual(workflow_runner.read(folder / "plan.json")["requirements"]["sources"][1:], sources)
        for source in sources:
            self.assertEqual(workflow_runner.sha(workflow_runner.ROOT / source["path"]), source["sha256"])
        with patch.dict("os.environ", {"AIMR_NATIVE_PID": "2468"}), patch.object(
            run_web.app.state.native_queue, "submit",
        ) as queue:
            queued = self.client.post("/api/part-tasks/" + task["task_id"] + "/run", json={"version": 1})
            self.assertEqual(queued.status_code, 200, queued.text)
            self.assertEqual(queued.json()["status"], "queued")
            self.assertEqual(queue.call_args.args[2], 2468)

    def test_image_cad_reference_stays_local_and_tampering_blocks_confirm(self):
        blob = BytesIO()
        Image.new("RGB", (128, 96), "white").save(blob, "PNG")
        cad = b"ISO-10303-21;\nHEADER;\nTEST-PRIVATE-CAD;\n"
        response = self.read(drawing=packed("drawing.png", blob.getvalue()), reference=packed("baseline.step", cad))
        self.assertEqual(response.status_code, 200, response.text)
        read = response.json()
        self.assertEqual(read["reference_kind"], "cad_reference")
        self.assertEqual(len(self.complete.call_args.args[-1]), 2)
        stored = self.store.root / "drawing-reads" / read["read_id"] / "reference.step"
        self.assertEqual(stored.read_bytes(), cad)
        stored.write_bytes(cad + b"change")
        self.assertEqual(self.confirm(read).status_code, 409)

    def test_missing_dimensions_stay_blank_and_conflicts_block_handoff(self):
        self.complete.return_value = evidence({"length": 120})
        read = self.read().json()
        fields = {row["id"]: row["evidence"] for row in read["dimensions"]}
        self.assertIsNone(fields["thickness"])
        self.assertEqual(self.confirm(read, {"length": 120}).status_code, 422)
        self.complete.return_value = evidence(blockers=["参考资料厚度与图纸冲突"])
        conflict = self.read()
        self.assertEqual(conflict.status_code, 200, conflict.text)
        self.assertEqual(self.confirm(conflict.json()).status_code, 422)
        self.complete.return_value = evidence({"length": 120})
        self.complete.return_value["fields"]["length"]["mark"] = "125 mm"
        self.assertEqual(self.read().status_code, 502)

    def test_unsupported_part_preserves_original_annotations_without_assuming_units(self):
        annotations = [
            {"label": "压配盲孔", "page": 1, "view": "轴详图", "mark": "Ø6PF"},
            {"label": "轴身长度", "page": 1, "view": "轴详图", "mark": "110"},
            {"label": "端部外螺纹", "page": 1, "view": "轴详图", "mark": "M6"},
        ]
        self.complete.return_value = evidence({}, family=None, unit=None, annotations=annotations,
                                              part_number="1-01.4")
        response = self.read(pages=[1], part_number="1-01.4")
        self.assertEqual(response.status_code, 200, response.text)
        read = response.json()
        self.assertEqual(read["annotations"], annotations)
        self.assertEqual(read["dimensions"], [])
        self.assertIsNone(read["unit"])
        self.assertEqual(self.confirm(read, {}).status_code, 422)
        stored = self.client.get(f"{self.endpoint}/{read['read_id']}", headers=self.headers).json()
        self.assertEqual(stored["analysis"]["annotations"], annotations)
        self.assertEqual(len(self.complete.call_args.args[-1]), 2)
        annotations[0]["page"] = 2
        self.assertEqual(self.read(pages=[1], part_number="1-01.4").status_code, 502)

    def test_round_flange_compiles_into_native_part_features(self):
        params = dict(outer_d=100, thickness=12, bore_d=26, bolt_pcd=72, bolt_d=7)
        self.complete.return_value = evidence(params, family=part_task.FLANGE)
        response = self.read()
        self.assertEqual(response.status_code, 200, response.text)
        result = self.confirm(response.json(), params)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["feature_ids"], ["BASE", "BORE", "BOLT", "BOLT_PATTERN"])

    def test_consent_and_file_format_checked_before_provider(self):
        self.assertEqual(self.read(consent=False).status_code, 422)
        self.assertEqual(self.read(drawing=packed("drawing.pdf", b"not a PDF")).status_code, 422)
        self.assertEqual(self.read(drawing=packed("drawing.slddrw", b"native drawing")).status_code, 422)
        self.assertEqual(self.read(reference=packed("broken.step", b"not a STEP")).status_code, 422)
        self.complete.assert_not_called()
        wrong_origin = self.client.post(self.endpoint, json=self.payload, headers={
            **self.headers, "Origin": "https://example.com",
        })
        self.assertEqual(wrong_origin.status_code, 403)

    def test_saved_sources_survive_failed_read_and_link_once_after_retry(self):
        staged = self.client.post(self.endpoint + "/prepare", json={
            "drawing": self.payload["drawing"],
            "reference": packed("notes.txt", b"Keep original plate notes."),
        }, headers=self.headers)
        self.assertEqual(staged.status_code, 200, staged.text)
        self.complete.assert_not_called()
        read_id = staged.json()["read_id"]
        url = self.endpoint + "/" + read_id
        model = {name: self.payload[name] for name in ("provider", "model", "consent")}
        self.complete.side_effect = part_intake.ProviderError("fixture offline")
        failure = self.client.post(url + "/read", json=model, headers=self.headers)
        self.assertEqual(failure.status_code, 502, failure.text)
        self.assertEqual(self.client.get(url, headers=self.headers).json()["status"], "read_failed")
        self.assertEqual(self.client.get(url + "/original", headers=self.headers).content, self.pdf)
        self.assertEqual(self.client.get(url + "/preview/1", headers=self.headers).headers["content-type"], "image/jpeg")
        self.assertEqual(self.client.get(url + "/preview/1").status_code, 403)
        tasks = "/api/workbench/tasks"
        self.assertEqual(self.client.get(tasks, headers=self.headers).json()[0]["id"], read_id)
        self.complete.side_effect = None
        retry = self.client.post(url + "/read", json=model | {"model": "vision-replacement"}, headers=self.headers)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(self.complete.call_args.args[1], "vision-replacement")
        self.assertIn("Keep original plate notes.", self.complete.call_args.args[-1][-1]["text"])
        task = self.confirm({"read_id": read_id}).json()
        listing = self.client.get(tasks, headers=self.headers).json()
        self.assertEqual([(row["id"], row["kind"]) for row in listing], [(task["task_id"], "drawing")])
        review = self.client.get("/api/part-tasks/" + task["task_id"] + "/drawing-review", headers=self.headers)
        self.assertEqual(review.status_code, 200, review.text)
        self.assertEqual(len(review.json()["rows"]), 6)
        self.assertEqual(review.json()["checks"], {})
        self.assertEqual(self.client.post(url + "/read", json=model, headers=self.headers).status_code, 409)

    def test_parent_id_with_local_bom_children_stops_before_provider(self):
        with pymupdf.open() as booklet:
            bom = booklet.new_page()
            for y, cells in ((40, ("QTY", "PART NUMBER")), (55, ("1", "1-01 Support group"))):
                for x, word in zip((30, 125), cells):
                    bom.insert_text((x, y), word, fontsize=10)
            booklet.new_page()
            detail = booklet.new_page()
            detail.insert_text((50, 60), "1-01.1")
            detail.insert_text((50, 120), "1-01.2")
            booklet.new_page()
            source = booklet.tobytes()
        staged = self.client.post(self.endpoint + "/prepare",
                                  json={"drawing": packed("booklet.pdf", source)}, headers=self.headers)
        endpoint = self.endpoint + "/" + staged.json()["read_id"]
        request = {key: self.payload[key] for key in ("provider", "model", "consent")}
        response = self.client.post(endpoint + "/read", json=request | {"pages": [1, 3], "part_number": "1-01"},
                                    headers=self.headers)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("第 3 页的 1-01.1", response.json()["detail"])
        self.complete.assert_not_called()
        original = self.client.get(endpoint + "/original", headers=self.headers)
        self.assertEqual(original.content, source)

    def test_inline_images_are_compacted_without_mutating_source_pages(self):
        from core import workbench_drawings

        output = BytesIO()
        Image.effect_noise((640, 480), 36).convert("RGB").save(output, "JPEG", quality=94)
        pages = [output.getvalue(), output.getvalue()]
        messages = workbench_drawings._image_message(pages, "原图", [1, 4])
        with patch.object(workbench_drawings, "VISION_IMAGE_BUDGET", 180_000):
            workbench_drawings.compact_vision_images(messages)
        image_urls = [p["image_url"]["url"] for p in messages if p["type"] == "image_url"]
        self.assertLessEqual(sum(map(len, image_urls)), 180_000)
        self.assertEqual(pages, [output.getvalue()] * 2)
        self.assertEqual([p["text"] for p in messages if p["type"] == "text"], ["原图第 1 页", "原图第 4 页"])

    def test_six_page_booklet_limits_model_scope_and_confirms_a_flywheel_trial(self):
        from core import flywheel_task

        with pymupdf.open(stream=self.pdf) as sheet, pymupdf.open() as booklet:
            for _ in range(6):
                booklet.insert_pdf(sheet)
            content = booklet.tobytes()
        staged = self.client.post(self.endpoint + "/prepare",
                                  json={"drawing": packed("booklet.pdf", content)}, headers=self.headers)
        read_id = staged.json()["read_id"]
        url = self.endpoint + "/" + read_id
        self.assertEqual(self.client.get(url, headers=self.headers).json()["pages"], 6)
        self.assertEqual(self.client.get(url + "/preview/6", headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get(url + "/preview/7", headers=self.headers).status_code, 404)
        model = {name: self.payload[name] for name in ("provider", "model", "consent")}
        for invalid in (model, model | {"pages": [2, 5]}, model | {"pages": [1, 2, 3, 4], "part_number": "2-02.7"}):
            self.assertEqual(self.client.post(url + "/read", json=invalid, headers=self.headers).status_code, 422)
        self.complete.assert_not_called()
        params = dict(outer_d=200, recess_d=170, recess_depth=8, web_t=8, bore_d=28, large_d=50, large_pcd=110,
                      outer_hole_d=16, outer_hole_pcd=144, hub_d=6, hub_pcd=44)
        flywheel = evidence(params, family=flywheel_task.FAMILY, part_number="2-02.7")
        self.complete.return_value = flywheel
        selected = model | {"pages": [5, 4], "part_number": "2-02.7"}
        self.assertEqual(self.client.post(url + "/read", json=selected, headers=self.headers).status_code, 502)
        for row in flywheel["fields"].values():
            row["page"] = 5
        read = self.client.post(url + "/read", json=selected, headers=self.headers)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.json()["scope"], {"pages": [4, 5], "part_number": "2-02.7"})
        messages = self.complete.call_args.args[-1]
        self.assertEqual([item["text"] for item in messages if item["type"] == "text"], ["原图第 4 页", "原图第 5 页"])
        self.assertEqual(sum(item["type"] == "image_url" for item in messages), 2)
        self.assertEqual(self.confirm(read.json(), params).status_code, 422)
        shifted = selected | {"pages": [6]}
        self.assertEqual(self.client.post(url + "/read", json=shifted, headers=self.headers).status_code, 502)
        response = self.client.post(url + "/confirm", json={"parameters": params, "reviewed": True, "trial": True},
                                    headers=self.headers)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.client.post(url + "/read", json=selected, headers=self.headers).status_code, 200)
        self.assertEqual(self.client.post(url + "/confirm", json={
            "parameters": params | {"outer_hole_pcd": 168}, "reviewed": True, "trial": True,
        }, headers=self.headers).status_code, 422)
        response = self.client.post(url + "/confirm", json={"parameters": params, "reviewed": True, "trial": True},
                                    headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        task = response.json()
        self.assertEqual(task["geometry_limitation"], flywheel_task.LIMITATION)
        plan = workflow_runner.read(self.store.directory(task["task_id"]) / "v1/plan.json")
        self.assertEqual(plan["geometry_limitation"], flywheel_task.LIMITATION)
        self.assertEqual([f["count"] for f in plan["instruction"]["features"] if f["op"] == "pattern"], [6, 6, 6])
        duplicate = self.client.post(url + "/fork", json={}, headers=self.headers).json()["read_id"]
        self.assertNotEqual(duplicate, read_id)
        next_url = self.endpoint + "/" + duplicate
        self.assertEqual(self.client.get(next_url, headers=self.headers).json()["status"], "uploaded")
        self.assertEqual(self.client.get(next_url + "/original", headers=self.headers).content, content)

    def test_crop_and_custom_timeout_are_applied_and_validated(self):
        from base64 import b64decode
        crop = {"page": 1, "x": 0.1, "y": 0.2, "w": 0.4, "h": 0.5}
        res = self.read(crop=crop, timeout_s=180)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["scope"]["crop"], crop)
        self.assertEqual(self.complete.call_args.kwargs["timeout"], 180)
        self.assertTrue(self.complete.call_args.kwargs["stream"])
        messages = self.complete.call_args.args[-1]
        self.assertIn("局部框选裁切", messages[0]["text"])
        raw_jpeg = b64decode(messages[1]["image_url"]["url"].split(",", 1)[1])
        with Image.open(BytesIO(raw_jpeg)) as img:
            # Original PDF is 650x450; 0.4*650 = 260, 0.5*450 = 225 -> ratio ~1.155, max side <= 1280
            self.assertAlmostEqual(img.width / img.height, (650 * 0.4) / (450 * 0.5), delta=0.05)
            self.assertLessEqual(max(img.size), 1280)

        # SSE stream parser ignores reasoning_content & keepalive comments and assembles content JSON
        sse_stream = BytesIO(
            b": keep-alive\n\n"
            b'data: {"choices":[{"delta":{"reasoning_content":"thinking..."}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"{\\"ok\\":"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":" true}"}}]}\n\n'
            b"data: [DONE]\n\n"
        )
        self.assertEqual(part_intake._read_sse_content(sse_stream, deadline=1e18), '{"ok": true}')

        # Invalid crop & out-of-range timeout are rejected before calling AI
        self.complete.reset_mock()
        for bad in (
            {"crop": {"page": 2, "x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5}},
            {"crop": {"page": 1, "x": 0.8, "y": 0.1, "w": 0.5, "h": 0.5}},
            {"crop": {"page": 1, "x": 0.1, "y": 0.1, "w": 0.01, "h": 0.5}},
            {"timeout_s": 5},
            {"timeout_s": 600},
        ):
            self.assertEqual(self.read(**bad).status_code, 422)
        self.complete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
