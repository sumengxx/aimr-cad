# -*- coding: utf-8 -*-
"""Offline unit tests for Step 1 shared primitives consolidated from Challenges 01–05."""

from __future__ import annotations

import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from assembly.fast_face_selector import (
    IDENTITY_TRANSFORM,
    compose_transform,
    invert_transform,
    match_cylinder_spec,
    match_plane_spec,
    match_sphere_spec,
    point_near_bbox_mm,
    rodrigues_transform,
    transform_point,
)
from core.l2_parametric_check import verify_readonly_roundtrip
from core.sketch_primitives import (
    draw_arc_slot,
    draw_equation_curve,
    draw_rounded_rect,
    sketch_orientation_sign,
)
from drawing.a3_helpers import resolve_localized_view_name


class _FakeSketchManager:
    def __init__(self):
        self.lines = []
        self.arcs = []
        self.eqs = []

    def CreateLine(self, x1, y1, z1, x2, y2, z2):
        self.lines.append(((x1, y1, z1), (x2, y2, z2)))
        return object()

    def CreateArc(self, xc, yc, zc, xs, ys, zs, xe, ye, ze, direction):
        self.arcs.append(((xc, yc, zc), (xs, ys, zs), (xe, ye, ze), direction))
        return object()

    def CreateEquationSpline2(self, *args):
        self.eqs.append(args)
        return object()


class SketchPrimitivesTests(unittest.TestCase):
    def test_orientation_sign_detects_flipped_top_plane(self):
        self.assertEqual(sketch_orientation_sign(lambda u, v: (u * 0.001, v * 0.001, 0.0)), 1)
        # Top plane mapping (x, z) -> (x, -z) has negative 2D Jacobian determinant
        self.assertEqual(sketch_orientation_sign(lambda u, v: (u * 0.001, -v * 0.001, 0.0)), -1)
        with self.assertRaises(ValueError):
            sketch_orientation_sign(lambda u, v: (u, 0.0, 0.0))

    def test_rounded_rect_respects_plane_orientation(self):
        sm_pos = _FakeSketchManager()
        segs = draw_rounded_rect(sm_pos, lambda u, v: (u, v, 0.0), 20.0, 10.0, 3.0)
        self.assertEqual(len(segs), 8)
        self.assertEqual(len(sm_pos.lines), 4)
        self.assertEqual([a[3] for a in sm_pos.arcs], [1, 1, 1, 1])

        sm_neg = _FakeSketchManager()
        draw_rounded_rect(sm_neg, lambda u, v: (u, -v, 0.0), 20.0, 10.0, 3.0)
        self.assertEqual([a[3] for a in sm_neg.arcs], [-1, -1, -1, -1])

        with self.assertRaises(ValueError):
            draw_rounded_rect(sm_pos, lambda u, v: (u, v, 0.0), 10.0, 5.0, 5.0)

    def test_arc_slot_and_equation_curve(self):
        sm = _FakeSketchManager()
        segs = draw_arc_slot(sm, lambda u, v: (u, -v, 0.0), r_pitch=33.0, width=10.0, deg_start=-70.0, deg_end=70.0)
        self.assertEqual(len(segs), 4)
        self.assertEqual([a[3] for a in sm.arcs], [-1, -1, -1, -1])
        with self.assertRaises(ValueError):
            draw_arc_slot(sm, lambda u, v: (u, v, 0.0), r_pitch=10.0, width=25.0, deg_start=0.0, deg_end=90.0)

        seg = draw_equation_curve(sm, "30*cos(t)", "30*sin(t)", 0.0, math.pi / 4)
        self.assertIsNotNone(seg)
        self.assertEqual(len(sm.eqs), 1)
        with self.assertRaises(ValueError):
            draw_equation_curve(sm, "t", "t", 1.0, 0.5)


