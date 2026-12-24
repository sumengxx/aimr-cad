# -*- coding: utf-8 -*-
"""R6 Engineering Delivery Closed-Loop Tests (Zero SolidWorks COM / Zero Network).

Covers:
  - Immutable R5 project version -> R6 6-folder delivery ZIP (STEP + GB A3 PDF + B-rep DFM
    + EBOM/MBOM + provenance receipt + ZIP CRC/SHA-256 self-check).
  - Recovery from SQLite STEP BLOB even after original occ_builds STEP is moved/deleted.
  - Persistent SQLite project delivery listing & on-demand ZIP integrity verification.
  - Tamper detection inside ZIP archives.
  - Honesty & security gates: CSRF header, DRAFT/DAMAGED rejection, FAIL -> REVIEW_REQUIRED,
    and strict_gate blocking non-PASS versions.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import site
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from fastapi.testclient import TestClient  # noqa: E402
from core import app_paths, factory_release_pack as rel, project_store as store  # noqa: E402
import run_web  # noqa: E402


def _plate_instr(depth: float = 12.0) -> dict:
    return {
        "version": "2.0",
        "unit": "mm",
        "name": "R6_MountingPlate",
        "manufacturing": {"material": "45", "drawing_no": "AIMR-R6-001"},
        "features": [
            {
                "op": "extrude",
                "id": "F1",
                "plane": "front",
                "start_offset": 0,
                "depth": depth,
                "merge": False,
                "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 50},
            },
            {
                "op": "hole",
                "id": "H1",
                "on": "F1.top",
                "diameter": 8,
                "positions": [[15, 15], [65, 15], [15, 35], [65, 35]],
                "through": True,
            },
        ],
    }


class TestR6EngineeringDeliveryLoop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"AIMR_DATA_DIR": tmp.name, "AIMR_OFFLINE": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 5052))
        self.headers = {"Origin": "http://127.0.0.1:8621", "X-AIMR-Versions": "1"}
        resp = self.client.post(
            "/api/workbench/projects",
            json={"name": "R6测试安装板项目", "process_type": "cnc_machining"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.pid = resp.json()["project_id"]

    def test_r5_pass_version_to_r6_verified_delivery_even_after_disk_step_deleted(self):
        # 1. Build & save immutable PASS version V1 in SQLite
        b_resp = self.client.post(
            "/api/workbench/occ-build-verify",
            headers=self.headers,
            json={
                "instruction": _plate_instr(12.0),
                "project_id": self.pid,
                "save_version": True,
                "version_note": "初版过检件",
                "requirements_text": "80x50x12 安装板 4xØ8通孔",
                "auto_repair": False,
                "geometry_requirements": {"expected_dims_mm": [80, 50, 12]},
            },
        )
        self.assertEqual(b_resp.status_code, 200, b_resp.text)
        b_data = b_resp.json()
        self.assertEqual(b_data["design_version"]["version"], 1)
        self.assertEqual(b_data["design_version"]["status"], "PASS")

        # 2. Delete original occ_builds STEP from disk to prove R6 recovers cleanly from SQLite BLOB!
        orig_step = Path(b_data["step"])
        self.assertTrue(orig_step.is_file())
        orig_step.unlink()
        self.assertFalse(orig_step.exists())

        # 3. Trigger R6 1-click delivery closed-loop
        d_resp = self.client.post(
            f"/api/workbench/projects/{self.pid}/versions/1/deliver",
            headers=self.headers,
            json={"auto_generate_drawings": True, "run_step_brep_dfm": True, "strict_gate": True},
        )
        self.assertEqual(d_resp.status_code, 200, d_resp.text)
        manifest = d_resp.json()
        self.assertTrue(manifest["zip_integrity_verified"])
        self.assertTrue(manifest["verification"]["ok"])
        self.assertEqual(manifest["verification"]["checked_step_headers"], 1)
        self.assertEqual(manifest["verification"]["checked_pdf_headers"], 1)
        self.assertEqual(manifest["folder_counts"]["02_Neutral_STEP"], 1)
        self.assertEqual(manifest["folder_counts"]["04_Drawings_PDF"], 1)
        self.assertGreaterEqual(manifest["folder_counts"]["06_DFM_Receipt"], 5)
        self.assertEqual(manifest["traceability"]["project_id"], self.pid)
        self.assertEqual(manifest["traceability"]["version"], 1)
        self.assertEqual(manifest["traceability"]["step_sha256"], b_data["step_sha256"])

        # 4. Inspect actual ZIP contents + traceability JSON + PDF magic header
        zip_path = Path(manifest["zip_path"])
        self.assertTrue(zip_path.is_file())
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("06_DFM_Receipt/DELIVERY_TRACEABILITY.json", names)
            self.assertIn("06_DFM_Receipt/INSTRUCTION_V1.json", names)
            self.assertIn("06_DFM_Receipt/DFM_AUDIT_SUMMARY.json", names)
            self.assertIn("06_DFM_Receipt/RELEASE_MANIFEST.json", names)
            tr = json.loads(zf.read("06_DFM_Receipt/DELIVERY_TRACEABILITY.json").decode("utf-8"))
            self.assertEqual(tr["version_status"], "PASS")
            self.assertEqual(tr["step_sha256"], b_data["step_sha256"])
            pdfs = [n for n in names if n.startswith("04_Drawings_PDF/") and n.endswith(".pdf")]
            self.assertEqual(len(pdfs), 1)
            self.assertTrue(zf.read(pdfs[0]).startswith(b"%PDF-"))

        # 5. Verify on-demand verify endpoint, download endpoint, and SQLite project deliveries list
        pkg_id = manifest["package_id"]
        v_resp = self.client.get(f"/api/workbench/release-packages/{pkg_id}/verify")
        self.assertEqual(v_resp.status_code, 200, v_resp.text)
        self.assertTrue(v_resp.json()["ok"])

        dl_resp = self.client.get(f"/api/workbench/release-packages/{pkg_id}/download")
        self.assertEqual(dl_resp.status_code, 200)
        self.assertEqual(hashlib.sha256(dl_resp.content).hexdigest(), manifest["zip_sha256"])

        list_resp = self.client.get(f"/api/workbench/projects/{self.pid}/deliveries", headers={"Origin": "http://127.0.0.1:8621"})
        self.assertEqual(list_resp.status_code, 200, list_resp.text)
        deliveries = list_resp.json()["deliveries"]
        self.assertEqual(len(deliveries), 1)
        self.assertEqual(deliveries[0]["package_id"], pkg_id)
        self.assertEqual(deliveries[0]["version"], 1)
        self.assertTrue(deliveries[0]["zip_integrity_verified"])

    def test_honesty_gates_and_tamper_detection(self):
        # 1. Draft without STEP -> HTTP 422
        draft_resp = self.client.post(
            f"/api/workbench/projects/{self.pid}/versions",
            headers=self.headers,
            json={"instruction": _plate_instr(10.0), "version_note": "仅草稿"},
        )
        self.assertEqual(draft_resp.status_code, 200)
        self.assertEqual(
            self.client.post(f"/api/workbench/projects/{self.pid}/versions/1/deliver", headers=self.headers, json={}).status_code,
            422,
        )

        # 2. Missing CSRF header -> HTTP 403
        self.assertEqual(
            self.client.post(f"/api/workbench/projects/{self.pid}/versions/1/deliver", json={}).status_code,
            403,
        )

        # 3. FAIL version -> strict_gate blocks 422; non-strict marks REVIEW_REQUIRED (never READY_FOR_MANUFACTURING)
        fail_build = self.client.post(
            "/api/workbench/occ-build",
            headers=self.headers,
            json={
                "instruction": _plate_instr(10.0),
                "project_id": self.pid,
                "save_version": True,
                "geometry_requirements": {"expected_dims_mm": [80, 50, 99]},
            },
        )
        self.assertEqual(fail_build.status_code, 200)
        v_num = fail_build.json()["design_version"]["version"]
        self.assertEqual(fail_build.json()["design_version"]["status"], "FAIL")

        strict_resp = self.client.post(
            f"/api/workbench/projects/{self.pid}/versions/{v_num}/deliver",
            headers=self.headers,
            json={"strict_gate": True},
        )
        self.assertEqual(strict_resp.status_code, 422)

        non_strict = self.client.post(
            f"/api/workbench/projects/{self.pid}/versions/{v_num}/deliver",
            headers=self.headers,
            json={"strict_gate": False, "auto_generate_drawings": False},
        )
        self.assertEqual(non_strict.status_code, 200, non_strict.text)
        m_fail = non_strict.json()
        self.assertEqual(m_fail["readiness_status"], "REVIEW_REQUIRED")
        self.assertTrue(any("FAIL" in s for s in m_fail["missing_checklist"]))

        # 4. Tamper with a file inside the generated ZIP -> verify_release_package_zip catches SHA mismatch!
        zp = Path(m_fail["zip_path"])
        tampered = zp.with_name("tampered.zip")
        with zipfile.ZipFile(zp, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename.endswith("DELIVERY_TRACEABILITY.json"):
                    data = data + b" "
                zout.writestr(info, data)
        v_bad = rel.verify_release_package_zip(tampered)
        self.assertFalse(v_bad["ok"])
        self.assertTrue(any("SHA-256" in s or "字节数" in s for s in v_bad["issues"]))

        # 5. Damaged SQLite payload -> HTTP 422
        with store._connect(app_paths.get_db_path()) as conn:
            conn.execute("UPDATE design_versions SET payload='{}' WHERE project_id=? AND version=?", (self.pid, v_num))
        self.assertEqual(
            self.client.post(
                f"/api/workbench/projects/{self.pid}/versions/{v_num}/deliver",
                headers=self.headers,
                json={},
            ).status_code,
            422,
        )


if __name__ == "__main__":
    unittest.main()
