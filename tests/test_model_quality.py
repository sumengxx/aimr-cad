# -*- coding: utf-8 -*-
"""P0 regressions. Real project modules, no SolidWorks or network calls.

Run: python -X utf8 tests/test_model_quality.py
"""
import importlib.util
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bridge import sw_session
from core import api_functions as api, delivery, execution, finishing, validator
from core import builder, schema
from core.errors import BuildFailed
from core.retry import _fix_or_stop, build_with_retry


def scan(cylinders=(), **overrides):
    result = {"available": True, "bodies": 1, "sliver_faces": 0,
              "cylinders": list(cylinders), "cylindrical": len(cylinders), "conical": 0}
    result.update(overrides)
    return result


def cylinder(radius=5.0):
    return {"axis": (0, 0, 1), "origin_mm": [0, 0, 0], "radius_mm": radius,
            "faces": 1, "face_areas_mm2": [20]}


HOLE = {"feature": "H1", "index": 0, "center_mm": [0, 0, 10],
        "axis": [0, 0, 1], "radii_mm": [5]}
PASSED = {"ok": True, "verified": True, "status": "passed", "findings": []}


class FilletTests(unittest.TestCase):
    def test_all_fillet_api_fallbacks_request_uniform_radius(self):
        calls = []
        class Manager:
            def FeatureFillet(self, *args): calls.append(args); return None
            def FeatureFillet3(self, *args): calls.append(args); return None
            def FeatureFillet2(self, *args): calls.append(args); return object()
        api.feature_fillet(Manager(), .002, 1)
        self.assertTrue(calls)
        self.assertTrue(all(args[0] & 2 for args in calls))

    def test_non_null_zero_radius_feature_is_rejected_without_retrying_changed_topology(self):
        edge = SimpleNamespace(Select4=lambda *_: True)
        feature = SimpleNamespace(GetDefinition=lambda: SimpleNamespace(DefaultRadius=0))
        model = SimpleNamespace(FeatureManager=object())
        with patch.object(api, 'cast', side_effect=lambda obj, _: obj), \
                patch.object(api, 'clear_selection'), patch.object(api, 'rebuild'), \
                patch.object(api, 'feature_fillet', return_value=(feature, 'F-7')) as create:
            with self.assertRaisesRegex(RuntimeError, '半径回读不符'):
                api.fillet_edges(model, [edge], 2)
            self.assertEqual(create.call_count, 1)

    def test_fixed_radius_readback_rejects_unknown_nan_and_changed_radius(self):
        with patch.object(api, 'cast', side_effect=lambda obj, _: obj):
            for radius in (0, .001, float('nan')):
                feature = SimpleNamespace(GetDefinition=lambda: SimpleNamespace(DefaultRadius=radius))
                with self.assertRaises(RuntimeError): api.verify_fillet_radius(feature, 2)
            feature = SimpleNamespace(GetDefinition=lambda: SimpleNamespace(DefaultRadius=.002))
            self.assertEqual(api.verify_fillet_radius(feature, 2), 2)

    def test_real_cast_already_unwraps_tuple(self):
        # The previous isolated analysis missed this compatibility behavior.
        edge = object()
        with patch.object(sw_session, "sw_module", side_effect=RuntimeError("offline")):
            self.assertIs(sw_session.cast((edge, "line", ()), "IEdge"), edge)

    def test_metadata_contract_filters_circle_and_short_edge_in_mm(self):
        edge, circle, short = object(), object(), object()
        candidates = [(edge, "line", ((0, 0, 10), (20, 0, 10))),
                      (circle, "circle", (0, 0, 10, 5)),
                      (short, "line", ((0, 0, 10), (4, 0, 10)))]
        with patch.object(api, "find_edges_at_z", return_value=candidates), \
                patch.object(api, "fillet_edges") as create:
            self.assertEqual(finishing.fillet_horizontal_lines("model", 10, 2, required=True), 1)
            create.assert_called_once_with("model", [edge], 2.0)

    def test_empty_required_set_fails_but_optional_set_returns_zero(self):
        with patch.object(api, "find_edges_at_z", return_value=[]):
            self.assertEqual(finishing.fillet_horizontal_lines(None, 10, 2), 0)
            with self.assertRaisesRegex(RuntimeError, "必做"):
                finishing.fillet_horizontal_lines(None, 10, 2, required=True)

    def test_read_failure_is_not_misreported_as_no_matching_edge(self):
        with patch.object(api, "find_edges_at_z", side_effect=RuntimeError("COM read failed")):
            with self.assertRaisesRegex(RuntimeError, "COM read failed"):
                finishing.fillet_horizontal_lines(None, 10, 2)

    def test_vertical_helpers_use_shared_selection_and_retry_wrapper(self):
        edges = [object()]
        with patch.object(api, "clear_selection"), \
                patch.object(api, "find_vertical_edges", return_value=edges), \
                patch.object(api, "fillet_edges") as create:
            self.assertEqual(finishing.fillet_all_vertical("m", 10, 7.5, required=True), 1)
            create.assert_called_once_with("m", edges, 7.5)


