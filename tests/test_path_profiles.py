# -*- coding: utf-8 -*-
"""Native line/arc path regressions; no SolidWorks or network required."""
import json
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core import api_functions as api, builder, compiler, delivery, intent_ir
from core import feature_layering as layering, profile_geometry as paths, references, schema, validator
from core.retry import _fix_or_stop
from validation.geometry import circle_inside, point_in_polygon
from parts.valve2 import flange_feature, flange_profile
from ai.instruction_schema import PROFILE_SCHEMA


def semicircle():
    return paths.normalize_path({"type": "path", "start": [0, -10], "segments": [
        {"type": "arc", "to": [0, 10], "center": [0, 0], "clockwise": False},
        {"type": "line", "to": [0, -10]}]})


def circle():
    return paths.normalize_path({"type": "path", "start": [10, 0], "segments": [
        {"type": "arc", "to": [-10, 0], "center": [0, 0], "clockwise": False},
        {"type": "arc", "to": [10, 0], "center": [0, 0], "clockwise": False}]})


def reverse(profile):
    parts = list(paths.segments(profile))
    return paths.normalize_path({"type": "path", "start": profile["start"], "segments": [
        {"type": s["type"], "to": s["start"], **({"center": s["center"],
          "clockwise": not s["clockwise"]} if s["type"] == "arc" else {})}
        for s in reversed(parts)]})


def instruction(profile=None, **fields):
    return {"version": "2.0", "unit": "mm", "name": "path-test", "features": [
        {"id": "F1", "op": "extrude", "plane": "front", "depth": 5,
         "profile": profile or semicircle()}], **fields}


