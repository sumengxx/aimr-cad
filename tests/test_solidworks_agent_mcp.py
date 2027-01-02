import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tools")]

import mcp_server
from core import mcp_cad_engine as open_profile
from core import solidworks_agent_mcp as profile, workflow_runner as workflow


_SLIDER7_BATCH = "examples/reconstruction_slider7_task_v3.json"
_CI_FIXTURE_TMP = None
BATCH = _SLIDER7_BATCH
_EXPECTED_MIN_CRITICAL_CHECKS = 13


def _local_slider7_available() -> bool:
    return (
        (ROOT / _SLIDER7_BATCH).is_file()
        and (ROOT / "output/reconstruction/practice_20261028/gripper_slider7_trial_1/requirements.json").is_file()
        and (ROOT / "练习/17050529267F683FF1776E40DB5127C8.jpg").is_file()
    )


def setUpModule():
    global _CI_FIXTURE_TMP, BATCH, _EXPECTED_MIN_CRITICAL_CHECKS
    (ROOT / "output/reconstruction").mkdir(parents=True, exist_ok=True)
    if _local_slider7_available():
        BATCH = _SLIDER7_BATCH
        _EXPECTED_MIN_CRITICAL_CHECKS = 13
        return
    # Clean-room CI (Ubuntu/Windows checkout without gitignored `output/` or local drawings):
    # materialize a self-contained closed v3 4-file fixture under `output/`.
    _CI_FIXTURE_TMP = tempfile.TemporaryDirectory(prefix="_ci_sw_mcp_", dir=ROOT / "output")
    fixture_dir = Path(_CI_FIXTURE_TMP.name)
    rel_dir = fixture_dir.relative_to(ROOT).as_posix()
    drawing = fixture_dir / "drawing.png"
    from PIL import Image
    with Image.new("RGB", (64, 48), "white") as img:
        img.save(drawing)
    files = profile._minimal_example()
    sha = workflow.sha(drawing)
    for name, payload in files.items():
        text = (
            json.dumps(payload, ensure_ascii=False, indent=2)
            .replace("output/minimal_v3/drawing.png", f"{rel_dir}/drawing.png")
            .replace("<SHA256_OF_ORIGINAL_DRAWING>", sha)
            .replace("output/minimal_v3/", f"{rel_dir}/")
        )
        (fixture_dir / name).write_text(text + "\n", encoding="utf-8")
    BATCH = f"{rel_dir}/batch.json"
    _EXPECTED_MIN_CRITICAL_CHECKS = 3


def tearDownModule():
    global _CI_FIXTURE_TMP
    if _CI_FIXTURE_TMP is not None:
        _CI_FIXTURE_TMP.cleanup()
        _CI_FIXTURE_TMP = None


def request(name, args):
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args}}


def call(name, args):
    return mcp_server.handle_message(request(name, args), profile=profile)["result"]


