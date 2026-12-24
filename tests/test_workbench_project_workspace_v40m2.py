"""Zero-COM Unit & REST API Tests for v4.0-M2: App/Data Dir Separation, SQLite Project Workspace,
Visual Artifact Pickers & Strictly Sanitized Support Diagnostic Exporter.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import site
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import run_web  # noqa: E402
from core import app_paths, factory_release_pack, project_store  # noqa: E402


class AppPathsSeparationTests(unittest.TestCase):
    def test_portable_env_override_and_readonly_appdata_fallback(self):
        tmp_app = Path(tempfile.mkdtemp(prefix="aimr_app_root_"))
        tmp_data = Path(tempfile.mkdtemp(prefix="aimr_user_data_"))
        self.addCleanup(shutil.rmtree, tmp_app, ignore_errors=True)
        self.addCleanup(shutil.rmtree, tmp_data, ignore_errors=True)

        prev_env = os.environ.pop(app_paths.ENV_DATA_DIR, None)
        try:
            # 1. Writable portable/dev dir -> keeps data inside app_root
            info_dev = app_paths.resolve_data_root_info(tmp_app)
            self.assertEqual(info_dev["mode"], "portable_workspace")
            self.assertFalse(info_dev["is_separated"])
            self.assertEqual(info_dev["data_root"], tmp_app.resolve())

            # 2. Protected install dir detection (Program Files on Windows)
            if os.name == "nt":
                self.assertTrue(app_paths.is_protected_install_dir(Path(r"C:\Program Files\AIMR")))
                self.assertTrue(app_paths.is_protected_install_dir(Path(r"C:\Program Files (x86)\AIMR")))

            # 3. Simulated read-only install root -> falls back to OS user appdata dir
            info_ro = app_paths.resolve_data_root_info(tmp_app, force_readonly_app=True)
            self.assertEqual(info_ro["mode"], "user_appdata")
            self.assertTrue(info_ro["is_separated"])
            self.assertEqual(info_ro["data_root"], app_paths.get_default_user_data_dir())

            # 4. Explicit AIMR_DATA_DIR override -> redirects output & allows safe artifact reads inside it
            os.environ[app_paths.ENV_DATA_DIR] = str(tmp_data)
            info_env = app_paths.resolve_data_root_info(tmp_app)
            self.assertEqual(info_env["mode"], "env_override")
            self.assertTrue(info_env["is_separated"])
            self.assertEqual(info_env["data_root"], tmp_data.resolve())
            self.assertEqual(app_paths.get_output_root(tmp_app), (tmp_data / "output").resolve())
            self.assertEqual(app_paths.get_tasks_root(tmp_app), (tmp_data / ".aimr_tasks").resolve())

            # Verify safe artifact resolver permits file inside AIMR_DATA_DIR/output but rejects traversal!
            step_in_data = tmp_data / "output" / "demo" / "part.step"
            step_in_data.parent.mkdir(parents=True, exist_ok=True)
            step_in_data.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
            resolved = factory_release_pack.resolve_safe_artifact("demo/part.step", project_root=tmp_app)
            self.assertEqual(resolved, step_in_data.resolve())

            with self.assertRaises(ValueError):
                factory_release_pack.resolve_safe_artifact("../../Windows/win.ini", project_root=tmp_app)
        finally:
            if prev_env is not None:
                os.environ[app_paths.ENV_DATA_DIR] = prev_env
            else:
                os.environ.pop(app_paths.ENV_DATA_DIR, None)


class SqliteProjectStoreAndDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="aimr_proj_store_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.prev_env = os.environ.pop(app_paths.ENV_DATA_DIR, None)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        if self.prev_env is not None:
            os.environ[app_paths.ENV_DATA_DIR] = self.prev_env
        else:
            os.environ.pop(app_paths.ENV_DATA_DIR, None)

    def test_project_crud_search_assign_and_non_destructive_delete(self):
        p1 = project_store.create_project(
            "减速箱输入轴组件",
            description="45钢调质阶梯轴 + 30211 轴承位",
            tags=["45钢", "轴类", "车磨"],
            process_type="turning",
            project_root=self.tmp,
        )
        p2 = project_store.create_project(
            "Q235 电气控制箱支架",
            description="2mm 激光下料折弯件",
            tags="Q235, 钣金",
            process_type="sheet_metal",
            project_root=self.tmp,
        )
        self.assertTrue(p1["project_id"].startswith("PRJ_"))
        self.assertEqual(p1["tags"], ["45钢", "轴类", "车磨"])
        self.assertEqual(p2["tags"], ["Q235", "钣金"])

        # Search by keyword & tag
        q_res = project_store.list_projects(query="阶梯轴", project_root=self.tmp)
        self.assertEqual([x["project_id"] for x in q_res], [p1["project_id"]])
        tag_res = project_store.list_projects(tag="钣金", project_root=self.tmp)
        self.assertEqual([x["project_id"] for x in tag_res], [p2["project_id"]])

        # Update project metadata
        upd = project_store.update_project(
            p1["project_id"],
            name="减速箱输入轴组件 Rev.B",
            tags=["45钢", "Rev.B"],
            project_root=self.tmp,
        )
        self.assertEqual(upd["name"], "减速箱输入轴组件 Rev.B")
        self.assertEqual(upd["tags"], ["45钢", "Rev.B"])

        # Register an artifact and assign it to project p1
        step_fp = self.tmp / "output" / "shaft_demo" / "input_shaft.step"
        step_fp.parent.mkdir(parents=True, exist_ok=True)
        step_fp.write_text("ISO-10303-21;\nDATA;\nENDSEC;\n", encoding="utf-8")
        art = project_store.register_artifact(step_fp, project_root=self.tmp)
        self.assertEqual(art["kind"], "step")
        self.assertEqual(art["rel_path"], "shaft_demo/input_shaft.step")

        assigned = project_store.assign_artifact_to_project(art["artifact_id"], p1["project_id"], project_root=self.tmp)
        self.assertEqual(assigned["project_id"], p1["project_id"])
        fetched = project_store.get_project(p1["project_id"], project_root=self.tmp)
        self.assertEqual(fetched["artifact_count"], 1)
        self.assertEqual(fetched["artifacts"][0]["rel_path"], "shaft_demo/input_shaft.step")

        # Deleting project MUST NOT delete CAD files on disk, and detaches artifact cleanly
        del_res = project_store.delete_project(p1["project_id"], project_root=self.tmp)
        self.assertTrue(del_res["deleted"])
        self.assertTrue(step_fp.is_file())
        arts_after = project_store.list_artifacts(kind="step", auto_sync_if_empty=False, project_root=self.tmp)
        self.assertEqual(len(arts_after), 1)
        self.assertIsNone(arts_after[0]["project_id"])

    def test_sync_output_artifacts_filters_skips_noise_and_prunes_deleted(self):
        out = self.tmp / "output"
        (out / "v37_demo").mkdir(parents=True)
        (out / "v37_demo" / "shaft.step").write_text("STEP-A", encoding="utf-8")
        (out / "v37_demo" / "bracket_flat.dxf").write_text("0\nSECTION\n0\nEOF\n", encoding="utf-8")
        (out / "v37_demo" / "shaft.SLDPRT").write_bytes(b"FAKE-SLDPRT")
        (out / "v37_demo" / "_checkpoints").mkdir()
        (out / "v37_demo" / "_checkpoints" / "ignored.step").write_text("NOISE", encoding="utf-8")

        (out / "occ_builds" / "OCC_20261209_abc123").mkdir(parents=True)
        (out / "occ_builds" / "OCC_20261209_abc123" / "plate.step").write_text("STEP-B", encoding="utf-8")

        (out / "production_drawings" / "DRW_20261209_111111").mkdir(parents=True)
        (out / "production_drawings" / "DRW_20261209_111111" / "AIMR-P01.pdf").write_bytes(b"%PDF-1.4\n")

        (out / "release_packages" / "REL_20261209_222222").mkdir(parents=True)
        (out / "release_packages" / "REL_20261209_222222" / "Demo_FactoryRelease.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)

        sync1 = project_store.sync_output_artifacts(project_root=self.tmp)
        self.assertTrue(sync1["ok"])
        counts = sync1["counts_by_kind"]
        self.assertEqual(counts.get("step"), 2)
        self.assertEqual(counts.get("dxf"), 1)
        self.assertEqual(counts.get("sldprt"), 1)
        self.assertEqual(counts.get("pdf_drawing"), 1)
        self.assertEqual(counts.get("release_zip"), 1)
        self.assertEqual(counts.get("scan_dir"), 2)  # v37_demo + occ_builds/OCC_20261209_abc123

        step_rels = {a["rel_path"] for a in project_store.list_artifacts(kind="step", project_root=self.tmp)}
        self.assertEqual(step_rels, {"v37_demo/shaft.step", "occ_builds/OCC_20261209_abc123/plate.step"})
        dir_rels = {a["rel_path"] for a in project_store.list_artifacts(kind="scan_dir", project_root=self.tmp)}
        self.assertEqual(dir_rels, {"v37_demo", "occ_builds/OCC_20261209_abc123"})

        # Re-sync with no changes -> 0 upserts (incremental fast path!)
        sync2 = project_store.sync_output_artifacts(project_root=self.tmp)
        self.assertEqual(sync2["upserted"], 0)
        self.assertEqual(sync2["pruned"], 0)

        # Delete a file -> pruned cleanly on next sync
        (out / "v37_demo" / "bracket_flat.dxf").unlink()
        sync3 = project_store.sync_output_artifacts(project_root=self.tmp)
        self.assertEqual(sync3["pruned"], 1)
        self.assertEqual(project_store.list_artifacts(kind="dxf", auto_sync_if_empty=False, project_root=self.tmp), [])

    def test_diagnostic_bundle_redacts_secrets_and_os_username(self):
        # Dynamically assemble synthetic secrets so static secret scanners never flag this test file
        fake_sk = "sk-" + "TestSecret9876543210ABCDEF"
        fake_bearer = "Bearer " + "eyJhbGciOiJIUzI1NiJ9_TestSecretToken123456"
        fake_pass = "DB_PASSWORD=MySuperSecretPass2026!"
        fake_email = "engineer.alice@factory-demo.example"
        fake_win_path = r"C:\Users\SecretOwner\Documents\cad_log.txt"

        log_fp = self.tmp / "output" / "workbench-launch.log"
        log_fp.parent.mkdir(parents=True, exist_ok=True)
        log_fp.write_text(
            f"[INFO] boot ok at {fake_win_path}\n"
            f"[DEBUG] auth header: {fake_bearer}\n"
            f"[DEBUG] openai key: {fake_sk}\n"
            f"[DEBUG] {fake_pass} contact={fake_email}\n",
            encoding="utf-8",
        )

        res = project_store.export_diagnostic_bundle(project_root=self.tmp)
        self.assertTrue(res["ok"])
        self.assertEqual(res["sw_solver_calls"], 0)
        self.assertGreaterEqual(res["redactions_applied"], 5)

        zp = Path(res["zip_path"])
        self.assertTrue(zp.is_file())
        with ZipFile(zp, "r") as zf:
            names = set(zf.namelist())
            self.assertTrue({
                "README_DIAGNOSTIC.txt",
                "system_info.json",
                "storage_layout.json",
                "doctor_report.json",
                "project_db_stats.json",
                "recent_logs_sanitized.txt",
            }.issubset(names))
            for name in names:
                content = zf.read(name).decode("utf-8")
                self.assertNotIn(fake_sk, content)
                self.assertNotIn("eyJhbGciOiJIUzI1NiJ9_TestSecretToken123456", content)
                self.assertNotIn("MySuperSecretPass2026!", content)
                self.assertNotIn(fake_email, content)
                self.assertNotIn("SecretOwner", content)

            sanitized_log = zf.read("recent_logs_sanitized.txt").decode("utf-8")
            self.assertIn("[REDACTED_API_KEY]", sanitized_log)
            self.assertIn("Bearer [REDACTED_TOKEN]", sanitized_log)
            self.assertIn("DB_PASSWORD=[REDACTED]", sanitized_log)
            self.assertIn("[REDACTED_EMAIL]", sanitized_log)
            self.assertIn(r"C:\Users\[REDACTED_USER]", sanitized_log)


class WorkbenchProjectWorkspaceRestTests(unittest.TestCase):
    def setUp(self):
        self.tmp_data = Path(tempfile.mkdtemp(prefix="aimr_v40m2_api_"))
        self.addCleanup(shutil.rmtree, self.tmp_data, ignore_errors=True)
        self.prev_env = os.environ.get(app_paths.ENV_DATA_DIR)
        os.environ[app_paths.ENV_DATA_DIR] = str(self.tmp_data)
        self.addCleanup(self._restore_env)
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.addCleanup(self.client.close)

    def _restore_env(self):
        if self.prev_env is not None:
            os.environ[app_paths.ENV_DATA_DIR] = self.prev_env
        else:
            os.environ.pop(app_paths.ENV_DATA_DIR, None)

    def test_home_html_exposes_project_workspace_and_visual_pickers(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        html = r.text
        for token in (
            'id="projectWorkspaceCard"',
            'id="projExportDiagBtn"',
            'id="projSyncArtifactsBtn"',
            'id="occPreviewStepSelect"',
            'id="caseDfmStepSelect"',
            'id="gdtStepSelect"',
            'id="gdtDxfSelect"',
            'id="relScanDirSelect"',
            '/workbench-static/project-workspace.js',
        ):
            self.assertIn(token, html)

    def test_end_to_end_project_occ_autoregister_picker_and_diagnostic_api(self):
        # 1. Storage info reports separated AIMR_DATA_DIR cleanly
        st = self.client.get("/api/workbench/storage-info")
        self.assertEqual(st.status_code, 200, st.text)
        st_data = st.json()
        self.assertEqual(st_data["mode"], "env_override")
        self.assertTrue(st_data["is_separated"])
        self.assertIn("db_stats", st_data)

        # 2. Create -> List -> Patch -> Get project via REST
        cr = self.client.post("/api/workbench/projects", json={
            "name": "API 测试伺服安装板",
            "process_type": "cnc_machining",
            "tags": ["6061", "安装板"],
            "description": "v4.0-M2 集成测试",
        })
        self.assertEqual(cr.status_code, 200, cr.text)
        pid = cr.json()["project_id"]

        ls = self.client.get("/api/workbench/projects?q=伺服")
        self.assertEqual(ls.status_code, 200)
        self.assertEqual([p["project_id"] for p in ls.json()["projects"]], [pid])

        pt = self.client.patch(f"/api/workbench/projects/{pid}", json={"name": "API 测试伺服安装板 v2"})
        self.assertEqual(pt.status_code, 200)
        self.assertEqual(pt.json()["name"], "API 测试伺服安装板 v2")

        # 3. Run OpenCASCADE build tagged with project_id -> auto-registered in SQLite artifacts!
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "V40M2_Servo_Plate",
            "manufacturing": {"material": "6061"},
            "features": [
                {"id": "B1", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 50}, "depth": 10},
                {"id": "H1", "op": "hole", "on": "B1.top", "positions": [[15, 15], [65, 35]], "diameter": 6.6, "through": True},
            ],
        }
        occ_r = self.client.post("/api/workbench/occ-build", json={"instruction": instr, "project_id": pid})
        self.assertEqual(occ_r.status_code, 200, occ_r.text)
        occ_data = occ_r.json()
        self.assertTrue(Path(occ_data["step"]).is_relative_to(self.tmp_data.resolve()))

        # Confirm newly built STEP & scan_dir are immediately listed under this project!
        arts_step = self.client.get(f"/api/workbench/artifacts?kind=step&project_id={pid}")
        self.assertEqual(arts_step.status_code, 200)
        step_items = arts_step.json()["artifacts"]
        self.assertEqual(len(step_items), 1)
        self.assertIn("V40M2_Servo_Plate.step", step_items[0]["rel_path"])

        arts_dir = self.client.get(f"/api/workbench/artifacts?kind=scan_dir&project_id={pid}")
        self.assertEqual(arts_dir.status_code, 200)
        self.assertEqual(len(arts_dir.json()["artifacts"]), 1)

        # 4. Export & download sanitized diagnostic bundle + verify invalid ID rejection
        diag_r = self.client.post("/api/workbench/diagnostics/export")
        self.assertEqual(diag_r.status_code, 200, diag_r.text)
        diag_data = diag_r.json()
        self.assertTrue(diag_data["ok"])
        dl_r = self.client.get(diag_data["download_url"])
        self.assertEqual(dl_r.status_code, 200)
        self.assertGreater(len(dl_r.content), 200)

        bad_dl = self.client.get("/api/workbench/diagnostics/..evil/download")
        self.assertEqual(bad_dl.status_code, 400)

        # 5. Delete project archive safely
        del_r = self.client.delete(f"/api/workbench/projects/{pid}")
        self.assertEqual(del_r.status_code, 200)
        self.assertTrue(del_r.json()["deleted"])


if __name__ == "__main__":
    unittest.main()
