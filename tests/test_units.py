# -*- coding: utf-8 -*-
"""units / gb_tables 单元测试（纯逻辑，不碰 COM）。直接运行: python tests/test_units.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import gb_tables, units  # noqa: E402


def test_units():
    assert units.mm_to_m(100) == 0.1
    assert units.m_to_mm(0.08) == 80.0
    # GetPartBox 返回**米**（不是文档单位）；dims_m_from_box 只做绝对差
    box = (0.0, 0.0, 0.0, 0.12, 0.06, 0.008)
    assert units.dims_m_from_box(box) == (0.12, 0.06, 0.008)
    print("✅ units 全部通过")


def test_gb_tables():
    dia, note = gb_tables.clearance_diameter("M6", "medium")
    assert dia == 6.6 and "GB/T 5277" in note
    dia2, _ = gb_tables.clearance_diameter("m8", "fine")
    assert dia2 == 8.4
    assert gb_tables.clearance_diameter("M99", "medium")[0] is None
    assert gb_tables.nearest_standard_radius(4.7) == (5.0, False)
    assert gb_tables.nearest_standard_radius(5.0) == (5.0, True)
    print("✅ gb_tables 全部通过")


if __name__ == "__main__":
    test_units()
    test_gb_tables()
    print("units/gb_tables 测试全部通过 ✅")