class SolidWorksAgentMcpTests(unittest.TestCase):
    def test_stdio_profile_discovers_guarded_tools_and_preflights_known_drawing(self):
        messages = [
            {"jsonrpc": "2.0", "id": 2, "method": "initialize"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            request("solidworks_preflight_reconstruction", {"batch_path": BATCH}),
        ]
        process = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ROOT / "tools/mcp_server.py"), "--solidworks-agent"],
            input="".join(json.dumps(message) + "\n" for message in messages),
            capture_output=True, encoding="utf-8", timeout=30, check=True,
        )
        replies = {reply["id"]: reply["result"] for reply in map(json.loads, process.stdout.splitlines())}
        self.assertEqual(replies[2]["serverInfo"]["name"], "aimr-solidworks-agent")
        self.assertEqual({tool["name"] for tool in replies[3]["tools"]},
                         {"solidworks_reconstruction_guide", "solidworks_preflight_reconstruction",
                          "solidworks_get_native_host", "solidworks_build_reconstruction",
                          "solidworks_read_reconstruction_result", "cad_crop_drawing_region",
                          "solidworks_init_reconstruction_draft", "solidworks_assemble_editable",
                          "solidworks_edit_part"})
        result = replies[1]["structuredContent"]
        self.assertEqual(result["status"], "ready_for_native")
        self.assertRegex(result["preflight_sha256"], "[a-f0-9]{64}")
        self.assertEqual(result["native_calls"], 0)
        self.assertGreaterEqual(len(result["critical_check_ids"]), _EXPECTED_MIN_CRITICAL_CHECKS)

    def test_ambiguous_task_dimension_blocks_before_host_or_worker(self):
        batch = workflow.read(ROOT / BATCH)
        self.assertEqual(len(batch["items"]), 1)
        item = batch["items"][0]
        contract = workflow.read(ROOT / item["task_requirements_file"])
        dimension = contract["dimensions"][0]
        known_value = dimension.pop("value")
        dimension.update(status="ambiguous", alternatives=[known_value, known_value + 1])
        with tempfile.TemporaryDirectory(dir=ROOT / "output") as directory:
            folder = Path(directory)
            workflow.atomic(folder / "contract.json", contract)
            item["task_requirements_file"] = str(folder / "contract.json")
            path = folder / "batch.json"
            workflow.atomic(path, batch)
            result = call("solidworks_preflight_reconstruction", {"batch_path": str(path)})["structuredContent"]
            self.assertEqual(result["status"], "blocked_requirements")
            self.assertIsNone(result["preflight_sha256"])
            self.assertIn("AMBIGUOUS_DIMENSIONS", result["task_issues"])
            self.assertEqual(result["task_ambiguous_dimensions"], [dimension["id"]])
            with patch.object(profile.reconstruction, "require_agent_native_host") as host:
                blocked = call("solidworks_build_reconstruction",
                               dict(batch_path=str(path), preflight_sha256="a" * 64,
                                    native_pid=1, run_id="test_blocked_contract"))
            host.assert_not_called()
            self.assertTrue(blocked["isError"])

    def test_changed_fingerprint_blocks_cli_before_output_creation(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "output/reconstruction") as directory:
            output = Path(directory) / "blocked"
            process = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(ROOT / "run_reconstruct.py"), BATCH,
                 "--agent-preflight-sha256", "a" * 64, "--native-pid", "1", "--output", str(output)],
                cwd=ROOT, capture_output=True, encoding="utf-8", timeout=30,
            )
            self.assertNotEqual(process.returncode, 0)
            self.assertIn("AGENT_PREFLIGHT_CHANGED_OR_BLOCKED", process.stderr)
            self.assertFalse(output.exists())

    def test_build_passes_the_fingerprint_to_the_guarded_worker_only_after_host_check(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "output") as directory:
            run_id = "test_" + Path(directory).name
            out, delivery = profile._run_paths({"run_id": run_id}, ROOT)
            preflight = call("solidworks_preflight_reconstruction", {"batch_path": BATCH})["structuredContent"]
            args = dict(batch_path=BATCH, run_id=run_id, native_pid=42, preflight_sha256=preflight["preflight_sha256"])
            with (patch.object(profile.reconstruction, "require_agent_native_host") as host,
                  patch.object(profile.subprocess, "run", return_value=subprocess.CompletedProcess(
                      [], 1, "", "simulated worker diagnostic")) as worker):
                result = call("solidworks_build_reconstruction", args)["structuredContent"]
            host.assert_called_once_with(42)
            command = worker.call_args.args[0]
            self.assertEqual(command[4], str(ROOT / "run_reconstruct.py"))
            self.assertEqual(command[command.index("--agent-preflight-sha256") + 1], preflight["preflight_sha256"])
            self.assertIn(str(delivery), command)
            self.assertIn(str(out), command)
            self.assertFalse(result["native_geometry_verified"])

    def test_recorded_success_requires_closed_session_and_matching_delivered_model(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "output") as directory:
            out, delivery = Path(directory) / "run", Path(directory) / "delivery"
            model = delivery / "part" / "model.sldprt"
            model.parent.mkdir(parents=True)
            model.write_bytes(b"receipt fixture")
            workflow.atomic(model.parent / "evidence.json", {"fixture": True})
            workflow.atomic(out / "state.json", dict(stage="completed", source_digest="fixture", native_pid=42, items=[
                dict(id="part", status="nominal_geometry_passed", read_only_reopen_verified=True,
                     sha256=workflow.sha(model))]))
            self.assertFalse(profile._result(out, delivery)["native_geometry_verified"])
            workflow.atomic(out / "end_session_receipt.json",
                            dict(source_digest="fixture", native_pid=42, open_documents=[],
                                 assembly_pending=False, m3_guard="clear"))
            self.assertTrue(profile._result(out, delivery)["native_geometry_verified"])
            model.write_bytes(b"changed")
            self.assertFalse(profile._result(out, delivery)["native_geometry_verified"])


