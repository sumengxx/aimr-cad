# -*- coding: utf-8 -*-
"""Drawing-grounded requirements and generator regressions, offline only."""
import copy
import importlib.util
import json
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from core import api_functions as api, compiler, delivery, drawing_requirements as dr, intent_ir, schema, validator
from core.retry import _fix_or_stop
from core import profile_geometry as paths
from parts import valve2
from validation.geometry import circle_inside


def tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / (name+".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cylinder(check):
    return {"origin_mm": check["center_mm"], "axis": check["axis"],
            "radius_mm": check["radius_mm"], "faces": 1, "face_areas_mm2": [50]}


class RequirementTests(unittest.TestCase):
    def setUp(self):
        self.spec = dr.load_catalog("valve2_drawing19")
        self.cylinders = [cylinder(c) for c in self.spec["checks"] if c["metric"] == "cylinder"]
        for check in self.spec['checks']:
            for support in check.get('supporting_cylinders',[]):
                self.cylinders.append({'origin_mm':support['center_mm'],'axis':support['axis'],
                    'radius_mm':support['radii_mm'][0],'faces':1,'face_areas_mm2':[50]})

    def evaluate(self, **kwargs):
        args = dict(dims_mm=[71, 72, 75], cylinders=self.cylinders, surfaces_verified=True)
        args.update(kwargs)
        return dr.evaluate("valve2_drawing19", **args)

    def test_both_catalog_sources_match_recorded_hash(self):
        for cid in dr.CATALOGS:
            spec = dr.load_catalog(cid)
            self.assertFalse(dr.source_errors(spec))
            self.assertTrue(all(c["source_view"] for c in spec["checks"]))

    def test_runtime_metadata_is_rejected_during_requirement_preflight(self):
        for key in ("part", "revision"):
            for invalid in (None, "", "  ", 1):
                spec = copy.deepcopy(self.spec)
                if invalid is None:
                    spec.pop(key)
                else:
                    spec[key] = invalid
                with self.subTest(key=key, invalid=invalid), self.assertRaisesRegex(ValueError, key):
                    dr.validate_spec(spec, spec['id'])

    def test_correct_basic_geometry_does_not_clear_manual_requirements(self):
        result = self.evaluate()
        self.assertFalse(result["ok"])
        self.assertFalse(result["verified"])
        self.assertTrue(all(r["status"] == "passed" for r in result["checks"]
                            if r["expected"]["metric"] in ('envelope','cylinder')))
        self.assertTrue(all(r["status"] == "unverified" for r in result["checks"]
                            if r["expected"]["metric"] not in ('envelope','cylinder')))

    def test_wrong_length_cannot_be_self_validated(self):
        result = self.evaluate(dims_mm=[65, 72, 75])
        self.assertEqual(next(r for r in result["checks"] if r["id"] == "V-LENGTH")["status"], "failed")

    def test_curved_box_tolerance_cannot_override_drawing_tolerance(self):
        result = self.evaluate(dims_mm=[70.7, 72, 75])
        self.assertEqual(result["checks"][0]["status"], "failed")

    def test_missing_hole_or_wrong_radius_fails_independent_requirement(self):
        for groups in (self.cylinders[1:], [{**c, "radius_mm": 13} for c in self.cylinders]):
            result = self.evaluate(cylinders=groups)
            self.assertIn("failed", [r["status"] for r in result["checks"]])

    def test_missing_measurements_stay_unverified(self):
        for dims in (None, [71, 72], [float("nan"), 72, 75], [True, 72, 75]):
            result = self.evaluate(dims_mm=dims, surfaces_verified=False)
            self.assertTrue(all(r["status"] == "unverified" for r in result["checks"]))

    def test_source_change_or_missing_file_invalidates_all_checks(self):
        spec = copy.deepcopy(self.spec)
        for key, value in (("sha256", "0"*64), ("path", "requirements/not_present.png"),
                           ("path", "../outside.png")):
            spec["sources"][0][key] = value
            with patch.object(dr, "load_catalog", return_value=spec):
                result = self.evaluate()
            self.assertTrue(result["source_errors"])
            self.assertTrue(all(r["status"] == "unverified" for r in result["checks"]))

    def test_invalid_catalog_identifier_cannot_select_arbitrary_path(self):
        for value in ("../../other", "valve2_drawing19.json", [], True, ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                dr.normalize_id(value)

    def test_catalog_empty_duplicate_or_invalid_values_rejected(self):
        variants = []
        s = copy.deepcopy(self.spec); s["checks"] = []; variants.append(s)
        s = copy.deepcopy(self.spec); s["checks"].append(s["checks"][0]); variants.append(s)
        s = copy.deepcopy(self.spec); s["checks"][0]["value_mm"] = float("nan"); variants.append(s)
        s = copy.deepcopy(self.spec); s["checks"][0]["tolerance_mm"] = -1; variants.append(s)
        s = copy.deepcopy(self.spec); s["checks"][0]["critical"] = "yes"; variants.append(s)
        for s in variants:
            with patch.object(Path, "read_text", return_value=json.dumps(s)), self.assertRaises(ValueError):
                dr.load_catalog("valve2_drawing19")

    def test_bindings_survive_schema_compiler_intent_and_fixer(self):
        data = tool("gen_valve2_layered").build_instruction()
        norm = schema.validate_instruction(data)
        self.assertEqual(compiler.compile_plan(norm)["requirements_id"], "valve2_drawing19")
        self.assertEqual(intent_ir.build_intent(norm)["requirements_id"], "valve2_drawing19")
        fixed = _fix_or_stop(lambda *_: {**data, "requirements_id": "pump_body_drawing2", "name": "fixed"},
                             data, {"stage": "build"}, [])
        self.assertEqual(fixed["requirements_id"], "valve2_drawing19")
        with self.assertRaises(schema.SchemaError):
            schema.validate_instruction({**data, "requirements_id": "invalid"})

    def test_validator_uses_drawing_even_when_instruction_agrees_with_wrong_model(self):
        scan = {"available": True, "complete": True, "bodies": 1, "cylinders": self.cylinders,
                "cylindrical": len(self.cylinders), "conical": 0, "sliver_faces": 0}
        with patch.object(validator, "scan_surfaces", return_value=scan), \
             patch.object(api, "read_part_box_m", return_value=((.065, .072, .075), None)):
            result = validator.validate_model(None, {"requirements_id": "valve2_drawing19"},
                        {"expected_dims_mm": [65,72,75]}, tree=[])
        self.assertEqual(result["status"], "failed")
        rows = result["drawing_requirements"]["checks"]
        self.assertEqual(next(r for r in rows if r["id"] == "V-LENGTH")["status"], "failed")
        self.assertEqual(delivery.assess_delivery(result), "failed")

    def test_validator_requires_manual_evidence_after_numeric_checks_pass(self):
        with patch.object(validator, "scan_surfaces", return_value={"available": True, "complete": True,
                "bodies": 1, "cylinders": self.cylinders, "sliver_faces": 0}), \
             patch.object(api, "read_part_box_m", return_value=((.071, .072, .075), None)):
            result = validator.validate_model(None, {}, {"requirements_id": "valve2_drawing19"}, tree=[])
        self.assertEqual(delivery.assess_delivery(result), "needs_review")


class ValveDrawingTests(unittest.TestCase):
    def test_hole_spacing_and_clearance_match_drawing(self):
        holes = valve2.flange_hole_positions()
        self.assertEqual(holes, [[-26,20],[-26,-20],[26,0]])
        self.assertEqual(holes[2][0]-holes[0][0], 52)
        self.assertEqual(holes[0][1]-holes[1][1], 40)
        for y,z in holes:
            self.assertTrue(circle_inside(valve2.flange_profile(), -z, y, 4.5)[0])

    def test_flange_curves_match_independent_drawing_centers_and_radii(self):
        curves, unknown = compiler.expected_profile_curves([valve2.flange_feature()], {})
        checks = [c for c in dr.load_catalog("valve2_drawing19")["checks"] if c["id"].startswith("V-FA")]
        self.assertFalse(unknown)
        groups = [{"axis": c["axis"], "radius_mm": c["radii_mm"][0], "origin_mm": c["center_mm"]} for c in curves]
        for check in checks:
            self.assertIsNotNone(validator.match_hole({"axis":check["axis"], "center_mm":check["center_mm"],
                "radii_mm":[check["radius_mm"]]}, groups, radius_tol_mm=1e-6, position_tol_mm=1e-6))

    def test_flange_has_drawing_thickness_and_symmetric_outline(self):
        self.assertEqual(valve2.flange_feature()["depth"], 6)
        self.assertEqual(paths.path_bounds(valve2.flange_profile()), (-30,-36,30,36))
        profile = valve2.flange_profile()
        for u in range(-35,36,5):
            for v in range(-40,41,5):
                self.assertEqual(paths.contains_point(profile,u,v), paths.contains_point(profile,-u,v))

    def test_generator_import_does_not_write_or_load_numpy(self):
        with patch.object(Path,"write_text",side_effect=AssertionError("import must be read only")):
            module = tool("gen_valve2_layered")
        self.assertNotIn("np", vars(module))

    def test_generator_retains_native_profile_binding_and_axial_dimension_chain(self):
        module = tool("gen_valve2_layered")
        data = module.build_instruction()
        norm = schema.validate_instruction(data)
        by_id = {f["id"]: f for f in norm["features"]}
        self.assertEqual(by_id["F1"]["profile"], valve2.flange_profile())
        self.assertEqual(by_id["H3"]["positions"], valve2.flange_hole_positions())
        self.assertEqual(by_id["B5"]["start_offset"],71)
        self.assertEqual(by_id["B5"]["depth"],16)
        self.assertEqual(by_id["B1"]["depth"],55)
        self.assertEqual(compiler.compile_plan(norm)["expected_dims_mm"][0],71)

    def test_static_audit_cannot_be_confused_with_real_validation(self):
        module = tool("audit_drawing_requirements")
        result = module.audit_instruction(tool("gen_valve2_layered").build_instruction())
        self.assertFalse(result["accepted"])
        self.assertEqual(result["evidence"],"static_instruction_only")
        # Matching declarations do not turn a static comparison into live acceptance.
        row = next(c for c in result["drawing_requirements"]["checks"] if c["id"] == "V-HEIGHT")
        self.assertEqual(row["status"],"passed")

    def test_migrated_instruction_and_generator_share_changed_geometry(self):
        actual = json.loads((ROOT / "竞赛图纸/阀体2指令v2分层.json").read_text(encoding="utf-8"))
        generated = json.loads(json.dumps(tool("gen_valve2_layered").build_instruction()))
        a = {f["id"]:f for f in actual["features"]}; b = {f["id"]:f for f in generated["features"]}
        for fid,key in (("F1","profile"),("F1","depth"),("H3","positions"),("R2","profile"),
                        ("B1","depth"),("B5","start_offset")):
            self.assertEqual(a[fid][key], b[fid][key])


if __name__ == "__main__":
    unittest.main(verbosity=2)
