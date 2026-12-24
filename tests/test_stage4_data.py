# -*- coding: utf-8 -*-
"""阶段 4 数据层测试：三份 GB 表一致 + 关键数值抽查。
运行: python tests/test_stage4_data.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core import gb_data as core_gb            # noqa: E402
from core import gb_tables as core_tb         # noqa: E402
from validation import gb_data as val_gb      # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


# ---------- 1. GB/T 5277 关键行 ----------
expect = {
    "M2": (2.2, 2.4, 2.6),
    "M2.5": (2.7, 2.9, 3.1),
    "M6": (6.4, 6.6, 7.0),
    "M8": (8.4, 9.0, 10.0),
    "M18": (19.0, 20.0, 21.0),
    "M22": (23.0, 24.0, 26.0),
}
for spec, row in expect.items():
    ok(val_gb.GB5277_CLEARANCE[spec] == row, f"{spec} 三档 {row}")

ok(core_gb.clearance_diameter("M2", "fine") == 2.2, "core.gb_data M2 精装配 = 2.2")
ok(core_gb.clearance_diameter("M8", "medium") == 9.0, "core.gb_data M8 中等装配 = 9.0")
ok(core_tb.clearance_diameter("m8", "fine")[0] == 8.4, "core.gb_tables M8 精装配 = 8.4")

# ---------- 2. 三份表一致 ----------
def norm(d):
    return {k: tuple(v) for k, v in dict(d).items()}


ok(norm(core_gb.CLEARANCE_HOLE) == norm(val_gb.GB5277_CLEARANCE),
   "core.gb_data 与 validation.gb_data 一致")
ok(norm(core_tb.GB_T_5277_CLEARANCE_HOLE) == norm(val_gb.GB5277_CLEARANCE),
   "core.gb_tables 与 validation.gb_data 一致")
ok(tuple(core_gb.RECOMMENDED_RADII) == tuple(val_gb.GB6403_4_RADII)
   == tuple(core_tb.GB_T_6403_4_RADII), "三份圆角系列一致（0.1~8.0）")

# ---------- 3. GB/T 1800.2 表 1 抽查 ----------
ok(val_gb.it_value_um(10, 7) == 15, "Ø10 IT7 = 15 μm")
ok(val_gb.it_value_um(25, 7) == 21, "Ø25 IT7 = 21 μm")
ok(val_gb.it_value_um(50, 6) == 16, "Ø50 IT6 = 16 μm")
ok(val_gb.limit_deviations_um(10, "H7") == (0.0, 15.0), "Ø10 H7 = 0/+15 μm")
ok(val_gb.limit_deviations_um(10, "h6") == (-9.0, 0.0), "Ø10 h6 = −9/0 μm")
ok(val_gb.limit_deviations_um(25, "JS7") == (-10.5, 10.5), "Ø25 JS7 = ±10.5 μm")
ok(val_gb.size_segment(10) == (6, 10), "Ø10 属于 >6~10 段")
ok(val_gb.size_segment(10.0001) == (10, 18), "Ø10.0001 属于 >10~18 段")

print(f"\n阶段 4 数据测试全部通过：{PASS} 项 ✅")
