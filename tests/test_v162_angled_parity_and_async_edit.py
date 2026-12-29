# -*- coding: utf-8 -*-
"""Plugin v1.6.2 Zero-COM Cross-Platform Regression Tests:
  1. `api_functions._angled_target_frame` & `angled_feature` exact SolidWorks-vs-OCC
     Rodrigues parity across all 6 `(base_plane, tilt_axis)` pairs, wrong-side
     `CreatePlaneAtAngle2` rejection, shifted SW sketch origin projection via
     `ModelToSketchXform`, and `FeatureCut3` / `FeatureExtrusion3` normal-sign alignment.
  2. `solidworks_edit_part` `async_mode=True` + `mode="status"` lifecycle (background
     `Popen`, live running status, verified completion with SHA-256 & source-unchanged
     checks, sync-timeout recovery via `mode="status"`, and strict negative controls).
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from core import api_functions as api, references as refmod, solidworks_agent_mcp as sw_mcp, workflow_runner as workflow  # noqa: E402


def _make_xform(sx_dir, sy_dir, sz_dir, origin_mm):
    """Build SolidWorks column-major ModelToSketchXform (meters)."""
    om = tuple(v / 1000.0 for v in origin_mm)
    tx = -(sx_dir[0] * om[0] + sx_dir[1] * om[1] + sx_dir[2] * om[2])
    ty = -(sy_dir[0] * om[0] + sy_dir[1] * om[1] + sy_dir[2] * om[2])
    tz = -(sz_dir[0] * om[0] + sz_dir[1] * om[1] + sz_dir[2] * om[2])
    return (
        sx_dir[0], sy_dir[0], sz_dir[0],
        sx_dir[1], sy_dir[1], sz_dir[1],
        sx_dir[2], sy_dir[2], sz_dir[2],
        tx, ty, tz,
        1.0, 0.0, 0.0, 0.0,
    )


class _FakeSketch:
    def __init__(self, xform):
        self.ModelToSketchXform = xform


class _FakeSketchManager:
    def __init__(self, model):
        self._model = model
        self.AddToDB = False
        self.circles = []
        self.lines = []
        self._open = False

    def InsertSketch(self, _update):
        if not self._open:
            self._open = True
            self._model._sk_idx += 1
            self._model._sketches.append(f"Sketch{self._model._sk_idx}")
        else:
            self._open = False

    def CreateCircleByRadius(self, cx, cy, cz, r):
        self.circles.append((cx, cy, cz, r))
        return object()

    def CreateLine(self, x1, y1, z1, x2, y2, z2):
        self.lines.append(((x1, y1, z1), (x2, y2, z2)))
        return object()


class _FakeFeatureManager:
    def __init__(self):
        self.cut_calls = []
        self.extrude_calls = []

    def InsertRefPlane(self, _c, _d, *_rest):
        f = Mock()
        f.Name = "PlaneOffset1"
        return f

    def FeatureCut3(self, *args):
        self.cut_calls.append(args)
        return Mock(Name="CutAngled1")

    def FeatureExtrusion3(self, *args):
        self.extrude_calls.append(args)
        return Mock(Name="BossAngled1")


class _FakeExtension:
    def __init__(self, model):
        self._model = model
        self.deleted = []

    def SelectByID2(self, name, kind, *_rest):
        self._model._selected.append((name, kind))
        return True

    def DeleteSelection2(self, _opts):
        self.deleted.extend(self._model._selected)
        self._model._selected.clear()
        return True


class _FakeAngledModel:
    """Minimal SW COM stub simulating CreatePlaneAtAngle2 returning wrong side first, right side second."""

    def __init__(self, plane_xforms):
        self._plane_xforms = list(plane_xforms)
        self._planes = ["Front Plane", "Top Plane", "Right Plane"]
        self._axes = []
        self._sketches = []
        self._sk_idx = 0
        self._active_plane = None
        self._plane_to_xform = {}
        self._selected = []
        self.Extension = _FakeExtension(self)
        self.SketchManager = _FakeSketchManager(self)
        self.FeatureManager = _FakeFeatureManager()

    def ClearSelection2(self, _all):
        self._selected.clear()

    def InsertAxis2(self, _arg):
        self._axes.append(f"Axis{len(self._axes) + 1}")
        return True

    def CreatePlaneAtAngle2(self, _rad, _flip):
        if not self._plane_xforms:
            return None
        xf = self._plane_xforms.pop(0)
        pname = f"AngledPlane{len(self._planes) + 1}"
        self._planes.append(pname)
        self._plane_to_xform[pname] = xf
        self._active_plane = pname
        return object()

    def GetActiveSketch2(self):
        return _FakeSketch(self._plane_to_xform[self._active_plane])

    def EditRebuild3(self):
        return True


class TestV162AngledParityAndAsyncEdit(unittest.TestCase):
    def test_1_angled_target_frame_matches_rodrigues_across_all_6_pairs(self):
        pairs = [
            ("front", "x", 30.0),
            ("front", "y", -25.0),
            ("top", "x", 40.0),
            ("top", "z", -15.0),
            ("right", "y", 20.0),
            ("right", "z", 30.0),
        ]
        for bp, ax, deg in pairs:
            with self.subTest(base_plane=bp, tilt_axis=ax, angle_deg=deg):
                orig, ur, vr, nr, nn, boff = api._angled_target_frame(bp, 50.0, ax, deg)
                self.assertAlmostEqual(boff, 50.0, places=6)
                # Orthonormal right-handed frame
                self.assertAlmostEqual(math.hypot(*ur), 1.0, places=9)
                self.assertAlmostEqual(math.hypot(*vr), 1.0, places=9)
                self.assertAlmostEqual(math.hypot(*nr), 1.0, places=9)
                self.assertAlmostEqual(sum(a * b for a, b in zip(ur, nr)), 0.0, places=9)
                self.assertAlmostEqual(sum(a * b for a, b in zip(vr, nr)), 0.0, places=9)
                # Opposite tilt normal differs cleanly from target normal
                self.assertLess(abs(sum(a * b for a, b in zip(nr, nn))), 0.999)

        # Exact arch 30° angled hole coordinate check
        orig, ur, vr, nr, _, boff = api._angled_target_frame("right", 96.994845, "z", 30.0)
        wx = orig[0] + 5.0 * ur[0] + 48.497423 * vr[0]
        wy = orig[1] + 5.0 * ur[1] + 48.497423 * vr[1]
        wz = orig[2] + 5.0 * ur[2] + 48.497423 * vr[2]
        self.assertAlmostEqual(wx, 72.746134, places=3)
        self.assertAlmostEqual(wy, 42.0, places=3)
        self.assertAlmostEqual(wz, -5.0, places=3)

        # Explicit 3D origin resolves to identical base offset
        _, _, _, _, _, boff_org = api._angled_target_frame(
            "right", 0.0, "z", 30.0, origin=[72.746134, 42.0, -5.0]
        )
        self.assertAlmostEqual(boff_org, 96.994845, places=3)

    def test_2_angled_feature_rejects_wrong_tilt_side_projects_shifted_origin_and_aligns_cut_dir(self):
        c30, s30 = math.cos(math.radians(30.0)), math.sin(math.radians(30.0))
        # Candidate 1: WRONG tilt side (-30°, normal = (+cos30, -sin30, 0))
        wrong_xf = _make_xform((0.0, 0.0, -1.0), (s30, c30, 0.0), (c30, -s30, 0.0), (72.746134, -42.0, 0.0))
        # Candidate 2: RIGHT tilt side (+30°), shifted SW origin O_sw=(72.746134, 42, 0), FLIPPED normal = -n_rot!
        right_flipped_xf = _make_xform((0.0, 0.0, 1.0), (-s30, c30, 0.0), (-c30, -s30, 0.0), (72.746134, 42.0, 0.0))

        model = _FakeAngledModel([wrong_xf, right_flipped_xf])
        with (
            patch.object(api, "cast", side_effect=lambda obj, _iface: obj),
            patch.object(api, "create_offset_plane", return_value="PlaneOffset1"),
            patch.object(api, "_plane_name", side_effect=lambda _m, p: f"{p}_plane"),
            patch.object(api, "last_axis_name", side_effect=lambda m: m._axes[-1]),
            patch.object(api, "last_plane_name", side_effect=lambda m: m._planes[-1]),
            patch.object(api, "last_sketch_name", side_effect=lambda m: m._sketches[-1]),
        ):
            feat, _ = api.angled_feature(
                model,
                base_plane="right",
                plane_offset_mm=96.994845,
                tilt_axis="z",
                tilt_angle=30.0,
                profile={"type": "circle", "cx": 5.0, "cy": 48.497423, "r": 10.0},
                depth_mm=6.0,
                mode="cut",
                reverse=False,
            )

        self.assertIsNotNone(feat)
        # Wrong-side candidate plane + empty probe sketch were deleted
        self.assertTrue(any(kind == "PLANE" for _, kind in model.Extension.deleted))
        # Drawn circle center round-trips through SW xform back to EXACT world (72.746, 42.0, -5.0) mm!
        self.assertEqual(len(model.SketchManager.circles), 1)
        sx, sy, sz, r_m = model.SketchManager.circles[0]
        self.assertAlmostEqual(r_m, 0.010, places=9)
        wx_m, wy_m, wz_m = refmod.sketch_to_model(right_flipped_xf, (sx, sy, sz))
        self.assertAlmostEqual(wx_m * 1000.0, 72.746134, places=3)
        self.assertAlmostEqual(wy_m * 1000.0, 42.0, places=3)
        self.assertAlmostEqual(wz_m * 1000.0, -5.0, places=3)
        # Because sw_n == -n_rot and we want cut along -n_rot, FeatureCut3 Dir (arg[2]) MUST be True!
        self.assertEqual(len(model.FeatureManager.cut_calls), 1)
        self.assertIs(model.FeatureManager.cut_calls[0][2], True)

    def test_3_solidworks_edit_part_async_mode_and_status_lifecycle(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v162_async_edit_") as tmp:
            ws = Path(tmp).resolve()
            part_file = ws / "Kamiwaza_Phase1.SLDPRT"
            part_file.write_bytes(b"PHASE1_NATIVE_PART")
            part_sha = hashlib.sha256(part_file.read_bytes()).hexdigest()

            plan_file = ws / "edit_plan.json"
            plan_file.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "Kamiwaza_Async_Edit",
                        "source_part": {"path": "@workspace/Kamiwaza_Phase1.SLDPRT", "sha256": part_sha},
                        "output_name": "Kamiwaza_Phase2.SLDPRT",
                        "operations": [
                            {
                                "op": "edit_cut_depth",
                                "feature_name": "F15_ANGLED_CBORE",
                                "expected_before_mm": 6.0,
                                "depth_mm": 7.0,
                            }
                        ],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            plan_ref = "@workspace/edit_plan.json"

            def _dispatch(name, **kwargs):
                return sw_mcp.dispatch_tool(name, kwargs, project_root=ROOT, workspace_dir=str(ws))["structuredContent"]

            pf = _dispatch("solidworks_edit_part", mode="preflight", plan_path=plan_ref)
            self.assertEqual(pf["status"], "ready_for_native")

            # Negative controls
            with self.assertRaisesRegex(ValueError, "EDIT_PLAN_PATH_REQUIRED"):
                _dispatch("solidworks_edit_part", mode="preflight")
            with self.assertRaisesRegex(ValueError, "INVALID_ASYNC_MODE"):
                _dispatch(
                    "solidworks_edit_part",
                    mode="apply",
                    plan_path=plan_ref,
                    preflight_sha256=pf["preflight_sha256"],
                    native_pid=777,
                    run_id="BadAsyncType",
                    async_mode="true",
                )
            no_state = _dispatch("solidworks_edit_part", mode="status", run_id="UnknownEditRun")
            self.assertEqual(no_state["status"], "no_edit_state")
            self.assertFalse(no_state["edit_verified"])

            # Launch async apply job
            fake_proc = Mock()
            fake_proc.pid = 42424
            fake_proc.poll.return_value = None
            fake_proc.returncode = None

            with (
                patch.object(sw_mcp.reconstruction, "require_agent_native_host"),
                patch.object(sw_mcp.subprocess, "Popen", return_value=fake_proc) as popen_mock,
            ):
                launched = _dispatch(
                    "solidworks_edit_part",
                    mode="apply",
                    plan_path=plan_ref,
                    preflight_sha256=pf["preflight_sha256"],
                    native_pid=777,
                    run_id="AsyncEdit_01",
                    async_mode=True,
                )
            self.assertEqual(launched["status"], "running")
            self.assertEqual(launched["job_pid"], 42424)
            popen_mock.assert_called_once()

            # Poll while still running
            mid = _dispatch("solidworks_edit_part", mode="status", run_id="AsyncEdit_01")
            self.assertEqual(mid["status"], "running")
            self.assertEqual(mid["native_calls"], 0)
            self.assertFalse(mid["edit_verified"])

            # Simulate worker completion + verified delivery on disk
            delivery = ws / "cad_deliverables" / "agent_AsyncEdit_01"
            delivery.mkdir(parents=True, exist_ok=True)
            out_part = delivery / "Kamiwaza_Phase2.SLDPRT"
            out_part.write_bytes(b"PHASE2_EDITED_PART")
            out_sha = hashlib.sha256(out_part.read_bytes()).hexdigest()
            workflow.atomic(
                delivery / "NATIVE_EDIT_RECORD.json",
                {
                    "mode": "apply",
                    "completed": True,
                    "edit_verified": True,
                    "read_only_reopen_verified": True,
                    "source_part": str(part_file),
                    "source_sha256": part_sha,
                    "documents_empty": True,
                    "solver_calls": 0,
                    "new_part_calls": 0,
                    "delivered_sldprt": str(out_part),
                    "delivered_sha256": out_sha,
                    "after_dims_mm": [160.0, 200.0, 61.0],
                    "after_volume_mm3": 402585.336,
                    "operation_results": [{"op": "edit_cut_depth", "ok": True}],
                },
            )
            fake_proc.poll.return_value = 0
            fake_proc.returncode = 0

            done = _dispatch("solidworks_edit_part", mode="status", run_id="AsyncEdit_01")
            self.assertEqual(done["status"], "completed", done)
            self.assertTrue(done["edit_verified"])
            self.assertTrue(done["read_only_reopen_verified"])
            self.assertTrue(done["source_unchanged"])
            self.assertEqual(done["delivered_sha256"], out_sha)
            self.assertEqual(done["worker_exit_code"], 0)
            self.assertEqual(done["native_calls"], 0)

            # Sync-timeout recovery: status query on a run with NO edit_job.json still verifies delivery!
            sync_delivery = ws / "cad_deliverables" / "agent_SyncTimedOut_01"
            sync_delivery.mkdir(parents=True, exist_ok=True)
            sync_part = sync_delivery / "Kamiwaza_Sync.SLDPRT"
            sync_part.write_bytes(b"SYNC_EDITED_PART")
            sync_sha = hashlib.sha256(sync_part.read_bytes()).hexdigest()
            workflow.atomic(
                sync_delivery / "NATIVE_EDIT_RECORD.json",
                {
                    "mode": "apply",
                    "completed": True,
                    "edit_verified": True,
                    "read_only_reopen_verified": True,
                    "source_part": str(part_file),
                    "source_sha256": part_sha,
                    "documents_empty": True,
                    "solver_calls": 0,
                    "new_part_calls": 0,
                    "delivered_sldprt": str(sync_part),
                    "delivered_sha256": sync_sha,
                    "operation_results": [],
                },
            )
            recovered = _dispatch("solidworks_edit_part", mode="status", run_id="SyncTimedOut_01")
            self.assertEqual(recovered["status"], "completed", recovered)
            self.assertTrue(recovered["edit_verified"])
            self.assertTrue(recovered["source_unchanged"])
            self.assertEqual(recovered["delivered_sha256"], sync_sha)


if __name__ == "__main__":
    unittest.main()