class PathGeometryTests(unittest.TestCase):
    def test_exact_bounds_include_arc_extrema(self):
        bounds = paths.path_bounds(semicircle())
        for a, b in zip(bounds, [0, -10, 10, 10]):
            self.assertAlmostEqual(a, b)
        self.assertEqual(paths.path_bounds(flange_profile()), (-30, -36, 30, 36))

    def test_major_arc_bounds_and_area(self):
        profile = paths.normalize_path({"type": "path", "start": [10, 0], "segments": [
            {"type": "arc", "to": [0, 10], "center": [0, 0], "clockwise": True},
            {"type": "line", "to": [10, 0]}]})
        self.assertEqual(paths.path_bounds(profile), (-10, -10, 10, 10))
        self.assertAlmostEqual(abs(paths.signed_area(profile)), 75 * math.pi + 50)
        self.assertTrue(paths.contains_point(profile, 0, 0))
        self.assertFalse(paths.contains_point(profile, 9, 9))

    def test_two_arc_circle_and_reversed_winding(self):
        for profile in (circle(), reverse(circle())):
            self.assertAlmostEqual(abs(paths.signed_area(profile)), 100 * math.pi)
            for x, y in ((0, 0), (0, 9), (9, 0), (-9, 0), (10, 0)):
                self.assertTrue(paths.contains_point(profile, x, y), (x, y))
            for x, y in ((11, 0), (-11, 0), (0, 11), (11, 10), (-11, 10)):
                self.assertFalse(paths.contains_point(profile, x, y), (x, y))

    def test_ray_at_joins_and_tangencies(self):
        for profile in (semicircle(), reverse(semicircle())):
            for y in (-10, -5, 0, 5, 10):
                self.assertFalse(paths.contains_point(profile, -1, y), y)
                self.assertFalse(paths.contains_point(profile, 11, y), y)
            self.assertTrue(paths.contains_point(profile, 5, 0))
            self.assertTrue(paths.contains_point(profile, 0, -10))

    def test_rotated_circle_membership_matches_analytic_disk(self):
        # Joins deliberately avoid cardinal axes and the ray crosses either arc.
        a = math.radians(37)
        p = [10 * math.cos(a), 10 * math.sin(a)]
        profile = paths.normalize_path({"type": "path", "start": p, "segments": [
            {"type": "arc", "to": [-p[0], -p[1]], "center": [0, 0], "clockwise": True},
            {"type": "arc", "to": p, "center": [0, 0], "clockwise": True}]})
        for x in range(-12, 13, 2):
            for y in range(-12, 13, 2):
                self.assertEqual(paths.contains_point(profile, x, y), x*x + y*y <= 100, (x, y))

    def test_exact_hole_clearance_uses_curve_not_bounding_rectangle(self):
        self.assertEqual(circle_inside(semicircle(), 5, 0, 4), (True, 5))
        self.assertFalse(circle_inside(semicircle(), 8, 8, 1)[0])
        self.assertFalse(point_in_polygon(semicircle(), 9, 9))
        self.assertAlmostEqual(paths.distance_to_path(semicircle(), -4, 0), 4)
        self.assertAlmostEqual(paths.distance_to_path(semicircle(), 20, 0), 10)

    def test_sampling_stays_ordered_and_preserves_area_estimate(self):
        for profile in (flange_profile(), reverse(flange_profile()), circle()):
            pts = paths.sample_path(profile)
            area = sum(a[0]*b[1] - a[1]*b[0] for a, b in zip(pts, pts[1:] + pts[:1]))/2
            self.assertLess(abs(area - paths.signed_area(profile)), 1)
            self.assertTrue(all(paths.distance_to_path(profile, *p) < 1e-6 for p in pts))

    def test_tangent_declarations_verified(self):
        profile = flange_profile()
        self.assertEqual(len(paths.corner_points(profile)), 2)
        profile["tangent_joins"].append(2)
        with self.assertRaisesRegex(ValueError, "不相切"):
            paths.normalize_path(profile)

    def test_invalid_geometry_rejected(self):
        invalid = []
        p = semicircle(); p["segments"][-1]["to"] = [0, -9]; invalid.append(p)
        p = semicircle(); p["segments"][0]["center"] = [2, 3]; invalid.append(p)
        p = semicircle(); p["segments"][0].pop("clockwise"); invalid.append(p)
        p = semicircle(); p["segments"][0]["clockwise"] = 1; invalid.append(p)
        p = semicircle(); p["start"][0] = float("nan"); invalid.append(p)
        p = semicircle(); p["start"][0] = True; invalid.append(p)
        p = semicircle(); p["tangent_joins"] = [False]; invalid.append(p)
        p = semicircle(); p["tangent_joins"] = [2]; invalid.append(p)
        p = semicircle(); p["tangent_joins"] = 0; invalid.append(p)
        p = semicircle(); p["segments"][0]["to"] = p["start"][:]; invalid.append(p)
        for p in invalid:
            with self.subTest(profile=p), self.assertRaises(ValueError):
                paths.normalize_path(p)

    def test_crossed_lines_overlapping_arcs_and_crossed_arc_line_rejected(self):
        shapes = [
            {"start": [0, 0], "segments": [{"type": "line", "to": p}
             for p in [[10, 10], [0, 10], [10, 0], [0, 0]]]},
            {"start": [10, 0], "segments": [
                {"type": "arc", "to": [-10, 0], "center": [0, 0], "clockwise": False},
                {"type": "arc", "to": [10, 0], "center": [0, 0], "clockwise": True}]},
            {"start": [0, -10], "segments": [
                {"type": "arc", "to": [0, 10], "center": [0, 0], "clockwise": False},
                {"type": "line", "to": [20, 0]}, {"type": "line", "to": [-5, 0]},
                {"type": "line", "to": [0, -10]}]},
        ]
        for p in shapes:
            with self.subTest(profile=p), self.assertRaisesRegex(ValueError, "自交或重疊"):
                paths.normalize_path(p)


