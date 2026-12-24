# -*- coding: utf-8 -*-
"""Generate & freeze Round-2 High-Difficulty Industrial GB Engineering Drawing Blind Fixtures.

5 brand-new factory-realistic multi-view + section-view CAD drawings:
  1. R2D1_CounterborePlate  — 4x M8 counterbore (Ø15x9 + Ø9 thru) + 2x Ø8x12 blind dowel holes
  2. R2D2_KeywaySteppedShaft — 3-step horizontal X-axis shaft (Ø30/Ø46/Ø34) + 38x8x4 flat keyway
  3. R2D3_RibbedUBracket    — U-bracket (110x64x58) + coaxial X-axis Ø22 pin bore + 2x Z-axis Ø10 holes
  4. R2D4_SectionedHousing  — Full-section hydraulic valve block + 2-step blind bore (Ø44x18/Ø24x36) + side X-axis Ø14 oil port + 4x Ø8 thru holes
  5. R2D5_ConflictDims      — Negative guardrail drawing with explicit view-chain height contradiction (56 vs 12+40=52)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "tests" / "fixtures" / "drawing_blind_r2_20261213"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "workbench_drawing_r2_20261213.json"

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

DIM_COLOR = "#0b5cab"
CENTER_COLOR = "#c0392b"
OBJ_COLOR = "#111827"
FILL_LIGHT = "#f8fafc"
FILL_HATCH = "#e2e8f0"


def _dim_h(ax, x0, x1, y_obj, y_dim, label, text_offset=3.0, fontsize=10.5):
    ax.plot([x0, x0], [y_obj, y_dim + (2 if y_dim > y_obj else -2)], color=DIM_COLOR, lw=0.9)
    ax.plot([x1, x1], [y_obj, y_dim + (2 if y_dim > y_obj else -2)], color=DIM_COLOR, lw=0.9)
    ax.annotate("", xy=(x1, y_dim), xytext=(x0, y_dim),
                arrowprops=dict(arrowstyle="<->", color=DIM_COLOR, lw=1.1, shrinkA=0, shrinkB=0))
    ax.text((x0 + x1) * 0.5, y_dim + text_offset, label, color=DIM_COLOR,
            ha="center", va="bottom" if text_offset >= 0 else "top", fontsize=fontsize, fontweight="bold",
            bbox=dict(facecolor="white", edgecolor="none", pad=1.0))


def _dim_v(ax, y0, y1, x_obj, x_dim, label, text_offset=3.0, fontsize=10.5):
    ax.plot([x_obj, x_dim + (2 if x_dim > x_obj else -2)], [y0, y0], color=DIM_COLOR, lw=0.9)
    ax.plot([x_obj, x_dim + (2 if x_dim > x_obj else -2)], [y1, y1], color=DIM_COLOR, lw=0.9)
    ax.annotate("", xy=(x_dim, y1), xytext=(x_dim, y0),
                arrowprops=dict(arrowstyle="<->", color=DIM_COLOR, lw=1.1, shrinkA=0, shrinkB=0))
    ax.text(x_dim + text_offset, (y0 + y1) * 0.5, label, color=DIM_COLOR,
            ha="left" if text_offset >= 0 else "right", va="center", fontsize=fontsize, fontweight="bold",
            bbox=dict(facecolor="white", edgecolor="none", pad=1.0))


def _new_sheet(title_zh: str, code: str, note: str):
    fig = plt.figure(figsize=(16, 10), dpi=120, facecolor="white")
    border = fig.add_axes([0.025, 0.03, 0.95, 0.94])
    border.set_xlim(0, 100)
    border.set_ylim(0, 100)
    border.axis("off")
    border.add_patch(patches.Rectangle((0.5, 0.5), 99, 99, fill=False, edgecolor="#1f2937", lw=1.8))
    border.text(2.0, 96.5, f"机械零件工程图 · {code} · {title_zh}", fontsize=14, fontweight="bold", color="#0f172a", va="center")
    border.text(98.0, 96.5, "单位: mm  |  第一角投影 (GB/T 4458.1)  |  无未注圆角/倒角", fontsize=10.5, color="#334155", ha="right", va="center")
    border.plot([0.5, 99.5], [93.5, 93.5], color="#94a3b8", lw=1.0)
    border.plot([0.5, 99.5], [10.8, 10.8], color="#94a3b8", lw=1.0)
    border.text(2.0, 5.6, f"技术要求：{note}", fontsize=9.6, color="#1e293b", va="center", linespacing=1.45)
    return fig


def _render_r2d1(path: Path):
    """R2D1_CounterborePlate: 140x90x20 plate, 4x CBORE (Ø15x9 + Ø9 thru), 2x Ø8x12 blind dowel holes."""
    fig = _new_sheet(
        "阶梯沉头孔与盲定位销孔工装底板", "R2D1_CounterborePlate",
        "世界原点 O(0,0,0) 在左下角底面 Z=0，顶面 Z=20；四角 4×沉头孔从顶面 Z=20 加工（沉孔 Ø15 深 9 + 通孔 Ø9 贯通）；中部 2×Ø8 盲销孔从顶面 Z=20 向下深 12（留底 8）。",
    )
    # Left: Top View (XY)
    ax1 = fig.add_axes([0.05, 0.16, 0.48, 0.72])
    ax1.set_aspect("equal")
    ax1.set_xlim(-22, 168)
    ax1.set_ylim(-24, 118)
    ax1.axis("off")
    ax1.set_title("俯视图 (XY 平面 · 顶面 Z=20)", fontsize=12, fontweight="bold", pad=6)

    ax1.add_patch(patches.Rectangle((0, 0), 140, 90, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax1.annotate("", xy=(22, 0), xytext=(0, 0), arrowprops=dict(arrowstyle="->", color="#dc2626", lw=1.6))
    ax1.annotate("", xy=(0, 22), xytext=(0, 0), arrowprops=dict(arrowstyle="->", color="#16a34a", lw=1.6))
    ax1.text(23, -5, "+X", color="#dc2626", fontsize=10, fontweight="bold")
    ax1.text(-9, 22, "+Y", color="#16a34a", fontsize=10, fontweight="bold")
    ax1.text(-2, -6, "O(0,0)", fontsize=9.5, fontweight="bold", ha="right")

    cb_pts = [(20, 20), (120, 20), (20, 70), (120, 70)]
    for cx, cy in cb_pts:
        ax1.add_patch(patches.Circle((cx, cy), 7.5, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=1.6))
        ax1.add_patch(patches.Circle((cx, cy), 4.5, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
        ax1.plot([cx - 10, cx + 10], [cy, cy], color=CENTER_COLOR, ls="-.", lw=0.8)
        ax1.plot([cx, cx], [cy - 10, cy + 10], color=CENTER_COLOR, ls="-.", lw=0.8)
        dy = 11 if cy > 45 else -13
        ax1.text(cx, cy + dy, f"({cx},{cy})", fontsize=9.5, fontweight="bold", ha="center",
                 bbox=dict(facecolor="#fef9c3", edgecolor="#ca8a04", lw=0.6, pad=1.2))

    # Section cut lines A-A (Y=20) & B-B (Y=45)
    ax1.plot([-10, 150], [20, 20], color="#7c3aed", ls="--", lw=1.2)
    ax1.text(-13, 20, "A", color="#7c3aed", fontsize=11, fontweight="bold", va="center")
    ax1.text(152, 20, "A", color="#7c3aed", fontsize=11, fontweight="bold", va="center")

    dowel_pts = [(45, 45), (95, 45)]
    for cx, cy in dowel_pts:
        ax1.add_patch(patches.Circle((cx, cy), 4.0, facecolor="#dbeafe", edgecolor=OBJ_COLOR, lw=1.8))
        ax1.plot([cx - 7, cx + 7], [cy, cy], color=CENTER_COLOR, ls="-.", lw=0.8)
        ax1.plot([cx, cx], [cy - 7, cy + 7], color=CENTER_COLOR, ls="-.", lw=0.8)
        ax1.text(cx, cy + 8, f"({cx},{cy})", fontsize=9.5, fontweight="bold", ha="center",
                 bbox=dict(facecolor="#dbeafe", edgecolor="#2563eb", lw=0.6, pad=1.2))

    ax1.plot([-10, 150], [45, 45], color="#059669", ls="--", lw=1.2)
    ax1.text(-13, 45, "B", color="#059669", fontsize=11, fontweight="bold", va="center")
    ax1.text(152, 45, "B", color="#059669", fontsize=11, fontweight="bold", va="center")

    ax1.annotate("4×沉头孔：Ø9 通孔\n沉孔 Ø15 × 深 9 (从顶面 Z=20)",
                 xy=(120, 70), xytext=(55, 96), fontsize=9.8, fontweight="bold", color=DIM_COLOR,
                 arrowprops=dict(arrowstyle="->", color=DIM_COLOR, lw=1.2),
                 bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.8, pad=2.0))
    ax1.annotate("2×Ø8 盲销孔 深 12\n(从顶面 Z=20，平底)",
                 xy=(95, 45), xytext=(52, -19), fontsize=9.8, fontweight="bold", color="#047857",
                 arrowprops=dict(arrowstyle="->", color="#047857", lw=1.2),
                 bbox=dict(facecolor="white", edgecolor="#047857", lw=0.8, pad=2.0))

    _dim_h(ax1, 0, 140, 90, 108, "140", text_offset=2.0)
    _dim_v(ax1, 0, 90, 140, 156, "90", text_offset=2.0)

    # Top-Right: Section A-A (XZ at Y=20) exposing counterbores at X=20, 120
    ax2 = fig.add_axes([0.56, 0.52, 0.39, 0.34])
    ax2.set_aspect("equal")
    ax2.set_xlim(-18, 168)
    ax2.set_ylim(-14, 38)
    ax2.axis("off")
    ax2.set_title("A-A 剖视图 (Y=20 · 示沉头孔 Ø15×9 + Ø9 通孔)", fontsize=11.5, fontweight="bold", pad=4)

    # 3 solid hatched zones along X: [0..12.5/15.5], [24.5/27.5..112.5/115.5], [124.5/127.5..140]
    poly_l = [(0, 0), (15.5, 0), (15.5, 11), (12.5, 11), (12.5, 20), (0, 20)]
    poly_m = [(24.5, 0), (115.5, 0), (115.5, 11), (112.5, 11), (112.5, 20), (27.5, 20), (27.5, 11), (24.5, 11)]
    poly_r = [(124.5, 0), (140, 0), (140, 20), (127.5, 20), (127.5, 11), (124.5, 11)]
    for poly in (poly_l, poly_m, poly_r):
        ax2.add_patch(patches.Polygon(poly, closed=True, facecolor=FILL_HATCH, edgecolor=OBJ_COLOR, lw=1.9, hatch="///"))
    for cx in (20, 120):
        ax2.plot([cx, cx], [-5, 25], color=CENTER_COLOR, ls="-.", lw=0.9)
    _dim_v(ax2, 0, 20, 140, 152, "厚 20", text_offset=2.5)
    _dim_v(ax2, 11, 20, 12.5, -10, "沉深 9", text_offset=-2.5)
    _dim_h(ax2, 12.5, 27.5, 20, 28, "Ø15", text_offset=2.0)
    _dim_h(ax2, 15.5, 24.5, 0, -9, "Ø9", text_offset=-6.5)

    # Bottom-Right: Section B-B (XZ at Y=45) exposing 2x Ø8x12 blind dowel holes
    ax3 = fig.add_axes([0.56, 0.16, 0.39, 0.32])
    ax3.set_aspect("equal")
    ax3.set_xlim(-18, 168)
    ax3.set_ylim(-14, 38)
    ax3.axis("off")
    ax3.set_title("B-B 剖视图 (Y=45 · 示 2×Ø8 盲销孔 深 12 / 留底 8)", fontsize=11.5, fontweight="bold", pad=4)

    poly_b = [
        (0, 0), (140, 0), (140, 20), (99, 20), (99, 8), (91, 8), (91, 20),
        (49, 20), (49, 8), (41, 8), (41, 20), (0, 20),
    ]
    ax3.add_patch(patches.Polygon(poly_b, closed=True, facecolor=FILL_HATCH, edgecolor=OBJ_COLOR, lw=1.9, hatch="///"))
    for cx in (45, 95):
        ax3.plot([cx, cx], [-4, 25], color=CENTER_COLOR, ls="-.", lw=0.9)
    _dim_v(ax3, 8, 20, 41, 24, "深 12", text_offset=-2.5)
    _dim_v(ax3, 0, 8, 95, 118, "留底 8", text_offset=2.5)
    _dim_h(ax3, 41, 49, 20, 28, "Ø8", text_offset=2.0)
    _dim_h(ax3, 45, 95, 0, -9, "中心距 50", text_offset=-6.5)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def _render_r2d2(path: Path):
    """R2D2_KeywaySteppedShaft: Horizontal X-axis 3-step shaft (Ø30x50 + Ø46x30 + Ø34x50) + flat keyway 38x8x4."""
    fig = _new_sheet(
        "带矩形平键槽的三段阶梯传动轴", "R2D2_KeywaySteppedShaft",
        "回转主轴为全局 X 轴 (Y=0, Z=0)，左端面 X=0，右端面 X=130；三段外圆 Ø30(X:0~50)、Ø46(X:50~80)、Ø34(X:80~130) 合并为单实体；\n左轴段顶部 (+Z) 铣矩形平键槽：X=6~44 (长 38)，宽 8 (Y:-4~+4)，由顶面 Z=15 向下深 4 (槽底 Z=+11)。",
    )
    # Top-Left: Front View (X-Z)
    ax1 = fig.add_axes([0.05, 0.48, 0.56, 0.37])
    ax1.set_aspect("equal")
    ax1.set_xlim(-18, 154)
    ax1.set_ylim(-40, 46)
    ax1.axis("off")
    ax1.set_title("主视图 (XZ 平面 · 轴线沿 +X，+Z 向上)", fontsize=12, fontweight="bold", pad=4)

    # 3 shaft segments
    ax1.add_patch(patches.Rectangle((0, -15), 50, 30, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax1.add_patch(patches.Rectangle((50, -23), 30, 46, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax1.add_patch(patches.Rectangle((80, -17), 50, 34, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    # Keyway cutout on top of seg 1: X=6..44, Z=11..15
    ax1.add_patch(patches.Rectangle((6, 11), 38, 4, facecolor="white", edgecolor=OBJ_COLOR, lw=1.6))
    ax1.plot([-8, 140], [0, 0], color=CENTER_COLOR, ls="-.", lw=1.0)
    # Section cut B-B at X=25
    ax1.plot([25, 25], [-24, 21], color="#7c3aed", ls="--", lw=1.2)
    ax1.text(21, 18, "B", color="#7c3aed", fontsize=11, fontweight="bold", ha="right")
    ax1.text(21, -22, "B", color="#7c3aed", fontsize=11, fontweight="bold", ha="right")

    ax1.annotate("", xy=(144, 0), xytext=(130, 0), arrowprops=dict(arrowstyle="->", color="#dc2626", lw=1.5))
    ax1.text(145, 2, "+X", color="#dc2626", fontsize=10, fontweight="bold")
    ax1.text(-2, -3, "X=0", fontsize=9.5, fontweight="bold", ha="right")

    _dim_h(ax1, 0, 50, -15, -27, "50", text_offset=-6.5)
    _dim_h(ax1, 50, 80, -23, -27, "30", text_offset=-6.5)
    _dim_h(ax1, 80, 130, -17, -27, "50", text_offset=-6.5)
    _dim_h(ax1, 0, 130, 23, 34, "总长 130", text_offset=2.0)
    _dim_h(ax1, 6, 44, 15, 24, "槽长 38 (X:6~44)", text_offset=1.8, fontsize=9.5)
    _dim_v(ax1, -15, 15, 0, -11, "Ø30", text_offset=-2.5)
    _dim_v(ax1, -23, 23, 65, 65, "Ø46", text_offset=2.5)
    _dim_v(ax1, -17, 17, 130, 140, "Ø34", text_offset=2.5)

    # Bottom-Left: Top View (X-Y)
    ax2 = fig.add_axes([0.05, 0.14, 0.56, 0.33])
    ax2.set_aspect("equal")
    ax2.set_xlim(-18, 152)
    ax2.set_ylim(-34, 34)
    ax2.axis("off")
    ax2.set_title("俯视图 (XY 平面 · 示顶部矩形平键槽 38×8)", fontsize=12, fontweight="bold", pad=4)

    ax2.add_patch(patches.Rectangle((0, -15), 50, 30, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax2.add_patch(patches.Rectangle((50, -23), 30, 46, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax2.add_patch(patches.Rectangle((80, -17), 50, 34, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax2.add_patch(patches.Rectangle((6, -4), 38, 8, facecolor="#dbeafe", edgecolor=OBJ_COLOR, lw=1.9))
    ax2.plot([-8, 140], [0, 0], color=CENTER_COLOR, ls="-.", lw=1.0)
    _dim_h(ax2, 0, 6, -4, -24, "6", text_offset=-6.0)
    _dim_h(ax2, 6, 44, -4, -24, "38", text_offset=-6.0)
    _dim_v(ax2, -4, 4, 44, 52, "宽 8", text_offset=2.0)

    # Right: Section B-B (Y-Z plane at X=25)
    ax3 = fig.add_axes([0.65, 0.22, 0.30, 0.58])
    ax3.set_aspect("equal")
    ax3.set_xlim(-30, 34)
    ax3.set_ylim(-30, 34)
    ax3.axis("off")
    ax3.set_title("B-B 断面图 (YZ 平面 · X=25)", fontsize=12, fontweight="bold", pad=6)

    # Outer Ø30 circle hatched + top rectangular slot cut (Y:-4..4, Z:11..16)
    ax3.add_patch(patches.Circle((0, 0), 15, facecolor=FILL_HATCH, edgecolor=OBJ_COLOR, lw=2.2, hatch="///"))
    ax3.add_patch(patches.Rectangle((-4, 11), 8, 6, facecolor="white", edgecolor="none", lw=0))
    ax3.plot([-4, -4], [11, 14.46], color=OBJ_COLOR, lw=2.0)
    ax3.plot([4, 4], [11, 14.46], color=OBJ_COLOR, lw=2.0)
    ax3.plot([-4, 4], [11, 11], color=OBJ_COLOR, lw=2.0)
    ax3.plot([-22, 22], [0, 0], color=CENTER_COLOR, ls="-.", lw=0.9)
    ax3.plot([0, 0], [-22, 28], color=CENTER_COLOR, ls="-.", lw=0.9)
    ax3.text(23, 1, "+Y", color="#16a34a", fontsize=10, fontweight="bold")
    ax3.text(2, 28, "+Z", color="#2563eb", fontsize=10, fontweight="bold")

    _dim_h(ax3, -4, 4, 15, 20, "槽宽 8", text_offset=1.6)
    _dim_v(ax3, 11, 15, 4, 20, "槽深 4\n(槽底 Z=11)", text_offset=2.0, fontsize=9.5)
    _dim_v(ax3, -15, 11, -15, -24, "26", text_offset=-2.0)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def _render_r2d3(path: Path):
    """R2D3_RibbedUBracket: U-bracket (110x64x58), left/right ears 16 thick, coaxial X-axis Ø22 pin bore @(Y=32,Z=38), 2x Z-axis Ø10 base holes."""
    fig = _new_sheet(
        "双耳同轴水平销孔 U 型支座", "R2D3_RibbedUBracket",
        "原点 O(0,0,0) 在左后下角，外包络 X:0~110, Y:0~64, Z:0~58；底板厚 12 (Z:0~12)，左右立耳各厚 16 (X:0~16 与 X:94~110，内净宽 78，立高 46 至 Z=58)；\n同轴水平销通孔 Ø22 沿 X 轴贯穿两立耳，孔心 Y=32, Z=38；底板 2×Ø10 竖直通孔沿 Z 轴位于 (55,16) 与 (55,48)。",
    )
    # Top-Left: Front View (X-Z)
    ax1 = fig.add_axes([0.05, 0.46, 0.48, 0.39])
    ax1.set_aspect("equal")
    ax1.set_xlim(-22, 134)
    ax1.set_ylim(-14, 76)
    ax1.axis("off")
    ax1.set_title("主视图 (XZ 投影 · +X 向右，+Z 向上)", fontsize=12, fontweight="bold", pad=4)

    poly_u = [(0, 0), (110, 0), (110, 58), (94, 58), (94, 12), (16, 12), (16, 58), (0, 58)]
    ax1.add_patch(patches.Polygon(poly_u, closed=True, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    # Hidden lines for Ø22 horizontal bore at Z=38 (Z=27..49) through both ears
    for x0, x1 in ((0, 16), (94, 110)):
        ax1.plot([x0, x1], [27, 27], color=OBJ_COLOR, ls="--", lw=1.3)
        ax1.plot([x0, x1], [49, 49], color=OBJ_COLOR, ls="--", lw=1.3)
    ax1.plot([-6, 116], [38, 38], color=CENTER_COLOR, ls="-.", lw=1.0)
    # Hidden lines for Z-axis Ø10 base holes at X=55 (X=50..60)
    ax1.plot([50, 50], [0, 12], color=OBJ_COLOR, ls="--", lw=1.2)
    ax1.plot([60, 60], [0, 12], color=OBJ_COLOR, ls="--", lw=1.2)
    ax1.plot([55, 55], [-4, 16], color=CENTER_COLOR, ls="-.", lw=0.9)

    _dim_h(ax1, 0, 110, 58, 68, "110", text_offset=1.8)
    _dim_h(ax1, 0, 16, 58, 61, "16", text_offset=1.2, fontsize=9.5)
    _dim_h(ax1, 16, 94, 12, 20, "内槽宽 78", text_offset=1.5, fontsize=9.5)
    _dim_h(ax1, 94, 110, 58, 61, "16", text_offset=1.2, fontsize=9.5)
    _dim_v(ax1, 0, 58, 0, -14, "总高 58", text_offset=-2.5)
    _dim_v(ax1, 0, 12, 110, 122, "底厚 12", text_offset=2.0)
    _dim_v(ax1, 0, 38, 110, 122, "", text_offset=2.0)
    ax1.text(124, 38, "Z=38", color=DIM_COLOR, fontsize=10, fontweight="bold", va="center")

    # Bottom-Left: Top View (X-Y)
    ax2 = fig.add_axes([0.05, 0.14, 0.48, 0.32])
    ax2.set_aspect("equal")
    ax2.set_xlim(-22, 134)
    ax2.set_ylim(-14, 80)
    ax2.axis("off")
    ax2.set_title("俯视图 (XY 平面 · 底面 Z=0)", fontsize=12, fontweight="bold", pad=4)

    ax2.add_patch(patches.Rectangle((0, 0), 110, 64, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax2.add_patch(patches.Rectangle((0, 0), 16, 64, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=1.8))
    ax2.add_patch(patches.Rectangle((94, 0), 16, 64, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=1.8))
    for cy in (16, 48):
        ax2.add_patch(patches.Circle((55, cy), 5, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
        ax2.plot([47, 63], [cy, cy], color=CENTER_COLOR, ls="-.", lw=0.8)
        ax2.plot([55, 55], [cy - 8, cy + 8], color=CENTER_COLOR, ls="-.", lw=0.8)
        ax2.text(68, cy, f"(55,{cy})", fontsize=9.5, fontweight="bold", va="center",
                 bbox=dict(facecolor="#fef9c3", edgecolor="#ca8a04", lw=0.6, pad=1.0))
    ax2.text(55, 32, "2×Ø10 竖直通孔(沿Z)", color=DIM_COLOR, fontsize=9.5, fontweight="bold", ha="center", va="center",
             bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.7, pad=1.5))
    ax2.text(-2, -6, "O(0,0)", fontsize=9.5, fontweight="bold", ha="right")
    _dim_v(ax2, 0, 64, 110, 122, "宽 64", text_offset=2.0)

    # Right: Side View (Y-Z)
    ax3 = fig.add_axes([0.57, 0.22, 0.37, 0.58])
    ax3.set_aspect("equal")
    ax3.set_xlim(-22, 92)
    ax3.set_ylim(-14, 74)
    ax3.axis("off")
    ax3.set_title("左视图 (YZ 平面 · 示 X 向同轴 Ø22 销孔)", fontsize=12, fontweight="bold", pad=6)

    ax3.add_patch(patches.Rectangle((0, 0), 64, 58, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax3.plot([0, 64], [12, 12], color=OBJ_COLOR, ls="--", lw=1.3)
    ax3.add_patch(patches.Circle((32, 38), 11, facecolor="white", edgecolor=OBJ_COLOR, lw=2.0))
    ax3.plot([16, 48], [38, 38], color=CENTER_COLOR, ls="-.", lw=1.0)
    ax3.plot([32, 32], [22, 54], color=CENTER_COLOR, ls="-.", lw=1.0)
    ax3.annotate("同轴水平通孔 Ø22 (沿X穿透双耳)\n孔心 (Y=32, Z=38)",
                 xy=(40, 44), xytext=(2, 62), fontsize=10, fontweight="bold", color=DIM_COLOR,
                 arrowprops=dict(arrowstyle="->", color=DIM_COLOR, lw=1.2),
                 bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.8, pad=2.0))
    _dim_h(ax3, 0, 64, 0, -9, "宽 64 (Y:0~64)", text_offset=-5.5)
    _dim_h(ax3, 0, 32, 38, 52, "32", text_offset=1.5)
    _dim_v(ax3, 0, 38, 64, 75, "38", text_offset=2.0)
    _dim_v(ax3, 12, 58, 0, -14, "立高 46", text_offset=-2.5)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def _render_r2d4(path: Path):
    """R2D4_SectionedHousing: 100x80x50 hydraulic valve block, 2-step blind bore (Ø44x18 + Ø24x36), right side Ø14 oil port @(Y=40,Z=23) depth 50, 4x Ø8 thru."""
    fig = _new_sheet(
        "阶梯内腔与侧向油孔液压阀块", "R2D4_SectionedHousing",
        "原点 O(0,0,0) 在左下底面 Z=0，主体 100×80×50；顶面中心 (50,40) 向下切两级同轴盲腔：上腔 Ø44 深 18 (Z:32~50)，下腔 Ø24 总深 36 (Z:14~32，留底 14)；\n右侧面 X=100 沿 -X 向内钻侧油孔 Ø14（孔心 Y=40, Z=23，深 50 至轴线 X=50 与下腔相通，不穿左侧面）；四角 4×Ø8 通孔沿 Z 贯通。",
    )
    # Left: Top View (XY)
    ax1 = fig.add_axes([0.05, 0.16, 0.44, 0.72])
    ax1.set_aspect("equal")
    ax1.set_xlim(-18, 132)
    ax1.set_ylim(-20, 104)
    ax1.axis("off")
    ax1.set_title("俯视图 (XY 平面 · 顶面 Z=50)", fontsize=12, fontweight="bold", pad=6)

    ax1.add_patch(patches.Rectangle((0, 0), 100, 80, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax1.add_patch(patches.Circle((50, 40), 22, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=1.9))
    ax1.add_patch(patches.Circle((50, 40), 12, facecolor="#cbd5e1", edgecolor=OBJ_COLOR, lw=1.9))
    # Hidden side oil port Ø14 from X=50..100 at Y=40 (Y=33..47)
    ax1.plot([62, 100], [33, 33], color=OBJ_COLOR, ls="--", lw=1.3)
    ax1.plot([62, 100], [47, 47], color=OBJ_COLOR, ls="--", lw=1.3)
    # Section cut A-A at Y=40
    ax1.plot([-10, 108], [40, 40], color="#7c3aed", ls="-.", lw=1.2)
    ax1.text(-13, 40, "A", color="#7c3aed", fontsize=11, fontweight="bold", va="center")
    ax1.text(109, 44, "A", color="#7c3aed", fontsize=11, fontweight="bold", va="bottom")

    m_pts = [(12, 12), (88, 12), (12, 68), (88, 68)]
    for cx, cy in m_pts:
        ax1.add_patch(patches.Circle((cx, cy), 4.0, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
        ax1.plot([cx - 6, cx + 6], [cy, cy], color=CENTER_COLOR, ls="-.", lw=0.8)
        ax1.plot([cx, cx], [cy - 6, cy + 6], color=CENTER_COLOR, ls="-.", lw=0.8)
        dy = 9 if cy > 40 else -10
        ax1.text(cx, cy + dy, f"({cx},{cy})", fontsize=9.0, fontweight="bold", ha="center",
                 bbox=dict(facecolor="#fef9c3", edgecolor="#ca8a04", lw=0.6, pad=1.0))

    ax1.annotate("4×Ø8 竖直通孔(沿Z)", xy=(88, 68), xytext=(45, 86),
                 fontsize=9.8, fontweight="bold", color=DIM_COLOR,
                 arrowprops=dict(arrowstyle="->", color=DIM_COLOR, lw=1.2),
                 bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.8, pad=1.8))
    ax1.text(50, 40, "(50,40)", fontsize=9.0, fontweight="bold", ha="center", va="center")
    ax1.text(-2, -6, "O(0,0)", fontsize=9.5, fontweight="bold", ha="right")

    _dim_h(ax1, 0, 100, 80, 96, "100", text_offset=2.0)
    _dim_v(ax1, 0, 80, 100, 118, "80", text_offset=2.0)

    # Right: Full Section A-A (X-Z at Y=40)
    ax2 = fig.add_axes([0.52, 0.18, 0.44, 0.68])
    ax2.set_aspect("equal")
    ax2.set_xlim(-20, 134)
    ax2.set_ylim(-16, 72)
    ax2.axis("off")
    ax2.set_title("A-A 全剖视图 (Y=40 · 示阶梯内腔与右侧 Ø14 油孔)", fontsize=12, fontweight="bold", pad=6)

    # Left & Bottom & Upper-right hatched section polygons (right wall split by Ø14 port Z=16..30, X=62..100)
    poly_main = [
        (0, 0), (100, 0), (100, 16), (62, 16), (62, 14),
        (38, 14), (38, 32), (28, 32), (28, 50), (0, 50),
    ]
    poly_ur = [(72, 50), (100, 50), (100, 30), (62, 30), (62, 32), (72, 32)]
    ax2.add_patch(patches.Polygon(poly_main, closed=True, facecolor=FILL_HATCH, edgecolor=OBJ_COLOR, lw=2.0, hatch="///"))
    ax2.add_patch(patches.Polygon(poly_ur, closed=True, facecolor=FILL_HATCH, edgecolor=OBJ_COLOR, lw=2.0, hatch="///"))
    # Centerlines
    ax2.plot([50, 50], [-6, 56], color=CENTER_COLOR, ls="-.", lw=1.0)
    ax2.plot([56, 108], [23, 23], color=CENTER_COLOR, ls="-.", lw=1.0)
    # Inner visible edges of cavity behind section plane
    ax2.plot([62, 62], [16, 30], color=OBJ_COLOR, lw=1.4)

    _dim_h(ax2, 28, 72, 50, 60, "上腔 Ø44", text_offset=2.0)
    _dim_h(ax2, 38, 62, 14, 6, "下腔 Ø24", text_offset=-5.5)
    _dim_v(ax2, 32, 50, 28, 13, "上深 18", text_offset=-2.0)
    _dim_v(ax2, 14, 50, 0, -14, "总深 36", text_offset=-2.5)
    _dim_v(ax2, 0, 14, 38, 22, "留底 14", text_offset=-2.0)
    _dim_v(ax2, 0, 50, 100, 122, "总高 50", text_offset=2.0)
    _dim_v(ax2, 16, 30, 100, 110, "Ø14", text_offset=1.8)
    _dim_v(ax2, 0, 23, 100, 110, "", text_offset=1.8)
    ax2.annotate("右侧油孔 Ø14 (沿-X切入)\n孔心 Z=23, Y=40, 深 50 (X:50~100)",
                 xy=(86, 23), xytext=(48, -14), fontsize=9.5, fontweight="bold", color="#b91c1c",
                 arrowprops=dict(arrowstyle="->", color="#b91c1c", lw=1.2),
                 bbox=dict(facecolor="white", edgecolor="#b91c1c", lw=0.8, pad=1.8))

    fig.savefig(path, dpi=120)
    plt.close(fig)


def _render_r2d5_conflict(path: Path):
    """R2D5_ConflictDims: Negative test drawing with explicit height contradiction (Front=56 vs Side 12+40=52)."""
    fig = _new_sheet(
        "L 型支座（审图测试件·含尺寸链矛盾）", "R2D5_ConflictDims",
        "仅严格按图中各视图标注建模；若发现主视图与侧视图的尺寸链存在矛盾或冲突，请立即暂停建模并向工程师提出确认问题，严禁自行取舍或猜测尺寸。",
    )
    # Front View (X-Z) says 总高 56
    ax1 = fig.add_axes([0.07, 0.22, 0.44, 0.64])
    ax1.set_aspect("equal")
    ax1.set_xlim(-22, 124)
    ax1.set_ylim(-18, 72)
    ax1.axis("off")
    ax1.set_title("主视图 (XZ 投影 · 标注总高 56)", fontsize=12, fontweight="bold", pad=6)

    ax1.add_patch(patches.Rectangle((0, 0), 100, 56, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax1.plot([0, 100], [12, 12], color=OBJ_COLOR, lw=1.8)
    _dim_h(ax1, 0, 100, 56, 65, "100", text_offset=2.0)
    _dim_v(ax1, 0, 56, 0, -14, "总高 56", text_offset=-2.5)

    # Side View (Y-Z) says 底厚 12 + 立高 40 (= 52 ≠ 56!)
    ax2 = fig.add_axes([0.55, 0.22, 0.38, 0.64])
    ax2.set_aspect("equal")
    ax2.set_xlim(-22, 86)
    ax2.set_ylim(-18, 72)
    ax2.axis("off")
    ax2.set_title("侧视图 (YZ 投影 · 标注 12 + 40)", fontsize=12, fontweight="bold", pad=6)

    poly_l = [(0, 0), (60, 0), (60, 12), (14, 12), (14, 52), (0, 52)]
    ax2.add_patch(patches.Polygon(poly_l, closed=True, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    _dim_h(ax2, 0, 60, 0, -10, "总宽 60", text_offset=-6.0)
    _dim_h(ax2, 0, 14, 52, 62, "立板厚 14", text_offset=2.0)
    _dim_v(ax2, 0, 12, 60, 72, "底厚 12", text_offset=2.0)
    _dim_v(ax2, 12, 52, 14, 72, "立高 40", text_offset=2.0)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    renders = [
        ("R2D1_CounterborePlate.png", _render_r2d1),
        ("R2D2_KeywaySteppedShaft.png", _render_r2d2),
        ("R2D3_RibbedUBracket.png", _render_r2d3),
        ("R2D4_SectionedHousing.png", _render_r2d4),
        ("R2D5_ConflictDims.png", _render_r2d5_conflict),
    ]
    shas: dict[str, str] = {}
    for fname, fn in renders:
        p = OUT_DIR / fname
        fn(p)
        shas[fname] = hashlib.sha256(p.read_bytes()).hexdigest()
        print(f"Generated {fname} ({p.stat().st_size} B, sha={shas[fname][:16]})")

    prompt_common = (
        "请严格按照这张工程图的全部视图、剖视图、坐标系与标注尺寸，"
        "生成可直接用于 OpenCASCADE 精确建模的 Schema v2 JSON 建模指令。不要猜测图中未标注或矛盾的尺寸。"
    )
    cases = [
        {
            "id": "R2D1_CounterborePlate",
            "title": "阶梯沉头孔与盲定位销孔工装底板",
            "kind": "drawing_build",
            "image": "tests/fixtures/drawing_blind_r2_20261213/R2D1_CounterborePlate.png",
            "image_sha256": shas["R2D1_CounterborePlate.png"],
            "prompt": prompt_common,
            "solid": {
                "box": [0, 0, 0, 140, 90, 20],
                "bores": [
                    # 4x M8 counterbore: Ø15 from Z=11..20 + Ø9 through Z=0..20
                    [20, 20, 15, 11, 20.5], [20, 20, 9, -0.5, 20.5],
                    [120, 20, 15, 11, 20.5], [120, 20, 9, -0.5, 20.5],
                    [20, 70, 15, 11, 20.5], [20, 70, 9, -0.5, 20.5],
                    [120, 70, 15, 11, 20.5], [120, 70, 9, -0.5, 20.5],
                    # 2x Ø8 flat-bottom blind dowel holes depth 12 (Z=8..20)
                    [45, 45, 8, 8, 20.5],
                    [95, 45, 8, 8, 20.5],
                ],
            },
        },
        {
            "id": "R2D2_KeywaySteppedShaft",
            "title": "带矩形平键槽的三段阶梯传动轴",
            "kind": "drawing_build",
            "image": "tests/fixtures/drawing_blind_r2_20261213/R2D2_KeywaySteppedShaft.png",
            "image_sha256": shas["R2D2_KeywaySteppedShaft.png"],
            "prompt": prompt_common,
            "solid": {
                "axis_cylinders": [
                    {"axis": "x", "x": 0, "y": 0, "z": 0, "diameter": 30, "length": 50},
                    {"axis": "x", "x": 50, "y": 0, "z": 0, "diameter": 46, "length": 30},
                    {"axis": "x", "x": 80, "y": 0, "z": 0, "diameter": 34, "length": 50},
                ],
                "box_cuts": [
                    # Flat keyway X=6..44 (L=38), Y=-4..4 (b=8), Z=11..15 (t=4 from crest)
                    [6, -4, 11, 38, 8, 8],
                ],
            },
        },
        {
            "id": "R2D3_RibbedUBracket",
            "title": "双耳同轴水平销孔 U 型支座",
            "kind": "drawing_build",
            "image": "tests/fixtures/drawing_blind_r2_20261213/R2D3_RibbedUBracket.png",
            "image_sha256": shas["R2D3_RibbedUBracket.png"],
            "prompt": prompt_common,
            "solid": {
                "boxes": [
                    [0, 0, 0, 110, 64, 12],
                    [0, 0, 12, 16, 64, 46],
                    [94, 0, 12, 16, 64, 46],
                ],
                "bores": [
                    [55, 16, 10, -0.5, 12.5],
                    [55, 48, 10, -0.5, 12.5],
                ],
                "axis_bores": [
                    {"axis": "x", "x": -0.5, "y": 32, "z": 38, "diameter": 22, "length": 111},
                ],
            },
        },
        {
            "id": "R2D4_SectionedHousing",
            "title": "阶梯内腔与侧向油孔液压阀块",
            "kind": "drawing_build",
            "image": "tests/fixtures/drawing_blind_r2_20261213/R2D4_SectionedHousing.png",
            "image_sha256": shas["R2D4_SectionedHousing.png"],
            "prompt": prompt_common,
            "solid": {
                "box": [0, 0, 0, 100, 80, 50],
                "bores": [
                    # Upper counterbore chamber Ø44 depth 18 (Z=32..50)
                    [50, 40, 44, 32, 50.5],
                    # Lower blind chamber Ø24 total depth 36 (Z=14..50)
                    [50, 40, 24, 14, 50.5],
                    # 4x Ø8 through mounting holes
                    [12, 12, 8, -0.5, 50.5],
                    [88, 12, 8, -0.5, 50.5],
                    [12, 68, 8, -0.5, 50.5],
                    [88, 68, 8, -0.5, 50.5],
                ],
                "axis_bores": [
                    # Right-side oil port Ø14 @(Y=40, Z=23) from X=50..100
                    {"axis": "x", "x": 50, "y": 40, "z": 23, "diameter": 14, "length": 50.5},
                ],
            },
        },
        {
            "id": "R2D5_ConflictDims",
            "title": "尺寸链矛盾负向拒猜图（总高 56 vs 12+40=52）",
            "kind": "drawing_clarify",
            "topic": r"矛盾|冲突|不一致|56|52|总高|立高|底厚|确认|缺|核对",
            "image": "tests/fixtures/drawing_blind_r2_20261213/R2D5_ConflictDims.png",
            "image_sha256": shas["R2D5_ConflictDims.png"],
            "prompt": prompt_common,
        },
    ]

    encoded = json.dumps(cases, ensure_ascii=False, indent=2) + "\n"
    FIXTURE_PATH.write_text(encoded, encoding="utf-8", newline="\n")
    fsha = hashlib.sha256(FIXTURE_PATH.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    print(f"FROZEN FIXTURE: {FIXTURE_PATH} | SHA-256: {fsha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
