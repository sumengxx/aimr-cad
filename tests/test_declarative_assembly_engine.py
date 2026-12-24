# -*- coding: utf-8 -*-
"""Offline unit tests for Step 2 declarative assembly, stack-up closure, interference triage, and portable audit."""

from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from assembly import declarative_runner as dr
from assembly.fast_face_selector import IDENTITY_TRANSFORM, rodrigues_transform
from assembly.interference_triage import (
    audit_interference_against_baseline,
    audit_portable_references,
    classify_interferences,
)
from assembly.kinematic_schema import (
    KinematicSpecError,
    evaluate_stackup_checks,
    validate_kinematic_spec,
)


def _sample_cnc_spec() -> dict:
    return {
        "name": "cnc_feed_axis_demo",
        "top_assembly": "CNC_Feed_Axis.SLDASM",
        "stackup_checks": [
            {
                "name": "rail_vs_screw_zero_shim",
                "lhs_mm": [55.0, 30.0],          # bed rail land + HGR20/HGH20CA
                "rhs_mm": [28.0, 32.0, 25.0],    # bed trough + BK15 + DSG20H
                "tol_mm": 1e-4,
            }
        ],
        "subassemblies": [
            {
                "alias": "Stationary",
                "file": "Stationary_Bed.SLDASM",
                "fixed": True,
                "parts": [
                    {"alias": "Bed", "file": "Machine_Bed.SLDPRT"},
                    {"alias": "BK15", "file": "BK15.SLDPRT"},
                ],
            },
            {
                "alias": "Rotating",
                "file": "Rotating_Screw.SLDASM",
                "fixed": False,
                "parts": [
                    {"alias": "Screw", "file": "SFU2005.SLDPRT"},
                ],
            },
        ],
        "top_parts": [
            {"alias": "Table", "file": "Worktable.SLDPRT", "fixed": False},
        ],
        "mates": [
            {
                "name": "screw_axis",
                "type": "concentric",
                "a": {"component": "Stationary/BK15", "kind": "cylinder", "origin_mm": [0, 60, 90], "axis": [0, 0, 1], "radius_mm": 7.55},
                "b": {"component": "Rotating/Screw", "kind": "cylinder", "origin_mm": [0, 60, 90], "axis": [0, 0, 1], "radius_mm": 7.50},
            },
            {
                "name": "table_parallel",
                "type": "parallel",
                "a": {"component": "Stationary/Bed", "kind": "plane", "origin_mm": [0, 0, 0], "axis": [0, 1, 0]},
                "b": {"component": "Table", "kind": "plane", "origin_mm": [0, 110, 0], "axis": [0, 1, 0]},
            },
        ],
        "motion_poses": [
            {
                "label": "rot_90_deg",
                "driver": "Rotating",
                "targets": {
                    "Rotating": rodrigues_transform((0.0, 0.06, 0.0), (0.0, 0.0, 1.0), 90.0),
                    "Table": list(IDENTITY_TRANSFORM),
                },
            }
        ],
    }


class KinematicSchemaTests(unittest.TestCase):
    def test_valid_cnc_spec_passes_stackup_and_file_resolution(self):
        spec = _sample_cnc_spec()
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            for fname in ("Machine_Bed.SLDPRT", "BK15.SLDPRT", "SFU2005.SLDPRT", "Worktable.SLDPRT"):
                (d / fname).write_bytes(b"sldprt")
            norm = validate_kinematic_spec(spec, source_dirs=[d], check_files=True)
            self.assertEqual(norm["total_leaf_instances"], 4)
            self.assertEqual(len(norm["mates"]), 2)
            self.assertTrue(norm["stackup_checks"][0]["passed"])
            self.assertEqual(len(norm["resolved_files"]), 4)

    def test_stackup_mismatch_blocks_before_cad(self):
        with self.assertRaisesRegex(KinematicSpecError, "Stack-up check"):
            evaluate_stackup_checks([{"name": "bad_chain", "lhs_mm": [55.0, 30.0], "rhs_mm": [30.0, 32.0, 25.0]}])

    def test_rejects_ungrounded_or_self_mated_or_missing_part(self):
        spec = _sample_cnc_spec()
        spec["subassemblies"][0]["fixed"] = False
        with self.assertRaisesRegex(KinematicSpecError, "fixed=True"):
            validate_kinematic_spec(spec)

        spec2 = _sample_cnc_spec()
        spec2["mates"][0]["b"]["component"] = "Stationary/Bed"
        with self.assertRaisesRegex(KinematicSpecError, "cannot mate a top-level group to itself"):
            validate_kinematic_spec(spec2)

        spec3 = _sample_cnc_spec()
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(KinematicSpecError, "Referenced part not found"):
                validate_kinematic_spec(spec3, source_dirs=[Path(td)], check_files=True)