class RebuildTests(unittest.TestCase):
    def test_reusing_a_completed_rebuild_keeps_body_and_volume_checks(self):
        for already in (False,True):
            with self.subTest(already_rebuilt=already),patch.object(api,'rebuild') as rebuild, \
                    patch.object(api,'volume_m3',return_value=1e-9) as volume, \
                    patch.object(api,'body_count',return_value=2) as bodies:
                actual,issues=builder._post_body_check('model','CUT',1e-9,mode='cut',already_rebuilt=already)
                self.assertEqual(actual,1e-9)
                self.assertTrue(any('体积未减少' in issue for issue in issues))
                _,add_issues=builder._post_body_check('model','ADD',1e-9,already_rebuilt=already)
                self.assertEqual(rebuild.call_count,0 if already else 2)
                self.assertEqual(volume.call_count,2);self.assertEqual(bodies.call_count,2)
                self.assertTrue(any('实体数=2' in issue for issue in add_issues))

    def test_swallowed_feature_failure_cannot_be_promoted_by_a_rebuild(self):
        log = execution.ExecutionLog(state_fn=lambda _: {"volume_m3": 1e-9})
        rec = log.begin("FIL1", "fillet", 0, "model")
        log.note_error("model", "fillet", RuntimeError("fillet failed"))
        with patch.object(api, "rebuild", return_value=True):
            log.complete(rec, "model")
        self.assertFalse(rec["ok"])
        self.assertEqual(log.failed_feature(), "FIL1")

    def test_false_and_exception_propagate(self):
        with self.assertRaisesRegex(RuntimeError, "重建失败"):
            api.rebuild(SimpleNamespace(EditRebuild3=lambda: False))
        with self.assertRaisesRegex(RuntimeError, "solver error"):
            api.rebuild(SimpleNamespace(EditRebuild3=Mock(side_effect=RuntimeError("solver error"))))
        self.assertTrue(api.rebuild(SimpleNamespace(EditRebuild3=lambda: True)))

    def test_log_cannot_promote_failed_rebuild_and_can_record_a_real_retry(self):
        log = execution.ExecutionLog(state_fn=lambda _: {"volume_m3": 1e-9})
        rec = log.begin("F1", "extrude", 0, "model")
        with patch.object(api, "rebuild", side_effect=RuntimeError("rebuild failed")):
            with self.assertRaises(RuntimeError):
                log.complete(rec, "model")
        self.assertFalse(rec["ok"])
        self.assertIn("rebuild failed", log.summary()["features"][0]["rebuild_error"])
        with patch.object(api, "rebuild", return_value=True):
            log.complete(rec, "model")
        self.assertTrue(rec["ok"])
        self.assertNotIn("rebuild_error", rec)
        self.assertEqual(rec["retries"], 1)


