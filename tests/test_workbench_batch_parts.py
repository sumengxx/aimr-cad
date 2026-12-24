"""Offline tests for multi-part drawing AI part detection and lossless batch cropping (v1.7.0)."""

from base64 import b64encode
from io import BytesIO
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pymupdf

import run_web
from core import drawing_requirements, part_intake, part_task, workbench_drawings, workflow_runner as workflow


BASE = "http://127.0.0.1:8621"
MARKER = {"X-AIMR-Drawing": "1"}


def _make_multipart_png(width=1200, height=800) -> bytes:
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    # Three distinct colored regions representing 3 parts on one engineering drawing sheet
    draw.rectangle((40, 60, 360, 380), fill=(220, 235, 250), outline=(20, 60, 120), width=4)
    draw.rectangle((420, 60, 760, 380), fill=(220, 250, 235), outline=(20, 120, 60), width=4)
    draw.rectangle((800, 60, 1140, 720), fill=(250, 235, 220), outline=(140, 60, 20), width=4)
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def _make_multipart_pdf() -> bytes:
    with pymupdf.open() as doc:
        page = doc.new_page(width=842, height=595)
        page.draw_rect(pymupdf.Rect(40, 40, 380, 280), color=(0, 0, 1), width=2)
        page.insert_text((60, 80), "PART 1 HOUSING", fontsize=14)
        page.draw_rect(pymupdf.Rect(420, 40, 780, 280), color=(0, 0.5, 0), width=2)
        page.insert_text((440, 80), "PART 2 SHAFT", fontsize=14)
        return doc.tobytes()


