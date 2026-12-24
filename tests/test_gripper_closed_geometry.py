# -*- coding: utf-8 -*-
"""Offline regression for the closed P1/P2/P3 profiles."""
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

from shapely.geometry import Polygon  # noqa: E402

import gripper_closed_geometry as g  # noqa: E402


def poly(path):
    return Polygon(g.sample_path(path))


class GripperClosedGeometryTest(unittest.TestCase):
    def test_p1_outer(self):
        p = poly(g.p1_outer_path())
        self.assertTrue(p.is_valid)
        self.assertAlmostEqual(p.bounds[0], 0.0, places=3)
        self.assertAlmostEqual(p.bounds[2], 105.0, places=3)
        self.assertAlmostEqual(p.bounds[1], -71.5, places=2)
        self.assertAlmostEqual(p.bounds[3], 71.5, places=2)
        self.assertAlmostEqual(p.area, 12506.58, delta=1.0)
        # six R9 outer corners produce 2*pi*R per full round; area is a
        # hexagon-like outline, not a rectangle.
        self.assertLess(p.area, 105.0 * 143.0)

    def test_p1_window(self):
        p = poly(g.p1_window_path())
        self.assertTrue(p.is_valid)
        self.assertAlmostEqual(p.bounds[0], 30.85, places=2)
        self.assertAlmostEqual(p.bounds[2], 85.0, places=2)
        self.assertAlmostEqual(p.bounds[1], -58.72, places=1)
        self.assertAlmostEqual(p.bounds[3], 58.72, places=1)
        self.assertAlmostEqual(p.area, 5612.31, delta=1.0)

    def test_p2_plan(self):
        p = poly(g.p2_plan_path())
        self.assertTrue(p.is_valid)
        self.assertAlmostEqual(p.bounds[0], -8.0, places=3)
        self.assertAlmostEqual(p.bounds[1], -8.0, places=3)
        self.assertAlmostEqual(p.bounds[2], 63.607, places=2)
        self.assertAlmostEqual(p.bounds[3], 62.237, places=2)
        self.assertAlmostEqual(p.area, 1680.54, delta=1.0)

    def test_p3_profile(self):
        p = poly(g.p3_profile_path())
        self.assertTrue(p.is_valid)
        self.assertAlmostEqual(p.bounds[0], -18.688, places=2)
        self.assertAlmostEqual(p.bounds[1], 0.0, places=3)
        self.assertAlmostEqual(p.bounds[2], 120.0, places=3)
        self.assertAlmostEqual(p.bounds[3], 59.862, places=2)
        self.assertAlmostEqual(p.area, 4358.17, delta=1.0)
        # R43 centre and bottom intersections
        self.assertAlmostEqual(g.P3_R43_C[0], 70.0)
        self.assertAlmostEqual(g.P3_R43_C[1], -30.0)
        half = math.sqrt(g.P3_R43 ** 2 - 30.0 ** 2)
        self.assertAlmostEqual(70.0 - half, 39.195, places=2)

    def test_derived_points(self):
        g.p1_window_path()
        g.p2_plan_path()
        g.p3_profile_path()
        self.assertAlmostEqual(g.DERIVED['p1_window_apex'][0], 71.078, places=2)
        self.assertAlmostEqual(g.DERIVED['p1_window_apex'][1], 58.721, places=2)
        self.assertAlmostEqual(g.DERIVED['p2_inner_corner'][0], 29.228, places=2)
        self.assertAlmostEqual(g.DERIVED['p3_fillet_centre'][0], 0.351, places=2)
        self.assertAlmostEqual(g.DERIVED['p3_tip_intersection'][0], 117.949, places=2)


if __name__ == '__main__':
    unittest.main()