class ValidatorTests(unittest.TestCase):
    def validate(self, surfaces, *, plan=None, tree=None, dims=None, run=None):
        with patch.object(validator, "scan_surfaces", return_value=surfaces), \
                patch.object(api, "read_part_box_m", return_value=((.02, .02, .01), None)), \
                patch.object(api, "feature_tree", return_value=[]):
            return validator.validate_model(object(), {}, plan or {}, tree=tree,
                                            dims_expected_mm=dims, execution=run)

    def test_expected_hole_is_missing_when_all_cylinders_are_absent(self):
        result = self.validate(scan(), plan={"expected_holes": [HOLE]})
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["findings"][0]["code"], "HOLE_AXIS_MISSING")

    def test_counterbore_requires_both_radii(self):
        plan = {"expected_holes": [{**HOLE, "radii_mm": [5, 8]}]}
        self.assertFalse(self.validate(scan([cylinder(8)]), plan=plan)["ok"])
        self.assertTrue(self.validate(scan([cylinder(5), cylinder(8)]), plan=plan)["ok"])

    def test_unavailable_scan_is_unverified_not_a_missing_hole_verdict(self):
        result = self.validate(scan(available=False, reason="COM failed"),
                               plan={"expected_holes": [HOLE]})
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "unverified")
        self.assertNotIn("HOLE_AXIS_MISSING", [f["code"] for f in result["findings"]])

    def test_partial_surface_reads_and_unknown_body_count_remain_unverified(self):
        for surfaces in (scan(complete=False, reason="one face could not be read"), scan(bodies=None)):
            with self.subTest(surfaces=surfaces):
                result = self.validate(surfaces, plan={"expected_bodies": 1})
                self.assertFalse(result["ok"])
                self.assertEqual(result["status"], "unverified")

    def test_extra_body_and_missing_feature_are_delivery_errors(self):
        self.assertFalse(self.validate(scan(bodies=2), plan={"expected_bodies": 1})["ok"])
        result = self.validate(scan(), plan={"order": ["FIL1"]}, tree=[])
        self.assertFalse(result["ok"])
        self.assertIn("FEATURE_MISSING", [f["code"] for f in result["findings"]])

    def test_failed_execution_and_empty_material_operation_fail_validation(self):
        for record in ({"id": "F1", "ok": False},
                       {"id": "P1", "ok": True, "no_effect": True}):
            with self.subTest(record=record):
                self.assertFalse(self.validate(scan(), run={"features": [record]})["ok"])

    def test_dimension_read_failure_is_unverified(self):
        with patch.object(validator, "scan_surfaces", return_value=scan()), \
                patch.object(api, "read_part_box_m", side_effect=RuntimeError("read failed")):
            result = validator.validate_model(None, {}, {}, tree=[], dims_expected_mm=[20, 20, 10])
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "unverified")


