"""Regression coverage for catalog source links and guarded assembly submission."""

from base64 import b64encode
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import pymupdf

import run_web
from assembly.fast_face_selector import IDENTITY_TRANSFORM, rodrigues_transform
from core import part_task, workbench_assembly, workflow_runner as workflow


def booklet():
    with pymupdf.open() as doc:
        page = doc.new_page()
        for y, columns in (
            (40, ("QTY", "PART NUMBER", "DESCRIPTION")),
            (55, ("1", "ASM-10", "Sleeve")),
            (70, ("1", "ASM-20", "Shaft")),
        ):
            for x, word in zip((30, 125, 280), columns):
                page.insert_text((x, y), word, fontsize=10)
        return doc.tobytes()


class WholeAssemblyWorkbenchTests(unittest.TestCase):
    headers = {"X-AIMR-Drawing": "1"}

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=workflow.ROOT / "output")))
        self.store = part_task.TaskStore(self.root / "tasks")
        self.enterContext(patch.object(run_web, "_TASKS", self.store))
        self.client = self.enterContext(TestClient(run_web.app, base_url="http://127.0.0.1:8621"))
        data = booklet()
        prepared = self.client.post("/api/workbench/drawing-reads/prepare", headers=self.headers,
                                    json={"drawing": {"name": "fixture.pdf", "content": b64encode(data).decode()}})
        self.assertEqual(prepared.status_code, 200, prepared.text)
        self.url = "/api/workbench/drawing-reads/" + prepared.json()["read_id"]
        self.plan = {"scope": "all_bom", "parts": [], "assembly": {
            "name": "Fixture", "top_parts": [], "mates": [], "motion_poses": []}}
        for i, alias, fixed in ((10, "Sleeve", True), (20, "Shaft", False)):
            file = self.root / (alias + ".SLDPRT")
            file.write_bytes(alias.encode())
            self.plan["parts"].append(dict(number=f"ASM-{i}", file=file.name, quantity=1, source_page=1,
                                           path=file.relative_to(workflow.ROOT).as_posix(), sha256=workflow.sha(file)))
            self.plan["assembly"]["top_parts"].append(
                dict(alias=alias, file=file.name, fixed=fixed, pose=list(IDENTITY_TRANSFORM)))
        self.plan["assembly"]["mates"].append(dict(type="concentric",
            a=dict(component="Sleeve", kind="cylinder", origin_mm=[0,0,0], axis=[0,0,1], radius_mm=7),
            b=dict(component="Shaft", kind="cylinder", origin_mm=[0,0,0], axis=[0,0,1], radius_mm=6.8)))
        self.plan["assembly"]["motion_poses"] = [
            dict(label=f"{angle} deg", driver="Shaft", targets={
                "Shaft": rodrigues_transform([0,0,0], [0,0,1], angle)})
            for angle in (0, 90)
        ]

    def confirm(self, plan, reviewed=True):
        return self.client.post(self.url + "/whole-assembly", headers=self.headers,
                                json={"plan": plan, "reviewed": reviewed})

    def test_identifies_bom_and_queues_a_confirmed_motion_job_once(self):
        catalog = self.client.get(self.url + "/catalog", headers=self.headers)
        self.assertEqual(catalog.status_code, 200)
        self.assertEqual([(r["number"], r["quantity"], r["page"]) for r in catalog.json()["parts"]],
                         [("ASM-10", 1, 1), ("ASM-20", 1, 1)])
        self.assertEqual(self.confirm(self.plan, False).status_code, 422)
        response = self.confirm(self.plan)
        self.assertEqual(response.status_code, 200, response.text)
        state = response.json()
        self.assertEqual(state["motion_poses"], 2)
        stored = workflow.read(self.store.root / "whole-assemblies" / state["id"] / "plan.json")
        self.assertEqual(stored["spec"]["motion_poses"][0]["targets"]["Sleeve"], list(IDENTITY_TRANSFORM))
        with patch.dict("os.environ", {"AIMR_NATIVE_PID": "1234"}), patch.object(
            run_web.app.state.native_queue, "submit"
        ) as queue:
            for _ in range(2):
                queued = self.client.post(f"/api/workbench/whole-assemblies/{state['id']}/run", headers=self.headers)
                self.assertEqual(queued.json()["status"], "queued")
            queue.assert_called_once()
        self.assertEqual(self.client.get("/api/workbench/tasks", headers=self.headers).json()[0]["kind"], "whole")

    def test_blocks_wrong_bom_stale_part_invalid_pose_and_skipped_interference(self):
        broken = deepcopy(self.plan)
        broken["parts"][1]["quantity"] = 2
        self.assertEqual(self.confirm(broken).status_code, 422)
        broken = deepcopy(self.plan)
        broken["parts"][0]["sha256"] = "0" * 64
        self.assertEqual(self.confirm(broken).status_code, 422)
        broken = deepcopy(self.plan)
        broken["assembly"]["top_parts"][0]["pose"][0] = -1
        self.assertEqual(self.confirm(broken).status_code, 422)
        broken = deepcopy(self.plan)
        broken["assembly"]["motion_poses"][1]["check_interference"] = False
        self.assertEqual(self.confirm(broken).status_code, 422)
        broken = deepcopy(self.plan)
        broken["assembly"]["motion_poses"].pop()
        self.assertEqual(self.confirm(broken).status_code, 422)
        self.assertEqual(self.client.get(self.url + "/catalog").status_code, 403)

    def test_never_executes_an_edited_assembly_plan(self):
        state = self.confirm(self.plan).json()
        queued, _ = workbench_assembly.claim(self.store, state["id"])
        path = self.store.root / "whole-assemblies" / state["id"] / "plan.json"
        path.write_bytes(path.read_bytes() + b" ")
        with patch("assembly.declarative_runner.run_declarative_assembly") as native:
            workbench_assembly.run(self.store, queued, 1234)
        native.assert_not_called()
        self.assertEqual(workbench_assembly.get(self.store, state["id"])["status"], "failed")

    def test_catalog_list_and_hierarchical_plan_draft_with_subassemblies_and_standard_parts(self):
        with pymupdf.open() as doc:
            p1 = doc.new_page()
            p1.insert_text((30, 20), "PROJECT No 05A-15-00", fontsize=10)
            for y, columns in (
                (40, ("QTY", "PART NUMBER", "DESCRIPTION")),
                (55, ("1", "05A-15-00-2-02-CRANK", "FLYWHEEL")),
                (70, ("1", "05A-15-00-2-04-CONROD", "ARM")),
                (85, ("2", "05A-15-00-M4x18", "CYL HEAD SCREW")),
            ):
                for x, word in zip((30, 125, 310), columns):
                    p1.insert_text((x, y), word, fontsize=10)
            p2 = doc.new_page()
            p2.insert_text((40, 40), "2-02.1  2-02.2", fontsize=10)
            hier_pdf = doc.tobytes()

        # Upload twice to verify SHA-256 deduplication in GET /api/workbench/catalogs
        r1 = self.client.post("/api/workbench/drawing-reads/prepare", headers=self.headers,
                              json={"drawing": {"name": "stirling-mini.pdf", "content": b64encode(hier_pdf).decode()}})
        r2 = self.client.post("/api/workbench/drawing-reads/prepare", headers=self.headers,
                              json={"drawing": {"name": "stirling-mini.pdf", "content": b64encode(hier_pdf).decode()}})
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        read_id = r1.json()["read_id"]
        url = "/api/workbench/drawing-reads/" + read_id

        cat = self.client.get(url + "/catalog", headers=self.headers)
        self.assertEqual(cat.status_code, 200, cat.text)
        roles = {row["lookup"]: row["role"] for row in cat.json()["parts"]}
        self.assertEqual(roles, {
            "2-02": "subassembly",
            "2-02.1": "detail_part",
            "2-02.2": "detail_part",
            "2-04": "custom_part",
            "M4x18": "standard_part",
        })

        listed = self.client.get("/api/workbench/catalogs", headers=self.headers)
        self.assertEqual(listed.status_code, 200)
        stirling_entries = [row for row in listed.json() if row["drawing"] == "stirling-mini.pdf"]
        self.assertEqual(len(stirling_entries), 1)
        self.assertEqual(
            (stirling_entries[0]["read_id"], stirling_entries[0]["bom_count"],
             stirling_entries[0]["subassembly_count"], stirling_entries[0]["detail_count"],
             stirling_entries[0]["standard_count"]),
            (read_id, 3, 1, 2, 1),
        )
        self.assertEqual(self.client.get("/api/workbench/catalogs").status_code, 403)

        draft_res = self.client.get(url + "/plan-draft", headers=self.headers)
        self.assertEqual(draft_res.status_code, 200, draft_res.text)
        draft = draft_res.json()
        self.assertEqual(draft["scope"], "all_bom")
        self.assertEqual(len(draft["assembly"]["subassemblies"]), 1)
        sub = draft["assembly"]["subassemblies"][0]
        self.assertTrue(sub["fixed"])
        self.assertEqual(sub["file"], "Sub_2_02.SLDASM")
        self.assertEqual([p["file"] for p in sub["parts"]], ["P_2_02_1.SLDPRT", "P_2_02_2.SLDPRT"])
        self.assertEqual([p["file"] for p in draft["assembly"]["top_parts"]],
                         ["P_2_04.SLDPRT", "STD_M4x18.SLDPRT", "STD_M4x18.SLDPRT"])
        std_part = next(p for p in draft["parts"] if p["file"] == "STD_M4x18.SLDPRT")
        self.assertIn("path", std_part)
        self.assertNotIn("task_id", std_part)

        # Bind native files & mates onto the hierarchically expanded draft and verify all_bom accepts it
        for row in draft["parts"]:
            f = self.root / row["file"]
            f.write_bytes(row["file"].encode())
            row.pop("task_id", None)
            row.pop("version", None)
            row["path"] = f.relative_to(workflow.ROOT).as_posix()
            row["sha256"] = workflow.sha(f)
        for top_item in draft["assembly"]["top_parts"]:
            draft["assembly"]["mates"].append(dict(
                type="coincident",
                a=dict(component=f"{sub['alias']}/{sub['parts'][0]['alias']}", kind="plane", origin_mm=[0,0,0], axis=[0,0,1]),
                b=dict(component=top_item["alias"], kind="plane", origin_mm=[0,0,0], axis=[0,0,1]),
            ))
        # Static geometry is checked through native mates without motion samples.
        ok = self.client.post(url + "/whole-assembly", headers=self.headers, json={"plan": draft, "reviewed": True})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual((ok.json()["part_types"], ok.json()["instances"]), (4, 5))
        self.assertEqual((ok.json()["mates"], ok.json()["motion_poses"]), (3, 0))

        # Dropping one detail part under a subassembly must fail all_bom coverage
        missing = deepcopy(draft)
        missing["parts"] = [p for p in missing["parts"] if p["file"] != "P_2_02_2.SLDPRT"]
        missing["assembly"]["subassemblies"][0]["parts"] = [missing["assembly"]["subassemblies"][0]["parts"][0]]
        bad = self.client.post(url + "/whole-assembly", headers=self.headers, json={"plan": missing, "reviewed": True})
        self.assertEqual(bad.status_code, 422)

    def test_running_job_reports_incremental_motion_sample_progress(self):
        state = self.confirm(self.plan).json()
        queued, _ = workbench_assembly.claim(self.store, state["id"])
        job_dir = self.store.root / "whole-assemblies" / state["id"]
        queued["status"] = "running"
        workflow.atomic(job_dir / "job.json", queued)
        rec = job_dir / queued["run_id"] / "DECLARATIVE_ASSEMBLY_RECORD.json"
        rec.parent.mkdir(parents=True, exist_ok=True)
        workflow.atomic(rec, {"completed_motion_samples": [{"label": "0 deg"}]})
        live = workbench_assembly.get(self.store, state["id"])
        self.assertEqual(live["passed_motion_poses"], 1)
