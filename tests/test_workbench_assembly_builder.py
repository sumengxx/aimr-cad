"""Offline source discovery and assembly-builder signature checks."""

from base64 import b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch
from uuid import uuid4

import run_web
from fastapi.testclient import TestClient
import pymupdf

from core import drawing_requirements, part_task, workbench_assembly as assembly, workflow_runner as workflow


URL = "/api/workbench/assembly-sources"
BASE = "http://127.0.0.1:8621"
MARKER = {"X-AIMR-Drawing": "1"}
PLATE = "制作矩形安装板，长120mm，宽70mm，厚8mm，横向孔距96mm，纵向孔距48mm，四角四个Ø8通孔。"


class AssemblyBuilderTests(unittest.TestCase):
    def setUp(self):
        self.root = run_web.PROJECT_ROOT / "output" / ("assembly-builder-fixture-" + uuid4().hex)
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.enterContext(patch.object(workflow, "ROOT", self.root))
        self.enterContext(patch.object(drawing_requirements, "ROOT", self.root))
        self.store = part_task.TaskStore(self.root / "tasks")
        self.enterContext(patch.object(run_web, "_TASKS", self.store))
        self.client = TestClient(run_web.app, base_url=BASE, client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)

    def native(self, name, contents=b"readonly part fixture", mtime=None):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def task(self, **changes):
        task = self.store.create(PLATE)
        task = self.store.confirm(task["task_id"], task["parsed"])
        if changes:
            task.update(changes)
            self.store._write(task)
        return task

    def sources(self):
        response = self.client.get(URL, headers=MARKER)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return response.json()

    def test_requires_real_loopback_host_origin_and_drawing_header(self):
        remote = TestClient(run_web.app, base_url=BASE, client=("192.0.2.1", 50000))
        self.addCleanup(remote.close)
        with patch.object(assembly, "list_assembly_sources") as loader:
            for client, headers in [
                (remote, MARKER), (self.client, {}), (self.client, {"X-AIMR-Drawing": "0"}),
                (self.client, {**MARKER, "Host": "untrusted.example"}),
                (self.client, {**MARKER, "Origin": "https://untrusted.example"}),
            ]:
                response = client.get(URL, headers=headers)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
            loader.assert_not_called()

    def test_only_eligible_bindable_single_part_tasks_are_listed(self):
        confirmed = self.task()
        accepted = self.task(status="accepted")
        self.task(family=part_task.SHAFT_FIT)
        self.task(family=part_task.BRACKETS)
        self.task(geometry_limitation="只完成试件")
        self.store.create(PLATE)
        damaged = self.task()
        frozen = self.store.directory(damaged["task_id"]) / "v1/plan.json"
        frozen.write_bytes(frozen.read_bytes() + b" ")
        corrupted = self.store.root / ("a" * 32) / "task.json"
        corrupted.parent.mkdir()
        corrupted.write_text("broken", encoding="utf-8")
        data = self.sources()
        rows = {row["task_id"]: row for row in data["tasks"]}
        self.assertEqual(set(rows), {confirmed["task_id"], accepted["task_id"]})
        self.assertEqual(rows[accepted["task_id"]]["status"], "accepted")
        for row in rows.values():
            self.assertEqual(set(row), {"task_id", "version", "label", "family", "status", "updated", "reference_faces", "bounds_mm", "dims_mm"})
            binding = assembly._task_binding(self.store, row)
            self.assertEqual(binding["version"], row["version"])
            self.assertEqual(row["dims_mm"], [120.0, 70.0, 8.0])
            labels = [f["label"] for f in row["reference_faces"]]
            self.assertIn("BASE 底面 (Z=0)", labels)
            self.assertIn("BASE 顶面 (Z=8)", labels)

    def test_native_candidates_are_newest_first_with_exact_hashes_and_limits(self):
        first = self.native("output/fixture/a.sldprt", b"a fixture", 100)
        second = self.native("deliverables/b.SLDPRT", b"expected bytes", 200)
        self.native("output/~$locked.SLDPRT", mtime=300)
        self.native("deliverables/copy.tmp.sldprt", mtime=310)
        self.native("output/tmp/scratch.sldprt", mtime=320)
        self.native("output/assembly.SLDASM", mtime=330)
        self.native("private/offlimits.sldprt", mtime=340)
        entries = self.sources()["native_parts"]
        self.assertEqual([row["path"] for row in entries], ["deliverables/b.SLDPRT", "output/fixture/a.sldprt"])
        for row, path in zip(entries, [second, first]):
            expected = path.read_bytes()
            self.assertEqual(row["file"], path.name)
            self.assertEqual(row["sha256"], sha256(expected).hexdigest())
            self.assertEqual(row["size_bytes"], len(expected))
            self.assertEqual(assembly._part_file(row), {"path": row["path"], "sha256": row["sha256"]})
        with patch.object(assembly, "_SOURCE_LIMIT", 1):
            self.assertEqual(self.sources()["native_parts"], entries[:1])

    def test_path_boundaries_and_failed_file_read(self):
        escape = self.native("private/escape.SLDPRT")
        self.native("output/readable.sldprt")
        self.native("deliverables/unreadable.sldprt")
        with self.assertRaisesRegex(ValueError, "output 或 deliverables"):
            assembly._part_file({"path": "output/../private/escape.SLDPRT", "sha256": workflow.sha(escape)})
        link = self.root / "output" / "escape-link.sldprt"
        try:
            link.symlink_to(escape)
        except (OSError, NotImplementedError):
            pass
        actual = workflow.sha

        def digest(path):
            if Path(path).name == "unreadable.sldprt":
                raise OSError("fixture read error")
            return actual(path)

        with patch.object(workflow, "sha", side_effect=digest):
            self.assertEqual([row["path"] for row in self.sources()["native_parts"]], ["output/readable.sldprt"])

    def test_html_keeps_original_controls_and_loads_builder_before_whole_assembly(self):
        html = self.client.get("/").text
        for name in (
            "wholeWorkbench", "wholeTemplate", "wholePlanFile", "wholeReviewed", "wholePrepare", "wholeRun",
            "wholeDownloads", "wholeViewsCard", "wholeViewsImg", "wholeViewsLink",
            "wholeMotionCard", "wholeMotionSummary", "wholeMotionRows",
            "advancedAssemblyBar", "advancedSendToAssembly", "advancedGoAssembly",
            "assemblyWorkbench", "assemblyForm", "assemblyPreview", "assemblyDownload",
            "wholeLoadDraft", "wholeExportPlan", "wholeAssemblyEditor", "wholeEditorFields", "wholeEditorJson",
            "wholeNewCustom", "wholeCatalogCard", "featurePreviewStage", "featurePreviewMeta", "featurePreviewWarn",
            "assemblyOpenWorkshop", "assemblyOpenNativeTemplate",
        ):
            self.assertEqual(html.count(f' id="{name}"'), 1, name)
        self.assertLess(html.index('src="/workbench-static/assembly-builder.js"'),
                        html.index('src="/workbench-static/whole-assembly.js"'))
        self.assertIn('src="/workbench-static/feature-preview.js"', html)
        self.assertEqual(self.client.get("/workbench-static/feature-preview.js").status_code, 200)
        line = next(line for line in html.splitlines() if 'id="wholePlanFile"' in line)
        self.assertNotIn("required", line)
        self.assertEqual(self.client.get("/workbench-static/assembly-builder.js").status_code, 200)

    def test_js_pose_passes_python_pose_and_end_to_end_prepare(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js required for cross-language pose validation")
        script = ("const {eulerToPose}=require('./web/workbench/assembly-builder.js');"
                  "process.stdout.write(JSON.stringify(eulerToPose([13.275,-20,32],[41,-35,117])));")
        pose = json.loads(subprocess.check_output([node, "-e", script], cwd=run_web.PROJECT_ROOT, text=True))
        self.assertEqual(assembly._pose(pose), pose)
        self.assertEqual(pose[9:12], [0.013275, -0.02, 0.032])

        with pymupdf.open() as doc:
            page = doc.new_page()
            for y, cells in ((40, ("QTY", "PART NUMBER", "DESCRIPTION")), (55, ("1", "A-10", "Sleeve"))):
                for x, cell in zip((30, 125, 280), cells):
                    page.insert_text((x, y), cell, fontsize=10)
            pdf = doc.tobytes()
        response = self.client.post("/api/workbench/drawing-reads/prepare", headers=MARKER, json={
            "drawing": {"name": "fixture.pdf", "content": b64encode(pdf).decode()},
        })
        self.assertEqual(response.status_code, 200, response.text)
        read_id = response.json()["read_id"]
        directory = "/api/workbench/drawing-reads/" + read_id
        draft_response = self.client.get(directory + "/plan-draft", headers=MARKER)
        self.assertEqual(draft_response.status_code, 200, draft_response.text)
        draft = draft_response.json()
        part_path = self.native("deliverables/sleeve.sldprt")
        binding = next(row for row in self.sources()["native_parts"] if row["file"] == part_path.name)
        for part in draft["parts"]:
            del part["task_id"]
            del part["version"]
            part.update(path=binding["path"], sha256=binding["sha256"])
        draft["assembly"]["top_parts"][0]["pose"] = pose
        confirmed = self.client.post(directory + "/whole-assembly", headers=MARKER, json={"plan": draft, "reviewed": True})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        job = confirmed.json()
        self.assertEqual(job["status"], "confirmed")
        receipt = workflow.read(self.store.root / "whole-assemblies" / job["id"] / "plan.json")
        self.assertEqual(receipt["spec"]["top_parts"][0]["pose"], pose)

    def test_custom_assembly_without_pdf_catalog_prepares_and_validates(self):
        part_a = self.native("output/base.sldprt", b"base part")
        part_b = self.native("deliverables/cap.sldprt", b"cap part")
        sources = {row["file"]: row for row in self.sources()["native_parts"]}
        identity = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
        shifted = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0.02, 1, 0, 0, 0]
        plan = {
            "scope": "custom",
            "parts": [
                {"number": "P-01", "file": part_a.name, "quantity": 1,
                 "path": sources[part_a.name]["path"], "sha256": sources[part_a.name]["sha256"]},
                {"number": "P-02", "file": part_b.name, "quantity": 1,
                 "path": sources[part_b.name]["path"], "sha256": sources[part_b.name]["sha256"]},
            ],
            "assembly": {
                "name": "无图册自定义装配",
                "top_parts": [
                    {"alias": "Base", "file": part_a.name, "fixed": True, "pose": identity},
                    {"alias": "Cap", "file": part_b.name, "fixed": False, "pose": shifted},
                ],
                "mates": [
                    {
                        "type": "coincident",
                        "a": {"component": "Base", "kind": "plane", "origin_mm": [0, 0, 20], "axis": [0, 0, 1]},
                        "b": {"component": "Cap", "kind": "plane", "origin_mm": [0, 0, 0], "axis": [0, 0, 1]},
                    }
                ],
                "motion_poses": [],
                "stackup_checks": [],
            },
        }
        # Rejects missing header or unreviewed
        self.assertEqual(self.client.post("/api/workbench/whole-assemblies/custom", json={"plan": plan, "reviewed": True}).status_code, 403)
        self.assertEqual(self.client.post("/api/workbench/whole-assemblies/custom", headers=MARKER, json={"plan": plan, "reviewed": False}).status_code, 422)
        # Accepts standalone custom plan without PDF catalog
        res = self.client.post("/api/workbench/whole-assemblies/custom", headers=MARKER, json={"plan": plan, "reviewed": True})
        self.assertEqual(res.status_code, 200, res.text)
        job = res.json()
        self.assertIsNone(job["read_id"])
        self.assertEqual(job["assembly_scope"], "custom")
        self.assertEqual(job["status"], "confirmed")
        self.assertEqual(job["part_types"], 2)
        self.assertEqual(job["instances"], 2)
        self.assertEqual(job["mates"], 1)
        self.assertEqual(job["motion_poses"], 0)
        plan["assembly"]["top_parts"][1]["fixed"] = True
        fixed_pair = self.client.post("/api/workbench/whole-assemblies/custom", headers=MARKER,
                                      json={"plan": plan, "reviewed": True})
        self.assertEqual(fixed_pair.status_code, 422, fixed_pair.text)
        self.assertIn("配合两端均为固定组件", fixed_pair.text)
        fetched = self.client.get("/api/workbench/whole-assemblies/" + job["id"], headers=MARKER)
        self.assertEqual(fetched.status_code, 200, fetched.text)
        self.assertEqual(fetched.json()["id"], job["id"])
        bundle = workflow.read(self.store.root / "whole-assemblies" / job["id"] / "plan.json")
        self.assertEqual(bundle["sources"], [])
        self.assertEqual(bundle["scope"], "custom")

    def test_native_part_sibling_instruction_extracts_stacked_boss_and_hole_reference_faces(self):
        part = self.native("output/runs/boss/带凸台底板.SLDPRT", b"boss part", 500)
        (part.parent / "instruction.json").write_text(json.dumps({
            "version": "2.0",
            "unit": "mm",
            "name": "带凸台底板",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60}, "depth": 10.0},
                {"id": "F2", "op": "extrude", "on": {"target": "F1", "kind": "top"}, "plane": "front",
                 "start_offset": 0.0, "profile": {"type": "rect", "x": 32, "y": 13, "w": 56, "h": 34}, "depth": 14.0},
                {"id": "H1", "op": "hole", "on": {"target": "F1", "kind": "top"}, "diameter": 6.6,
                 "positions": [[15, 15], [105, 45]]},
            ],
        }, ensure_ascii=False), encoding="utf-8")
        plain = self.native("output/plain.SLDPRT", b"plain part", 400)
        rows = {row["file"]: row for row in self.sources()["native_parts"]}
        self.assertEqual(rows[plain.name]["reference_faces"], [])
        self.assertGreater(rows[part.name]["updated"], 0)
        refs = rows[part.name]["reference_faces"]
        by_label = {f["label"]: f for f in refs}
        self.assertEqual(by_label["F1 底面 (Z=0)"]["origin_mm"], [60.0, 30.0, 0.0])
        self.assertEqual(by_label["F1 底面 (Z=0)"]["axis"], [0.0, 0.0, -1.0])
        self.assertEqual(by_label["F2 顶面 (Z=24)"]["origin_mm"], [60.0, 30.0, 24.0])
        self.assertEqual(by_label["F2 顶面 (Z=24)"]["axis"], [0.0, 0.0, 1.0])
        self.assertEqual(by_label["H1 孔 #1 (Ø6.6)"]["kind"], "cylinder")
        self.assertEqual(by_label["H1 孔 #1 (Ø6.6)"]["radius_mm"], 3.3)
        self.assertEqual(rows[part.name]["bounds_mm"], [0.0, 0.0, 0.0, 120.0, 60.0, 24.0])
        self.assertEqual(rows[part.name]["dims_mm"], [120.0, 60.0, 24.0])

    def test_v140_kernel_ops_reference_faces_and_bounds_extraction(self):
        # 1) Mirror body part (half bracket X in [0, 40] mirrored across right -> X in [-40, 40])
        mirror_part = self.native("output/runs/mirror/对称支架.SLDPRT", b"mirror part", 600)
        (mirror_part.parent / "instruction.json").write_text(json.dumps({
            "version": "2.0", "unit": "mm", "name": "对称支架",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 40, "h": 30}, "depth": 12.0},
                {"id": "M1", "op": "mirror", "mirror_plane": "right", "plane_offset": 0.0, "mirror_body": True},
            ],
        }, ensure_ascii=False), encoding="utf-8")

        # 2) Loft transition duct (50x50 square at Z=0 -> R15 circle at Z=60)
        loft_part = self.native("output/runs/loft/方转圆过渡管.SLDPRT", b"loft part", 610)
        (loft_part.parent / "instruction.json").write_text(json.dumps({
            "version": "2.0", "unit": "mm", "name": "方转圆过渡管",
            "features": [
                {"id": "L1", "op": "loft", "plane": "front", "sections": [
                    {"offset": 0.0, "profile": {"type": "rect", "x": -25, "y": -25, "w": 50, "h": 50}},
                    {"offset": 60.0, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 15}},
                ]},
            ],
        }, ensure_ascii=False), encoding="utf-8")

        # 3) Revolve spindle along Y axis
        rev_part = self.native("output/runs/rev/阶梯轴.SLDPRT", b"revolve part", 620)
        (rev_part.parent / "instruction.json").write_text(json.dumps({
            "version": "2.0", "unit": "mm", "name": "阶梯轴",
            "features": [
                {"id": "R1", "op": "revolve", "plane": "front", "axis": "y", "angle_deg": 360,
                 "profile": {"type": "polygon", "points": [[0, 0], [16, 0], [16, 80], [0, 80]]}},
            ],
        }, ensure_ascii=False), encoding="utf-8")

        rows = {row["file"]: row for row in self.sources()["native_parts"]}
        self.assertEqual(rows[mirror_part.name]["bounds_mm"], [-40.0, 0.0, 0.0, 40.0, 30.0, 12.0])
        self.assertEqual(rows[mirror_part.name]["dims_mm"], [80.0, 30.0, 12.0])
        mirror_labels = {f["label"] for f in rows[mirror_part.name]["reference_faces"]}
        self.assertIn("F1 顶面 (Z=12) (镜像)", mirror_labels)

        self.assertEqual(rows[loft_part.name]["bounds_mm"], [-25.0, -25.0, 0.0, 25.0, 25.0, 60.0])
        self.assertEqual(rows[loft_part.name]["dims_mm"], [50.0, 50.0, 60.0])
        loft_labels = {f["label"] for f in rows[loft_part.name]["reference_faces"]}
        self.assertIn("L1 放样底面 (0)", loft_labels)
        self.assertIn("L1 放样顶面 (60)", loft_labels)

        self.assertEqual(rows[rev_part.name]["dims_mm"], [32.0, 80.0, 32.0])
        rev_labels = {f["label"] for f in rows[rev_part.name]["reference_faces"]}
        self.assertIn("R1 下端面 (0)", rev_labels)
        self.assertIn("R1 上端面 (80)", rev_labels)

    def test_js_motion_sampling_matches_python_rodrigues_and_passes_custom_prepare(self):
        from assembly.fast_face_selector import rodrigues_transform

        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js required for cross-language kinematics validation")

        # 1) Exact 16-float cross-language agreement: JS rodriguesPose == Python rodrigues_transform
        py_tf = rodrigues_transform([0.01, -0.025, 0.04], [1.0, 2.0, 3.0], 67.5)
        js_tf = json.loads(subprocess.check_output(
            [node, "-e",
             "const {rodriguesPose}=require('./web/workbench/assembly-builder.js');"
             "process.stdout.write(JSON.stringify(rodriguesPose([10,-25,40],[1,2,3],67.5)));"],
            cwd=run_web.PROJECT_ROOT, text=True,
        ))
        self.assertEqual(len(js_tf), 16)
        for a, b in zip(py_tf, js_tf):
            self.assertAlmostEqual(a, b, places=10)

        # 2) End-to-end JS autoSuggestMates -> inferMotionJoints -> generateMotionPoses -> Python /custom API
        housing = self.native("output/runs/kin/housing.sldprt", b"housing fixture", 700)
        (housing.parent / "instruction.json").write_text(json.dumps({
            "version": "2.0", "unit": "mm", "name": "Housing",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0,
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 20}, "depth": 30.0},
                {"id": "H1", "op": "hole", "on": {"target": "F1", "kind": "top"},
                 "diameter": 20.0, "positions": [[0, 0]]},
            ],
        }), encoding="utf-8")
        crank = self.native("output/runs/kin/crank.sldprt", b"crank fixture", 710)
        (crank.parent / "instruction.json").write_text(json.dumps({
            "version": "2.0", "unit": "mm", "name": "Crank",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0.0,
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 9.8}, "depth": 30.0},
                {"id": "F2", "op": "extrude", "on": {"target": "F1", "kind": "top"}, "plane": "front",
                 "start_offset": 0.0, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 18}, "depth": 8.0},
            ],
        }), encoding="utf-8")

        sources_payload = self.sources()
        by_file = {row["file"]: row for row in sources_payload["native_parts"]}
        script = (
            "const b=require('./web/workbench/assembly-builder.js');"
            "const data=JSON.parse(require('fs').readFileSync(0,'utf8'));"
            "const {sources, housing, crank}=data;"
            "const plan={scope:'custom',parts:["
            "{number:'P-01',file:housing.file,quantity:1,source_page:1,path:housing.path,sha256:housing.sha256},"
            "{number:'P-02',file:crank.file,quantity:1,source_page:1,path:crank.path,sha256:crank.sha256}"
            "],assembly:{name:'RevoluteAutoMotion',top_parts:["
            "{alias:'Housing',file:housing.file,fixed:true,pose:b.eulerToPose([0,0,0],[0,0,0])},"
            "{alias:'Crank',file:crank.file,fixed:false,pose:b.eulerToPose([0,0,0],[0,0,0])}"
            "],mates:[],motion_poses:[],stackup_checks:[]}};"
            "const m=b.autoSuggestMates(plan,sources,{apply:true});"
            "const joints=b.inferMotionJoints(plan,sources);"
            "const j=joints[0];"
            "const gen=b.generateMotionPoses(plan,{driver:j.driver,motion:j.defaultMotion,"
            "origin_mm:j.origin_mm,axis:j.axis,start:0,end:360,steps:9,apply:true});"
            "process.stdout.write(JSON.stringify({mates:m,joints,gen,plan}));"
        )
        out = json.loads(subprocess.check_output(
            [node, "-e", script],
            input=json.dumps({"sources": sources_payload, "housing": by_file["housing.sldprt"], "crank": by_file["crank.sldprt"]}),
            cwd=run_web.PROJECT_ROOT, text=True,
        ))
        self.assertEqual(out["joints"][0]["jointKind"], "revolute")
        self.assertGreaterEqual(len(out["plan"]["assembly"]["mates"]), 2)
        self.assertEqual(out["gen"]["count"], 9)

        # Submit the JS-generated kinematic plan directly to Python /custom API
        res = self.client.post("/api/workbench/whole-assemblies/custom", headers=MARKER,
                               json={"plan": out["plan"], "reviewed": True})
        self.assertEqual(res.status_code, 200, res.text)
        job = res.json()
        self.assertEqual(job["status"], "confirmed")
        self.assertEqual(job["motion_poses"], 9)
        self.assertGreaterEqual(job["mates"], 2)


if __name__ == "__main__":
    unittest.main()