class DeliveryTests(unittest.TestCase):
    def test_save_exception_is_a_reported_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            result = delivery.save_delivery(
                SimpleNamespace(save_as=Mock(side_effect=OSError("disk full"))),
                "part", directory, PASSED)
            self.assertFalse(result["ok"])
            self.assertIn("disk full", result["save_error"])
            self.assertIsNone(result["saved"])
    def test_unverified_warning_or_known_simplification_requires_review(self):
        self.assertEqual(delivery.assess_delivery(PASSED), "accepted")
        self.assertEqual(delivery.assess_delivery({**PASSED, "verified": False}), "needs_review")
        self.assertEqual(delivery.assess_delivery(PASSED, review_reasons=["missing R38"]), "needs_review")
        self.assertEqual(delivery.assess_delivery({**PASSED, "findings": [
            {"severity": "warning", "code": "SLIVER_FACE"}]}), "needs_review")

    def test_diagnostic_save_cannot_overwrite_an_existing_part(self):
        with tempfile.TemporaryDirectory() as directory:
            old = Path(directory) / "part.sldprt"
            old.write_bytes(b"accepted old model")
            def save(path):
                path.write_bytes(b"diagnostic model")
                return True
            result = delivery.save_delivery(SimpleNamespace(save_as=save), "part", directory,
                                             {**PASSED, "ok": False, "verified": False})
            self.assertFalse(result["ok"])
            self.assertTrue(result["save_ok"])
            self.assertIn("_diagnostics", result["saved"])
            self.assertEqual(old.read_bytes(), b"accepted old model")
            path = delivery.write_report(result)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["saved"], result["saved"])

    def test_fresh_save_and_return_code_both_required(self):
        with tempfile.TemporaryDirectory() as directory:
            result = delivery.save_delivery(SimpleNamespace(save_as=lambda _: True), "part", directory, PASSED)
            self.assertFalse(result["ok"])
            self.assertIsNone(result["saved"])

    def test_accepted_runs_have_distinct_artifact_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            def save(path):
                path.write_bytes(b"part")
                return True
            session = SimpleNamespace(save_as=save)
            first = delivery.save_delivery(session, "part", directory, PASSED)
            second = delivery.save_delivery(session, "part", directory, PASSED)
            self.assertTrue(first["accepted"] and second["accepted"])
            self.assertNotEqual(first["saved"], second["saved"])

    def test_native_validation_failure_and_known_gaps_are_not_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            def save(path):
                path.write_bytes(b"part")
                return True
            with patch.object(api, "rebuild", return_value=True), \
                    patch.object(api, "volume_m3", return_value=1e-8), \
                    patch.object(api, "feature_tree", return_value=[]), \
                    patch.object(api, "export_step", return_value=True), \
                    patch.object(validator, "validate_model", return_value={**PASSED, "findings": []}):
                result = delivery.finish_native_model(SimpleNamespace(save_as=save), object(), "p",
                    directory, {}, failures=[{"feature": "R7.5", "message": "failed"}])
            self.assertFalse(result["ok"])
            self.assertEqual(result["delivery_status"], "failed")
            self.assertIn("REQUIRED_DETAIL_MISSING", [f["code"] for f in result["validation"]["findings"]])


class RetryTests(unittest.TestCase):
    def test_fixed_radius_cannot_be_shrunk_or_removed_by_fixer(self):
        instruction = {"version": "2.0", "features": [
            {"id": "FIL1", "op": "fillet", "radius": 7.5}]}
        for features in ([], [{"id": "FIL1", "op": "fillet", "radius": 2.0}]):
            with self.subTest(features=features), self.assertRaises(BuildFailed):
                _fix_or_stop(lambda *args: {"version": "2.0", "features": features},
                             instruction, {"stage": "build"}, [])

    def test_unverified_report_does_not_trigger_dimension_changes(self):
        instruction = {"version": "2.0", "unit": "mm", "name": "test", "features": [
            {"id": "F1", "op": "extrude", "plane": "front", "depth": 10,
             "profile": {"type": "rect", "w": 20, "h": 20}, "merge": False}]}
        fixer = Mock(side_effect=AssertionError("must not call fixer"))
        build = Mock(return_value={"ok": False, "delivery_status": "needs_review"})
        result = build_with_retry(instruction, build_fn=build, fixer=fixer)
        self.assertEqual(result["attempts"], 1)
        build.assert_called_once()
        fixer.assert_not_called()


