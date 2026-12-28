# -*- coding: utf-8 -*-
"""Plugin v1.6.0 Zero-COM Cross-Platform Regression Tests for `solidworks_edit_part`:
  1. Offline preflight validation across all 4 edit ops (`edit_cut_depth`, `edit_dimension`,
     `add_fillet`, `add_chamfer`), bound `requirements_file`, SHA-256 fingerprint changes,
     and strict negative controls (no-op edits, duplicate names, traversal, tampering).
  2. Guarded `inspect` & `apply` isolated child-worker dispatch (`--_edit-worker`),
     independent delivered SHA-256 + source-unchanged verification, tamper detection,
     and `RUN_ID_ALREADY_USED` enforcement.
  3. `native_session_guard.validate_processes` blocks concurrent `--_edit-worker` processes,
     and `aimr://solidworks/edit-guide` is served cleanly over `--profile full` stdio MCP.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from core import native_session_guard, solidworks_agent_mcp as sw_mcp, solidworks_native_edit as native_edit, workflow_runner as workflow  # noqa: E402


def _make_sample_edge_target() -> dict:
    return {
        "points_mm": [
            [10.0, 0.0, 20.0],
            [20.0, 0.0, 20.0],
            [30.0, 0.0, 20.0],
        ]
    }


class TestV160SolidWorksEditPart(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="aimr_v160_sw_edit_")
        self.ws = Path(self._tmp.name).resolve()
        self.part_file = self.ws / "ValveBody_Verified.SLDPRT"
        self.part_file.write_bytes(b"FAKE_NATIVE_SLDPRT_BINARY_V1")
        self.part_sha = hashlib.sha256(self.part_file.read_bytes()).hexdigest()

        self.drawing = self.ws / "valve_drawing.png"
        Image.new("RGB", (64, 48), "white").save(self.drawing)
        self.drawing_sha = hashlib.sha256(self.drawing.read_bytes()).hexdigest()

        self.req_file = self.ws / "requirements.json"
        self.req_file.write_text(
            json.dumps(
                {
                    "id": "valve_edit_req",
                    "version": 1,
                    "part": "ValveBody_Verified",
                    "revision": "B",
                    "sources": [{"id": "S1", "path": "@workspace/valve_drawing.png", "sha256": self.drawing_sha}],
                    "checks": [
                        {
                            "id": "ENV_X",
                            "label": "Width X",
                            "source_view": "FRONT",
                            "critical": True,
                            "metric": "envelope",
                            "axis": "x",
                            "value_mm": 208.0,
                            "tolerance_mm": 0.05,
                        }
                    ],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _dispatch(self, name: str, **args) -> dict:
        return sw_mcp.dispatch_tool(name, args, project_root=ROOT, workspace_dir=str(self.ws))["structuredContent"]

    def _write_plan(self, payload: dict, filename: str = "edit_plan.json") -> str:
        p = self.ws / filename
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return f"@workspace/{filename}"

    def test_1_preflight_validates_all_four_ops_and_detects_tampering(self):
        plan_ref = self._write_plan(
            {
                "schema_version": 1,
                "id": "ValveBody_Finish_R3",
                "source_part": {"path": "@workspace/ValveBody_Verified.SLDPRT", "sha256": self.part_sha},
                "requirements_file": "@workspace/requirements.json",
                "output_name": "ValveBody_R3.SLDPRT",
                "export_step": True,
                "operations": [
                    {
                        "op": "edit_cut_depth",
                        "feature_name": "F12_BLIND_POCKET",
                        "expected_before_mm": 18.0,
                        "depth_mm": 20.0,
                    },
                    {
                        "op": "edit_dimension",
                        "dimension_name": "D1@Sketch_Boss",
                        "expected_before_mm": 54.0,
                        "value_mm": 56.0,
                    },
                    {
                        "op": "add_fillet",
                        "feature_name": "CAST_FILLET_R3",
                        "radius_mm": 3.0,
                        "scope": "selected_edges",
                        "targets": [_make_sample_edge_target()],
                        "fallback_per_edge": True,
                    },
                    {
                        "op": "add_fillet",
                        "feature_name": "NECK_FILLET_R2",
                        "radius_mm": 2.0,
                        "scope": "surface_edges",
                        "surface_kind": "cylinder",
                        "surface_radius_mm": 27.0,
                        "face_points_mm": [[0.0, 27.0, 40.0]],
                    },
                    {
                        "op": "add_chamfer",
                        "feature_name": "PORT_CHAMFER_C1P5",
                        "distance_mm": 1.5,
                        "angle_deg": 45.0,
                        "scope": "selected_edges",
                        "targets": [_make_sample_edge_target()],
                    },
                    {
                        "op": "add_chamfer",
                        "feature_name": "FLANGE_CHAMFER_1X3",
                        "distance_mm": 1.0,
                        "distance2_mm": 3.0,
                        "scope": "surface_edges",
                        "surface_kind": "plane",
                        "face_points_mm": [[50.0, 0.0, 10.0]],
                    },
                ],
            }
        )
        res = self._dispatch("solidworks_edit_part", mode="preflight", plan_path=plan_ref)
        self.assertEqual(res["status"], "ready_for_native", res)
        self.assertEqual(res["native_calls"], 0)
        self.assertEqual(res["operation_count"], 6)
        self.assertTrue(res["requirements_bound"])
        self.assertRegex(res["preflight_sha256"], r"^[a-f0-9]{64}$")

        # Mutating source .SLDPRT MUST immediately fail preflight with SOURCE_PART_SHA_CHANGED
        self.part_file.write_bytes(b"TAMPERED_SLDPRT_BYTES")
        res_tamper = self._dispatch("solidworks_edit_part", mode="preflight", plan_path=plan_ref)
        self.assertEqual(res_tamper["status"], "blocked_edit")
        self.assertIsNone(res_tamper["preflight_sha256"])
        self.assertTrue(any("SOURCE_PART_SHA_CHANGED" in i for i in res_tamper["issues"]))

        # Restore part and verify strict negative controls
        self.part_file.write_bytes(b"FAKE_NATIVE_SLDPRT_BINARY_V1")
        bad_cases = [
            ("unknown_top_field", {"schema_version": 1, "source_part": {"path": "@workspace/ValveBody_Verified.SLDPRT"}, "operations": [], "bogus": 1}),
            ("invalid_dim_no_at", {"schema_version": 1, "source_part": {"path": "@workspace/ValveBody_Verified.SLDPRT"}, "operations": [{"op": "edit_dimension", "dimension_name": "D1_NO_AT", "expected_before_mm": 10, "value_mm": 12}]}),
            ("noop_cut_depth", {"schema_version": 1, "source_part": {"path": "@workspace/ValveBody_Verified.SLDPRT"}, "operations": [{"op": "edit_cut_depth", "feature_name": "CUT1", "expected_before_mm": 10, "depth_mm": 10}]}),
            ("dup_feature_name", {"schema_version": 1, "source_part": {"path": "@workspace/ValveBody_Verified.SLDPRT"}, "operations": [
                {"op": "add_fillet", "feature_name": "R3_DUP", "radius_mm": 3.0, "scope": "all_sharp"},
                {"op": "add_fillet", "feature_name": "R3_DUP", "radius_mm": 2.0, "scope": "all_sharp"},
            ]}),
            ("non_sldprt_source", {"schema_version": 1, "source_part": {"path": "@workspace/valve_drawing.png"}, "operations": []}),
        ]
        for label, bad_payload in bad_cases:
            with self.subTest(case=label):
                bad_ref = self._write_plan(bad_payload, f"bad_{label}.json")
                r_bad = self._dispatch("solidworks_edit_part", mode="preflight", plan_path=bad_ref)
                self.assertEqual(r_bad["status"], "blocked_edit", r_bad)
                self.assertIsNone(r_bad["preflight_sha256"])

        # Empty operations list is valid for inspect preflight, but MUST be blocked on apply!
        empty_ref = self._write_plan(
            {"schema_version": 1, "source_part": {"path": "@workspace/ValveBody_Verified.SLDPRT", "sha256": self.part_sha}, "operations": []},
            "inspect_only.json",
        )
        r_insp_pf = self._dispatch("solidworks_edit_part", mode="preflight", plan_path=empty_ref)
        self.assertEqual(r_insp_pf["status"], "ready_for_native")
        with self.assertRaisesRegex(ValueError, "EDIT_PREFLIGHT_CHANGED_OR_BLOCKED"):
            self._dispatch(
                "solidworks_edit_part",
                mode="apply",
                plan_path=empty_ref,
                preflight_sha256=r_insp_pf["preflight_sha256"],
                native_pid=42,
                run_id="empty_apply_blocked",
            )

    def test_2_inspect_and_apply_dispatch_isolated_worker_and_verify_reopen(self):
        # 2a. mode="inspect" isolated child worker flow
        insp_ref = self._write_plan(
            {"schema_version": 1, "source_part": {"path": "@workspace/ValveBody_Verified.SLDPRT", "sha256": self.part_sha}, "operations": []},
            "inspect_plan.json",
        )
        insp_pf = self._dispatch("solidworks_edit_part", mode="preflight", plan_path=insp_ref)
        self.assertEqual(insp_pf["status"], "ready_for_native")

        def fake_inspect_run(invocation, **kwargs):
            self.assertEqual(invocation[5:7], ["--_edit-worker", "inspect"])
            run_id = invocation[-1]
            delivery = self.ws / "cad_deliverables" / f"agent_{run_id}"
            delivery.mkdir(parents=True, exist_ok=True)
            workflow.atomic(
                delivery / "PART_INSPECTION.json",
                {
                    "mode": "inspect",
                    "completed": True,
                    "stage": "completed_inspection",
                    "source_sha256": self.part_sha,
                    "documents_empty": True,
                    "solver_calls": 0,
                    "baseline_health": {"healthy": True, "features": [{"id": 1, "name": "BODY", "type": "Extrusion"}]},
                    "dimensions": [{"full_name": "D1@BODY", "value": 208.0}],
                    "sharp_edge_inventory": {"complete": True, "edges": [{"status": "sharp", "points_mm": _make_sample_edge_target()["points_mm"]}]},
                    "baseline_dims_mm": [208.0, 94.64, 148.0],
                    "baseline_volume_mm3": 979512.0,
                },
            )
            return Mock(returncode=0, stdout="", stderr="")

        with (
            patch.object(sw_mcp.reconstruction, "require_agent_native_host") as host_chk,
            patch.object(sw_mcp.subprocess, "run", side_effect=fake_inspect_run),
        ):
            r_insp = self._dispatch(
                "solidworks_edit_part",
                mode="inspect",
                plan_path=insp_ref,
                preflight_sha256=insp_pf["preflight_sha256"],
                native_pid=777,
                run_id="ValveInspect_01",
            )
        host_chk.assert_called_once_with(777)
        self.assertEqual(r_insp["status"], "completed", r_insp)
        self.assertTrue(r_insp["inspection_verified"])
        self.assertTrue(r_insp["source_unchanged"])
        self.assertEqual(r_insp["feature_count"], 1)
        self.assertEqual(r_insp["dimension_count"], 1)
        self.assertEqual(r_insp["sharp_edge_count"], 1)

        # 2b. mode="apply" isolated child worker flow + delivered SHA & reopen verification
        apply_ref = self._write_plan(
            {
                "schema_version": 1,
                "source_part": {"path": "@workspace/ValveBody_Verified.SLDPRT", "sha256": self.part_sha},
                "output_name": "ValveBody_Filleted.SLDPRT",
                "operations": [
                    {"op": "add_fillet", "feature_name": "CAST_R3", "radius_mm": 3.0, "scope": "all_sharp"}
                ],
            },
            "apply_plan.json",
        )
        apply_pf = self._dispatch("solidworks_edit_part", mode="preflight", plan_path=apply_ref)
        self.assertEqual(apply_pf["status"], "ready_for_native")

        def fake_apply_run(invocation, **kwargs):
            self.assertEqual(invocation[5:7], ["--_edit-worker", "apply"])
            run_id = invocation[-1]
            delivery = self.ws / "cad_deliverables" / f"agent_{run_id}"
            delivery.mkdir(parents=True, exist_ok=True)
            out_part = delivery / "ValveBody_Filleted.SLDPRT"
            out_part.write_bytes(b"EDITED_FILLETED_SLDPRT_BYTES_V2")
            out_step = delivery / "ValveBody_Filleted.step"
            out_step.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
            workflow.atomic(
                delivery / "NATIVE_EDIT_RECORD.json",
                {
                    "mode": "apply",
                    "completed": True,
                    "stage": "completed",
                    "edit_verified": True,
                    "read_only_reopen_verified": True,
                    "documents_empty": True,
                    "solver_calls": 0,
                    "new_part_calls": 0,
                    "delivered_sldprt": str(out_part),
                    "delivered_sha256": workflow.sha(out_part),
                    "delivered_step": str(out_step),
                    "after_dims_mm": [208.0, 94.64, 148.0],
                    "after_volume_mm3": 980200.0,
                    "operation_results": [{"op": "add_fillet", "feature_name": "CAST_R3", "ok": True, "status": "committed"}],
                },
            )
            return Mock(returncode=0, stdout="", stderr="")

        with (
            patch.object(sw_mcp.reconstruction, "require_agent_native_host") as host_chk2,
            patch.object(sw_mcp.subprocess, "run", side_effect=fake_apply_run),
        ):
            r_apply = self._dispatch(
                "solidworks_edit_part",
                mode="apply",
                plan_path=apply_ref,
                preflight_sha256=apply_pf["preflight_sha256"],
                native_pid=777,
                run_id="ValveEdit_01",
            )
        host_chk2.assert_called_once_with(777)
        self.assertEqual(r_apply["status"], "completed", r_apply)
        self.assertTrue(r_apply["edit_verified"])
        self.assertTrue(r_apply["read_only_reopen_verified"])
        self.assertTrue(r_apply["source_unchanged"])
        self.assertTrue(Path(r_apply["delivered_sldprt"]).is_file())

        # Reusing run_id MUST be blocked!
        with self.assertRaisesRegex(ValueError, "RUN_ID_ALREADY_USED"):
            self._dispatch(
                "solidworks_edit_part",
                mode="apply",
                plan_path=apply_ref,
                preflight_sha256=apply_pf["preflight_sha256"],
                native_pid=777,
                run_id="ValveEdit_01",
            )

        # Negative tampering test: worker reports wrong delivered_sha256 -> edit_verified MUST be False!
        def fake_tampered_apply(invocation, **kwargs):
            run_id = invocation[-1]
            delivery = self.ws / "cad_deliverables" / f"agent_{run_id}"
            delivery.mkdir(parents=True, exist_ok=True)
            out_part = delivery / "ValveBody_Filleted.SLDPRT"
            out_part.write_bytes(b"TAMPERED_BYTES")
            workflow.atomic(
                delivery / "NATIVE_EDIT_RECORD.json",
                {
                    "mode": "apply",
                    "completed": True,
                    "edit_verified": True,
                    "read_only_reopen_verified": True,
                    "documents_empty": True,
                    "solver_calls": 0,
                    "new_part_calls": 0,
                    "delivered_sldprt": str(out_part),
                    "delivered_sha256": "0" * 64,
                },
            )
            return Mock(returncode=0, stdout="", stderr="")

        with (
            patch.object(sw_mcp.reconstruction, "require_agent_native_host"),
            patch.object(sw_mcp.subprocess, "run", side_effect=fake_tampered_apply),
        ):
            r_bad = self._dispatch(
                "solidworks_edit_part",
                mode="apply",
                plan_path=apply_ref,
                preflight_sha256=apply_pf["preflight_sha256"],
                native_pid=777,
                run_id="ValveEdit_Tampered",
            )
        self.assertEqual(r_bad["status"], "failed")
        self.assertFalse(r_bad["edit_verified"])

    def test_3_native_session_guard_blocks_concurrent_edit_worker_and_reads_edit_guide(self):
        script = ROOT / "tools/mcp_server.py"
        sw = dict(ProcessId=42, ParentProcessId=1, CommandLine="", Name="SLDWORKS.exe")
        parent = dict(ProcessId=43, ParentProcessId=1, CommandLine=f'python.exe -B -X utf8 "{script}" --profile full', Name="python.exe")
        worker_own = dict(ProcessId=44, ParentProcessId=43, CommandLine=f'python.exe "{script}" --_edit-worker apply ...', Name="python.exe")
        worker_other = dict(ProcessId=45, ParentProcessId=43, CommandLine=f'python.exe "{script}" --_edit-worker apply ...', Name="python.exe")

        # Parent + own edit worker passes
        self.assertEqual(native_session_guard.validate_processes([sw, parent, worker_own], 42, 44), [sw, parent, worker_own])
        # Second concurrent edit worker MUST be blocked!
        with self.assertRaisesRegex(RuntimeError, r"OTHER_PYTHON_WORKER_REQUIRES_REVIEW: pid=45"):
            native_session_guard.validate_processes([sw, parent, worker_own, worker_other], 42, 44)

        # Live --profile full stdio serves aimr://solidworks/edit-guide resource cleanly
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            {"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": "aimr://solidworks/edit-guide"}},
        ]
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(script), "--profile", "full"],
            input="".join(json.dumps(m) + "\n" for m in msgs),
            capture_output=True, text=True, encoding="utf-8", timeout=30, check=True,
        )
        replies = {r["id"]: r["result"] for r in map(json.loads, proc.stdout.splitlines())}
        guide_txt = replies[2]["contents"][0]["text"]
        self.assertIn("edit_cut_depth", guide_txt)
        self.assertIn("add_fillet", guide_txt)
        self.assertIn("add_chamfer", guide_txt)


if __name__ == "__main__":
    unittest.main()