class BatchPartsTests(unittest.TestCase):
    def setUp(self):
        self.root = run_web.PROJECT_ROOT / "output" / ("batch-parts-fixture-" + uuid4().hex)
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.enterContext(patch.object(workflow, "ROOT", self.root))
        self.enterContext(patch.object(drawing_requirements, "ROOT", self.root))
        self.store = part_task.TaskStore(self.root / "tasks")
        self.enterContext(patch.object(run_web, "_TASKS", self.store))
        self.client = TestClient(run_web.app, base_url=BASE, client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)

    def _upload(self, name: str, raw: bytes) -> str:
        res = self.client.post(
            "/api/workbench/drawing-reads/prepare",
            headers=MARKER,
            json={"drawing": {"name": name, "content": b64encode(raw).decode("ascii")}},
        )
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["read_id"]

    def test_html_includes_batch_split_controls_and_serves_batch_parts_js(self):
        html = self.client.get("/").text
        for elem_id in (
            "workshopBatchDialog", "workshopBatchQueueCard", "workshopBatchSplitBtn",
            "featureDrawingBatchBtn", "workshopBatchDetectBtn", "workshopBatchRunBtn",
            "workshopBatchAssembleBtn",
        ):
            self.assertEqual(html.count(f' id="{elem_id}"'), 1, elem_id)
        self.assertIn('src="/workbench-static/batch-parts.js"', html)
        js = self.client.get("/workbench-static/batch-parts.js")
        self.assertEqual(js.status_code, 200)
        self.assertIn("buildCropBatchPayload", js.text)

    def test_normalize_detected_parts_dedupes_pads_drops_fullsheet_and_sorts(self):
        raw = {
            "parts": [
                # Full-sheet catch-all box should be dropped when sub-parts exist
                {"part_number": "ALL", "name": "Sheet", "quantity": 1, "bbox_1000": [5, 5, 995, 995]},
                # Right side box listed first -> should sort after left box
                {"part_number": "6", "name": "Gland", "quantity": 2, "bbox_1000": [520, 80, 820, 420], "notes": "双耳压盖"},
                # Left side box
                {"part_number": "4", "name": "Valve Seat", "quantity": 1, "bbox_1000": [60, 90, 380, 410], "notes": "回转阀座"},
                # Duplicate of left box (high IoU) -> dropped
                {"part_number": "4B", "name": "Dup", "quantity": 1, "bbox_1000": [65, 92, 378, 408]},
                # Tiny speck -> dropped
                {"part_number": "X", "name": "Tiny", "quantity": 1, "bbox_1000": [10, 10, 20, 20]},
            ]
        }
        parts = workbench_drawings._normalize_detected_parts(raw)
        self.assertEqual([p["part_number"] for p in parts], ["4", "6"])
        self.assertEqual(parts[0]["index"], 1)
        self.assertEqual(parts[1]["quantity"], 2)
        # Padding applied (0.06 - 0.012 = 0.048)
        self.assertAlmostEqual(parts[0]["box"]["x"], 0.048, places=3)

    def test_detect_parts_endpoint_validates_headers_and_returns_normalized_boxes(self):
        read_id = self._upload("valve_sheet.png", _make_multipart_png())
        # Missing header -> 403
        self.assertEqual(
            self.client.post(f"/api/workbench/drawing-reads/{read_id}/detect-parts", json={"page": 1, "consent": True}).status_code,
            403,
        )
        # Consent false -> 422
        self.assertEqual(
            self.client.post(
                f"/api/workbench/drawing-reads/{read_id}/detect-parts",
                headers=MARKER,
                json={"page": 1, "consent": False, "provider": "discovery", "model": "kimi-k3.1-pro"},
            ).status_code,
            422,
        )
        mock_ai = {
            "parts": [
                {"part_number": "4", "name": "Valve Seat", "quantity": 1, "bbox_1000": [30, 70, 310, 480], "notes": "阀座"},
                {"part_number": "7", "name": "Spindle", "quantity": 1, "bbox_1000": [660, 70, 960, 910], "notes": "主轴"},
            ]
        }
        with patch.object(part_intake, "_complete", return_value=mock_ai), \
             patch.object(part_intake, "provider_key", return_value="test-key"):
            res = self.client.post(
                f"/api/workbench/drawing-reads/{read_id}/detect-parts",
                headers={**MARKER, "Authorization": "Bearer test-key"},
                json={"page": 1, "consent": True, "provider": "discovery", "model": "kimi-k3.1-pro"},
            )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["read_id"], read_id)
        self.assertEqual(len(data["parts"]), 2)
        self.assertEqual(data["parts"][0]["part_number"], "4")
        self.assertEqual(data["parts"][1]["part_number"], "7")

    def test_crop_batch_losslessly_splits_png_and_pdf_and_validates_limits(self):
        # 1) PNG sheet batch crop (3 regions)
        png_id = self._upload("sheet.png", _make_multipart_png(1200, 800))
        self.assertEqual(
            self.client.post(f"/api/workbench/drawing-reads/{png_id}/crop-batch", json={"page": 1, "items": []}).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(f"/api/workbench/drawing-reads/{png_id}/crop-batch", headers=MARKER, json={"page": 1, "items": []}).status_code,
            422,
        )
        items = [
            {"part_number": "4", "name": "Valve Seat", "quantity": 1, "x": 0.03, "y": 0.05, "w": 0.28, "h": 0.44},
            {"part_number": "6", "name": "Gland", "quantity": 2, "x": 0.34, "y": 0.05, "w": 0.30, "h": 0.44},
            {"part_number": "7", "name": "Spindle", "quantity": 1, "x": 0.66, "y": 0.05, "w": 0.30, "h": 0.86},
        ]
        res = self.client.post(
            f"/api/workbench/drawing-reads/{png_id}/crop-batch",
            headers=MARKER,
            json={"page": 1, "items": items},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["source_read_id"], png_id)
        self.assertEqual(len(body["items"]), 3)
        self.assertEqual(len({row["read_id"] for row in body["items"]}), 3)
        self.assertEqual(body["items"][1]["quantity"], 2)
        # Verify cropped PNG preview is readable and matches cropped aspect ratio
        prev = self.client.get(body["items"][2]["preview_url"], headers=MARKER)
        self.assertEqual(prev.status_code, 200)
        with Image.open(BytesIO(prev.content)) as cropped_img:
            # Tall spindle box (0.30*1200=360 x 0.86*800=688) -> height > width
            self.assertGreater(cropped_img.height, cropped_img.width)

        # 2) Vector PDF batch crop (2 regions)
        pdf_id = self._upload("booklet.pdf", _make_multipart_pdf())
        pdf_res = self.client.post(
            f"/api/workbench/drawing-reads/{pdf_id}/crop-batch",
            headers=MARKER,
            json={"page": 1, "items": [
                {"part_number": "1", "name": "Housing", "quantity": 1, "x": 0.04, "y": 0.05, "w": 0.42, "h": 0.44},
                {"part_number": "2", "name": "Shaft", "quantity": 1, "x": 0.49, "y": 0.05, "w": 0.45, "h": 0.44},
            ]},
        )
        self.assertEqual(pdf_res.status_code, 200, pdf_res.text)
        self.assertEqual(len(pdf_res.json()["items"]), 2)
        for row in pdf_res.json()["items"]:
            self.assertEqual(self.client.get(row["preview_url"], headers=MARKER).status_code, 200)


if __name__ == "__main__":
    unittest.main()