class PluginProfileTests(unittest.TestCase):
    def test_full_stdio_routes_both_kernels_resources_and_prompts(self):
        full = mcp_server.FullProfile(open_profile, profile)
        expected_tools = open_profile.get_tool_definitions() + profile.get_tool_definitions()
        self.assertEqual(full.get_tool_definitions(), expected_tools)
        self.assertEqual(len(expected_tools), 43)
        messages = [dict(id=1, method="initialize"),
                    dict(id=2, method="resources/read", params=dict(uri="aimr://spec/schema-v2")),
                    dict(id=3, method="resources/read", params=dict(uri="aimr://solidworks/v3-batch-contract")),
                    dict(id=4, method="prompts/get", params=dict(name="solidworks_assemble_editable_unit")),
                    request("solidworks_reconstruction_guide", {}) | dict(id=5)]
        process = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ROOT / "tools/mcp_server.py"), "--profile", "full"],
            input="".join(json.dumps(dict(jsonrpc="2.0") | msg) + "\n" for msg in messages),
            capture_output=True, encoding="utf-8", timeout=30, check=True,
        )
        result = {row["id"]: row["result"] for row in map(json.loads, process.stdout.splitlines())}
        expected_ver = json.loads((ROOT / "plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
        self.assertEqual(result[1]["serverInfo"], {"name": "aimr-cad-plugin", "version": expected_ver})
        self.assertIn("contents", result[2])
        self.assertIn("task_requirements.json", result[3]["contents"][0]["text"])
        self.assertIn("配合", result[4]["messages"][0]["content"]["text"])
        self.assertIn("guide", result[5]["structuredContent"])

    def test_duplicate_tools_resources_and_prompts_refuse_startup(self):
        for getter in ("get_tool_definitions", "get_resource_definitions", "get_prompt_definitions"):
            with self.subTest(getter=getter), patch.object(profile, getter, getattr(open_profile, getter)):
                with self.assertRaisesRegex(ValueError, "MCP registration conflict"):
                    mcp_server.FullProfile(open_profile, profile)

    def test_cli_configs_and_listing_with_workspace_and_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve()
            command = [sys.executable, "-B", "-X", "utf8", str(ROOT / "tools/mcp_server.py")]
            for name, count, server in (
                ("open", 34, "ai-modeling-robot"), ("solidworks", 9, "aimr-solidworks-agent"),
                ("full", 43, "aimr-cad-plugin"),
            ):
                with self.subTest(profile=name):
                    env = dict(os.environ, AIMR_USER_WORKSPACE=str(path))
                    listing = json.loads(subprocess.check_output(command + ["--profile", name, "--list-tools"],
                                                                 env=env, encoding="utf-8"))
                    self.assertEqual(listing["tool_count"], count)
                    self.assertEqual(listing["workspace_dir"], str(path))
                    for flag in ([], ["--resolved"]):
                        config = json.loads(subprocess.check_output(
                            command + ["--profile", name, "--workspace-dir", str(path), "--print-config"] + flag,
                            encoding="utf-8"))
                        args = config["mcpServers"][server]["args"]
                        self.assertEqual(args[-4:], ["--profile", name, "--workspace-dir", str(path)])
            self.assertEqual(subprocess.check_output(command + ["--solidworks-agent", "--list-tools"]),
                             subprocess.check_output(command + ["--profile", "solidworks", "--list-tools"]))


class OfflinePluginToolsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name).resolve()

    def dispatch(self, name, **args):
        return profile.dispatch_tool(name, args, project_root=ROOT, workspace_dir=self.workspace)["structuredContent"]

    def picture(self, name="drawing.png"):
        from PIL import Image

        path = self.workspace / name
        with Image.new("RGB", (100, 80), "white") as image:
            image.save(path)
        return path

    def test_grid_and_exact_box_report_pixels_and_keep_original_hash(self):
        from PIL import Image

        path = self.picture("drawing.jpg")
        grid = self.dispatch("cad_crop_drawing_region", source_path=path.name, mode="grid", scale=2)
        self.assertEqual(grid["image_size_px"], [100, 80])
        self.assertEqual(grid["source_sha256"], workflow.sha(path))
        self.assertEqual(len(grid["crops"]), 4)
        self.assertEqual(grid["crops"][0]["bounds_px"], [0, 0, 53, 42])
        box = self.dispatch("cad_crop_drawing_region", source_path=str(path), mode="box",
                            box_norm=[.2, .25, .6, .75], output_dir="focused")
        tile = box["crops"][0]
        self.assertEqual(tile["bounds_px"], [20, 20, 60, 60])
        self.assertEqual(tile["box_norm"], [.2, .25, .6, .75])
        with Image.open(tile["path"]) as image:
            self.assertEqual((image.format, image.size), ("PNG", (80, 80)))
        with self.assertRaisesRegex(ValueError, "INVALID_NORMALIZED_BOX"):
            self.dispatch("cad_crop_drawing_region", source_path=path.name, mode="box", box_norm=[.5, 0, .4, 1])

    def test_pdf_page_selection_and_required_optional_dependency(self):
        try:
            import pymupdf
        except ImportError:
            self.skipTest("PyMuPDF unavailable")
        path = self.workspace / "drawing.pdf"
        with pymupdf.open() as doc:
            doc.new_page(width=30, height=20)
            doc.new_page(width=60, height=40)
            doc.save(path)
        result = self.dispatch("cad_crop_drawing_region", source_path=path.name, mode="grid",
                               rows=1, cols=1, page=2, scale=1)
        self.assertEqual((result["page"], result["image_size_px"]), (2, [120, 80]))
        with self.assertRaisesRegex(ValueError, "DRAWING_PAGE_OUT_OF_RANGE"):
            self.dispatch("cad_crop_drawing_region", source_path=path.name, mode="grid", page=3)
        with patch.dict(sys.modules, {"pymupdf": None, "fitz": None}):
            with self.assertRaisesRegex(ValueError, "PyMuPDF"):
                self.dispatch("cad_crop_drawing_region", source_path=path.name, mode="grid")

    def test_paths_block_traversal_sensitive_members_and_outside_output(self):
        path = self.picture()
        for name in ("../drawing.png", "private/../drawing.png", ".env", ".env.local", "settings.bin",
                     "priv.KEY", "priv.pem", "priv.pfx", "priv.p12", "priv.bin", "drawing.png:alternate",
                     str(ROOT / "README.md")):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "BOUNDARY|PROTECTED|UNSAFE"):
                self.dispatch("cad_crop_drawing_region", source_path=name, mode="grid")
        with self.assertRaisesRegex(ValueError, "BOUNDARY"):
            self.dispatch("cad_crop_drawing_region", source_path=path.name, mode="grid", output_dir=str(ROOT / "output"))
        with self.assertRaisesRegex(ValueError, "UNSAFE"):
            self.dispatch("cad_crop_drawing_region", source_path=path.name, mode="grid", output_dir="x/../crops")

    def test_protected_indirect_source_is_rejected_before_hashing(self):
        batch = workflow.read(ROOT / BATCH)
        row = batch["items"][0]
        requirements = workflow.read(ROOT / row["requirements_file"])
        requirements["sources"][0]["path"] = str(ROOT / "output" / "hidden.pem")
        with tempfile.TemporaryDirectory(dir=ROOT / "output") as directory:
            req_file = Path(directory) / "requirements.json"
            batch_file = Path(directory) / "batch.json"
            row["requirements_file"] = str(req_file)
            workflow.atomic(req_file, requirements)
            workflow.atomic(batch_file, batch)
            with patch.object(profile.reconstruction.dr, "source_errors") as source_errors:
                result = call("solidworks_preflight_reconstruction", {"batch_path": str(batch_file)})
            source_errors.assert_not_called()
            self.assertTrue(result["isError"])
            self.assertIn("PROTECTED_FILE", result["content"][0]["text"])

    def test_external_draft_resolves_all_four_files_and_blocks_for_missing_geometry(self):
        source = self.picture()
        width = dict(id="outer_width", value=2, unit="cm", source_view="front", note="fixture width")
        for part, dimensions in (("P00_Draft", []), ("P01_Pin", [width])):
            with self.subTest(part=part):
                result = self.dispatch("solidworks_init_reconstruction_draft", source_path=source.name,
                                       part_id=part, part_name="待确认零件", known_dimensions=dimensions)
                self.assertEqual(result["source_sha256"], workflow.sha(source))
                for name in ("batch", "requirements", "drawing_audit", "task_requirements"):
                    self.assertTrue(Path(result[f"{name}_path"]).is_file())
                check = self.dispatch("solidworks_preflight_reconstruction", batch_path=result["batch_path"])
                self.assertEqual(check["status"], "blocked_requirements", check)
                self.assertIsNone(check["preflight_sha256"])
                self.assertEqual(check["planned_feature_ids"], [])
                self.assertIn("drawing_dimensions_remaining", check["unresolved_dimensions"])
                task = workflow.read(result["task_requirements_path"])
                self.assertEqual(task["dimensions"][-1]["status"], "unknown")
                self.assertEqual(task["unit"], "mm" if dimensions else None)
                if dimensions:
                    self.assertEqual(task["dimensions"][0]["value"], 20)
                self.assertIn("FEATURE_RECIPE_REQUIRED", str(check["feature_plan_issues"]))
                with self.assertRaises(FileExistsError):
                    self.dispatch("solidworks_init_reconstruction_draft", source_path=source.name,
                                  part_id=part, part_name="不覆盖")

    def test_minimal_external_example_binds_source_requirements_and_batch(self):
        source = self.picture()
        resource = profile.read_resource("aimr://solidworks/minimal-v3-example")["contents"][0]
        files = json.loads(resource["text"])["files"]
        for name, payload in files.items():
            text = (json.dumps(payload).replace("output/minimal_v3/drawing.png", "@workspace/drawing.png")
                    .replace("<SHA256_OF_ORIGINAL_DRAWING>", workflow.sha(source))
                    .replace("output/minimal_v3/", "@workspace/"))
            (self.workspace / name).write_text(text, encoding="utf-8")
        args = dict(batch_path="@workspace/batch.json")
        result = self.dispatch("solidworks_preflight_reconstruction", **args)
        self.assertEqual(result["status"], "ready_for_native", result)
        self.assertEqual(result["scope"], "nominal_drawing_geometry")
        self.assertRegex(result["preflight_sha256"], "[a-f0-9]{64}")
        command = [sys.executable, "-B", "-X", "utf8", str(ROOT / "run_reconstruct.py"),
                   args["batch_path"], "--check-only", "--agent-preflight-sha256", result["preflight_sha256"]]
        env = dict(os.environ, AIMR_USER_WORKSPACE=str(self.workspace), AIMR_AGENT_PREFLIGHT="1")
        out = self.workspace / ".aimr_plugin/runs/check"
        ready = subprocess.run(command + ["--output", str(out)], env=env, cwd=ROOT, capture_output=True,
                               encoding="utf-8", timeout=30)
        self.assertEqual(ready.returncode, 0, ready.stderr)
        self.assertIn("1 ready", ready.stdout)
        self.assertTrue((out / "preflight.json").is_file())
        for extra, error in [
            (["--output", str(self.workspace / "outside")], "OUTPUT_BOUNDARY"),
            (["--output", f"{out}/../escape"], "UNSAFE_PATH_COMPONENT"),
            (["--output", str(out.with_name("bad_delivery")), "--delivery", str(ROOT / "deliverables" / "forbidden")],
             "FRESH_DELIVERY_REQUIRED"),
        ]:
            blocked = subprocess.run(command + extra, env=env, cwd=ROOT, capture_output=True,
                                     encoding="utf-8", timeout=30)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn(error, blocked.stderr)
        spec = workflow.read(self.workspace / "requirements.json")
        with profile.reconstruction.agent_workspace(self.workspace):
            with profile.reconstruction._measurement_spec(spec, out / "sources") as measured:
                from core import drawing_requirements
                evidence = drawing_requirements.evaluate_spec(measured, dims_mm=[10, 8, 6])
        self.assertTrue(evidence["ok"], evidence)
        source.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "DRAWING_SOURCE_CHANGED"):
            self.dispatch("solidworks_preflight_reconstruction", **args)

    def test_assembly_preflight_and_fingerprint_changes_are_offline(self):
        from assembly.fast_face_selector import IDENTITY_TRANSFORM

        files = ["base.SLDPRT", "pin.SLDPRT"]
        for file in files:
            (self.workspace / file).write_bytes(file.encode())
        spec = dict(name="pin fit", top_parts=[
            dict(alias="Base", file=files[0], fixed=True, pose=list(IDENTITY_TRANSFORM)),
            dict(alias="Pin", file=files[1], fixed=False, pose=list(IDENTITY_TRANSFORM))],
            mates=[dict(type="concentric",
                        a=dict(component="Base", kind="cylinder", origin_mm=[0, 0, 0], axis=[0, 0, 1], radius_mm=4),
                        b=dict(component="Pin", kind="cylinder", origin_mm=[0, 0, 0], axis=[0, 0, 1], radius_mm=4))])
        plan = self.workspace / "assembly.json"
        workflow.atomic(plan, spec)
        args = dict(mode="preflight", plan_path=plan.name)
        with patch.object(profile.reconstruction, "require_agent_native_host") as host:
            result = self.dispatch("solidworks_assemble_editable", **args)
            self.assertEqual(result["status"], "ready_for_native", result)
            self.assertEqual((result["component_count"], result["mate_count"], result["fixed_components"]),
                             (2, 1, ["Base"]))
            worker = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(ROOT / "tools/mcp_server.py"),
                 "--_assembly-worker", str(plan), "a" * 64, "42", "wrong_hash"],
                env=dict(os.environ, AIMR_USER_WORKSPACE=str(self.workspace)),
                capture_output=True, encoding="utf-8", timeout=30,
            )
            self.assertNotEqual(worker.returncode, 0)
            self.assertIn("ASSEMBLY_PREFLIGHT_CHANGED_OR_BLOCKED", worker.stderr)
            self.assertFalse((self.workspace / ".aimr_plugin").exists())
            (self.workspace / files[1]).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "CHANGED_OR_BLOCKED"):
                self.dispatch("solidworks_assemble_editable", **(args | dict(mode="build", native_pid=42, run_id="pin_fit",
                              preflight_sha256=result["preflight_sha256"])))
            spec["top_parts"][1]["fixed"] = True
            workflow.atomic(plan, spec)
            self.assertIn("ONLY_ONE_FIXED_BASE_ALLOWED", self.dispatch("solidworks_assemble_editable", **args)["issues"])
            spec["top_parts"][1]["fixed"] = False
            saved = spec["mates"][0].pop("b")
            workflow.atomic(plan, spec)
            self.assertIn("EDITABLE_MATE_FACE_REFERENCES_REQUIRED", self.dispatch("solidworks_assemble_editable", **args)["issues"])
            spec["mates"][0]["b"] = saved
            (self.workspace / files[1]).unlink()
            workflow.atomic(plan, spec)
            self.assertEqual(self.dispatch("solidworks_assemble_editable", **args)["status"], "blocked_assembly")
        host.assert_not_called()

    def test_assembly_build_dispatches_worker_and_checks_reopened_evidence(self):
        with profile.reconstruction.agent_workspace(self.workspace):
            out, delivery = profile._run_paths(dict(run_id="assembly_test"), ROOT)
        plan = self.workspace / "assembly.json"
        spec = dict(top_assembly="assembly.SLDASM")
        preflight = dict(mate_count=2, preflight_sha256="a" * 64)
        record = dict(completed=True, build=dict(mate_count=2), portable_verification=dict(
            reopened_mate_count=2, portable_references=dict(passed=True), zero_pose_interference=dict(
                passed=True, new_cross_count=0, known_baseline_cross_count=0, intra_group_count=0)))

        def worker(command, **kwargs):
            self.assertIn("--_assembly-worker", command)
            self.assertEqual(kwargs["env"]["AIMR_USER_WORKSPACE"], str(self.workspace))
            evidence = delivery / "DECLARATIVE_ASSEMBLY_RECORD.json"
            workflow.atomic(evidence, record)
            model = delivery / "package" / spec["top_assembly"]
            model.parent.mkdir()
            model.write_bytes(b"assembly fixture")
            independent = delivery / "independent_reopen" / spec["top_assembly"]
            independent.parent.mkdir()
            independent.write_bytes(model.read_bytes())
            return subprocess.CompletedProcess(command, 0, "", "")

        with (patch.object(profile, "_assembly_preflight", return_value=(preflight, (plan, spec, {}, {}))),
              patch.object(profile.reconstruction, "require_agent_native_host") as host,
              patch.object(profile, "_assembly_session_verified", return_value=True),
              patch.object(profile.subprocess, "run", side_effect=worker)):
            result = self.dispatch("solidworks_assemble_editable", mode="build", plan_path=str(plan), run_id="assembly_test",
                                   native_pid=42, preflight_sha256="a" * 64)
        self.assertTrue(out.is_dir())
        host.assert_called_once_with(42)
        self.assertTrue(result["editable_mates_verified"])
        self.assertEqual((result["mate_count"], result["interference_count"], result["worker_exit_code"]), (2, 0, 0))

    def test_async_job_reports_running_then_verified_and_detects_tampering(self):
        run_id = "async_test"
        with profile.reconstruction.agent_workspace(self.workspace):
            out, delivery = profile._run_paths(dict(run_id=run_id), ROOT)
        self.assertEqual(out, self.workspace / ".aimr_plugin/runs/agent_async_test")
        self.assertEqual(delivery, self.workspace / "cad_deliverables/agent_async_test")
        self.addCleanup(profile._JOBS.pop, out, None)
        preflight = self.dispatch("solidworks_preflight_reconstruction", batch_path=BATCH)
        worker = Mock(pid=12345, returncode=0)
        worker.poll.return_value = None
        args = dict(batch_path=BATCH, run_id=run_id, native_pid=42, preflight_sha256=preflight["preflight_sha256"],
                    async_mode=True)
        with (patch.object(profile.reconstruction, "require_agent_native_host") as host,
              patch.object(profile.subprocess, "Popen", return_value=worker) as spawn):
            result = self.dispatch("solidworks_build_reconstruction", **args)
            self.assertEqual((result["status"], result["job_pid"]), ("running", worker.pid))
            self.assertEqual(self.dispatch("solidworks_read_reconstruction_result", run_id=run_id)["status"], "running")
            with self.assertRaisesRegex(ValueError, "RUN_ID_ALREADY_USED"):
                self.dispatch("solidworks_build_reconstruction", **args)
        host.assert_called_once_with(42)
        self.assertEqual(spawn.call_args.kwargs["env"]["AIMR_USER_WORKSPACE"], str(self.workspace))
        job = workflow.read(out / "agent_job.json")
        self.assertEqual(job["preflight_sha256"], args["preflight_sha256"])
        self.assertEqual(Path(job["batch_path"]).resolve(), (ROOT / BATCH).resolve())
        self.assertIn("started_at", job)
        model = delivery / "part" / "model.sldprt"
        model.parent.mkdir(parents=True)
        model.write_bytes(b"async model")
        workflow.atomic(model.parent / "evidence.json", {"fixture": True})
        workflow.atomic(out / "worker/state.json", dict(stage="completed", source_digest="fixture", native_pid=42, items=[
            dict(id="part", status="nominal_geometry_passed", read_only_reopen_verified=True, sha256=workflow.sha(model))]))
        self.assertEqual(self.dispatch("solidworks_read_reconstruction_result", run_id=run_id)["status"], "running")
        workflow.atomic(out / "worker/end_session_receipt.json",
                        dict(source_digest="fixture", native_pid=42, open_documents=[],
                             assembly_pending=False, m3_guard="clear"))
        worker.poll.return_value = 0
        completed = self.dispatch("solidworks_read_reconstruction_result", run_id=run_id)
        self.assertEqual(completed["status"], "completed")
        self.assertTrue(completed["native_geometry_verified"])
        model.write_bytes(b"changed")
        with patch.object(profile, "_job_running", return_value=False):
            self.assertEqual(self.dispatch("solidworks_read_reconstruction_result", run_id=run_id)["status"], "failed")