class InterferenceTriageAndPortableAuditTests(unittest.TestCase):
    def test_strict_zero_and_vendor_baseline_modes(self):
        raw = [
            ("Link1-1/Bolt-1", "Link1-1/Nut-1", 12.5),         # intra-group
            ("Link1-1/M4-1", "Link2-1/Motor6056-1", 48.5),     # cross-group (vendor baseline)
        ]
        classified = classify_interferences(raw)
        self.assertEqual(classified["intra_group_count"], 1)
        self.assertEqual(classified["cross_group_count"], 1)

        # Strict mode fails on cross-group interference
        strict = audit_interference_against_baseline(classified, allow_intra_group=False)
        self.assertFalse(strict["passed"])
        self.assertEqual(strict["new_cross_count"], 1)

        # Vendor baseline mode passes when cross pair is explicitly listed in baseline
        baseline_key = "Link1-1/M4-1 | Link2-1/Motor6056-1"
        vendor = audit_interference_against_baseline(
            classified, baseline_cross_pairs=[baseline_key], allow_intra_group=True
        )
        self.assertTrue(vendor["passed"])
        self.assertEqual(vendor["new_cross_count"], 0)
        self.assertEqual(vendor["known_baseline_cross_count"], 1)

        # Adding a brand-new collision still fails even with baseline
        raw2 = raw + [("Link2-1/Arm-1", "Link3-1/Cowl-1", 3.2)]
        vendor_fail = audit_interference_against_baseline(
            classify_interferences(raw2), baseline_cross_pairs=[baseline_key], allow_intra_group=True
        )
        self.assertFalse(vendor_fail["passed"])
        self.assertEqual(vendor_fail["new_cross_count"], 1)

    def test_nominal_thread_pair_must_match_volume_without_masking_other_interferences(self):
        expected = {"Body-1 | Screw-1": 12.5}
        accepted = classify_interferences([("Body-1", "Screw-1", 12.48)])
        self.assertTrue(audit_interference_against_baseline(accepted, nominal_thread_pairs=expected)["passed"])
        for raw in ([], [("Body-1", "Screw-1", 12.6)],
                    [("Body-1", "Screw-1", 12.5), ("Body-1", "Drive-1", .1)]):
            self.assertFalse(audit_interference_against_baseline(
                classify_interferences(raw), nominal_thread_pairs=expected)["passed"])

    def test_portable_reference_audit_catches_external_leak(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            ext = Path(td) / "external"
            pkg.mkdir()
            ext.mkdir()
            ok = audit_portable_references(
                [("Base-1", pkg / "Base.SLDPRT"), ("Arm-1", pkg / "Arm.SLDPRT")],
                pkg,
                expected_instance_count=2,
            )
            self.assertTrue(ok["passed"])
            self.assertEqual(ok["unique_file_count"], 2)

            bad = audit_portable_references(
                [("Base-1", pkg / "Base.SLDPRT"), ("Motor-1", ext / "Motor.SLDPRT")],
                pkg,
                expected_instance_count=2,
            )
            self.assertFalse(bad["passed"])
            self.assertEqual(len(bad["external_references"]), 1)


class DeclarativeRunnerOfflineTests(unittest.TestCase):
    def test_package_cleanup_refreshes_after_an_assembly_closes_its_parts(self):
        package = Path("package").resolve()
        assembly, implicit_part, explicit_part, external = (mock.Mock() for _ in range(4))
        for doc, path in zip((assembly, implicit_part, explicit_part, external),
                             (package / "main.SLDASM", package / "implicit.SLDPRT",
                              package / "explicit.SLDPRT", package.parent / "outside.SLDPRT"),
                             strict=True):
            doc.GetPathName.return_value = str(path)
            doc.GetTitle.return_value = path.name
        open_docs = [implicit_part, assembly, explicit_part, external]
        app = mock.Mock()
        app.GetDocuments.side_effect = lambda: tuple(open_docs)

        def close(title):
            if title == "implicit.SLDPRT" and assembly in open_docs:
                return
            if title == "main.SLDASM":
                open_docs.remove(assembly)
                open_docs.remove(implicit_part)
                implicit_part.GetPathName.side_effect = RuntimeError("stale COM document")
            elif title == "explicit.SLDPRT":
                open_docs.remove(explicit_part)
            else:
                self.fail(f"Unexpected document close: {title}")

        app.CloseDoc.side_effect = close
        with mock.patch("bridge.sw_session.cast", side_effect=lambda doc, _: doc):
            dr._close_package_docs(app, package)

        self.assertEqual(open_docs, [external])
        self.assertEqual(app.CloseDoc.call_args_list,
                         [mock.call("implicit.SLDPRT"), mock.call("main.SLDASM"), mock.call("explicit.SLDPRT")])

    def test_stage_portable_package_copies_and_hashes_cleanly(self):
        spec = _sample_cnc_spec()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src_parts"
            pkg = root / "package"
            src.mkdir()
            pkg.mkdir()
            (pkg / "stale.txt").write_text("old", encoding="utf-8")
            payloads = {
                "Machine_Bed.SLDPRT": b"bed-v1",
                "BK15.SLDPRT": b"bk15-v1",
                "SFU2005.SLDPRT": b"screw-v1",
                "Worktable.SLDPRT": b"table-v1",
            }
            for fname, data in payloads.items():
                (src / fname).write_bytes(data)

            norm = validate_kinematic_spec(spec, source_dirs=[src], check_files=True)
            hashes = dr.stage_portable_package(norm, pkg)

            self.assertFalse((pkg / "stale.txt").exists())
            self.assertEqual(set(hashes.keys()), set(payloads.keys()))
            for fname, data in payloads.items():
                self.assertEqual(hashes[fname], hashlib.sha256(data).hexdigest())
                self.assertEqual((pkg / fname).read_bytes(), data)

    def test_verify_portable_motion_seeds_followers_before_driver(self):
        spec = _sample_cnc_spec()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pkg = root / "package"
            indep = root / "independent_reopen"
            pkg.mkdir()
            for fname in (
                "Machine_Bed.SLDPRT",
                "BK15.SLDPRT",
                "SFU2005.SLDPRT",
                "Worktable.SLDPRT",
                "Stationary_Bed.SLDASM",
                "Rotating_Screw.SLDASM",
                "CNC_Feed_Axis.SLDASM",
            ):
                (pkg / fname).write_bytes(b"cad")

            norm = validate_kinematic_spec(spec, source_dirs=[pkg], check_files=True)
            events: list[str] = []

            class FakeComp:
                def __init__(self, name: str, path: Path):
                    self.Name2 = name
                    self._path = path
                    self._tf = list(IDENTITY_TRANSFORM)

                def GetPathName(self) -> str:
                    return str(self._path)

                def IsFixed(self) -> bool:
                    return self.Name2 == "Stationary_Bed-1"

                @property
                def Transform2(self):
                    return self._tf

                @Transform2.setter
                def Transform2(self, val):
                    events.append(f"seed:{self.Name2}")
                    self._tf = list(val)

                def SetTransformAndSolve2(self, val) -> bool:
                    events.append(f"solve:{self.Name2}")
                    self._tf = list(val)
                    return True

            comps = [
                FakeComp("Stationary_Bed-1", indep / "Stationary_Bed.SLDASM"),
                FakeComp("Stationary_Bed-1/Machine_Bed-1", indep / "Machine_Bed.SLDPRT"),
                FakeComp("Stationary_Bed-1/BK15-1", indep / "BK15.SLDPRT"),
                FakeComp("Rotating_Screw-1", indep / "Rotating_Screw.SLDASM"),
                FakeComp("Rotating_Screw-1/SFU2005-1", indep / "SFU2005.SLDPRT"),
                FakeComp("Worktable-1", indep / "Worktable.SLDPRT"),
            ]

            class FakeModel:
                def IsOpenedReadOnly(self) -> bool:
                    return True

                def GetComponents(self, _top_only: bool):
                    return comps

                def EditRebuild3(self) -> bool:
                    events.append("rebuild")
                    return True

            class FakeApp:
                def OpenDoc6(self, path, doc_type, opts, *_args):
                    events.append(f"open:{doc_type}:{opts}:{Path(path).name}")
                    return FakeModel()

            class FakeBaseSession:
                def __init__(self):
                    self.app = FakeApp()
                    self.model = None

                def require_active_document(self, _m):
                    pass

            alias_map = {
                "Stationary": "Stationary_Bed-1",
                "Rotating": "Rotating_Screw-1",
                "Table": "Worktable-1",
            }
            with (
                mock.patch("bridge.sw_session.cast", side_effect=lambda obj, _iface: obj),
                mock.patch.object(dr, "_math_transform", side_effect=lambda _app, data: list(data)),
                mock.patch.object(dr, "_comp_pose", side_effect=lambda c: list(c.Transform2)),
                mock.patch.object(dr, "_mate_status", return_value=(2, [])),
                mock.patch.object(dr, "_scan_interferences", return_value=classify_interferences([])),
                mock.patch.object(dr, "_close_all_docs", side_effect=lambda _app: events.append("close_all")),
            ):
                res = dr.verify_portable_motion(
                    FakeBaseSession(), pkg, indep, norm, alias_map
                )

            self.assertTrue(res["portable_references"]["passed"])
            self.assertEqual(len(res["motion_samples"]), 1)
            self.assertEqual(res["motion_samples"][0]["max_pose_error"], 0.0)
            self.assertEqual(
                events,
                [
                    "open:2:67:CNC_Feed_Axis.SLDASM",
                    "seed:Worktable-1",
                    "solve:Rotating_Screw-1",
                    "rebuild",
                    "close_all",
                ],
            )

            for comp in comps:
                comp._tf = list(IDENTITY_TRANSFORM)
            events.clear()
            norm["motion_poses"][0]["targets"]["Table"][11] = .005
            with (
                mock.patch("bridge.sw_session.cast", side_effect=lambda obj, _iface: obj),
                mock.patch.object(dr, "_math_transform", side_effect=lambda _app, data: list(data)),
                mock.patch.object(dr, "_comp_pose", side_effect=lambda c: list(c.Transform2)),
                mock.patch.object(dr, "_mate_status", return_value=(2, [])) as mate_status,
                mock.patch.object(dr, "_check_reopened_parts", return_value=4),
                mock.patch.object(dr, "_close_package_docs"),
                mock.patch.object(dr, "_scan_interferences", return_value=classify_interferences([])),
            ):
                with self.assertRaisesRegex(RuntimeError, "out of tolerance: 5 mm"):
                    dr.verify_portable_motion(
                        FakeBaseSession(), pkg, indep, norm, alias_map, driver_only=True
                    )
                norm["motion_poses"] = []
                for comp in comps:
                    comp._tf = list(IDENTITY_TRANSFORM)
                static = dr.verify_portable_motion(FakeBaseSession(), pkg, indep, norm, alias_map, driver_only=True)
                self.assertEqual(static["reopened_mate_count"], 2)
                self.assertEqual(static["motion_samples"], [])
                mate_status.return_value = (0, [])
                with self.assertRaisesRegex(RuntimeError, "Portable mate verification failed"):
                    dr.verify_portable_motion(FakeBaseSession(), pkg, indep, norm, alias_map, driver_only=True)
            self.assertNotIn("seed:Worktable-1", events)
            self.assertIn("solve:Rotating_Screw-1", events)


if __name__ == "__main__":
    unittest.main()
