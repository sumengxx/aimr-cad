# -*- coding: utf-8 -*-
"""Generate & freeze Round-3 Unseen Holdout Industrial Engineering Drawings (True Blind Validation).

3 completely unseen drawings created AFTER the v4.4.4 drawing generalization upgrades:
  1. R3H1_TBlockCounterbore — Stepped T-block (120x70x42) + 4x M6 counterbore (Ø11x6 + Ø6.6 thru) on lower flanges + 2x Y-axis Ø10 horizontal holes through upper rib
  2. R3H2_SteppedKeyShaft   — 2-step horizontal X-axis shaft (Ø36x45 + Ø24x55) + top +Z flat keyway on right journal (X:52..92, b=6, t=3.5, floor Z=+8.5)
  3. R3H3_ConflictFlange    — Negative guardrail stepped flange with height conflict (Total 40 vs 15 + 20 = 35)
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
OUT_DIR = ROOT / "tests" / "fixtures" / "drawing_blind_r3_holdout_20261213"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "workbench_drawing_r3_holdout_20261213.json"

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

DIM_COLOR = "#0b5cab"
CENTER_COLOR = "#c0392b"
OBJ_COLOR = "#111827"
FILL_LIGHT = "#f8fafc"
FILL_HATCH = "#e2e8f0"


def _dim_h(ax, x0, x1, y_obj, y_dim, label, text_offset=2.8, fontsize=10.2):
    ax.plot([x0, x0], [y_obj, y_dim + (2 if y_dim > y_obj else -2)], color=DIM_COLOR, lw=0.9)
    ax.plot([x1, x1], [y_obj, y_dim + (2 if y_dim > y_obj else -2)], color=DIM_COLOR, lw=0.9)
    ax.annotate("", xy=(x1, y_dim), xytext=(x0, y_dim),
                arrowprops=dict(arrowstyle="<->", color=DIM_COLOR, lw=1.1, shrinkA=0, shrinkB=0))
    ax.text((x0 + x1) * 0.5, y_dim + text_offset, label, color=DIM_COLOR,
            ha="center", va="bottom" if text_offset >= 0 else "top", fontsize=fontsize, fontweight="bold",
            bbox=dict(facecolor="white", edgecolor="none", pad=1.0))


def _dim_v(ax, y0, y1, x_obj, x_dim, label, text_offset=2.8, fontsize=10.2):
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


def _render_r3h1(path: Path):
    """R3H1_TBlockCounterbore: Base 120x70x16 + centered rib X:0..120,Y:22..48,Z:16..42 + 4x CBORE (Ø11x6+Ø6.6) + 2x Y-axis Ø10 thru."""
    fig = _new_sheet(
        "倒 T 型带沉头孔与侧向通孔支座", "R3H1_TBlockCounterbore",
        "原点 O(0,0,0) 在左前下角底面 Z=0；底座 X:0~120, Y:0~70, Z:0~16；中部立筋 X:0~120, Y:22~48(厚26), Z:16~42(立高26, 总高42)；\n底座两侧面 Z=16 向下加工 4×沉头孔（沉孔 Ø11 深 6 + Ø6.6 通孔沿 Z 贯通）@(20,10),(100,10),(20,60),(100,60)；立筋 2×Ø10 水平通孔沿 Y 贯通 @(X=35,Z=30),(X=85,Z=30)。",
    )
    # Top-Left: Front View (X-Z)
    ax1 = fig.add_axes([0.05, 0.48, 0.48, 0.37])
    ax1.set_aspect("equal")
    ax1.set_xlim(-22, 142)
    ax1.set_ylim(-10, 58)
    ax1.axis("off")
    ax1.set_title("主视图 (XZ 投影 · +X 向右，+Z 向上)", fontsize=12, fontweight="bold", pad=4)

    ax1.add_patch(patches.Rectangle((0, 0), 120, 16, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax1.add_patch(patches.Rectangle((0, 16), 120, 26, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    for cx in (35, 85):
        ax1.add_patch(patches.Circle((cx, 30), 5, facecolor="white", edgecolor=OBJ_COLOR, lw=1.9))
        ax1.plot([cx - 8, cx + 8], [30, 30], color=CENTER_COLOR, ls="-.", lw=0.8)
        ax1.plot([cx, cx], [22, 38], color=CENTER_COLOR, ls="-.", lw=0.8)
    for cx in (20, 100):
        ax1.plot([cx - 5.5, cx - 5.5], [10, 16], color=OBJ_COLOR, ls="--", lw=1.1)
        ax1.plot([cx + 5.5, cx + 5.5], [10, 16], color=OBJ_COLOR, ls="--", lw=1.1)
        ax1.plot([cx - 3.3, cx - 3.3], [0, 10], color=OBJ_COLOR, ls="--", lw=1.1)
        ax1.plot([cx + 3.3, cx + 3.3], [0, 10], color=OBJ_COLOR, ls="--", lw=1.1)

    ax1.annotate("2×Ø10 水平通孔 (沿Y穿透立筋)\n中心 X=35, 85; Z=30",
                 xy=(85, 30), xytext=(44, 43.5), fontsize=9.2, fontweight="bold", color=DIM_COLOR,
                 arrowprops=dict(arrowstyle="->", color=DIM_COLOR, lw=1.2),
                 bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.8, pad=1.5))
    _dim_h(ax1, 0, 120, 42, 52, "120", text_offset=1.0)
    _dim_v(ax1, 0, 42, 0, -14, "总高 42", text_offset=-2.0)
    _dim_v(ax1, 0, 16, 120, 130, "底厚 16", text_offset=2.0)
    _dim_v(ax1, 16, 42, 120, 130, "立高 26", text_offset=2.0)

    # Bottom-Left: Top View (X-Y)
    ax2 = fig.add_axes([0.05, 0.14, 0.48, 0.32])
    ax2.set_aspect("equal")
    ax2.set_xlim(-22, 142)
    ax2.set_ylim(-14, 84)
    ax2.axis("off")
    ax2.set_title("俯视图 (XY 平面 · 底座顶面 Z=16，立筋 Y:22~48)", fontsize=12, fontweight="bold", pad=4)

    ax2.add_patch(patches.Rectangle((0, 0), 120, 70, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax2.add_patch(patches.Rectangle((0, 22), 120, 26, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=2.0))
    for cx, cy in ((20, 10), (100, 10), (20, 60), (100, 60)):
        ax2.add_patch(patches.Circle((cx, cy), 5.5, facecolor="#dbeafe", edgecolor=OBJ_COLOR, lw=1.5))
        ax2.add_patch(patches.Circle((cx, cy), 3.3, facecolor="white", edgecolor=OBJ_COLOR, lw=1.7))
        ax2.text(cx + (12 if cx < 60 else -12), cy, f"({cx},{cy})", fontsize=9.0, fontweight="bold",
                 ha="left" if cx < 60 else "right", va="center",
                 bbox=dict(facecolor="#fef9c3", edgecolor="#ca8a04", lw=0.6, pad=1.0))
    ax2.text(60, 35, "立筋区域 Y:22~48 (厚26)", fontsize=9.5, fontweight="bold", ha="center", va="center")
    ax2.text(-2, -6, "O(0,0)", fontsize=9.5, fontweight="bold", ha="right")
    _dim_v(ax2, 0, 70, 120, 130, "宽 70", text_offset=2.0)

    # Right: Side Section A-A (Y-Z at X=20 showing T profile + counterbore Ø11x6 + Ø6.6 thru + Z=30 bore)
    ax3 = fig.add_axes([0.57, 0.20, 0.38, 0.62])
    ax3.set_aspect("equal")
    ax3.set_xlim(-22, 108)
    ax3.set_ylim(-14, 60)
    ax3.axis("off")
    ax3.set_title("侧视剖面 (YZ 平面 · 示沉头孔与立筋)", fontsize=12, fontweight="bold", pad=6)

    # T profile with two counterbore cuts at Y=10 and Y=60
    poly_t = [
        (0, 0), (6.7, 0), (6.7, 10), (4.5, 10), (4.5, 16), (0, 16),
    ]
    poly_mid = [
        (13.3, 0), (56.7, 0), (56.7, 10), (54.5, 10), (54.5, 16),
        (48, 16), (48, 42), (22, 42), (22, 16), (15.5, 16), (15.5, 10), (13.3, 10),
    ]
    poly_r = [(63.3, 0), (70, 0), (70, 16), (65.5, 16), (65.5, 10), (63.3, 10)]
    for poly in (poly_t, poly_mid, poly_r):
        ax3.add_patch(patches.Polygon(poly, closed=True, facecolor=FILL_HATCH, edgecolor=OBJ_COLOR, lw=1.9, hatch="///"))
    # Hidden Ø10 horizontal bore through rib at Z=30 (Z=25..35)
    ax3.plot([22, 48], [25, 25], color=OBJ_COLOR, ls="--", lw=1.3)
    ax3.plot([22, 48], [35, 35], color=OBJ_COLOR, ls="--", lw=1.3)
    ax3.plot([16, 54], [30, 30], color=CENTER_COLOR, ls="-.", lw=1.0)

    ax3.annotate("4×沉头孔 (从 Z=16 向下)\n沉孔 Ø11 × 深 6 + Ø6.6 通孔",
                 xy=(60, 16), xytext=(52, 34), fontsize=9.3, fontweight="bold", color=DIM_COLOR,
                 arrowprops=dict(arrowstyle="->", color=DIM_COLOR, lw=1.2),
                 bbox=dict(facecolor="white", edgecolor=DIM_COLOR, lw=0.8, pad=1.8))
    _dim_h(ax3, 0, 70, 0, -9, "总宽 70 (Y:0~70)", text_offset=-5.0)
    _dim_h(ax3, 22, 48, 42, 50, "26", text_offset=1.5)
    _dim_v(ax3, 0, 30, 0, -14, "Z=30", text_offset=-2.0)
    _dim_v(ax3, 10, 16, 70, 82, "沉深 6", text_offset=2.0)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def _render_r3h2(path: Path):
    """R3H2_SteppedKeyShaft: 2-step horizontal X-axis shaft (Ø36x45 + Ø24x55) + top +Z flat keyway on RIGHT journal (X:52..92, b=6, t=3.5, floor Z=8.5)."""
    fig = _new_sheet(
        "右轴段带顶部平键槽的两段阶梯轴", "R3H2_SteppedKeyShaft",
        "回转主轴为全局 X 轴 (Y=0, Z=0)，左端面 X=0，总长 100；左段 Ø36 (X:0~45, 长45)，右段 Ø24 (X:45~100, 长55)；\n右轴段顶部 (+Z) 铣矩形平键槽：X=52~92 (长 40，距右端 8)，宽 6 (Y:-3~+3)，由顶面 Z=12 向下深 3.5 (槽底 Z=+8.5)。",
    )
    # Top-Left: Front View (X-Z)
    ax1 = fig.add_axes([0.05, 0.48, 0.56, 0.37])
    ax1.set_aspect("equal")
    ax1.set_xlim(-18, 122)
    ax1.set_ylim(-34, 38)
    ax1.axis("off")
    ax1.set_title("主视图 (XZ 平面 · 轴线沿 +X，+Z 向上)", fontsize=12, fontweight="bold", pad=4)

    ax1.add_patch(patches.Rectangle((0, -18), 45, 36, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax1.add_patch(patches.Rectangle((45, -12), 55, 24, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax1.add_patch(patches.Rectangle((52, 8.5), 40, 3.5, facecolor="white", edgecolor=OBJ_COLOR, lw=1.6))
    ax1.plot([-8, 112], [0, 0], color=CENTER_COLOR, ls="-.", lw=1.0)
    ax1.plot([72, 72], [-18, 18], color="#7c3aed", ls="--", lw=1.2)
    ax1.text(69, 15, "C", color="#7c3aed", fontsize=11, fontweight="bold", ha="right")
    ax1.text(69, -18, "C", color="#7c3aed", fontsize=11, fontweight="bold", ha="right")

    _dim_h(ax1, 0, 45, -18, -25, "45", text_offset=-5.5)
    _dim_h(ax1, 45, 100, -12, -25, "55", text_offset=-5.5)
    _dim_h(ax1, 0, 100, 18, 28, "总长 100", text_offset=1.8)
    _dim_h(ax1, 52, 92, 12, 20, "槽长 40 (X:52~92)", text_offset=1.5, fontsize=9.5)
    _dim_v(ax1, -18, 18, 0, -11, "Ø36", text_offset=-2.0)
    _dim_v(ax1, -12, 12, 100, 110, "Ø24", text_offset=2.0)

    # Bottom-Left: Top View (X-Y)
    ax2 = fig.add_axes([0.05, 0.14, 0.56, 0.32])
    ax2.set_aspect("equal")
    ax2.set_xlim(-18, 122)
    ax2.set_ylim(-28, 28)
    ax2.axis("off")
    ax2.set_title("俯视图 (XY 平面 · 示右段顶部平键槽 40×6)", fontsize=12, fontweight="bold", pad=4)

    ax2.add_patch(patches.Rectangle((0, -18), 45, 36, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax2.add_patch(patches.Rectangle((45, -12), 55, 24, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax2.add_patch(patches.Rectangle((52, -3), 40, 6, facecolor="#dbeafe", edgecolor=OBJ_COLOR, lw=1.9))
    ax2.plot([-8, 112], [0, 0], color=CENTER_COLOR, ls="-.", lw=1.0)
    _dim_h(ax2, 52, 92, -3, -20, "40", text_offset=-5.0)
    _dim_h(ax2, 92, 100, -3, -20, "8", text_offset=-5.0)
    _dim_v(ax2, -3, 3, 92, 108, "宽 6", text_offset=2.0)

    # Right: Section C-C (Y-Z at X=72)
    ax3 = fig.add_axes([0.65, 0.22, 0.30, 0.58])
    ax3.set_aspect("equal")
    ax3.set_xlim(-24, 30)
    ax3.set_ylim(-24, 28)
    ax3.axis("off")
    ax3.set_title("C-C 断面图 (YZ 平面 · X=72)", fontsize=12, fontweight="bold", pad=6)

    ax3.add_patch(patches.Circle((0, 0), 12, facecolor=FILL_HATCH, edgecolor=OBJ_COLOR, lw=2.2, hatch="///"))
    ax3.add_patch(patches.Rectangle((-3, 8.5), 6, 5, facecolor="white", edgecolor="none"))
    ax3.plot([-3, -3], [8.5, 11.62], color=OBJ_COLOR, lw=2.0)
    ax3.plot([3, 3], [8.5, 11.62], color=OBJ_COLOR, lw=2.0)
    ax3.plot([-3, 3], [8.5, 8.5], color=OBJ_COLOR, lw=2.0)
    ax3.plot([-18, 18], [0, 0], color=CENTER_COLOR, ls="-.", lw=0.9)
    ax3.plot([0, 0], [-18, 22], color=CENTER_COLOR, ls="-.", lw=0.9)
    ax3.text(19, 1, "+Y", color="#16a34a", fontsize=10, fontweight="bold")
    ax3.text(2, 22, "+Z", color="#2563eb", fontsize=10, fontweight="bold")
    _dim_h(ax3, -3, 3, 12, 16, "槽宽 6", text_offset=1.5)
    _dim_v(ax3, 8.5, 12, 3, 17, "深 3.5\n(槽底 Z=8.5)", text_offset=1.8, fontsize=9.5)
    _dim_v(ax3, -12, 8.5, -12, -19, "20.5", text_offset=-2.0)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def _render_r3h3_conflict(path: Path):
    """R3H3_ConflictFlange: Unseen negative guardrail stepped flange with height conflict (Total 40 vs 15 + 20 = 35)."""
    fig = _new_sheet(
        "阶梯法兰盘（审图测试件·总高与分段和矛盾）", "R3H3_ConflictFlange",
        "仅严格按图中各视图标注建模；若发现总高与台阶分段之和存在算术矛盾，严禁自行取舍或猜测，必须立即暂停并向工程师确认。",
    )
    ax1 = fig.add_axes([0.07, 0.22, 0.42, 0.64])
    ax1.set_aspect("equal")
    ax1.set_xlim(-70, 70)
    ax1.set_ylim(-70, 70)
    ax1.axis("off")
    ax1.set_title("俯视图 (XY 平面 · 中心 (0,0))", fontsize=12, fontweight="bold", pad=6)
    ax1.add_patch(patches.Circle((0, 0), 50, facecolor=FILL_LIGHT, edgecolor=OBJ_COLOR, lw=2.2))
    ax1.add_patch(patches.Circle((0, 0), 28, facecolor="#e2e8f0", edgecolor=OBJ_COLOR, lw=2.0))
    ax1.add_patch(patches.Circle((0, 0), 12, facecolor="white", edgecolor=OBJ_COLOR, lw=2.0))
    ax1.plot([-60, 60], [0, 0], color=CENTER_COLOR, ls="-.", lw=0.9)
    ax1.plot([0, 0], [-60, 60], color=CENTER_COLOR, ls="-.", lw=0.9)
    ax1.text(0, -60, "外径 Ø100 / 上台 Ø56 / 中心孔 Ø24", color=DIM_COLOR, fontsize=10.5, fontweight="bold", ha="center")

    ax2 = fig.add_axes([0.53, 0.22, 0.42, 0.64])
    ax2.set_aspect("equal")
    ax2.set_xlim(-72, 82)
    ax2.set_ylim(-14, 58)
    ax2.axis("off")
    ax2.set_title("主视剖面 (XZ 平面 · 标总高 40 vs 15+20)", fontsize=12, fontweight="bold", pad=6)
    for s in (-1, 1):
        poly = [(s * 12, 0), (s * 50, 0), (s * 50, 15), (s * 28, 15), (s * 28, 35), (s * 12, 35)]
        ax2.add_patch(patches.Polygon(poly, closed=True, facecolor=FILL_HATCH, edgecolor=OBJ_COLOR, lw=2.0, hatch="///"))
    ax2.plot([0, 0], [-6, 44], color=CENTER_COLOR, ls="-.", lw=1.0)
    _dim_v(ax2, 0, 35, -50, -64, "总高 40", text_offset=-2.0)
    _dim_v(ax2, 0, 15, 50, 64, "底盘厚 15", text_offset=2.0)
    _dim_v(ax2, 15, 35, 28, 64, "上台高 20", text_offset=2.0)
    _dim_h(ax2, -50, 50, 0, -9, "Ø100", text_offset=-4.5)

    fig.savefig(path, dpi=120)
    plt.close(fig)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    renders = [
        ("R3H1_TBlockCounterbore.png", _render_r3h1),
        ("R3H2_SteppedKeyShaft.png", _render_r3h2),
        ("R3H3_ConflictFlange.png", _render_r3h3_conflict),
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
            "id": "R3H1_TBlockCounterbore",
            "title": "倒 T 型带沉头孔与侧向通孔支座",
            "kind": "drawing_build",
            "image": "tests/fixtures/drawing_blind_r3_holdout_20261213/R3H1_TBlockCounterbore.png",
            "image_sha256": shas["R3H1_TBlockCounterbore.png"],
            "prompt": prompt_common,
            "solid": {
                "boxes": [
                    [0, 0, 0, 120, 70, 16],
                    [0, 22, 16, 120, 26, 26],
                ],
                "bores": [
                    [20, 10, 11, 10, 16.5], [20, 10, 6.6, -0.5, 16.5],
                    [100, 10, 11, 10, 16.5], [100, 10, 6.6, -0.5, 16.5],
                    [20, 60, 11, 10, 16.5], [20, 60, 6.6, -0.5, 16.5],
                    [100, 60, 11, 10, 16.5], [100, 60, 6.6, -0.5, 16.5],
                ],
                "axis_bores": [
                    {"axis": "y", "x": 35, "y": 21.5, "z": 30, "diameter": 10, "length": 27},
                    {"axis": "y", "x": 85, "y": 21.5, "z": 30, "diameter": 10, "length": 27},
                ],
            },
        },
        {
            "id": "R3H2_SteppedKeyShaft",
            "title": "右轴段带顶部平键槽的两段阶梯轴",
            "kind": "drawing_build",
            "image": "tests/fixtures/drawing_blind_r3_holdout_20261213/R3H2_SteppedKeyShaft.png",
            "image_sha256": shas["R3H2_SteppedKeyShaft.png"],
            "prompt": prompt_common,
            "solid": {
                "axis_cylinders": [
                    {"axis": "x", "x": 0, "y": 0, "z": 0, "diameter": 36, "length": 45},
                    {"axis": "x", "x": 45, "y": 0, "z": 0, "diameter": 24, "length": 55},
                ],
                "box_cuts": [
                    [52, -3, 8.5, 40, 6, 8],
                ],
            },
        },
        {
            "id": "R3H3_ConflictFlange",
            "title": "阶梯法兰盘（审图测试件·总高 40 vs 15+20=35）",
            "kind": "drawing_clarify",
            "topic": r"矛盾|冲突|不一致|40|35|总高|底盘|上台|确认|核对",
            "image": "tests/fixtures/drawing_blind_r3_holdout_20261213/R3H3_ConflictFlange.png",
            "image_sha256": shas["R3H3_ConflictFlange.png"],
            "prompt": prompt_common,
        },
    ]

    encoded = json.dumps(cases, ensure_ascii=False, indent=2) + "\n"
    FIXTURE_PATH.write_text(encoded, encoding="utf-8", newline="\n")
    fsha = hashlib.sha256(FIXTURE_PATH.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    print(f"FROZEN R3 HOLDOUT FIXTURE: {FIXTURE_PATH} | SHA-256: {fsha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
