"""Offline unit tests for whole-assembly GB engineering drawing (SLDDRW + PDF) integration."""

import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import run_web
from fastapi.testclient import TestClient

from core import part_task, workbench_assembly


HEADERS = {"X-AIMR-Drawing": "1"}


def _identity_pose():
    return [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]


class WholeAssemblyDrawingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="aimr_b_draw_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.store = part_task.TaskStore(self.tmp / "tasks")
        self.part_dir = Path(run_web.PROJECT_ROOT) / "output" / "_test_asm_draw_part"
        self.part_dir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.part_dir, ignore_errors=True)
        self.part_file = self.part_dir / "DemoPart.SLDPRT"
        self.part_file.write_bytes(b"fake-sldprt-bytes")
        self.part_sha = hashlib.sha256(self.part_file.read_bytes()).hexdigest()
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)

    def _custom_plan(self):
        return {
            "scope": "custom",
            "parts": [
                {
                    "number": "P1", "file": "DemoPart.SLDPRT", "quantity": 1, "source_page": 1,
                    "path": "output/_test_asm_draw_part/DemoPart.SLDPRT", "sha256": self.part_sha,
                },
            ],
            "assembly": {
                "name": "DemoAsm",
                "top_parts": [
                    {"alias": "P1_1", "file": "DemoPart.SLDPRT", "fixed": True, "pose": _identity_pose()},
                ],
                "mates": [],
            },
        }

    def test_custom_assembly_prepare_run_and_download_gb_drawing_artifacts(self):
        with patch.object(run_web, "_TASKS", self.store):
            # Reject invalid drawing paper
            bad = self.client.post("/api/workbench/whole-assemblies/custom", headers=HEADERS, json={
                "plan": self._custom_plan(), "reviewed": True, "draw_assembly": True, "drawing_paper": "A1",
            })
            self.assertEqual(bad.status_code, 422)

            # Prepare with draw_assembly=True
            prep = self.client.post("/api/workbench/whole-assemblies/custom", headers=HEADERS, json={
                "plan": self._custom_plan(), "reviewed": True, "draw_assembly": True, "drawing_paper": "A3",
            })
            self.assertEqual(prep.status_code, 200, prep.text)
            job = prep.json()
            self.assertTrue(job["draw_assembly"])
            self.assertEqual(job["drawing_paper"], "A3")

            # Simulate guarded declarative runner writing SLDASM + SLDDRW + PDF
            def fake_run(spec, run_dir, **kwargs):
                self.assertTrue(kwargs.get("draw_assembly"))
                self.assertEqual(kwargs.get("drawing_paper"), "A3")
                pkg = Path(run_dir) / "package"
                pkg.mkdir(parents=True, exist_ok=True)
                (pkg / "assembly.SLDASM").write_bytes(b"sldasm-data")
                (pkg / "assembly.slddrw").write_bytes(b"slddrw-data")
                (pkg / "assembly.pdf").write_bytes(b"%PDF-1.4\nfake-pdf")
                (pkg / "assembly_views.png").write_bytes(b"\x89PNG\r\n\x1a\nfake-views")
                return {
                    "completed": True,
                    "session_receipt": "receipt-123",
                    "portable_verification": {"motion_samples": []},
                    "assembly_drawing": {"ok": True, "paper": "A3", "bom": {"inserted": True, "rows": 1}},
                    "assembly_views": str(pkg / "assembly_views.png"),
                }

            state, created = workbench_assembly.claim(self.store, job["id"])
            self.assertTrue(created)
            with patch("assembly.declarative_runner.run_declarative_assembly", side_effect=fake_run):
                workbench_assembly.run(self.store, state, native_pid=12345)

            done = workbench_assembly.get(self.store, job["id"])
            self.assertEqual(done["status"], "accepted", done)
            self.assertTrue(done["has_drawing"])
            self.assertTrue(done["has_slddrw"])
            self.assertTrue(done["has_pdf"])
            self.assertTrue(done["has_views"])
            check_labels = [c["label"] for c in done["validation"]["checks"]]
            self.assertIn("GB 原生总装工程图与明细栏（SLDDRW + PDF）", check_labels)
            self.assertIn("总装 Z-buffer 四视图预览", check_labels)

            # Verify HTTP downloads for views PNG, PDF, SLDDRW, and ZIP containing all
            views_res = self.client.get(f"/api/workbench/whole-assemblies/{job['id']}/files/views", headers=HEADERS)
            self.assertEqual(views_res.status_code, 200)
            self.assertTrue(views_res.content.startswith(b"\x89PNG\r\n\x1a\n"))

            pdf_res = self.client.get(f"/api/workbench/whole-assemblies/{job['id']}/files/pdf", headers=HEADERS)
            self.assertEqual(pdf_res.status_code, 200)
            self.assertTrue(pdf_res.content.startswith(b"%PDF-1.4"))

            drw_res = self.client.get(f"/api/workbench/whole-assemblies/{job['id']}/files/slddrw", headers=HEADERS)
            self.assertEqual(drw_res.status_code, 200)
            self.assertEqual(drw_res.content, b"slddrw-data")

            zip_path = workbench_assembly.artifact(self.store, job["id"], "assembly_zip")
            with ZipFile(zip_path) as zf:
                names = set(zf.namelist())
                self.assertIn("assembly.slddrw", names)
                self.assertIn("assembly.pdf", names)
                self.assertIn("assembly_views.png", names)
                self.assertIn("assembly.SLDASM", names)

            # HTML includes the new checkbox
            html = self.client.get("/").text
            self.assertIn('id="wholeDrawAssembly"', html)

    def test_custom_assembly_accepts_slddrw_when_pdf_exporter_unavailable(self):
        with patch.object(run_web, "_TASKS", self.store):
            prep = self.client.post("/api/workbench/whole-assemblies/custom", headers=HEADERS, json={
                "plan": self._custom_plan(), "reviewed": True, "draw_assembly": True, "drawing_paper": "A3",
            })
            self.assertEqual(prep.status_code, 200, prep.text)
            job = prep.json()

            def fake_run_no_pdf(spec, run_dir, **kwargs):
                pkg = Path(run_dir) / "package"
                pkg.mkdir(parents=True, exist_ok=True)
                (pkg / "assembly.SLDASM").write_bytes(b"sldasm-data")
                (pkg / "assembly.SLDDRW").write_bytes(b"slddrw-only-data")
                return {
                    "completed": True,
                    "session_receipt": "receipt-456",
                    "portable_verification": {"motion_samples": []},
                    "assembly_drawing": {"ok": True, "slddrw_ok": True, "pdf_ok": False, "paper": "A3"},
                }

            state, _ = workbench_assembly.claim(self.store, job["id"])
            with patch("assembly.declarative_runner.run_declarative_assembly", side_effect=fake_run_no_pdf):
                workbench_assembly.run(self.store, state, native_pid=12345)

            done = workbench_assembly.get(self.store, job["id"])
            self.assertEqual(done["status"], "accepted", done)
            self.assertTrue(done["has_slddrw"])
            self.assertFalse(done["has_pdf"])
            drw_res = self.client.get(f"/api/workbench/whole-assemblies/{job['id']}/files/slddrw", headers=HEADERS)
            self.assertEqual(drw_res.status_code, 200)
            self.assertEqual(drw_res.content, b"slddrw-only-data")
            pdf_res = self.client.get(f"/api/workbench/whole-assemblies/{job['id']}/files/pdf", headers=HEADERS)
            self.assertEqual(pdf_res.status_code, 404)

    def test_drawing_session_export_pdf_falls_back_to_temp_path_on_dot_folder(self):
        from drawing.session import DrawingSession

        class FakeModel:
            def __init__(self):
                self.calls = []

            def SaveAs4(self, path, *_args):
                self.calls.append(path)
                if ".aimr_tasks" in path:
                    return (False, 0, 0)
                Path(path).write_bytes(b"%PDF-1.4\nfallback-ok")
                return (True, 0, 0)

        sess = object.__new__(DrawingSession)
        sess.model = FakeModel()
        sess.app = None
        target = self.tmp / ".aimr_tasks" / "package" / "assembly.pdf"
        target.parent.mkdir(parents=True, exist_ok=True)
        ok, out = sess.export_pdf(target)
        self.assertTrue(ok)
        self.assertEqual(Path(out), target.resolve())
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), b"%PDF-1.4\nfallback-ok")
        self.assertEqual(len(sess.model.calls), 2)


if __name__ == "__main__":
    unittest.main()
