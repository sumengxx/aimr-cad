"""Part workbench boundaries with an injected executor, without CAD access."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from core import artifacts, part_task, part_task_native, part_task_views, workflow_runner as workflow
from core.drawing_requirements import source_errors


SENTENCE = "生成法兰，外径76毫米，板厚10，中心通孔直径16，PCD54，四个均布的直径8通孔。"
PLATE_SENTENCE = "制作矩形安装板，长120mm，宽70mm，厚8mm，横向孔距96mm，纵向孔距48mm，四角四个Ø8通孔。"


class PartTaskTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=ROOT / "output")
        self.addCleanup(temporary.cleanup)
        self.store = part_task.TaskStore(temporary.name)
        self.task = self.store.create(SENTENCE)
        self.task_id = self.task["task_id"]
        self.params = self.task["parsed"]

    def confirm(self):
        return self.store.confirm(self.task_id, self.params)

    def test_native_acceptance_requires_reviewed_body_count_and_checks_every_solid(self):
        first, second = Mock(), Mock()
        first.Check2.return_value = second.Check2.return_value = 0
        model = Mock()
        model.GetBodies2.return_value = (first, second)
        plan = dict(requirements=dict(checks=[]), instruction=dict(features=[dict(id="BODY")]))
        feature_state = dict(healthy=True, features=[dict(name="BODY")])
        with (patch.object(part_task_native.reconstruction, "observe", return_value={}),
              patch.object(part_task_native.native_feature_state, "snapshot", return_value=feature_state),
              patch.object(part_task_native, "cast", side_effect=lambda value, _: value)):
            with self.assertRaisesRegex(RuntimeError, "EXPECTED_SINGLE_SOLID"):
                part_task_native._observe(model, plan)
            plan["requirements"]["checks"] = [dict(metric="body_count", critical=True, count=2)]
            result = part_task_native._observe(model, plan)
            self.assertEqual(result["body_fault_count"], 0)
            first.Check2.assert_called_once_with()
            second.Check2.assert_called_once_with()
            second.Check2.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "NATIVE_BODY_CHECK_FAILED: body 2"):
                part_task_native._observe(model, plan)

    def test_supported_wording_and_missing_dimension_are_distinct(self):
        sentence = "做一个外径72、中心孔Ø14的法兰，在Ø52的分度圆上均布4个Ø8通孔。"
        parsed, issues = part_task.parse_sentence(sentence)
        self.assertEqual(issues, [])
        self.assertEqual(parsed, dict(outer_d=72, bore_d=14, bolt_pcd=52, bolt_d=8))
        draft = self.store.create(sentence)
        with self.assertRaisesRegex(ValueError, "五项"):
            self.store.confirm(draft["task_id"], parsed)
        ready = self.store.confirm(draft["task_id"], dict(parsed, thickness=8))
        self.assertEqual(ready["plan_version"], 1)

    def test_unsupported_features_and_ambiguous_inputs_cannot_confirm(self):
        for sentence in (SENTENCE + "再倒角R2", SENTENCE.replace("四个", "六个"),
                         SENTENCE + "外径80", SENTENCE.replace("76毫米", "76cm")):
            with self.subTest(sentence=sentence):
                draft = self.store.create(sentence)
                self.assertTrue(draft["issues"])
                with self.assertRaises(ValueError):
                    self.store.confirm(draft["task_id"], self.params)

    def test_geometric_conflicts_are_rejected_before_claim(self):
        for params in (dict(self.params, outer_d=61), dict(self.params, bore_d=50),
                       dict(self.params, bolt_pcd=12, bore_d=2, bolt_d=9),
                       dict(self.params, thickness=True), dict(self.params, thickness=float("nan"))):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.store.confirm(self.task_id, params)
        self.assertEqual(self.store.get(self.task_id)["status"], "draft")

    def test_confirmation_freezes_sources_and_preserves_old_versions(self):
        first = self.confirm()
        self.assertEqual(first, self.confirm())
        directory = self.store.directory(self.task_id)
        previous = (directory / "v1" / "plan.json").read_bytes()
        plan = json.loads(previous)
        self.assertEqual(source_errors(plan["requirements"]), [])
        self.assertEqual(len(plan["requirements"]["checks"]), 10)
        second = self.store.confirm(self.task_id, dict(self.params, thickness=9))
        self.assertEqual(second["plan_version"], 2)
        self.assertEqual((directory / "v1" / "plan.json").read_bytes(), previous)
        with self.assertRaises(part_task.TaskConflict):
            self.store.claim(self.task_id, 1)

    def test_plate_confirmation_binds_four_centered_holes_to_shared_evidence(self):
        task = self.store.create(PLATE_SENTENCE.replace("厚8mm，", ""))
        self.assertEqual(task["family"], "mounting_plate")
        self.assertEqual(task["issues"], [])
        self.assertEqual(task["parsed"], dict(length=120, width=70, pitch_x=96, pitch_y=48, bolt_d=8))
        with self.assertRaisesRegex(ValueError, "六项"):
            self.store.confirm(task["task_id"], task["parsed"])
        ready = self.store.confirm(task["task_id"], dict(task["parsed"], thickness=8))
        self.assertEqual(ready["feature_ids"], ["BASE", "MOUNT_HOLES"])
        plan = workflow.read(self.store.directory(task["task_id"]) / "v1" / "plan.json")
        spec = plan["requirements"]
        self.assertEqual(source_errors(spec), [])
        self.assertEqual(len(spec["checks"]), 9)
        self.assertEqual([check["center_mm"] for check in spec["checks"] if check["metric"] == "cylinder"],
                         [[48, 24, 0], [-48, 24, 0], [-48, -24, 0], [48, -24, 0]])

    def test_plate_refuses_unsupported_layouts_and_intersections(self):
        task = self.store.create(PLATE_SENTENCE)
        for edits, label in ((dict(pitch_x=112), "板边"), (dict(pitch_y=8), "相邻安装孔")):
            with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, label):
                self.store.confirm(task["task_id"], dict(task["parsed"], **edits))
        self.assertEqual(self.store.get(task["task_id"])["status"], "draft")
        for sentence in (PLATE_SENTENCE.replace("四个", "六个"), PLATE_SENTENCE + "再加法兰"):
            self.assertTrue(self.store.create(sentence)["issues"])

    def test_existing_flange_record_without_family_still_confirms(self):
        del self.task["family"]
        workflow.atomic(self.store.directory(self.task_id) / "task.json", self.task)
        confirmed = self.confirm()
        self.assertEqual(confirmed["family"], "round_flange")
        self.assertEqual(confirmed["feature_ids"], ["BASE", "BORE", "BOLT", "BOLT_PATTERN"])

    def test_duplicate_submission_and_interrupted_session(self):
        self.confirm()
        task, created = self.store.claim(self.task_id, 1)
        self.assertTrue(created)
        self.assertEqual(self.store.claim(self.task_id, 1), (task, False))
        with self.assertRaises(part_task.TaskConflict):
            self.store.confirm(self.task_id, dict(self.params, thickness=9))
        restarted = part_task.TaskStore(self.store.root)
        self.assertEqual(restarted.get(self.task_id)["status"], "interrupted")
        with self.assertRaises(part_task.TaskConflict):
            restarted.claim(self.task_id, 1)

    def test_recover_preserves_interrupted_run_and_prepares_new_version_only(self):
        self.confirm()
        previous, _ = self.store.claim(self.task_id, 1)
        restarted = part_task.TaskStore(self.store.root)
        interrupted = restarted.get(self.task_id)
        folder = restarted.directory(self.task_id) / "v1"
        old_plan = (folder / "plan.json").read_bytes()
        self.assertTrue(part_task.diagnose(interrupted)["can_retry"])
        with self.assertRaises(part_task.TaskConflict):
            restarted.confirm(self.task_id, self.params)
        ready = restarted.recover(self.task_id, 1)
        self.assertEqual((ready["status"], ready["plan_version"], ready["parameters"]),
                         ("confirmed", 2, self.params))
        self.assertNotIn("run_id", ready)
        self.assertEqual(ready["previous_diagnostic_version"], 1)
        self.assertEqual((folder / "plan.json").read_bytes(), old_plan)
        self.assertEqual(restarted.diagnostic_record(self.task_id, 1), interrupted)
        self.assertEqual(interrupted["run_id"], previous["run_id"])
        with self.assertRaises(part_task.TaskConflict):
            restarted.recover(self.task_id, 1)

    def test_guard_blocks_recovery_and_is_checked_again_before_start(self):
        self.confirm()
        task, _ = self.store.claim(self.task_id, 1)

        def refused(_plan, _directory, progress):
            progress("guarding")
            raise RuntimeError("IDLE_SESSION_REQUIRED")

        self.store.run(task, refused)
        result = self.store.get(self.task_id)
        self.assertTrue(part_task.diagnose(result)["can_retry"])
        with patch.object(part_task.native_session_guard, "pending_guards", return_value=("pending.json",)):
            self.assertFalse(part_task.diagnose(result)["can_retry"])
            with self.assertRaisesRegex(part_task.TaskConflict, "复核原生会话"):
                self.store.recover(self.task_id, 1)
        ready = self.store.recover(self.task_id, 1)
        with patch.object(part_task.native_session_guard, "pending_guards", return_value=("pending.json",)):
            with self.assertRaisesRegex(part_task.TaskConflict, "复核原生会话"):
                self.store.claim(self.task_id, ready["plan_version"])
        self.assertEqual(self.store.get(self.task_id)["status"], "confirmed")

    def test_recovery_refuses_changed_confirmation_source(self):
        self.confirm()
        self.store.claim(self.task_id, 1)
        (self.store.directory(self.task_id) / "v1" / "confirmed_input.json").write_text("{}")
        restarted = part_task.TaskStore(self.store.root)
        with self.assertRaisesRegex(part_task.TaskConflict, "确认资料校验失败"):
            restarted.recover(self.task_id, 1)
        self.assertEqual(restarted.get(self.task_id)["status"], "interrupted")
        self.assertFalse((self.store.directory(self.task_id) / "v2").exists())

    def test_failed_step_is_persisted_and_rejects_delivery(self):
        self.confirm()
        task, _ = self.store.claim(self.task_id, 1)

        def execute(_plan, _directory, progress):
            progress("building", current_step="BORE")
            raise RuntimeError("fixture cut failure")

        self.store.run(task, execute)
        result = self.store.get(self.task_id)
        self.assertEqual((result["status"], result["current_step"]), ("failed", "BORE"))
        self.assertIn("fixture cut failure", result["error"])
        diagnosis = part_task.diagnose(result)
        self.assertEqual((diagnosis["stage"], diagnosis["step"], diagnosis["can_retry"]), ("building", "BORE", False))
        with self.assertRaises(part_task.TaskConflict):
            self.store.recover(self.task_id, 1)
        with self.assertRaises(FileNotFoundError):
            self.store.artifact(self.task_id, 1, "sldprt")

    def test_confirmed_source_tampering_blocks_executor(self):
        self.confirm()
        (self.store.directory(self.task_id) / "v1" / "confirmed_input.json").write_text("{}")
        task, _ = self.store.claim(self.task_id, 1)
        self.store.run(task, lambda *_: self.fail("tampered input reached executor"))
        result = self.store.get(self.task_id)
        self.assertIn("输入文件校验失败", result["error"])
        self.assertEqual(part_task.diagnose(result)["stage"], "verifying_plan")
        self.assertFalse(part_task.diagnose(result)["can_retry"])

    def test_delivery_rechecks_actual_files_and_keeps_older_versions(self):
        self.confirm()
        task, _ = self.store.claim(self.task_id, 1)

        def execute(plan, directory, _progress):
            directory.mkdir()
            part = directory / "fixture.sldprt"
            part.write_bytes(b"simulated output")
            evidence = directory / "acceptance.json"
            workflow.atomic(evidence, {"test": True})
            workflow.atomic(directory / "build_report.json", {"build_id": "fixture"})
            workflow.atomic(directory / "instruction.json", plan["instruction"])
            manifest = artifacts.write_manifest(
                dict(artifact_dir=directory, saved=part, build_id="fixture"),
                instruction=plan["instruction"])
            return dict(status="accepted", manifest=manifest.name,
                        manifest_sha256=workflow.sha(manifest), evidence_sha256=workflow.sha(evidence))

        self.store.run(task, execute)
        self.assertFalse(self.store.claim(self.task_id, 1)[1])
        part = self.store.artifact(self.task_id, 1, "sldprt")
        self.store.confirm(self.task_id, dict(self.params, thickness=9))
        self.assertEqual(self.store.artifact(self.task_id, 1, "sldprt"), part)
        part.write_bytes(b"changed")
        with self.assertRaises(FileNotFoundError):
            self.store.artifact(self.task_id, 1, "sldprt")

    def test_native_failure_control_never_reports_following_step_as_current(self):
        seen = []
        control = part_task_native._ExecutionControl(None, lambda stage, **data: seen.append(data))
        execution = {"features": [{"id": "BORE", "ok": False, "no_effect": False}]}
        with self.assertRaisesRegex(RuntimeError, "BORE"):
            control.step("BOLT", execution)
        self.assertEqual(seen[-1]["current_step"], "BORE")

    def test_native_views_reject_changed_part_and_changed_image(self):
        directory = self.store.directory(self.task_id)
        native = directory / "part.SLDPRT"
        native.write_bytes(b"native fixture")
        view = directory / "views" / "top.png"
        view.parent.mkdir()
        view.write_bytes(b"view fixture")
        workflow.atomic(view.parent / "manifest.json", {
            "part_sha256": workflow.sha(native),
            "views": {"top": {"path": view.name, "sha256": workflow.sha(view)}},
        })
        self.assertEqual(part_task_views.file_for(directory, native, "top"), view)
        with self.assertRaises(FileNotFoundError):
            part_task_views.file_for(directory, native, "../top")
        view.write_bytes(b"changed")
        with self.assertRaisesRegex(FileNotFoundError, "视图文件"):
            part_task_views.file_for(directory, native, "top")
        native.write_bytes(b"another part")
        with self.assertRaisesRegex(FileNotFoundError, "零件版本"):
            part_task_views.file_for(directory, native, "top")


if __name__ == "__main__":
    unittest.main()