class PathSchemaAndPlanTests(unittest.TestCase):
    def test_v2_roundtrip_and_legacy_acceptance(self):
        norm = schema.validate_instruction(instruction())
        self.assertEqual(schema.validate_instruction(norm), norm)
        legacy = schema.validate_instruction({"version": "1.0", "unit": "mm", "name": "D",
            "base_feature": {"plane": "front", "profile": semicircle(), "depth": 5}})
        self.assertEqual(legacy["base_feature"]["profile"], semicircle())
        self.assertIn("path", [s["properties"]["type"]["enum"][0] for s in PROFILE_SCHEMA["anyOf"]])

    def test_legacy_schema_rejects_hole_center_inside_box_but_outside_curve(self):
        with self.assertRaisesRegex(schema.SchemaError, "轮廓之外"):
            schema.validate_instruction({"version": "1.0", "unit": "mm", "name": "D",
                "base_feature": {"profile": semicircle(), "depth": 5,
                                 "holes": [{"diameter_mm": 1, "pos": [9, 9]}]}})

    def test_front_and_right_curve_axes(self):
        for plane, center, axis in (("front", [0, 0, 2], [0, 0, 1]),
                                   ("right", [2, 0, 0], [1, 0, 0]),
                                   ("top", [0, 2, 0], [0, 1, 0])):
            data = instruction(); data["features"][0].update(plane=plane, start_offset=2)
            plan = compiler.compile_plan(schema.validate_instruction(data))
            curve = plan["expected_curves"][0]
            self.assertEqual(curve["center_mm"], center)
            self.assertEqual(curve["axis"], axis)
            self.assertEqual(curve["radii_mm"], [10])
            self.assertEqual(plan["unverified_curve_features"], [])

    def test_reference_face_arc_mapping(self):
        state = references.feature_state({"type": "rect", "x": 0, "y": 0, "w": 20, "h": 30}, 0, 5)
        curves, unsupported = compiler.expected_profile_curves([
            {"id": "A", "op": "cut", "profile": semicircle(),
             "on": {"target": "B", "kind": "right"}}], {"B": state})
        self.assertFalse(unsupported)
        self.assertEqual(curves[0]["axis"], [1, 0, 0])
        self.assertEqual(curves[0]["center_mm"], [20, 0, 0])

    def test_unsupported_curve_operations_need_review(self):
        for fields in ({"op": "revolve"}, {"draft_angle": 2}, {"tilt_angle": 10}, {"plane": "top", "op": "cut"}):
            feature = instruction()["features"][0]; feature.update(fields)
            curves, unsupported = compiler.expected_profile_curves([feature], {})
            self.assertFalse(curves)
            self.assertEqual(unsupported, ["F1"])

    def test_top_plane_bounds_do_not_use_front_frame(self):
        profile = {"type": "rect", "x": -36, "y": -35, "w": 72, "h": 35}
        state = references.datum_feature_state(profile, "top", -2, 10)
        self.assertEqual(state["bounds"], (-36, -2, 36, 8))
        self.assertEqual((state["z0"], state["z1"]), (0, 35))
        feature = dict(id="BASE", op="extrude", profile=profile, plane="top", start_offset=-2, depth=10)
        self.assertEqual(compiler.static_states([feature])["BASE"], state)

    def test_all_line_path_needs_no_cylinder_contract(self):
        p = {"type": "path", "start": [0, 0], "segments": [
            {"type": "line", "to": t} for t in [[10, 0], [10, 10], [0, 0]]]}
        plan = compiler.compile_plan(schema.validate_instruction(instruction(p)))
        self.assertFalse(plan["expected_curves"])

    def test_curve_bounds_feed_references_compiler_and_layering(self):
        profile = semicircle()
        self.assertEqual(references.profile_uv_bounds(profile), schema.profile_bounds(profile))
        self.assertEqual(layering.profile_bounds(profile), schema.profile_bounds(profile))
        plan = compiler.compile_plan(schema.validate_instruction(instruction(profile)))
        self.assertEqual(plan["expected_dims_mm"], [10, 20, 5])
        state = references.feature_state(profile, 0, 5); state["op"] = "extrude"
        self.assertTrue(layering.section_contains(state, 2, {"type": "circle", "cx": 5, "cy": 0, "r": 4}))
        self.assertFalse(layering.section_contains(state, 2, {"type": "circle", "cx": 9, "cy": 9, "r": .5}))

    def test_revolve_axis_crossing_uses_analytic_support(self):
        data = instruction(circle()); data["features"][0].update(op="revolve", axis="x", angle=360)
        with self.assertRaisesRegex(schema.SchemaError, "跨越轴线"):
            schema.validate_instruction(data)

    def test_full_revolve_bounds_include_exact_off_grid_support(self):
        # A torus cross-section rotated about an oblique axis. Its exact box
        # has radial supports that do not coincide with 5-degree samples.
        a = math.radians(23)
        ux, uy = math.cos(a), math.sin(a)
        nx, ny = -uy, ux
        center = [15*ux + 7*nx, 15*uy + 7*ny]
        p = circle()
        p["start"] = [center[0]+2, center[1]]
        p["segments"][0].update(to=[center[0]-2, center[1]], center=center)
        p["segments"][1].update(to=p["start"][:], center=center)
        p = paths.normalize_path(p)
        actual = references.revolve_bounds_mm(p, [0, 0], [ux, uy])
        rx, ry = 7*abs(uy)+2, 7*abs(ux)+2
        expected = [15*ux-rx, 15*uy-ry, -9, 15*ux+rx, 15*uy+ry, 9]
        for x, y in zip(actual, expected):
            self.assertAlmostEqual(x, y, places=8)

    def test_review_reasons_survive_normalization_intent_and_retry(self):
        norm = schema.validate_instruction(instruction(review_reasons=["總長待核對"]))
        self.assertEqual(intent_ir.build_intent(norm)["review_reasons"], ["總長待核對"])
        fixed = _fix_or_stop(lambda *_: instruction(name="fixed"), norm, {"stage": "build"}, [])
        self.assertEqual(fixed["review_reasons"], ["總長待核對"])
        self.assertEqual(delivery.assess_delivery({"ok": True, "verified": True},
                         review_reasons=norm["review_reasons"]), "needs_review")
        for value in ("reason", [""], [1], None):
            with self.subTest(value=value), self.assertRaises(schema.SchemaError):
                schema.validate_instruction(instruction(review_reasons=value))

    def test_valve_catalog_contract_and_migrated_instruction(self):
        p = flange_profile()
        self.assertEqual(sum(s["type"] == "arc" for s in p["segments"]), 5)
        self.assertEqual(sum(s["type"] == "line" for s in p["segments"]), 7)
        data = json.loads((ROOT / "竞赛图纸/阀体2指令v2分层.json").read_text(encoding="utf-8-sig"))
        norm = schema.validate_instruction(data)
        self.assertEqual(next(f for f in norm["features"] if f["id"] == "F1")["profile"], p)
        self.assertTrue(norm["review_reasons"])
        plan = compiler.compile_plan(norm)
        self.assertEqual(len([c for c in plan["expected_curves"] if c["feature"] == "F1"]), 5)


