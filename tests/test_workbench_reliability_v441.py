"""v4.4.1 regression cases from the independent release check. No COM or remote AI."""

from copy import deepcopy
import json
import os
from pathlib import Path
import site
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
import gmsh
import run_web
from core import ai_protocol, factory_release_pack, occ_assembly, part_intake, part_task


def prism(name="cube", depth=20, profile=None):
    return {"version": "2.0", "name": name, "unit": "mm", "features": [{
        "id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": depth,
        "profile": profile or {"type": "rect", "x": 0, "y": 0, "w": 20, "h": 20},
    }]}


class RequirementChecks(unittest.TestCase):
    def setUp(self):
        self.client = self.enterContext(TestClient(run_web.app, base_url="http://127.0.0.1:8621",
                                                   client=("127.0.0.1", 50123)))
        self.headers = {"Authorization": "Bearer offline-fixture", "X-AIMR-AI-Settings": "1"}
        self.credentials = {"provider": "deepseek", "model": "offline"}

    def test_nested_declarations_are_not_erased_by_inner_defaults(self):
        plate = prism()
        del plate["unit"]
        for payload, code in [
            ({"unit": "inch", "instruction": plate}, "unit_not_mm"),
            ({"unit": "inch", "data": {"instruction": prism()}}, "unit_conflict"),
            (dict(prism(), units="cm"), "unit_conflict"),
            (plate, "unit_missing"),
            ({"missing_dimensions": ["板厚"], "spec": dict(prism(), missing_dimensions=[])}, "missing_dimensions"),
            ({"out_of_scope": True, "result": dict(prism(), out_of_scope=False)}, "out_of_scope"),
            ({"review_reasons": ["孔距"], "model": dict(prism(), review_reasons=["板厚"])}, "model_review_required"),
        ]:
            with self.subTest(code=code):
                original = deepcopy(payload)
                result = ai_protocol.run_modeling_protocol(payload, confirmed=True, build_fn=self.fail)
                self.assertEqual(result["status"], "clarify_required")
                self.assertIn(code, [b["code"] for b in result["clarify_blockers"]])
                self.assertEqual(original, payload)
                self.assertTrue(ai_protocol.normalize_instruction_payload(result["instruction"])["clarify_blockers"])
        self.assertEqual(set(result["instruction"]["review_reasons"]), {"孔距", "板厚"})
        valid = ai_protocol.run_modeling_protocol({"units": "毫米", "instruction": plate})
        self.assertEqual(valid["status"], "ready_to_build")
        self.assertEqual(valid["instruction"]["unit"], "mm")

    def test_export_with_unaccepted_features_is_not_a_successful_build(self):
        result = ai_protocol.run_modeling_protocol(
            prism(), confirmed=True, build_fn=lambda _: {"ok": True, "accepted": False})
        self.assertEqual(result["status"], "build_failed")
        self.assertFalse(result["ok"])

    def test_pending_features_never_reach_a_builder(self):
        with (patch.object(run_web.occ_builder, "build_part_occ") as occ,
              patch.object(run_web.occ_assembly, "build_occ_assembly") as assembly,
              patch.object(run_web, "_bound_native_pid", side_effect=AssertionError("native dispatch"))):
            for metadata in ({"missing_dimensions": ["板厚待确认"]}, {"clarify_questions": ["请确认厚度"]},
                             {"review_reasons": ["需复核"]}, {"out_of_scope": True},
                             {"unit": "inch", "instruction": prism()}):
                instr = metadata if "instruction" in metadata else dict(prism(), **metadata)
                with self.subTest(metadata=metadata), patch.object(part_intake, "complete_text_json", return_value=instr):
                    r = self.client.post("/api/llm", headers=self.headers, json={"text": "做板", **self.credentials})
                    self.assertEqual(r.json()["protocol_status"], "clarify_required")
                    self.assertIsNone(r.json()["instruction"])
                    self.assertFalse(r.json()["spec_card"]["ready_to_build"])
                    for endpoint in ("/api/build", "/api/workbench/occ-build"):
                        self.assertEqual(self.client.post(endpoint, json={"instruction": instr}).status_code, 422)
                    reply = self.client.post("/api/workbench/occ-assembly/build", json={
                        "assembly_name": "blocked", "parts": [{"id": "a", "instruction": instr}]})
                    self.assertEqual(reply.status_code, 422, reply.text)
            occ.assert_not_called()
            assembly.assert_not_called()

    def test_ambiguous_thickness_is_never_submitted_or_saved(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(run_web, "_TASKS", part_task.TaskStore(root)))
        task = self.client.post("/api/part-tasks", json={
            "text": "做一块安装板，长120，宽70，横向孔距96，纵向孔距48。"}).json()
        path = "/api/part-tasks/" + task["task_id"]
        with patch.object(part_intake, "_ask_provider", return_value={"measurement": "8 mm"}) as ask:
            for answer in ("孔径8 mm", "板厚不要 8 mm", "板厚至少 8 mm", "板厚≤8 mm"):
                r = self.client.post(path + "/answer", headers=self.headers,
                                     json={"field": "thickness", "answer": answer, **self.credentials})
                self.assertEqual(r.status_code, 422, answer)
                self.assertEqual(self.client.get(path).json()["parsed"], task["parsed"])
            ask.assert_not_called()
            ok = self.client.post(path + "/answer", json={"field": "thickness", "answer": "8 mm"})
            self.assertEqual(ok.json()["question"]["field"], "bolt_d")
            self.assertEqual(part_intake.interpret_answer(ok.json()["question"], "孔径8 mm",
                                                          "deepseek", "offline", "Bearer fixture"), 8)


