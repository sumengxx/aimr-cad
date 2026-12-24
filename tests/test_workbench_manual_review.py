import io
from base64 import b64encode
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from core import part_intake, part_task, workbench_drawings as drawings, workbench_tasks, workflow_runner as workflow


class ManualDrawingTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(dir=ROOT / "output")
        self.addCleanup(directory.cleanup)
        self.store = part_task.TaskStore(Path(directory.name))
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=200, height=200)
            page.insert_text((30, 150), "SELECTED")
            page.insert_text((30, 30), "OUTSIDE")
            page.set_rotation(90)
            self.raw = pdf.tobytes()
        saved = drawings.prepare(self.store, {"name": "rotated.pdf", "content": b64encode(self.raw).decode()}, None)
        self.read_id = saved["read_id"]

    def test_real_crop_uses_rotated_preview_coordinates_without_provider(self):
        with patch.object(part_intake, "_complete") as provider:
            r = drawings.local_text(self.store, self.read_id, [1], "TEST", {"page": 1, "x": 0, "y": 0, "w": .5, "h": .8})
        self.assertIn("SELECTED", r["pages"][0]["text"])
        self.assertNotIn("OUTSIDE", r["pages"][0]["text"])
        provider.assert_not_called()

    def test_reviewed_plan_is_bound_to_source_and_queue_input(self):
        payload = {
            "drawing_sha256": workflow.sha(drawings.original_file(self.store, self.read_id)[0]),
            "part_number": "TEST", "pages": [1],
            "annotations": [{"label": "Height", "page": 1, "view": "side", "mark": "8"}],
            "instruction": {"name": "ManualTest", "version": "2.0", "unit": "mm", "features": [
                {"id": "BODY", "op": "extrude", "plane": "front", "depth": 8,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 42, "h": 12}},
            ]},
            "checks": [{"id": "H", "label": "Height", "source_page": 1, "source_view": "side",
                        "metric": "envelope", "critical": True, "axis": "z", "value_mm": 8, "tolerance_mm": .01}],
            "limitation": "Trial profile",
        }
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            drawings.confirm_manual(self.store, self.read_id, dict(payload, drawing_sha256="bad"), True)
        task = drawings.confirm_manual(self.store, self.read_id, payload, True)
        self.assertEqual(task["task_id"], drawings.confirm_manual(self.store, self.read_id, payload, True)["task_id"])
        self.assertEqual(workbench_tasks.drawing_review(self.store, task["task_id"])["annotations"], payload["annotations"])
        self.assertEqual(task["status"], "confirmed")
        path = self.store.directory(task["task_id"]) / "v1/plan.json"
        self.assertEqual(part_task._read_confirmed_plan(path, task["plan_sha256"])["geometry_limitation"], "Trial profile")
        record = self.store.root / "drawing-reads" / self.read_id / "manual-review.json"
        record.write_bytes(record.read_bytes() + b" ")
        with self.assertRaises(workflow.IntegrityError):
            part_task._read_confirmed_plan(path, task["plan_sha256"])

    def test_stream_request_uses_selected_timeout(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.headers = {"Content-Type": "text/event-stream"}
        response.readline.side_effect = io.BytesIO(b'data: {"choices":[{"delta":{"content":"{\\"ok\\":true}"}}]}\n'
                                                   b'data: [DONE]\n').readline
        with patch.object(part_intake, "build_opener") as opener:
            opener.return_value.open.return_value = response
            self.assertEqual(part_intake._complete("discovery", "model", "secret", "sys", "msg", timeout=180, stream=True), {"ok": True})
        self.assertEqual(opener.return_value.open.call_args.kwargs["timeout"], 180)