class McpNativeParentGuardTests(unittest.TestCase):
    def test_only_direct_stdio_dispatcher_is_allowed(self):
        from core.native_session_guard import validate_processes

        def row(pid, command, parent, name="python.exe", **extra):
            return dict(ProcessId=pid, ParentProcessId=parent, CommandLine=command, Name=name, **extra)

        script = ROOT / "tools/mcp_server.py"
        sw = row(42, "", 1, "SLDWORKS.exe")
        worker = row(44, f'python.exe "{script}" --_assembly-worker', 43)
        parent = row(43, f'python.exe -B -X utf8 "{script}" --profile full', 1)
        self.assertEqual(validate_processes([sw, parent, worker], 42, 44), [sw, parent, worker])
        relative = row(43, "python.exe tools/mcp_server.py --solidworks-agent", 1, CurrentDirectory=str(ROOT))
        self.assertEqual(validate_processes([sw, relative, worker], 42, 44), [sw, relative, worker])
        for cli in (f'python.exe "{script}" --_assembly-worker',
                    f'python.exe -c "{script}"', 'python.exe tools/mcp_server.py',
                    f'python.exe "{ROOT.parent / "other/tools/mcp_server.py"}" --profile full'):
            with self.subTest(cli=cli), self.assertRaisesRegex(RuntimeError, "OTHER_PYTHON_WORKER_REQUIRES_REVIEW"):
                validate_processes([sw, row(43, cli, 1), worker], 42, 44)
        # A second resident stdio MCP dispatcher (e.g., Antigravity + Codex running simultaneously) is allowed,
        # while any concurrent native worker (`--_assembly-worker`, `run_reconstruct.py`, or unknown python) stays blocked.
        second_ide_mcp = row(46, f'python.exe -B -X utf8 "{script}" --profile full', 99)
        self.assertEqual(validate_processes([sw, parent, second_ide_mcp, worker], 42, 44),
                         [sw, parent, second_ide_mcp, worker])
        for cli in (f'python.exe "{script}" --_assembly-worker', "python.exe run_reconstruct.py",
                    f'python.exe "{ROOT.parent / "other/tools/mcp_server.py"}" --profile full',
                    "python.exe unrelated.py"):
            with self.subTest(cli=cli), self.assertRaisesRegex(RuntimeError, r"OTHER_PYTHON_WORKER_REQUIRES_REVIEW: pid=45"):
                validate_processes([sw, parent, worker, row(45, cli, 43)], 42, 44)


if __name__ == "__main__":
    unittest.main()