class NativeSketchTests(unittest.TestCase):
    def draw(self, profile, mapper=None):
        calls = []
        def create(kind, *args):
            calls.append((kind, args))
            return SimpleNamespace(GetType=lambda: kind)
        sk = SimpleNamespace(AddToDB=False, CreateLine=lambda *a: create(0, *a), CreateArc=lambda *a: create(1, *a))
        with patch.object(api, "cast", side_effect=lambda o, _: o):
            api._draw_path(sk, profile, mapper)
        return calls

    def test_five_native_arcs_seven_lines_in_metres(self):
        calls = self.draw(flange_profile())
        self.assertEqual([c[0] for c in calls], [0, 1, 0, 0, 1, 0, 0, 1, 0, 1, 0, 1])
        first = calls[1][1]
        self.assertEqual(len(first), 10)
        self.assertAlmostEqual(first[0], -.025)
        self.assertAlmostEqual(first[1], -.005)
        self.assertEqual(first[-1], -1)

    def test_reflection_reverses_arc_direction(self):
        original = self.draw(semicircle())
        mirrored = self.draw(semicircle(), lambda u, v: (-u/1000, v/1000, 0))
        self.assertEqual(original[0][1][-1], 1)
        self.assertEqual(mirrored[0][1][-1], -1)

    def test_direct_database_mode_prevents_inference_and_is_restored(self):
        for fail in (False, True):
            sk = SimpleNamespace(AddToDB=False)
            observed = []
            def create_arc(*args):
                observed.append(sk.AddToDB)
                if fail:
                    raise RuntimeError("COM failed")
                return SimpleNamespace(GetType=lambda: 1)
            sk.CreateArc = create_arc
            sk.CreateLine = lambda *a: SimpleNamespace(GetType=lambda: 0)
            with patch.object(api,"cast",side_effect=lambda o,_:o):
                if fail:
                    with self.assertRaisesRegex(RuntimeError,"COM failed"):
                        api._draw_path(sk,semicircle())
                else:
                    api._draw_path(sk,semicircle())
            self.assertEqual(observed,[True])
            self.assertFalse(sk.AddToDB)

    def test_missing_entity_wrong_entity_and_degenerate_mapping_fail(self):
        for result in (None, SimpleNamespace(GetType=lambda: 0)):
            sk = SimpleNamespace(AddToDB=False, CreateArc=lambda *a: result)
            with patch.object(api, "cast", side_effect=lambda o, _: o), self.assertRaises(RuntimeError):
                api._draw_path(sk, semicircle())
        with self.assertRaisesRegex(RuntimeError, "變換"):
            self.draw(semicircle(), lambda u, v: (0, v/1000, u/1000))

    def test_mapped_face_uses_transform_and_refuses_missing_transform(self):
        info = {"kind": "right", "point": [20, 0, 0]}
        xform = [0, 0, 1, -1, 0, 0, 0, 1, 0, 0, 0, -.02]
        calls = []
        sk = SimpleNamespace(AddToDB=False, CreateArc=lambda *a: (calls.append(a) or SimpleNamespace(GetType=lambda: 1)),
                             CreateLine=lambda *a: SimpleNamespace(GetType=lambda: 0))
        with patch.object(api, "cast", side_effect=lambda o, _: o):
            api._draw_profile_mapped(sk, semicircle(), xform, info)
            self.assertEqual(calls[0][-1], -1)
            with self.assertRaisesRegex(RuntimeError, "變換"):
                api._draw_profile_mapped(sk, semicircle(), None, info)


