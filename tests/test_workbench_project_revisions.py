"""Project versions: exercise SQLite, actual OCC output, restoration and HTTP boundaries."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import site
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
from fastapi.testclient import TestClient
from core import project_store as store, app_paths
import run_web


def plate(depth):
    return {"version": "2.0", "unit": "mm", "name": "R5_Plate", "features": [
        {"op": "extrude", "id": "B1", "plane": "front", "depth": depth, "merge": False,
         "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 50}},
    ]}


class RevisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"AIMR_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 5050))
        self.headers = {"Origin": "http://127.0.0.1:8621", "X-AIMR-Versions": "1"}
        self.projects = "/api/workbench/projects"
        self.pid = self.client.post(self.projects, json={"name": "试制件"}).json()["project_id"]
        self.path = self.projects + "/" + self.pid + "/versions"

    def draft(self, depth=10, **kw):
        response = self.client.post(self.path, json={"instruction": plate(depth), **kw}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_save_restore_fork_download_and_reopen(self):
        self.assertEqual(self.draft(requirements_text="底板", version_note="初稿")["version"], 1)
        for depth, version, route in [(10, 2, "occ-build"), (12, 3, "occ-build-verify")]:
            res = self.client.post("/api/workbench/" + route, headers=self.headers, json={
                "instruction": plate(depth), "project_id": self.pid, "save_version": True,
                "parent_version": version - 1, "auto_repair": False,
                "geometry_requirements": {"expected_dims_mm": [80, 50, depth]},
            })
            self.assertEqual(res.status_code, 200, res.text)
            report = res.json()
            self.assertIn("design_version", report, report.get("version_error"))
            rev = report["design_version"]
            self.assertEqual((rev["version"], rev["status"]), (version, "PASS"))
            self.assertAlmostEqual(rev["volume_mm3"], 4000 * depth, places=1)
            output = Path(report["step"])
            self.assertTrue(output.resolve().is_relative_to(self.root.resolve()))
            output.rename(output.with_suffix(".moved"))
            saved = self.client.get(f"{self.path}/{version}/step")
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(hashlib.sha256(saved.content).hexdigest(), report["step_sha256"])
        old = self.client.get(self.path + "/2").json()
        self.assertEqual(old["instruction"], plate(10))
        self.assertEqual(self.draft(14, parent_version=2)["version"], 4)
        self.assertEqual(self.client.get(self.path + "/2").json(), old)
        versions = self.client.get(self.path).json()["versions"]
        self.assertEqual([(x["version"], x["parent"]) for x in versions], [(4, 2), (3, 2), (2, 1), (1, None)])
        self.assertTrue(all("instruction" not in x for x in versions))
        self.assertEqual(self.client.get(self.path + "/1/step").status_code, 404)
        self.assertEqual(len(self.client.get(self.path + "?before=3").json()["versions"]), 2)

    def test_isolation_and_incomplete_input(self):
        self.draft()
        other = store.create_project("独立项目")["project_id"]
        path = self.projects + "/" + other + "/versions"
        self.assertEqual(self.client.get(path + "/1").status_code, 404)
        self.assertEqual(self.client.post(path, headers=self.headers, json={
            "instruction": plate(10), "parent_version": 1}).status_code, 422)
        self.assertEqual(self.client.post(self.path, json={"instruction": plate(12)}).status_code, 403)
        self.assertEqual(self.client.post(self.path, headers=self.headers, json={"instruction": {}}).status_code, 422)
        with self.assertRaises(ValueError):
            store.save_design_version(self.pid, dict(plate(10), api_key="do-not-archive"))
        self.assertEqual(len(store.list_design_versions(self.pid)), 1)

    def test_legacy_build_does_not_opt_in_and_failed_check_is_recorded(self):
        for save in (False, True):
            res = self.client.post("/api/workbench/occ-build", headers=self.headers, json={
                "project_id": self.pid, "instruction": plate(10), "save_version": save,
                "geometry_requirements": {"expected_dims_mm": [80, 50, 99]},
            }).json()
            self.assertEqual("design_version" in res, save)
        self.assertEqual(store.list_design_versions(self.pid)[0]["status"], "FAIL")
        self.assertEqual(len(store.list_design_versions(self.pid)), 1)

    def test_parallel_append_and_archive(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            versions = list(pool.map(lambda i: store.save_design_version(self.pid, plate(i)), range(1, 9)))
        self.assertEqual(sorted(v["version"] for v in versions), list(range(1, 9)))
        self.assertTrue(store.delete_project(self.pid)["archived"])
        with self.assertRaises(ValueError):
            store.save_design_version(self.pid, plate(9))
        self.assertEqual(len(store.list_design_versions(self.pid)), 8)
        store.update_project(self.pid, status="active")
        self.assertEqual(self.draft()["version"], 9)

    def test_corruption_is_detected_before_restore(self):
        self.draft()
        self.draft(12)
        with store._connect(app_paths.get_db_path()) as conn:
            conn.execute("UPDATE design_versions SET payload='{}' WHERE version=1")
        self.assertEqual(self.client.get(self.path + "/1").status_code, 422)
        self.assertEqual([v["status"] for v in store.list_design_versions(self.pid)], ["DRAFT", "DAMAGED"])

    def test_store_failure_keeps_build_downloadable(self):
        with patch.object(store, "save_design_version", side_effect=sqlite3.OperationalError("simulated")):
            result = self.client.post("/api/workbench/occ-build", headers=self.headers, json={
                "instruction": plate(10), "project_id": self.pid, "save_version": True}).json()
        self.assertTrue(result["ok"])
        self.assertIn("version_error", result)
        self.assertTrue(Path(result["step"]).is_file())
        self.assertFalse(store.list_design_versions(self.pid))


if __name__ == "__main__":
    unittest.main()
