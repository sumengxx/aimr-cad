"""Offline regression cases for confirmed plans, display geometry and collision reporting."""

from base64 import b64encode
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run_web
from fastapi.testclient import TestClient
import gmsh
from core import app_paths, drawing_requirements, factory_release_pack, occ_assembly, occ_builder, part_task, workbench_drawings


CUBE = {
    "version": "2.0", "unit": "mm", "name": "Cube20",
    "features": [{"id": "B1", "op": "extrude", "plane": "front", "depth": 20,
                  "profile": {"type": "rect", "x": 0, "y": 0, "w": 20, "h": 20}}],
}


class WorkbenchReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"AIMR_DATA_DIR": str(self.data)}))
        self.store = part_task.TaskStore(app_paths.get_tasks_root())
        self.enterContext(patch.object(run_web, "_TASKS", self.store))
        self.client = self.enterContext(TestClient(
            run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000)))

    def _post(self, path, payload, status=200):
        response = self.client.post(path, json=payload)
        self.assertEqual(response.status_code, status, response.text[:500])
        return response.json()

    def test_external_storage_followup_to_download_and_confirmed_version(self):
        draft = self._post("/api/workbench/intake", {"text": "做一块安装板，长120，宽70，横向孔距96，纵向孔距48。"})
        tid = draft["task_id"]
        path = "/api/part-tasks/" + tid
        for field in ("thickness", "bolt_d"):
            self.assertEqual(draft["question"]["field"], field)
            draft = self._post(path + "/answer", {"field": field, "answer": "8 mm"})
        self._post(path + "/occ-build", {"version": 0}, 409)
        task = self._post(path + "/confirm", {"parameters": draft["parsed"]})
        self._post(path + "/occ-build", {"version": 2}, 409)
        report = self._post(path + "/occ-build", {"version": 1})
        self.assertEqual(report["source_task"]["plan_sha256"], task["plan_sha256"])
        self.assertTrue(report["accepted"])
        self.assertEqual(report["dims_mm"], [120, 70, 8])
        self.assertAlmostEqual(report["manufacturing"]["mass_properties"]["volume_mm3"],
                               (120 * 70 - 4 * math.pi * 4**2) * 8, delta=0.05)
        step = self.client.get(report["urls"]["step"])
        self.assertEqual(sha256(step.content).hexdigest(), report["step_sha256"])
        self.assertEqual(self.store.get(tid)["status"], "confirmed")
        source = self.store.directory(tid) / "v1/confirmed_input.json"
        source.write_text("{}", encoding="utf-8")
        self._post(path + "/occ-build", {"version": 1}, 409)

    def test_flange_uses_confirmed_pattern_and_refuses_modified_plan(self):
        task = self.store.create("生成法兰，外径76毫米，板厚10，中心通孔直径16，PCD54，四个均布的直径8通孔。")
        tid = task["task_id"]
        self.store.confirm(tid, task["parsed"])
        path = f"/api/part-tasks/{tid}/occ-build"
        report = self._post(path, {"version": 1})
        self.assertEqual(report["bodies"], 1)
        self.assertAlmostEqual(report["manufacturing"]["mass_properties"]["volume_mm3"],
                               math.pi * (38**2 - 8**2 - 4 * 4**2) * 10, delta=0.05)
        (self.store.directory(tid) / "v1/plan.json").write_text("{}", encoding="utf-8")
        self._post(path, {"version": 1}, 409)

    def test_external_image_and_json_keep_source_hashes_and_roots(self):
        image = (run_web.PROJECT_ROOT / "web/workbench/mark.png").read_bytes()
        saved = workbench_drawings.prepare(self.store, {"name": "ref.png", "content": b64encode(image).decode()}, None)
        folder = self.store.root / "drawing-reads" / saved["read_id"]
        stored = json.loads((folder / "sources.json").read_text(encoding="utf-8"))
        source, _ = workbench_drawings._source_files(folder, stored)
        self.assertEqual(source.read_bytes(), image)
        source.write_bytes(b"changed")
        with self.assertRaises(part_task.TaskConflict):
            workbench_drawings._source_files(folder, stored)
        with self.assertRaises(ValueError):
            drawing_requirements.source_path("@tasks/../elsewhere")
        with self.assertRaises(ValueError):
            drawing_requirements.source_reference(self.data / "outside.txt")
        task = self.store.import_requirements(json.dumps({
            "version": 1, "family": part_task.PLATE, "unit": "mm", "parameters": {"length": 120},
        }).encode())
        self.assertFalse(drawing_requirements.source_errors({"sources": [task["import_source"]]}))

    def _pair(self, x=15, **options):
        report = occ_assembly.build_occ_assembly("Pair", [
            {"id": "a", "instruction": CUBE},
            {"id": "b", "instruction": CUBE, "pos_mm": [x, 0, 0]},
        ], **options)
        mesh = json.loads(Path(report["mesh_json"]).read_text(encoding="utf-8"))
        for key in ("interference_status", "interference_free", "checked_pairs", "failed_pairs", "interferences"):
            self.assertEqual(mesh[key], report[key])
        return report

    def test_skipped_and_failed_checks_are_not_clearance(self):
        skipped = self._pair(check_interference=False)
        self.assertIsNone(skipped["interference_free"])
        self.assertEqual(skipped["interference_status"], "NOT_CHECKED")
        with patch.object(gmsh.model.occ, "intersect", side_effect=RuntimeError("fixture")):
            failed = self._pair()
        self.assertIsNone(failed["interference_free"])
        self.assertEqual(failed["interference_status"], "INCOMPLETE")
        self.assertEqual(failed["checked_pairs"], 0)
        self.assertEqual(failed["failed_pairs"], [{"part_a_id": "a", "part_b_id": "b", "error": "RuntimeError"}])

    def test_thin_overlap_and_false_thread_declaration(self):
        for x, expected in ((19.995, 2.0), (15, 2000.0), (0, 8000.0)):
            with self.subTest(x=x):
                rep = self._pair(x=x, threaded_mates=[{"part_a": "a", "part_b": "b"}])
                self.assertFalse(rep["interference_free"])
                self.assertAlmostEqual(rep["interferences"][0]["volume_mm3"], expected, delta=0.001)
        self.assertTrue(self._pair(x=20)["interference_free"])

    def test_automatic_thread_inference_requires_review(self):
        stud = dict(CUBE, features=[dict(CUBE["features"][0], profile={"type": "circle", "cx": 0, "cy": 0, "r": 5})])
        block = dict(CUBE, features=[
            dict(CUBE["features"][0], profile={"type": "rect", "x": -10, "y": -10, "w": 20, "h": 20}),
            {"id": "H", "op": "hole", "on": "B1.top", "positions": [[0, 0]], "diameter": 9, "through": True},
        ])
        rep = occ_assembly.build_occ_assembly("Coaxial", [
            {"id": "stud", "instruction": stud}, {"id": "block", "instruction": block}])
        self.assertEqual(rep["interference_status"], "REVIEW_REQUIRED")
        self.assertIsNone(rep["interference_free"])
        self.assertEqual(len(rep["thread_candidates"]), 1)

    def test_rejects_invalid_placements_before_building(self):
        with patch.object(occ_builder, "build_part_occ") as build:
            for invalid in ({"id": "a"}, {"mate_to": {"target": "missing"}},
                            {"mate_to": {"target": "a", "align": "sideways"}},
                            {"pos_mm": ["NaN", 0, 0]}, {"rot_deg": "123"}):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    occ_assembly.build_occ_assembly("invalid", [
                        {"id": "a", "instruction": CUBE}, {"id": "b", "instruction": CUBE, **invalid}])
            build.assert_not_called()

    def test_skipped_fillet_is_not_accepted(self):
        instr = dict(CUBE, features=CUBE["features"] + [
            {"id": "F", "op": "fillet", "target": "B1.z=999", "radius": 1}])
        result = occ_builder.build_part_occ(instr)
        self.assertTrue(result["warnings"])
        self.assertFalse(result["accepted"])
        package = factory_release_pack.build_factory_release_package(
            project_name="test", scan_dir=result["relative_build_dir"])
        self.assertEqual(package["readiness_status"], "REVIEW_REQUIRED")
        self.assertIn("跳过", " ".join(package["missing_checklist"]))

    def test_legacy_clearance_needs_a_new_check_before_release(self):
        report = self._pair(x=25)
        step = Path(report["step"])
        self.assertEqual(factory_release_pack._step_review_issues(step), [])
        for field in ("failed_pairs", "thread_candidates"):
            report.pop(field)
        (step.parent / "assembly_report.json").write_text(json.dumps(report), encoding="utf-8")
        self.assertIn("重新检查", " ".join(factory_release_pack._step_review_issues(step)))

    def test_factory_release_requires_completed_dfm_and_clear_assembly(self):
        part = occ_builder.build_part_occ(CUBE)
        folder = Path(part["step"]).parent
        for ext in ("SLDPRT", "pdf"):
            (folder / f"Cube20.{ext}").write_bytes(b"fixture")
        options = {"project_name": "test", "scan_dir": folder}
        skipped = factory_release_pack.build_factory_release_package(**options, run_step_brep_dfm=False)
        self.assertEqual(skipped["readiness_status"], "REVIEW_REQUIRED")
        with patch.object(factory_release_pack.dfm_audit, "audit_step_brep_dfm", side_effect=RuntimeError("fixture")):
            failed = factory_release_pack.build_factory_release_package(**options)
        self.assertEqual(failed["readiness_status"], "REVIEW_REQUIRED")
        self.assertEqual(failed["dfm_summary"]["scanned_step_count"], 0)
        self.assertEqual(failed["dfm_summary"]["failed_step_count"], 1)
        asm = self._pair()
        blocked = factory_release_pack.build_factory_release_package(
            project_name="test", artifact_paths=[asm["step"]], custom_parts=[{"name": "Pair"}])
        self.assertEqual(blocked["readiness_status"], "REVIEW_REQUIRED")
        self.assertIn("装配干涉", " ".join(blocked["missing_checklist"]))
