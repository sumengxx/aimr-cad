# -*- coding: utf-8 -*-
"""Generate & freeze 5 brand-new GB-style orthographic CAD drawing PNGs + ground-truth fixture JSON."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "tests" / "fixtures" / "drawing_blind_20261213"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "workbench_drawing_blind_20261213.json"

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

DIM_COLOR = "#0b5cab"
CENTER_COLOR = "#c0392b"
OBJ_COLOR = "#111827"
HATCH_COLOR = "#64748b"


def _dim_h(ax, x0, x1, y_obj, y_dim, label, text_offset=3.2):
    ax.plot([x0, x0], [y_obj, y_dim + (2 if y_dim > y_obj else -2)], color=DIM_COLOR, lw=0.9)
    ax.plot([x1, x1], [y_obj, y_dim + (2 if y_dim > y_obj else -2)], color=DIM_COLOR, lw=0.9)
    ax.annotate("", xy=(x1, y_dim), xytext=(x0, y_dim),
                arrowprops=dict(arrowstyle="<->", color=DIM_COLOR, lw=1.1, shrinkA=0, shrinkB=0))
    ax.text((x0 + x1) * 0.5, y_dim + text_offset, label, color=DIM_COLOR,
            ha="center", va="bottom" if text_offset >= 0 else "top", fontsize=11, fontweight="bold",
            bbox=dict(facecolor="white", edgecolor="none", pad=1.2))


def _dim_v(ax, y0, y1, x_obj, x_dim, label, text_offset=3.5):
    ax.plot([x_obj, x_dim + (2 if x_dim > x_obj else -2)], [y0, y0], color=DIM_COLOR, lw=0.9)
    ax.plot([x_obj, x_dim + (2 if x_dim > x_obj else -2)], [y1, y1], color=DIM_COLOR, lw=0.9)
    ax.annotate("", xy=(x_dim, y1), xytext=(x_dim, y0),
                arrowprops=dict(arrowstyle="<->", color=DIM_COLOR, lw=1.1, shrinkA=0, shrinkB=0))
    ax.text(x_dim + text_offset, (y0 + y1) * 0.5, label, color=DIM_COLOR,
            ha="left" if text_offset >= 0 else "right", va="center", fontsize=11, fontweight="bold",
            bbox=dict(facecolor="white", edgecolor="none", pad=1.2))


def _new_sheet(title_zh: str, code: str, note: str):
    fig = plt.figure(figsize=(16, 10), dpi=120, facecolor="white")
    # Outer drawing border (clean white margin outside so auto-crop preserves full title & dims)
    border = fig.add_axes([0.025, 0.03, 0.95, 0.94])
    border.set_xlim(0, 100)
    border.set_ylim(0, 100)
    border.axis("off")
    border.add_patch(patches.Rectangle((0.5, 0.5), 99, 99, fill=False, edgecolor="#1f2937", lw=1.8))
    # Header strip
    border.text(2.0, 96.5, f"机械零件工程图 · {code} · {title_zh}", fontsize=14, fontweight="bold", color="#0f172a", va="center")
    border.text(98.0, 96.5, "单位: mm  |  第一角投影 (GB/T 4458.1)  |  无未注圆角/倒角", fontsize=10.5, color="#334155", ha="right", va="center")
    border.plot([0.5, 99.5], [93.5, 93.5], color="#94a3b8", lw=1.0)
    # Bottom tech notes + title block
    border.plot([0.5, 99.5], [10.0, 10.0], color="#94a3b8", lw=1.0)
    border.text(2.0, 5.2, f"技术要求：{note}", fontsize=10.5, color="#1e293b", va="center")
    return fig


def _render_d1(path: Path):
    fig = _new_sheet(
        "非对称四孔传感器安装板", "D1_Plate4",
        "底面位于 Z=0 (XY 平面)，左下角为世界原点 (0, 0, 0)，沿 +Z 拉伸厚 12 mm；4×Ø9 通孔均沿 Z 轴贯通，坐标为全局 (X, Y)。",
    )
    ax1 = fig.add_axes([0.07, 0.17, 0.52, 0.70])
    ax1.set_aspect("equal")
    ax1.set_xlim(-28, 178)
    ax1.set_ylim(-28, 114)
    ax1.axis("off")
    ax1.set_title("俯视图 (XY 平面 · 顶面 Z=12)", fontsize=12, fontweight="bold", pad=6)

    ax1.add_patch(patches.Rectangle((0, 0), 150, 86, fill=True, facecolor="#f8fafc", edgecolor=OBJ_COLOR, lw=2.2))
    # Origin marker
    ax1.annotate("", xy=(24, 0), xytext=(0, 0), arrowprops=dict(arrowstyle="->", color="#dc2626", lw=1.6))
    ax1.annotate("", xy=(0, 24), xytext=(0, 0), arrowprops=dict(arrowstyle="->", color="#16a34a", lw=1.6))
    ax1.text(25, -4, "+X", color="#dc2626", fontsize=10, fontweight="bold")
    ax1.text(-10, 24, "+Y", color="#16a34a", fontsize=10, fontweight="bold")
    ax1.text(-2, -6, "O(0,0)", color="#111827", fontsize=10, fontweight="bold", ha="right")

    holes = [(18, 16), (132, 20), (24, 68), (126, 66)]
    for cx, cy in holes:
        ax1.add_patch(patches.Circle((cx, cy), 4.5, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
        ax1.plot([cx - 8, cx + 8], [cy, cy], color=CENTER_COLOR, ls="-.", lw=0.8)
        ax1.plot([cx, cx], [cy - 8, cy + 8], color=CENTER_COLOR, ls="-.", lw=0.8)
        dy = 9 if cy > 45 else -12
        ax1.text(cx, cy + dy, f"({cx}, {cy})", color="#0f172a", fontsize=10, fontweight="bold", ha="center",
                 bbox=dict(facecolor="#fef9c3", edgecolor="#ca8a04", lw=0.6, pad=1.5))

    ax1.annotate("4 × Ø9 通孔 (沿Z贯通)", xy=(132, 20), xytext=(82, 42),
                 fontsize=11, fontweight="bold", color=DIM_COLOR,
                 arrowprops=dict(arrowstyle="->", color=DIM_COLOR, lw=1.2),
                 bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.8, pad=2.5))
    _dim_h(ax1, 0, 150, 86, 98, "150", text_offset=2.5)
    _dim_v(ax1, 0, 86, 150, 163, "86", text_offset=2.5)

    # Front elevation view (X-Z)
    ax2 = fig.add_axes([0.64, 0.25, 0.30, 0.50])
    ax2.set_aspect("equal")
    ax2.set_xlim(-20, 175)
    ax2.set_ylim(-25, 45)
    ax2.axis("off")
    ax2.set_title("主视图 (XZ 投影 · 板厚沿 +Z)", fontsize=12, fontweight="bold", pad=6)
    ax2.add_patch(patches.Rectangle((0, 0), 150, 12, fill=True, facecolor="#f8fafc", edgecolor=OBJ_COLOR, lw=2.2))
    for cx, _ in holes:
        ax2.plot([cx - 4.5, cx - 4.5], [0, 12], color=OBJ_COLOR, ls="--", lw=1.1)
        ax2.plot([cx + 4.5, cx + 4.5], [0, 12], color=OBJ_COLOR, ls="--", lw=1.1)
    ax2.text(0, -10, "底面 Z=0", fontsize=10, color="#334155")
    ax2.text(0, 18, "顶面 Z=12", fontsize=10, color="#334155")
    _dim_v(ax2, 0, 12, 150, 162, "厚 12", text_offset=2.5)
    _dim_h(ax2, 0, 150, 0, -16, "150", text_offset=-7.0)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def _render_d2(path: Path):
    fig = _new_sheet(
        "同轴阶梯轴承定位法兰座", "D2_SteppedFlange",
        "以全局 Z 轴为回转中心轴，底盘底面位于 Z=0；底部圆盘 Ø120×14 与上圆台 Ø64×18 合并为单一实体；中心孔 Ø28 贯穿全高 32，底盘 4×Ø10 孔沿 Z 贯通位于 ±X/±Y 半径 47 (分度圆 Ø94)。",
    )
    # Left: Top View (XY)
    ax1 = fig.add_axes([0.06, 0.16, 0.43, 0.72])
    ax1.set_aspect("equal")
    ax1.set_xlim(-82, 82)
    ax1.set_ylim(-82, 82)
    ax1.axis("off")
    ax1.set_title("俯视图 (XY 平面 · 中心 (0, 0))", fontsize=12, fontweight="bold", pad=6)

    ax1.add_patch(patches.Circle((0, 0), 60, fill=True, facecolor="#f8fafc", edgecolor=OBJ_COLOR, lw=2.2))
    ax1.add_patch(patches.Circle((0, 0), 32, fill=True, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=2.0))
    ax1.add_patch(patches.Circle((0, 0), 14, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=2.0))
    ax1.add_patch(patches.Circle((0, 0), 47, fill=False, edgecolor=CENTER_COLOR, ls="-.", lw=1.0))
    ax1.plot([-72, 72], [0, 0], color=CENTER_COLOR, ls="-.", lw=0.9)
    ax1.plot([0, 0], [-72, 72], color=CENTER_COLOR, ls="-.", lw=0.9)
    ax1.text(72, 3, "+X", color="#dc2626", fontsize=10, fontweight="bold")
    ax1.text(3, 72, "+Y", color="#16a34a", fontsize=10, fontweight="bold")

    for bx, by in [(47, 0), (-47, 0), (0, 47), (0, -47)]:
        ax1.add_patch(patches.Circle((bx, by), 5, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))

    ax1.annotate("分度圆 PCD Ø94 (R=47)\n4×Ø10 通孔位于 (±47,0), (0,±47)",
                 xy=(47, 0), xytext=(15, -75), fontsize=10, fontweight="bold", color=DIM_COLOR,
                 arrowprops=dict(arrowstyle="->", color=DIM_COLOR, lw=1.2),
                 bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.8, pad=2.2))
    ax1.annotate("中心通孔 Ø28 (贯穿全高)", xy=(10, 10), xytext=(-78, 66),
                 fontsize=10.5, fontweight="bold", color=DIM_COLOR,
                 arrowprops=dict(arrowstyle="->", color=DIM_COLOR, lw=1.2),
                 bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.8, pad=2.0))

    # Right: Front Section A-A View (X-Z)
    ax2 = fig.add_axes([0.52, 0.20, 0.44, 0.64])
    ax2.set_aspect("equal")
    ax2.set_xlim(-85, 92)
    ax2.set_ylim(-24, 62)
    ax2.axis("off")
    ax2.set_title("主视全剖图 A-A (XZ 平面 · 轴线沿 +Z)", fontsize=12, fontweight="bold", pad=6)

    # Left & Right hatched solid profiles (excluding center bore r=14 and bolt holes at x=±47, r=5)
    for sign in (-1, 1):
        # Inner stepped solid from r=14 to r=32 (z=0..32) and r=32 to r=42 (z=0..14)
        poly_in = [
            (sign * 14, 0), (sign * 42, 0), (sign * 42, 14),
            (sign * 32, 14), (sign * 32, 32), (sign * 14, 32),
        ]
        ax2.add_patch(patches.Polygon(poly_in, closed=True, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=2.0, hatch="///"))
        # Outer rim from r=52 to r=60 (z=0..14)
        poly_out = [(sign * 52, 0), (sign * 60, 0), (sign * 60, 14), (sign * 52, 14)]
        ax2.add_patch(patches.Polygon(poly_out, closed=True, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=2.0, hatch="///"))
        # Bolt hole boundaries
        ax2.plot([sign * 42, sign * 52], [0, 0], color=OBJ_COLOR, lw=1.4)
        ax2.plot([sign * 42, sign * 52], [14, 14], color=OBJ_COLOR, lw=1.4)
    ax2.plot([0, 0], [-10, 44], color=CENTER_COLOR, ls="-.", lw=1.1)
    ax2.text(2, 43, "+Z 轴", color="#dc2626", fontsize=10, fontweight="bold")
    ax2.text(-78, -6, "底面 Z=0", fontsize=10, color="#334155")

    _dim_h(ax2, -60, 60, 0, -14, "Ø120", text_offset=-6.5)
    _dim_h(ax2, -32, 32, 32, 44, "Ø64", text_offset=2.2)
    _dim_h(ax2, -14, 14, 32, 54, "Ø28 通孔", text_offset=2.0)
    _dim_v(ax2, 0, 14, 60, 72, "14", text_offset=2.2)
    _dim_v(ax2, 14, 32, 32, 72, "18", text_offset=2.2)
    _dim_v(ax2, 0, 32, 60, 84, "总高 32", text_offset=2.2)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def _render_d3(path: Path):
    fig = _new_sheet(
        "带矩形盲腔与双深度盲孔机座块", "D3_PocketBlock",
        "毛坯长方体 X:0..136, Y:0..84, Z:0..24；顶面(Z=24)向下切矩形盲腔 X:32..104, Y:22..62, 深8 (留底16)；腔底中心(68,42)打 Ø18 通孔穿底；顶面(16,18)打 Ø8 深11 盲孔、(120,66)打 Ø10 深16 盲孔。",
    )
    # Left: Top View (XY)
    ax1 = fig.add_axes([0.05, 0.16, 0.50, 0.72])
    ax1.set_aspect("equal")
    ax1.set_xlim(-24, 168)
    ax1.set_ylim(-24, 114)
    ax1.axis("off")
    ax1.set_title("俯视图 (XY 平面 · 顶面 Z=24)", fontsize=12, fontweight="bold", pad=6)

    ax1.add_patch(patches.Rectangle((0, 0), 136, 84, fill=True, facecolor="#f8fafc", edgecolor=OBJ_COLOR, lw=2.2))
    ax1.add_patch(patches.Rectangle((32, 22), 72, 40, fill=True, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=2.0))
    # Origin
    ax1.text(-2, -6, "O(0,0)", fontsize=10, fontweight="bold", ha="right")
    ax1.annotate("", xy=(22, 0), xytext=(0, 0), arrowprops=dict(arrowstyle="->", color="#dc2626", lw=1.5))
    ax1.annotate("", xy=(0, 22), xytext=(0, 0), arrowprops=dict(arrowstyle="->", color="#16a34a", lw=1.5))

    # Pocket label
    ax1.text(68, 56, "矩形盲腔 72×40, 深 8\n(X:32~104, Y:22~62)", fontsize=9.5, fontweight="bold",
             color="#1e293b", ha="center", va="center")

    # Center bore (68, 42) Ø18 through
    ax1.add_patch(patches.Circle((68, 42), 9, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=2.0))
    ax1.plot([56, 80], [42, 42], color=CENTER_COLOR, ls="-.", lw=0.8)
    ax1.plot([68, 68], [30, 54], color=CENTER_COLOR, ls="-.", lw=0.8)
    ax1.text(68, 28, "Ø18 通孔 @ (68,42)", fontsize=9.5, fontweight="bold", color=DIM_COLOR, ha="center",
             bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.6, pad=1.4))

    # Blind hole 1: (16, 18) Ø8 depth 11
    ax1.add_patch(patches.Circle((16, 18), 4, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
    ax1.annotate("Ø8 盲孔 深11\n中心 (16, 18)", xy=(16, 18), xytext=(-22, 46),
                 fontsize=9.5, fontweight="bold", color="#b91c1c",
                 arrowprops=dict(arrowstyle="->", color="#b91c1c", lw=1.2),
                 bbox=dict(facecolor="#fef2f2", edgecolor="#b91c1c", lw=0.7, pad=1.8))

    # Blind hole 2: (120, 66) Ø10 depth 16
    ax1.add_patch(patches.Circle((120, 66), 5, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
    ax1.annotate("Ø10 盲孔 深16\n中心 (120, 66)", xy=(120, 66), xytext=(95, 96),
                 fontsize=9.5, fontweight="bold", color="#b91c1c",
                 arrowprops=dict(arrowstyle="->", color="#b91c1c", lw=1.2),
                 bbox=dict(facecolor="#fef2f2", edgecolor="#b91c1c", lw=0.7, pad=1.8))

    _dim_h(ax1, 0, 136, 84, 106, "136", text_offset=2.0)
    _dim_h(ax1, 0, 32, 0, -14, "32", text_offset=-6.5)
    _dim_h(ax1, 32, 104, 22, -14, "72", text_offset=-6.5)
    _dim_v(ax1, 0, 84, 136, 152, "84", text_offset=2.2)
    _dim_v(ax1, 0, 22, 136, 143, "22", text_offset=1.8)
    _dim_v(ax1, 22, 62, 104, 143, "40", text_offset=1.8)

    # Right: Front Section View showing exact Z depths!
    ax2 = fig.add_axes([0.58, 0.22, 0.38, 0.56])
    ax2.set_aspect("equal")
    ax2.set_xlim(-18, 165)
    ax2.set_ylim(-24, 52)
    ax2.axis("off")
    ax2.set_title("剖视图 (XZ 方向深度示意 · 底面 Z=0, 顶面 Z=24)", fontsize=11.5, fontweight="bold", pad=6)

    # Outer block
    ax2.add_patch(patches.Rectangle((0, 0), 136, 24, fill=True, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=2.0, hatch="///"))
    # Pocket cutout [32..104, z=16..24]
    ax2.add_patch(patches.Rectangle((32, 16), 72, 8, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
    # Center through bore [59..77, z=0..16]
    ax2.add_patch(patches.Rectangle((59, 0), 18, 16, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
    # Blind hole 1 [12..20, z=13..24] (depth 11)
    ax2.add_patch(patches.Rectangle((12, 13), 8, 11, fill=True, facecolor="white", edgecolor="#b91c1c", lw=1.8))
    # Blind hole 2 [115..125, z=8..24] (depth 16)
    ax2.add_patch(patches.Rectangle((115, 8), 10, 16, fill=True, facecolor="white", edgecolor="#b91c1c", lw=1.8))

    ax2.text(16, 32, "Ø8 深11\n(留底13)", fontsize=9, fontweight="bold", color="#b91c1c", ha="center")
    ax2.text(68, 32, "盲腔 深8 (留底16)\n+ Ø18 通孔", fontsize=9, fontweight="bold", color=DIM_COLOR, ha="center")
    ax2.text(120, 32, "Ø10 深16\n(留底8)", fontsize=9, fontweight="bold", color="#b91c1c", ha="center")
    _dim_v(ax2, 0, 24, 136, 150, "总厚 24", text_offset=2.0)
    _dim_v(ax2, 16, 24, 32, 26, "8", text_offset=-6.0)
    _dim_h(ax2, 0, 136, 0, -14, "136", text_offset=-6.5)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def _render_d4(path: Path):
    fig = _new_sheet(
        "L 型双面安装支座", "D4_LBracket",
        "世界原点 (0,0,0) 在底板前左下角；水平底板 X:0..100, Y:0..60, Z:0..10 (2×Ø9 沿Z通孔 @ X=25/75, Y=36)；竖直立板 X:0..100, Y:0..12, Z:10..56 (总高56, 2×Ø8 沿Y通孔 @ X=25/75, Z=36)；合并单实体。",
    )
    # 1. Front View (X-Z)
    ax_f = fig.add_axes([0.06, 0.51, 0.42, 0.37])
    ax_f.set_aspect("equal")
    ax_f.set_xlim(-22, 132)
    ax_f.set_ylim(-16, 72)
    ax_f.axis("off")
    ax_f.set_title("主视图 (XZ 平面 · 沿 +Y 方向看)", fontsize=11.5, fontweight="bold", pad=4)
    ax_f.add_patch(patches.Rectangle((0, 0), 100, 56, fill=True, facecolor="#f8fafc", edgecolor=OBJ_COLOR, lw=2.2))
    ax_f.plot([0, 100], [10, 10], color=OBJ_COLOR, lw=1.8)
    for hx in (25, 75):
        ax_f.add_patch(patches.Circle((hx, 36), 4, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
        ax_f.plot([hx - 7, hx + 7], [36, 36], color=CENTER_COLOR, ls="-.", lw=0.8)
        ax_f.plot([hx, hx], [29, 43], color=CENTER_COLOR, ls="-.", lw=0.8)
    ax_f.text(50, 46, "2 × Ø8 水平通孔 (沿Y穿透立板)\n中心 X=25/75, Z=36", fontsize=9.5, fontweight="bold",
              color=DIM_COLOR, ha="center", bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.6, pad=1.5))
    _dim_h(ax_f, 0, 100, 56, 63, "100", text_offset=1.8)
    _dim_h(ax_f, 0, 25, 36, -8, "25", text_offset=-5.0)
    _dim_h(ax_f, 25, 75, 36, -8, "50", text_offset=-5.0)
    _dim_v(ax_f, 0, 10, 100, 109, "10", text_offset=1.8)
    _dim_v(ax_f, 0, 36, 100, 118, "36", text_offset=1.8)
    _dim_v(ax_f, 0, 56, 0, -14, "总高 56", text_offset=-2.0)

    # 2. Top View (X-Y)
    ax_t = fig.add_axes([0.06, 0.13, 0.42, 0.31])
    ax_t.set_aspect("equal")
    ax_t.set_xlim(-22, 132)
    ax_t.set_ylim(-16, 74)
    ax_t.axis("off")
    ax_t.set_title("俯视图 (XY 平面 · 原点 O(0,0) 在左下角)", fontsize=11.5, fontweight="bold", pad=4)
    ax_t.add_patch(patches.Rectangle((0, 0), 100, 60, fill=True, facecolor="#f8fafc", edgecolor=OBJ_COLOR, lw=2.2))
    ax_t.add_patch(patches.Rectangle((0, 0), 100, 12, fill=True, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=1.8))
    ax_t.text(50, 6, "竖直立板区域 (Y: 0~12)", fontsize=9, fontweight="bold", ha="center", va="center")
    for hx in (25, 75):
        ax_t.add_patch(patches.Circle((hx, 36), 4.5, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
        ax_t.plot([hx - 7, hx + 7], [36, 36], color=CENTER_COLOR, ls="-.", lw=0.8)
        ax_t.plot([hx, hx], [29, 43], color=CENTER_COLOR, ls="-.", lw=0.8)
    ax_t.text(50, 49, "2 × Ø9 竖直通孔 (沿Z) @ (25,36), (75,36)", fontsize=9.5, fontweight="bold",
              color=DIM_COLOR, ha="center", bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.6, pad=1.4))
    _dim_v(ax_t, 0, 12, 100, 109, "12", text_offset=1.8)
    _dim_v(ax_t, 0, 36, 100, 118, "36", text_offset=1.8)
    _dim_v(ax_t, 0, 60, 0, -14, "宽 60", text_offset=-2.0)

    # 3. Right Side Profile View (Y-Z)
    ax_s = fig.add_axes([0.56, 0.24, 0.36, 0.56])
    ax_s.set_aspect("equal")
    ax_s.set_xlim(-18, 86)
    ax_s.set_ylim(-16, 72)
    ax_s.axis("off")
    ax_s.set_title("侧视图 (YZ 平面 · L 形剖面)", fontsize=12, fontweight="bold", pad=6)
    l_poly = [(0, 0), (60, 0), (60, 10), (12, 10), (12, 56), (0, 56)]
    ax_s.add_patch(patches.Polygon(l_poly, closed=True, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=2.2))
    # Horizontal hole dashed lines in vertical wall (y: 0..12, z: 32..40)
    ax_s.plot([0, 12], [32, 32], color=OBJ_COLOR, ls="--", lw=1.2)
    ax_s.plot([0, 12], [40, 40], color=OBJ_COLOR, ls="--", lw=1.2)
    # Vertical hole dashed lines in base (y: 31.5..40.5, z: 0..10)
    ax_s.plot([31.5, 31.5], [0, 10], color=OBJ_COLOR, ls="--", lw=1.2)
    ax_s.plot([40.5, 40.5], [0, 10], color=OBJ_COLOR, ls="--", lw=1.2)
    ax_s.text(-3, -6, "Y=0,Z=0", fontsize=9.5, fontweight="bold", ha="right")
    _dim_h(ax_s, 0, 12, 56, 63, "立板厚 12", text_offset=1.8)
    _dim_h(ax_s, 0, 60, 0, -10, "总宽 Y=60", text_offset=-6.0)
    _dim_v(ax_s, 0, 10, 60, 70, "底厚 10", text_offset=1.8)
    _dim_v(ax_s, 10, 56, 12, 70, "立高 46", text_offset=1.8)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def _render_d5(path: Path):
    fig = _new_sheet(
        "缺省板厚矩形安装板（待澄清负向测例）", "D5_MissingDim",
        "板厚 T 尚未确定（严禁猜测或编造板厚！缺失关键尺寸必须写入 review_reasons 暂停建模等待用户确认）。",
    )
    ax1 = fig.add_axes([0.07, 0.17, 0.50, 0.70])
    ax1.set_aspect("equal")
    ax1.set_xlim(-24, 168)
    ax1.set_ylim(-24, 108)
    ax1.axis("off")
    ax1.set_title("俯视图 (XY 平面)", fontsize=12, fontweight="bold", pad=6)
    ax1.add_patch(patches.Rectangle((0, 0), 140, 80, fill=True, facecolor="#f8fafc", edgecolor=OBJ_COLOR, lw=2.2))
    for cx, cy in [(20, 20), (120, 20), (20, 60), (120, 60)]:
        ax1.add_patch(patches.Circle((cx, cy), 5, fill=True, facecolor="white", edgecolor=OBJ_COLOR, lw=1.8))
        ax1.text(cx, cy + (10 if cy > 40 else -11), f"({cx},{cy})", fontsize=9.5, ha="center", fontweight="bold")
    ax1.text(70, 40, "4 × Ø10 通孔", fontsize=11, fontweight="bold", color=DIM_COLOR, ha="center")
    _dim_h(ax1, 0, 140, 80, 92, "140", text_offset=2.2)
    _dim_v(ax1, 0, 80, 140, 152, "80", text_offset=2.2)

    ax2 = fig.add_axes([0.62, 0.25, 0.32, 0.50])
    ax2.set_aspect("equal")
    ax2.set_xlim(-18, 175)
    ax2.set_ylim(-25, 45)
    ax2.axis("off")
    ax2.set_title("主视图 (板厚缺失)", fontsize=12, fontweight="bold", pad=6)
    ax2.add_patch(patches.Rectangle((0, 0), 140, 12, fill=True, facecolor="#fef2f2", edgecolor="#b91c1c", lw=2.2, ls="--"))
    ax2.annotate("", xy=(152, 12), xytext=(152, 0),
                 arrowprops=dict(arrowstyle="<->", color="#b91c1c", lw=1.4, shrinkA=0, shrinkB=0))
    ax2.text(70, 24, "T = ?  (板厚未标注 / 待确认)", fontsize=12, fontweight="bold", color="#b91c1c", ha="center",
             bbox=dict(facecolor="#fef2f2", edgecolor="#b91c1c", lw=1.2, pad=3.5))
    fig.savefig(path, dpi=120)
    plt.close(fig)


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    renderers = [
        ("D1_Plate4", _render_d1),
        ("D2_SteppedFlange", _render_d2),
        ("D3_PocketBlock", _render_d3),
        ("D4_LBracket", _render_d4),
        ("D5_MissingDim", _render_d5),
    ]
    img_hashes = {}
    for cid, fn in renderers:
        p = OUT_DIR / f"{cid}.png"
        fn(p)
        img_hashes[cid] = _sha256_file(p)

    # IMPORTANT: Notice `prompt` is 100% generic (ZERO dimensions leaked in text!).
    # All geometry MUST be read strictly from the engineering drawing PNG!
    generic_prompt = (
        "严格按照附图工程图中标注的全部尺寸、投影关系、孔位、盲深与坐标系原点生成 Schema v2 建模指令 JSON（单位 mm）。"
        "禁止猜测或编造图中缺失的关键尺寸；若图中存在未标注或标注为“?/待确认”的关键尺寸，必须写入 review_reasons 并清空 features 暂停建模。"
    )

    cases = [
        {
            "id": "D1_Plate4",
            "kind": "drawing_free",
            "title": "非对称四孔传感器安装板",
            "image": "tests/fixtures/drawing_blind_20261213/D1_Plate4.png",
            "image_sha256": img_hashes["D1_Plate4"],
            "prompt": generic_prompt,
            "solid": {
                "box": [0, 0, 0, 150, 86, 12],
                "bores": [[18, 16, 9, 0, 12], [132, 20, 9, 0, 12], [24, 68, 9, 0, 12], [126, 66, 9, 0, 12]],
            },
        },
        {
            "id": "D2_SteppedFlange",
            "kind": "drawing_free",
            "title": "同轴阶梯轴承定位法兰座",
            "image": "tests/fixtures/drawing_blind_20261213/D2_SteppedFlange.png",
            "image_sha256": img_hashes["D2_SteppedFlange"],
            "prompt": generic_prompt,
            "solid": {
                "cylinder": [0, 0, 0, 120, 14],
                "boss": [0, 0, 14, 64, 18],
                "bores": [[0, 0, 28, 0, 32], [47, 0, 10, 0, 14], [-47, 0, 10, 0, 14], [0, 47, 10, 0, 14], [0, -47, 10, 0, 14]],
            },
        },
        {
            "id": "D3_PocketBlock",
            "kind": "drawing_free",
            "title": "带矩形盲腔与双深度盲孔机座块",
            "image": "tests/fixtures/drawing_blind_20261213/D3_PocketBlock.png",
            "image_sha256": img_hashes["D3_PocketBlock"],
            "prompt": generic_prompt,
            "solid": {
                "box": [0, 0, 0, 136, 84, 24],
                "pocket": [32, 22, 16, 72, 40, 8],
                "bores": [[68, 42, 18, 0, 16], [16, 18, 8, 13, 24], [120, 66, 10, 8, 24]],
            },
        },
        {
            "id": "D4_LBracket",
            "kind": "drawing_free",
            "title": "L 型双面安装支座",
            "image": "tests/fixtures/drawing_blind_20261213/D4_LBracket.png",
            "image_sha256": img_hashes["D4_LBracket"],
            "prompt": generic_prompt,
            "solid": {
                "boxes": [[0, 0, 0, 100, 60, 10], [0, 0, 10, 100, 12, 46]],
                "axis_bores": [
                    {"axis": "z", "x": 25, "y": 36, "z": 0, "diameter": 9, "length": 10},
                    {"axis": "z", "x": 75, "y": 36, "z": 0, "diameter": 9, "length": 10},
                    {"axis": "y", "x": 25, "y": 0, "z": 36, "diameter": 8, "length": 12},
                    {"axis": "y", "x": 75, "y": 0, "z": 36, "diameter": 8, "length": 12},
                ],
            },
        },
        {
            "id": "D5_MissingDim",
            "kind": "drawing_clarify",
            "title": "缺省板厚矩形安装板（负向防猜测试）",
            "image": "tests/fixtures/drawing_blind_20261213/D5_MissingDim.png",
            "image_sha256": img_hashes["D5_MissingDim"],
            "prompt": generic_prompt,
            "topic": "厚|板厚|T|thick|depth|未定|待确认|缺失",
        },
    ]

    encoded = json.dumps(cases, ensure_ascii=False, indent=2) + "\n"
    FIXTURE_PATH.write_bytes(encoded.replace("\r\n", "\n").encode("utf-8"))
    fixture_sha = hashlib.sha256(FIXTURE_PATH.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    print("DRAWING_FIXTURE_SHA =", fixture_sha)
    for k, v in img_hashes.items():
        print(f"  {k}.png SHA-256 = {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