class CurveVerificationTests(unittest.TestCase):
    def validate(self, cylinders=(), *, toruses=(), **extra):
        plan = compiler.compile_plan(schema.validate_instruction(instruction()))
        plan.update(extra)
        scan = {"available": True, "complete": True, "bodies": 1, "sliver_faces": 0,
                "cylinders": list(cylinders), "cylindrical": len(cylinders), "conical": 0,
                "toruses": list(toruses)}
        with patch.object(validator, "scan_surfaces", return_value=scan), \
             patch.object(api, "read_part_box_m", return_value=((.01, .02, .005), None)):
            return validator.validate_model(None, {}, plan, tree=["F1"])

    @staticmethod
    def cylinder(**fields):
        return {"radius_mm": 10, "axis": [0, 0, 1], "origin_mm": [0, 0, 0],
                "faces": 1, "face_areas_mm2": [100], **fields}

    def test_faceted_profile_fails_even_without_tiny_faces(self):
        result = self.validate()
        self.assertFalse(result["ok"])
        self.assertIn("ANALYTIC_CURVE_MISSING", [f["code"] for f in result["findings"]])

    def test_correct_cylinder_axis_and_radius_pass(self):
        result = self.validate([self.cylinder()])
        self.assertTrue(result["ok"])
        self.assertTrue(result["verified"])

    def test_wrong_radius_axis_or_position_fails(self):
        for fields in ({"radius_mm": 9.9}, {"axis": [1, 0, 0]}, {"origin_mm": [1, 0, 0]}):
            with self.subTest(fields=fields):
                self.assertFalse(self.validate([self.cylinder(**fields)])["ok"])

    def test_unsupported_curve_cannot_be_accepted(self):
        result = self.validate([self.cylinder()], unverified_curve_features=["F2"])
        self.assertFalse(result["verified"])
        self.assertEqual(delivery.assess_delivery(result), "needs_review")

    def test_toroidal_arcs_require_distinct_faces_with_both_radii(self):
        actual = dict(center_mm=[0, 0, 0], axis=(0, 0, 1), major_radius_mm=11, minor_radius_mm=2.32)
        expected = [dict(actual, feature=fid, index=0, surface="torus", axis=[0, 0, -1])
                    for fid in ("F1", "RACE")]
        self.assertTrue(self.validate(toruses=[actual, actual.copy()], expected_curves=expected)["ok"])
        for candidates in ([actual], [actual, dict(actual, minor_radius_mm=2.30)]):
            result = self.validate(toruses=candidates, expected_curves=expected)
            self.assertFalse(result["ok"])
            self.assertIn("ANALYTIC_TORUS_MISSING", [row["code"] for row in result["findings"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