class NativeScriptTests(unittest.TestCase):
    def test_pump_default_entry_uses_shared_instruction_and_gate(self):
        pump=self.load_script('build_pump_body_native')
        with patch.object(pump,'build_shared_model',return_value={'ok':False,'delivery_status':'needs_review'}) as build:
            self.assertEqual(pump.main([]),1)
        instruction=build.call_args.args[0]
        self.assertEqual(instruction['requirements_id'],'pump_body_drawing2')
        self.assertTrue(any(f['id']=='P_TOP_R2' and f['radius']==2 and f['expected_edges']==4 for f in instruction['features']))

    def load_script(self, name):
        spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def setup_api(self, stack, module):
        model = Mock()
        session = Mock()
        session.new_part.return_value = model
        stack.enter_context(patch.object(module, "SWSession", return_value=session))
        finish = stack.enter_context(patch.object(module, "finish_native_model", return_value={"ok": False}))
        for name in ("extrude_profile_at", "revolve_profile_on_edge", "revolve_cut_on_edge",
                     "set_feature_name", "fillet_vertical_edges", "rebuild"):
            stack.enter_context(patch.object(api, name, return_value=object()))
        stack.enter_context(patch.object(api, "volume_m3", return_value=1e-7))
        stack.enter_context(patch.object(api, "body_count", return_value=1))
        stack.enter_context(patch.object(api, "read_part_box_m", return_value=((.14, .108, .041),
                                                                              (0, 0, 0, .14, .108, .041))))
        return finish

    def test_valve_native_entry_uses_shared_instruction_and_gate(self):
        valve = self.load_script("build_valve2_native")
        from parts.valve2 import diagnostic_instruction
        with patch.object(valve, 'build_shared_model', return_value={'ok':False}) as shared:
            self.assertEqual(valve.main([]), 1)
            self.assertEqual(shared.call_args.args[0], diagnostic_instruction())
            norm = schema.validate_instruction(shared.call_args.args[0])
            self.assertEqual(next(f['diameter'] for f in norm['features'] if f['id']=='V_TOP'), 17.5)

    def test_pump_uses_native_curves_and_records_required_detail_failure(self):
        pump = self.load_script("build_pump_body_native")
        with ExitStack() as stack:
            finish = self.setup_api(stack, pump)
            fillet = stack.enter_context(patch.object(pump, "fillet_all_vertical"))
            stack.enter_context(patch.object(pump, "fillet_horizontal_lines",
                                             side_effect=RuntimeError("cannot solve required R2")))
            stack.enter_context(patch.object(pump, "cut_circles_try"))
            stack.enter_context(patch.object(pump, "cut_on_face_try"))
            stack.enter_context(patch.object(api, "insert_cosmetic_thread", return_value=True))
            self.assertEqual(pump.legacy_main([]), 1)
            fillet.assert_not_called() # R7.5 is in the native front profile, not on arbitrary flange edges.
            from core.profile_geometry import segments
            front=next(c.args[2] for c in api.extrude_profile_at.call_args_list
                       if c.args[2].get("type")=="path" and c.args[3]==25)
            self.assertEqual(sorted(round(s["radius"],5) for s in segments(front) if s["type"]=="arc"),
                             [7.5,7.5,7.5,7.5,38,38])
            failures = finish.call_args.kwargs["failures"]
            self.assertEqual(failures[0]["feature"], "flange_z10.0_R2")

    def test_pump_does_not_invent_a_32mm_counterbore_and_uses_drawing_hole_position(self):
        pump = self.load_script("build_pump_body_native")
        with ExitStack() as stack:
            self.setup_api(stack, pump)
            stack.enter_context(patch.object(pump, "fillet_all_vertical", return_value=2))
            stack.enter_context(patch.object(pump, "fillet_horizontal_lines", return_value=2))
            circles = stack.enter_context(patch.object(pump, "cut_circles_try"))
            faces = stack.enter_context(patch.object(pump, "cut_on_face_try"))
            stack.enter_context(patch.object(api, "insert_cosmetic_thread", return_value=True))
            pump.legacy_main([])
            self.assertFalse(any(c.args[3] == 32 for c in faces.call_args_list))
            self.assertTrue(any(c.args[1] == [[60,16]] and c.args[2] == 10 for c in circles.call_args_list))