class AssemblyChecks(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"AIMR_DATA_DIR": tmp}))

    @staticmethod
    def travel(x, end, check=True):
        return occ_assembly.build_occ_assembly("travel", [
            {"id": "fixed", "instruction": prism(), "pos_mm": [x, 0, 0]},
            {"id": "moving", "instruction": prism()},
        ], check_interference=check, motion_joints=[{
            "id": "stroke", "type": "prismatic", "parts": ["moving"], "axis": "x",
            "min_val": 0, "max_val": end, "steps": 3,
        }])

    def test_station_clash_reaches_mesh_and_factory(self):
        report = self.travel(30, 15)
        self.assertEqual(report["interference_status"], "CLEARANCE_OK")
        self.assertEqual(report["motion_status"], "INTERFERENCE_DETECTED")
        self.assertEqual(report["overall_status"], "INTERFERENCE_DETECTED")
        last = report["motion_sweeps"][0]["stations"][-1]
        self.assertEqual(last["value"], 15)
        self.assertAlmostEqual(last["clashes"][0]["volume_mm3"], 2000)
        mesh = json.loads(Path(report["mesh_json"]).read_text(encoding="utf-8"))
        for field in ("motion_status", "overall_status", "motion_sweeps", "motion_joints"):
            self.assertEqual(mesh[field], report[field])
        release = factory_release_pack.build_factory_release_package(
            project_name="motion", artifact_paths=[report["step"]], custom_parts=[{"name": "two cubes"}])
        self.assertEqual(release["readiness_status"], "REVIEW_REQUIRED")
        self.assertTrue(any("行程" in s and "15" in s for s in release["missing_checklist"]))

    def test_failed_boolean_at_either_endpoint_never_counts_as_clear(self):
        with patch.object(gmsh.model.occ, "intersect", side_effect=RuntimeError("fixture")):
            for x, end, index in ((15, -30, 0), (30, 15, -1)):
                report = self.travel(x, end)
                sweep = report["motion_sweeps"][0]
                self.assertFalse(sweep["all_clear"])
                station = sweep["stations"][index]
                self.assertEqual(station["failed_pairs"], 1)
                self.assertEqual(station["failure_details"][0]["error"], "RuntimeError")
                self.assertEqual(report["motion_status"], "INCOMPLETE")
                self.assertEqual(report["overall_status"], "INCOMPLETE")
                self.assertTrue(factory_release_pack._step_review_issues(Path(report["step"])))

    def test_skipped_or_truncated_motion_is_distinct_from_clear(self):
        with patch.object(gmsh.model.occ, "intersect") as intersect:
            unchecked = self.travel(15, 10, check=False)
            intersect.assert_not_called()
        self.assertEqual(unchecked["motion_status"], "NOT_CHECKED")
        self.assertEqual(unchecked["motion_sweeps"], [])
        self.assertTrue(factory_release_pack._assembly_review_issues(unchecked, "sample"))
        clear = self.travel(30, 5)
        self.assertEqual(clear["overall_status"], "CLEARANCE_OK")
        self.assertFalse(factory_release_pack._step_review_issues(Path(clear["step"])))
        clear["motion_sweeps"][0]["stations"].pop()
        self.assertTrue(factory_release_pack._assembly_review_issues(clear, "sample"))

    def test_eccentric_and_ambiguous_bores_cannot_pass_on_matching_box_centers(self):
        pin = prism("pin", 30, {"type": "circle", "cx": 0, "cy": 0, "r": 3})
        for positions, distance in (([[10, 10]], 0), ([[12, 10]], 2), ([[5, 10], [15, 10]], None)):
            with self.subTest(positions=positions):
                body = prism("body")
                body["features"].append({"id": "H1", "op": "hole", "on": "F1.top", "type": "simple",
                                         "diameter": 8, "through": True, "positions": positions})
                report = occ_assembly.build_occ_assembly("bores", [
                    {"id": "base", "instruction": body},
                    {"id": "pin", "instruction": pin, "pos_mm": [0, 0, 45],
                     "mate_to": {"target": "base", "align": "axis_align", "axis": "z", "source_axis": "z"}},
                ])
                mate = report["mate_report"][0]
                self.assertEqual(mate["axis_distance_mm"], distance)
                self.assertEqual(mate["ok"], distance == 0)
                self.assertEqual(report["overall_status"], "CLEARANCE_OK" if distance == 0 else "REVIEW_REQUIRED")

    def test_axis_requires_measured_cylinder_in_assembly_coordinates(self):
        pin = prism("pin", 30, {"type": "circle", "cx": 0, "cy": 0, "r": 5})
        for base, rotation, expected in ((pin, 0, 0), (pin, 90, 90), (pin, 0.02, 0.02), (prism(), 0, None)):
            with self.subTest(expected=expected):
                report = occ_assembly.build_occ_assembly("axes", [
                    {"id": "base", "instruction": base},
                    {"id": "shaft", "instruction": pin, "rot_deg": [rotation, 0, 0],
                     "pos_mm": [0, 0, 45], "mate_to": {"target": "base", "align": "axis_align",
                                                       "axis": "z", "source_axis": "z"}},
                ])
                mate = report["mate_report"][0]
                self.assertEqual(mate["axis_verified"], expected is not None)
                self.assertEqual(mate["ok"], expected == 0)
                if expected is None:
                    self.assertIsNone(mate["angle_error_deg"])
                else:
                    self.assertAlmostEqual(mate["angle_error_deg"], expected)
                issues = factory_release_pack._assembly_review_issues(report, "axes")
                self.assertEqual(bool(issues), expected != 0)
                if expected == 0:
                    del mate["axis_verified"]
                    self.assertTrue(factory_release_pack._assembly_review_issues(report, "legacy"))


if __name__ == "__main__":
    unittest.main()
