# -*- coding: utf-8 -*-
"""gb_data 单元测试（国标对照表）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core import gb_data


class TestGbData(unittest.TestCase):
    def test_m6_medium(self):
        self.assertEqual(gb_data.clearance_diameter("M6", "medium"), 6.6)

    def test_m6_fits(self):
        self.assertEqual(gb_data.clearance_diameter("M6", "fine"), 6.4)
        self.assertEqual(gb_data.clearance_diameter("M6", "coarse"), 7.0)

    def test_unknown_spec(self):
        with self.assertRaises(KeyError):
            gb_data.clearance_diameter("M999")
        with self.assertRaises(KeyError):
            gb_data.clearance_diameter("M6", "hyper")

    def test_recommended_radius(self):
        self.assertTrue(gb_data.is_recommended_radius(5))
        self.assertTrue(gb_data.is_recommended_radius(1.6))
        self.assertTrue(gb_data.is_recommended_radius(0.5))   # 表 1 系列含 0.5
        self.assertFalse(gb_data.is_recommended_radius(7))
        self.assertFalse(gb_data.is_recommended_radius(10))   # 原表系列止于 8.0

    def test_clearance_hole_m8(self):
        # GB/T 5277-1985：M8 精/中/粗 = 8.4 / 9.0 / 10.0
        self.assertEqual(gb_data.clearance_diameter("M8", "fine"), 8.4)
        self.assertEqual(gb_data.clearance_diameter("M8", "medium"), 9.0)
        self.assertEqual(gb_data.clearance_diameter("M8", "coarse"), 10.0)


if __name__ == "__main__":
    unittest.main()