class BuilderGateTests(unittest.TestCase):
    def test_path_curves_and_review_reasons_reach_both_delivery_gates(self):
        profile = {"type": "path", "start": [10, 0], "segments": [
            {"type": "arc", "to": [-10, 0], "center": [0, 0], "clockwise": False},
            {"type": "arc", "to": [10, 0], "center": [0, 0], "clockwise": False}]}
        for version in ("1.0", "2.0"):
            for mode in ("missing_curve", "accepted", "review"):
                with self.subTest(version=version, mode=mode), tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
                    root = Path(directory)
                    instruction = {"version": version, "unit": "mm", "name": "arc"}
                    if version == "2.0":
                        instruction["features"] = [{"id": "F1", "op": "extrude", "plane": "front",
                                                    "depth": 10, "profile": profile}]
                    else:
                        instruction["base_feature"] = {"plane": "front", "depth": 10, "profile": profile}
                    if mode == "review":
                        instruction["review_reasons"] = ["總長待核對"]
                    session = Mock()
                    session.new_part.return_value = object()
                    def save(path):
                        path.write_bytes(b"offline arc fixture")
                        return True
                    session.save_as.side_effect = save
                    state = {"volume": 0}
                    def extrude(*args, **kwargs):
                        state["volume"] = 4e-6
                        return object()
                    stack.enter_context(patch.object(builder, "PROJECT_ROOT", root))
                    stack.enter_context(patch.object(builder, "SessionLog", return_value=Mock(path=None)))
                    for name in ("select_plane", "rebuild", "set_feature_name"):
                        stack.enter_context(patch.object(api, name, return_value=True))
                    for name in ("boss_extrude", "extrude_profile_at"):
                        stack.enter_context(patch.object(api, name, side_effect=extrude))
                    stack.enter_context(patch.object(api, "sketch_profile_with_holes", return_value={}))
                    stack.enter_context(patch.object(api, "feature_tree", return_value=["F1"]))
                    stack.enter_context(patch.object(api, "volume_m3", side_effect=lambda _: state["volume"]))
                    stack.enter_context(patch.object(api, "body_count", return_value=1))
                    stack.enter_context(patch.object(api, "read_part_box_m",
                        return_value=((.02, .02, .01), (-.01, -.01, 0, .01, .01, .01))))
                    stack.enter_context(patch.object(validator, "scan_surfaces",
                        return_value=scan([] if mode == "missing_curve" else [cylinder(10)])))
                    stack.enter_context(patch.object(builder.quality_scan, "scan_part",
                        return_value={"available": True, "sliver_faces": 0, "curved_faces": 1}))
                    result = builder.build(instruction, session=session, out_dir=root / "artifacts")
                    expected = {"missing_curve": "failed", "accepted": "accepted", "review": "needs_review"}[mode]
                    self.assertEqual(result["delivery_status"], expected)
                    self.assertEqual(result["ok"], mode == "accepted")
                    self.assertEqual((root / "output/history/arc/latest.json").exists(), mode == "accepted")
                    if mode == "review":
                        self.assertEqual(result["review_reasons"], ["總長待核對"])

    def test_real_v2_flow_only_advances_history_for_validated_runs(self):
        for missing_fillet in (False, True):
            with self.subTest(missing_fillet=missing_fillet), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                instruction = {"version": "2.0", "unit": "mm", "name": "part", "features": [
                    {"id": "F1", "op": "extrude", "plane": "front", "depth": 10,
                     "profile": {"type": "rect", "w": 20, "h": 20}, "merge": False}]}
                if missing_fillet:
                    instruction["features"].append({"id": "FIL1", "op": "fillet",
                                                    "target": "F1.top_edges", "radius": 2})
                state = {"volume": 0, "tree": []}
                model = object()
                session = Mock()
                session.new_part.return_value = model
                def save(path):
                    path.write_bytes(b"offline fixture")
                    return True
                session.save_as.side_effect = save
                def extrude(*args, **kwargs):
                    state["volume"] = 4e-6
                    return object()
                latest = root / "output/history/part/latest.json"
                latest.parent.mkdir(parents=True)
                latest.write_text('"previous"', encoding="utf-8")
                with ExitStack() as stack:
                    stack.enter_context(patch.object(builder, "PROJECT_ROOT", root))
                    stack.enter_context(patch.object(builder, "_ACTIVE_EXEC", None))
                    stack.enter_context(patch.object(api, "rebuild", return_value=True))
                    stack.enter_context(patch.object(api, "extrude_profile_at", side_effect=extrude))
                    stack.enter_context(patch.object(api, "set_feature_name",
                        side_effect=lambda feat, name: state["tree"].append(name)))
                    stack.enter_context(patch.object(api, "feature_tree", side_effect=lambda _: state["tree"]))
                    stack.enter_context(patch.object(api, "volume_m3", side_effect=lambda _: state["volume"]))
                    stack.enter_context(patch.object(api, "body_count", return_value=1))
                    stack.enter_context(patch.object(api, "read_part_box_m",
                        return_value=((.02, .02, .01), (0, 0, 0, .02, .02, .01))))
                    stack.enter_context(patch.object(api, "find_edges_at_z", return_value=[]))
                    stack.enter_context(patch.object(validator, "scan_surfaces", return_value=scan()))
                    stack.enter_context(patch.object(builder.quality_scan, "scan_part",
                        return_value={"available": True, "sliver_faces": 0, "curved_faces": 0}))
                    result = builder._build_v2(builder.schema.validate_instruction(instruction),
                                               session=session, out_dir=root / "artifacts")
                self.assertEqual(result["ok"], not missing_fillet)
                self.assertTrue(Path(result["saved"]).is_file())
                if missing_fillet:
                    self.assertEqual(json.loads(latest.read_text(encoding="utf-8")), "previous")
                    records = [r for r in result["execution"]["features"] if r["id"] == "FIL1"]
                    self.assertEqual(len(records), 1)
                    self.assertFalse(records[0]["ok"])
                else:
                    self.assertEqual(json.loads(latest.read_text(encoding="utf-8"))["name"], "part")

    def test_v1_entry_also_requires_observed_holes_before_delivery(self):
        instruction = {"version": "1.0", "unit": "mm", "name": "legacy", "base_feature": {
            "plane": "front", "profile": {"type": "rect", "w": 20, "h": 20},
            "feature": "boss_extrude", "depth": 10,
            "holes": [{"diameter_mm": 6, "pos": [10, 10]}]}}
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            session = Mock()
            session.new_part.return_value = object()
            def save(path):
                path.write_bytes(b"diagnostic legacy fixture")
                return True
            session.save_as.side_effect = save
            stack.enter_context(patch.object(builder, "PROJECT_ROOT", root))
            stack.enter_context(patch.object(builder, "SessionLog", return_value=Mock(path=None)))
            for name in ("select_plane", "boss_extrude", "rebuild"):
                stack.enter_context(patch.object(api, name, return_value=True))
            stack.enter_context(patch.object(api, "sketch_profile_with_holes", return_value={}))
            stack.enter_context(patch.object(api, "feature_tree", return_value=["base"]))
            stack.enter_context(patch.object(api, "read_part_box_m", return_value=((.02, .02, .01), None)))
            stack.enter_context(patch.object(validator, "scan_surfaces", return_value=scan()))
            result = builder.build(instruction, session=session, out_dir=root / "artifacts")
            self.assertFalse(result["ok"])
            self.assertEqual(result["delivery_status"], "failed")
            self.assertIn("HOLE_AXIS_MISSING", [f["code"] for f in result["validation"]["findings"]])
            self.assertFalse((root / "output/history/legacy/latest.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
