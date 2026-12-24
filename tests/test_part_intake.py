"""Exercise guided workbench intake at the HTTP and provider boundaries."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import run_web
from fastapi.testclient import TestClient
from core import assembly_task, bracket_assembly_task, part_intake, part_task, workflow_runner


class PartIntakeTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=workflow_runner.ROOT / "output")
        self.addCleanup(scratch.cleanup)
        self.store = part_task.TaskStore(scratch.name)
        self.enterContext(patch.object(run_web, "_TASKS", self.store))
        self.client = self.enterContext(TestClient(run_web.app))
        draft = self.client.post("/api/part-tasks", json={
            "text": "做一块安装板，长120，宽70，横向孔距96，纵向孔距48。",
        })
        self.assertEqual(draft.status_code, 200, draft.text)
        self.task_url = "/api/part-tasks/" + draft.json()["task_id"]
        self.assertEqual(draft.json()["question"]["field"], "thickness")

    def answer(self, field, answer, provider=None):
        credentials = {} if provider is None else {"provider": provider, "model": "model-fixture"}
        headers = {} if provider is None else {"Authorization": "Bearer fixture-secret"}
        return self.client.post(self.task_url + "/answer", json={
            "field": field, "answer": answer, **credentials,
        }, headers=headers)

    def test_switch_provider_and_confirm_the_same_native_plan(self):
        def complete(request, timeout):
            self.assertEqual(request.get_header("Authorization"), "Bearer fixture-secret")
            payload = json.loads(request.data)
            self.assertEqual(payload["model"], "model-fixture")
            self.assertNotIn("fixture-secret", request.data.decode())
            upstream = {
                part_intake.PROVIDERS["deepseek"]: "8 mm",
                part_intake.PROVIDERS["qwen"]: "7.5 毫米",
            }
            content = json.dumps({"measurement": upstream[request.full_url]})
            response = io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode())
            response.headers = {"Content-Type": "application/json"}
            return response

        with patch.object(part_intake, "build_opener") as opener:
            opener.return_value.open.side_effect = complete
            first = self.answer("thickness", "板厚就按 8 mm 来做。", "deepseek")
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json()["question"]["field"], "bolt_d")
            resumed = self.client.get(self.task_url).json()
            self.assertEqual(resumed["parsed"]["thickness"], 8)
            self.assertEqual(resumed["question"]["field"], "bolt_d")
            final = self.answer("bolt_d", "安装孔直径用 7.5 毫米。", "qwen")
            self.assertEqual(final.status_code, 200, final.text)
            self.assertEqual(opener.call_count, 2)

        self.assertIsNone(final.json()["question"])
        confirmed = self.client.post(self.task_url + "/confirm", json={"parameters": final.json()["parsed"]})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        task = confirmed.json()
        self.assertEqual(task["feature_ids"], ["BASE", "MOUNT_HOLES"])
        version_dir = self.store.directory(task["task_id"]) / "v1"
        self.assertEqual(len(workflow_runner.read(version_dir / "plan.json")["requirements"]["checks"]), 9)
        for path in Path(self.store.root).rglob("*.json"):
            self.assertNotIn("fixture-secret", path.read_text(encoding="utf-8"))
        self.assertNotIn("fixture-secret", confirmed.text)

    def test_wrong_field_or_missing_evidence_leaves_the_draft_unchanged(self):
        with patch.object(part_intake, "build_opener") as opener:
            stale = self.answer("bolt_d", "安装孔直径 8 mm。", "deepseek")
            self.assertEqual(stale.status_code, 409)
            ambiguous = self.answer("thickness", "8 mm 或 10。", "deepseek")
            self.assertEqual(ambiguous.status_code, 422)
            wrong_unit = self.answer("thickness", "板厚用 8 cm。", "deepseek")
            self.assertEqual(wrong_unit.status_code, 422)
            opener.assert_not_called()

        with patch.object(part_intake, "_ask_provider", return_value={"measurement": "12 mm"}):
            invented = self.answer("thickness", "板厚用 8 mm。", "deepseek")
            self.assertEqual(invented.status_code, 422)
        self.assertEqual(self.client.get(self.task_url).json()["question"]["field"], "thickness")

    def test_wrong_dimension_label_never_reaches_any_provider_or_changes_draft(self):
        before = self.client.get(self.task_url).json()
        with patch.object(part_intake, "_ask_provider", return_value={"measurement": "8 mm"}) as ask:
            for provider in part_intake.PROVIDERS:
                with self.subTest(provider=provider):
                    response = self.answer("thickness", "安装孔直径用 8 mm。", provider)
                    self.assertEqual(response.status_code, 422)
                    self.assertIn("板厚", response.json()["detail"])
                    current = self.client.get(self.task_url).json()
                    self.assertEqual(current["parsed"], before["parsed"])
                    self.assertEqual(current["question"], before["question"])
            ask.assert_not_called()
            self.assertEqual(self.answer("thickness", "8 mm").json()["question"]["field"], "bolt_d")

    def test_provider_error_sanitized_and_plain_mm_answer_stays_available(self):
        with patch.object(part_intake, "build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError(
                part_intake.PROVIDERS["deepseek"], 401, "fixture-secret", {}, None)
            response = self.answer("thickness", "板厚就用 8 mm。", "deepseek")
            self.assertEqual(response.status_code, 502)
            self.assertNotIn("fixture-secret", response.text)
            fallback = self.answer("thickness", "8 mm", "deepseek")
            self.assertEqual(fallback.status_code, 200, fallback.text)
            self.assertEqual(opener.call_count, 1)
        self.assertEqual(fallback.json()["parsed"]["thickness"], 8)

    def recommend(self, text):
        return self.client.post("/api/part-tasks", json={
            "text": text, "provider": "discovery", "model": "model-fixture",
        }, headers={"Authorization": "Bearer fixture-secret"})

    def test_purpose_routes_to_plate_and_keeps_original_dimensions(self):
        text = "给小设备做个能用四个螺钉固定的底座，长151毫米，宽88毫米。"

        def complete(request, timeout):
            self.assertEqual(request.full_url, part_intake.PROVIDERS["discovery"])
            self.assertEqual(request.get_header("Authorization"), "Bearer fixture-secret")
            payload = json.loads(request.data)
            self.assertEqual(json.loads(payload["messages"][1]["content"]), {"description": text})
            content = json.dumps({"family": part_task.PLATE})
            response = io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode())
            response.headers = {"Content-Type": "application/json"}
            return response

        with patch.object(part_intake, "build_opener") as opener:
            opener.return_value.open.side_effect = complete
            response = self.recommend(text)
        self.assertEqual(response.status_code, 200, response.text)
        draft = response.json()
        self.assertEqual((draft["family"], draft["family_source"]), (part_task.PLATE, "ai_recommendation"))
        self.assertEqual(draft["parsed"], {"length": 151, "width": 88})
        self.assertEqual(draft["question"]["field"], "thickness")
        self.assertEqual(draft["text"], text)
        url = "/api/part-tasks/" + draft["task_id"]
        self.assertEqual(self.client.get(url).json()["family_source"], "ai_recommendation")
        parameters = {**draft["parsed"], "thickness": 8, "pitch_x": 119, "pitch_y": 60, "bolt_d": 7}
        for version, thickness in enumerate((8, 8.5), start=1):
            parameters["thickness"] = thickness
            response = self.client.post(url + "/confirm", json={"parameters": parameters})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["family_source"], "ai_recommendation")
            confirmed = workflow_runner.read(self.store.directory(draft["task_id"]) / f"v{version}/confirmed_input.json")
            self.assertEqual((confirmed["text"], confirmed["family_source"]), (text, "ai_recommendation"))
            self.assertNotIn("fixture-secret", json.dumps(confirmed))

    def test_text_intake_and_answer_allow_slow_streamed_responses(self):
        timeouts = []

        def complete(request, timeout):
            timeouts.append(timeout)
            if timeout <= 20:
                raise TimeoutError("fixture model needs more than 20 seconds")
            payload = json.loads(request.data)
            self.assertTrue(payload["stream"])
            message = json.loads(payload["messages"][1]["content"])
            result = {"family": part_task.PLATE} if "description" in message else {"measurement": "8 mm"}
            content = json.dumps(result)
            events = [{"choices": [{"delta": {"reasoning_content": "checking"}}]}]
            events.extend({"choices": [{"delta": {"content": piece}}]} for piece in (content[:5], content[5:]))
            raw = "".join("data: " + json.dumps(event) + "\n\n" for event in events) + "data: [DONE]\n\n"
            response = io.BytesIO(raw.encode())
            response.headers = {"Content-Type": "text/event-stream"}
            return response

        with patch.object(part_intake, "build_opener") as opener:
            opener.return_value.open.side_effect = complete
            response = self.client.post("/api/workbench/intake", json={
                "text": "给小设备做个能用四个螺钉固定的底座，长151毫米，宽88毫米。",
                "provider": "discovery", "model": "model-fixture",
            }, headers={"Authorization": "Bearer fixture-secret"})
            self.assertEqual(response.status_code, 200, response.text)
            draft = response.json()
            self.assertEqual(draft["parsed"], {"length": 151, "width": 88})
            self.assertEqual(draft["question"]["field"], "thickness")
            self.task_url = "/api/part-tasks/" + draft["task_id"]
            answer = self.answer("thickness", "板厚就做 8 mm 吧。", "discovery")
            self.assertEqual(answer.status_code, 200, answer.text)
            self.assertEqual(answer.json()["parsed"]["thickness"], 8)
        self.assertEqual(timeouts, [120, 120])

    def test_recommendation_cannot_discard_dimensions_or_override_explicit_family(self):
        with patch.object(part_intake, "_complete", return_value={"family": part_task.PLATE}):
            for text in ("给设备做六个螺钉的底座。", "做设备底座，长12 cm。", "做设备底座，厚8毫米以内。",
                         "给设备做个底座，板厚8毫米又说板厚10毫米。", "给设备做个底座，边缘留 12 mm。",
                         "给设备做一个防振圆法兰。"):
                with self.subTest(text=text):
                    draft = self.recommend(text).json()
                    self.assertTrue(draft["issues"])
                    self.assertIsNone(draft["question"])
                    answer = self.client.post("/api/part-tasks/" + draft["task_id"] + "/confirm",
                                              json={"parameters": {}})
                    self.assertEqual(answer.status_code, 422)

    def test_unsupported_and_malformed_recommendations_and_local_fast_path(self):
        with patch.object(part_intake, "_complete") as complete:
            local = self.recommend("做安装板，长120，宽70。")
            self.assertNotIn("family_source", local.json())
            complete.assert_not_called()
            complete.return_value = {"family": None}
            unsupported = self.recommend("做一块折弯支架，要六个螺纹孔。").json()
            self.assertIsNone(unsupported["question"])
            self.assertTrue(unsupported["issues"])
            complete.return_value = {"family": part_task.PLATE, "length": 123}
            self.assertEqual(self.recommend("给设备做个底座。").status_code, 502)

    def test_sleeve_shaft_freezes_two_part_plans_and_blocks_bad_fits(self):
        response = self.client.post("/api/part-tasks", json={
            "text": "做一个轴套与轴装配，轴套外径26，轴套孔径14，轴套长度18，轴径13.8。",
        })
        self.assertEqual(response.status_code, 200, response.text)
        draft = response.json()
        self.assertEqual(draft["family"], part_task.SHAFT_FIT)
        self.assertEqual(draft["question"]["field"], "shaft_h")
        url = "/api/part-tasks/" + draft["task_id"]
        answered = self.client.post(url + "/answer", json={"field": "shaft_h", "answer": "22 mm"})
        params = answered.json()["parsed"]
        for override in ({"shaft_d": 14.1}, {"outer_d": 13}, {"shaft_h": 17}):
            bad = self.client.post(url + "/confirm", json={"parameters": {**params, **override}})
            self.assertEqual(bad.status_code, 422)
        confirmed = self.client.post(url + "/confirm", json={"parameters": params})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        task = confirmed.json()
        self.assertEqual(task["feature_ids"], ["COMPONENTS", "MATES"])
        plan_path = self.store.directory(draft["task_id"]) / "v1/plan.json"
        plan = part_task._read_confirmed_plan(plan_path, task["plan_sha256"])
        self.assertEqual(plan["instruction"]["mates"], ["concentric", "coincident"])
        self.assertEqual(set(plan["components"]), {"housing", "shaft"})
        for item in plan["components"].values():
            self.assertEqual(workflow_runner.read(plan_path.parent / "confirmed_input.json")["parameters"], params)
            self.assertEqual(item["requirements"]["sources"], plan["requirements"]["sources"])

    def test_assembly_package_refuses_a_modified_dependency_or_zip(self):
        run = self.store.root / "fixture-run"
        package = run / "package"
        package.mkdir(parents=True)
        for filename in assembly_task.FILES.values():
            (package / filename).write_bytes(filename.encode())
        archive = run / assembly_task.ARCHIVE
        archive.write_bytes(b"bundle")
        manifest = run / "manifest.json"
        workflow_runner.atomic(manifest, dict(files=workflow_runner.inventory(package),
                                               zip_sha256=workflow_runner.sha(archive)))
        task = {"manifest_sha256": workflow_runner.sha(manifest)}
        self.assertEqual(assembly_task.artifact(run, task, "assembly_zip"), archive)
        archive.write_bytes(b"changed")
        with self.assertRaises(FileNotFoundError):
            assembly_task.artifact(run, task, "assembly_zip")
        (package / "shaft.sldprt").write_bytes(b"changed")
        with self.assertRaises(FileNotFoundError):
            assembly_task.artifact(run, task, "sldasm")

    def test_bracket_variant_freezes_native_sources_and_rejects_other_gaps(self):
        created = self.client.post("/api/part-tasks", json={"text": "做一个 CSWA 三支架两销装配。"})
        self.assertEqual(created.status_code, 200, created.text)
        draft = created.json()
        self.assertEqual((draft["family"], draft["question"]["field"]), (part_task.BRACKETS, "bracket_gap"))
        url = "/api/part-tasks/" + draft["task_id"]
        rejected = self.client.post(url + "/confirm", json={"parameters": {"bracket_gap": 1.25}})
        self.assertEqual(rejected.status_code, 422)
        with patch("core.drawing_requirements.source_errors", return_value=["file changed"]):
            rejected = self.client.post(url + "/confirm", json={"parameters": {"bracket_gap": 1.5}})
        self.assertEqual(rejected.status_code, 422)
        for version, gap in enumerate((1, 1.5), start=1):
            confirmed = self.client.post(url + "/confirm", json={"parameters": {"bracket_gap": gap}})
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
            plan = part_task._read_confirmed_plan(
                self.store.directory(draft["task_id"]) / f"v{version}/plan.json",
                confirmed.json()["plan_sha256"],
            )
            self.assertEqual(plan["instruction"]["pin_length_mm"], 4 + gap)
            self.assertEqual(plan["instruction"]["angle_deg"], 45)
            hashes = {entry["path"]: entry["sha256"] for entry in plan["requirements"]["sources"][1:]}
            self.assertEqual(hashes, bracket_assembly_task.SOURCE_HASHES)

    def test_purpose_can_recommend_sleeve_without_inventing_dimensions(self):
        text = "让一根圆杆在直筒里转动，筒固定，同心，底端面齐平。轴套外径28毫米，轴套孔径14毫米。"
        with patch.object(part_intake, "_complete", return_value={"family": part_task.SHAFT_FIT}):
            response = self.recommend(text)
        self.assertEqual(response.status_code, 200, response.text)
        draft = response.json()
        self.assertEqual((draft["family"], draft["family_source"]), (part_task.SHAFT_FIT, "ai_recommendation"))
        self.assertEqual(draft["parsed"], {"outer_d": 28, "bore_d": 14})
        self.assertEqual(draft["question"]["field"], "sleeve_h")
        url = "/api/part-tasks/" + draft["task_id"]
        params = {**draft["parsed"], "sleeve_h": 19, "shaft_d": 13.7, "shaft_h": 21}
        confirmed = self.client.post(url + "/confirm", json={"parameters": params})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["family_source"], "ai_recommendation")

    def test_sleeve_recommendation_cannot_drop_explicit_unsupported_requirements(self):
        with patch.object(part_intake, "_complete", return_value={"family": part_task.SHAFT_FIT}):
            for description in (
                "想做成一根圆杆在套筒里轴向滑动。", "给圆杆配套筒并用四个螺钉锁紧。",
                "想做一对可以转的孔轴，轴上带键槽。", "给设备做个矩形安装板用于减振。",
                "圆杆在筒里转动，轴套孔径14毫米，另留 3 mm 内槽。",
            ):
                with self.subTest(description=description):
                    response = self.recommend(description)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertTrue(response.json()["issues"])
                    self.assertIsNone(response.json()["question"])

    def test_history_presents_confirmed_current_and_accepted_previous_versions(self):
        params = dict(length=120, width=70, thickness=8, pitch_x=96, pitch_y=48, bolt_d=7.5)
        first = self.client.post(self.task_url + "/confirm", json={"parameters": params})
        self.assertEqual(first.status_code, 200, first.text)
        task, _ = self.store.claim(first.json()["task_id"], 1)
        self.store.run(task, lambda *_: dict(status="accepted", validation={"checks": [{"status": "passed"}]}))
        changed = {**params, "thickness": 9}
        second = self.client.post(self.task_url + "/confirm", json={"parameters": changed})
        self.assertEqual(second.status_code, 200, second.text)
        rows = self.client.get(self.task_url + "/versions")
        self.assertEqual(rows.status_code, 200, rows.text)
        self.assertEqual(rows.json(), [
            dict(version=2, status="confirmed", parameters=changed, passed_checks=0, total_checks=0),
            dict(version=1, status="accepted", parameters=params, passed_checks=1, total_checks=1),
        ])

    def test_import_binds_original_bytes_through_questions_and_confirmation(self):
        payload = b'\xef\xbb\xbf{ "version":1,"family":"mounting_plate","unit":"mm","parameters":{"length":129,"width":77} }\n'
        response = self.client.post("/api/part-tasks/import", content=payload)
        self.assertEqual(response.status_code, 200, response.text)
        draft = response.json()
        self.assertEqual(draft["family_source"], "requirements_json")
        self.assertEqual(draft["question"]["field"], "thickness")
        source = workflow_runner.ROOT / draft["import_source"]["path"]
        self.assertEqual(source.read_bytes(), payload)
        url = "/api/part-tasks/" + draft["task_id"]
        answered = self.client.post(url + "/answer", json={"field": "thickness", "answer": "8.25"})
        self.assertEqual(answered.json()["parsed"], {"length": 129, "width": 77, "thickness": 8.25})
        params = {**answered.json()["parsed"], "pitch_x": 100, "pitch_y": 54, "bolt_d": 6.25}
        task = self.client.post(url + "/confirm", json={"parameters": params}).json()
        self.assertEqual(task["import_source"], draft["import_source"])
        path = self.store.directory(draft["task_id"]) / "v1/plan.json"
        plan = part_task._read_confirmed_plan(path, task["plan_sha256"])
        self.assertEqual(plan["requirements"]["sources"][1], draft["import_source"])
        source.write_bytes(payload + b" ")
        with self.assertRaisesRegex(workflow_runner.IntegrityError, "输入文件"):
            part_task._read_confirmed_plan(path, task["plan_sha256"])
        next_version = self.client.post(url + "/confirm", json={"parameters": {**params, "thickness": 9}})
        self.assertEqual(next_version.status_code, 409)

    def test_import_refuses_oversize_wrong_units_duplicates_and_unknown_fields(self):
        url = "/api/part-tasks/import"
        base = dict(version=1, family="mounting_plate", unit="mm", parameters={"length": 129})
        self.assertEqual(self.client.post(url, content=b" " * (part_task.MAX_IMPORT_BYTES + 1)).status_code, 413)
        for change in ({"unit": "cm"}, {"version": True}, {"family": []}, {"parameters": {"weight": 10}},
                       {"parameters": {"length": True}}, {"parameters": {"length": "129"}}, {"extra": 1}):
            with self.subTest(change=change):
                self.assertEqual(self.client.post(url, json={**base, **change}).status_code, 422)
        duplicate = b'{"version":1,"unit":"mm","family":"mounting_plate","parameters":{"length":120,"length":129}}'
        self.assertEqual(self.client.post(url, content=duplicate).status_code, 422)