class L2ParametricCheckTests(unittest.TestCase):
    def test_roundtrip_passes_and_preserves_sha(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "part.SLDPRT"
            p.write_bytes(b"solidworks-binary-placeholder")
            cur = {"val": 15.0}

            def read_state():
                v = 1000.0 + cur["val"] * 10.0
                return {"angle": cur["val"], "volume_mm3": v, "bodies": 1, "healthy": True}

            def apply_val(x):
                cur["val"] = x

            res = verify_readonly_roundtrip(
                p, read_state, apply_val,
                initial=15.0, modified=12.0,
                validate_change_fn=lambda a, b: abs(b["angle"] - 12.0) < 1e-6 and b["volume_mm3"] < a["volume_mm3"],
            )
            self.assertTrue(res["passed"])
            self.assertAlmostEqual(res["delta_vol_mm3"], -30.0)
            self.assertEqual(res["restore_vol_error_mm3"], 0.0)

    def test_roundtrip_rejects_disk_mutation_or_unhealthy_tree(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "part.SLDPRT"
            p.write_bytes(b"original-bytes")
            cur = {"val": 9}

            def read_state():
                return {"count": cur["val"], "volume_mm3": 5000.0 - cur["val"] * 100.0, "bodies": 1, "healthy": True}

            def mutating_apply(x):
                cur["val"] = x
                p.write_bytes(b"mutated-bytes")

            with self.assertRaisesRegex(RuntimeError, "altered file on disk"):
                verify_readonly_roundtrip(
                    p, read_state, mutating_apply,
                    initial=9, modified=7,
                    validate_change_fn=lambda a, b: b["count"] == 7,
                )

            p.write_bytes(b"original-bytes")
            with self.assertRaisesRegex(RuntimeError, "unhealthy"):
                verify_readonly_roundtrip(
                    p, lambda: {"volume_mm3": 100.0, "bodies": 1, "healthy": False}, lambda x: None,
                    initial=1, modified=2, validate_change_fn=lambda a, b: True,
                )


class FastFaceSelectorAndTransformsTests(unittest.TestCase):
    def test_transform_invert_and_rodrigues(self):
        origin = (0.0182, 0.1119, 0.0)
        rot90 = rodrigues_transform(origin, (0.0, 0.0, 1.0), 90.0)
        # Origin stays fixed under rotation about itself
        moved_origin = transform_point(origin, rot90)
        self.assertLess(math.dist(moved_origin, origin), 1e-12)
        # Point offset +1 along X rotates to +1 along Y
        moved_x = transform_point((origin[0] + 1.0, origin[1], 0.0), rot90)
        self.assertLess(math.dist(moved_x, (origin[0], origin[1] + 1.0, 0.0)), 1e-12)
        # T * inv(T) == I
        inv = invert_transform(rot90)
        ident = compose_transform(rot90, inv)
        self.assertLess(max(abs(a - b) for a, b in zip(ident, IDENTITY_TRANSFORM)), 1e-12)

    def test_bbox_culling_and_surface_matchers(self):
        bbox = [10.0, 20.0, 30.0, 50.0, 60.0, 70.0]
        self.assertTrue(point_near_bbox_mm((11.0, 21.0, 31.0), bbox, pad_mm=2.0))
        self.assertFalse(point_near_bbox_mm((0.0, 21.0, 31.0), bbox, pad_mm=2.0))

        self.assertTrue(match_cylinder_spec((33.0, 0.0, 120.0), (0.0, 0.0, 1.0), 7.55,
                                            origin_mm=(33.0, 0.0, 94.0), axis=(0.0, 0.0, -1.0), expected_radius_mm=7.55))
        self.assertFalse(match_cylinder_spec((33.0, 0.0, 120.0), (0.0, 0.0, 1.0), 7.55,
                                             origin_mm=(30.0, 0.0, 94.0), axis=(0.0, 0.0, 1.0), expected_radius_mm=7.55))

        swash_n = (0.0, -math.sin(math.radians(15.0)), math.cos(math.radians(15.0)))
        self.assertTrue(match_plane_spec((10.0, 33.0, 64.0 + 33.0 * math.tan(math.radians(15.0))),
                                         swash_n, origin_mm=(0.0, 0.0, 64.0), axis=swash_n))
        self.assertFalse(match_plane_spec((0.0, 0.0, 65.0), swash_n, origin_mm=(0.0, 0.0, 64.0), axis=swash_n))

        self.assertTrue(match_sphere_spec((33.0, 0.0, 72.28), 4.90, origin_mm=(33.0, 0.0, 72.28), expected_radius_mm=4.90))
        self.assertFalse(match_sphere_spec((33.0, 0.0, 72.28), 5.00, origin_mm=(33.0, 0.0, 72.28), expected_radius_mm=4.90))


class A3DrawingHelpersTests(unittest.TestCase):
    def test_resolve_localized_views(self):
        zh = ("*前视", "*后视", "*右视", "*等轴测")
        self.assertEqual(resolve_localized_view_name(zh, "*Front"), "*前视")
        self.assertEqual(resolve_localized_view_name(zh, "*Isometric"), "*等轴测")
        en = ("*Front", "*Right", "*Isometric")
        self.assertEqual(resolve_localized_view_name(en, "*Right"), "*Right")
        with self.assertRaises(RuntimeError):
            resolve_localized_view_name(zh, "*Top")


class AssemblySubassemblyPreloadTests(unittest.TestCase):
    def test_session_add_component_uses_doc_type_2_for_sldasm(self):
        # Verify the doc_type selection logic in src/assembly/session.py statically via source inspection
        src = (ROOT / "src/assembly/session.py").read_text(encoding="utf-8")
        self.assertIn('doc_type = 2 if p.lower().endswith(".sldasm") else 1', src)
        self.assertIn('open_opts = 67 if doc_type == 2 else 1', src)


if __name__ == "__main__":
    unittest.main()
