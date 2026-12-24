# -*- coding: utf-8 -*-
"""Generate the frozen unseen R11.6 engineering drawing fixture `H6_DualFacePocketBlock.png`.

Part: H6_DualFacePocketBlock (120 x 76 x 24 mm, 45# steel Q&T)
  - Outer envelope: X in [0, 120], Y in [0, 76], Z in [0, 24]
  - Top face (+Z, Z=24):
      * 2x counterbored through holes along centerline Y=38 at X=20 and X=100 (pitch 80):
        through bore Ø10 + top counterbore Ø16 x depth 8 (Z=16..24)
      * 1x centered rectangular blind pocket: 48 x 32 mm (X in [36, 84], Y in [22, 54]),
        depth 7 mm from top face (Z=17..24, floor Z=17)
  - Right side face (+X, X=120):
      * 1x horizontal blind hole Ø8 x depth 11 mm (X in [109, 120]) at Y=38, Z=10
  - No chamfers / no fillets (sharp deburred edges).

Uses real GB orthographic dimensioning (Top View + Section A-A + Right View) without coordinate
cheat-bubbles, testing genuine multi-view engineering drawing generalization.
"""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Polygon, Rectangle

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "tests" / "fixtures" / "holdout_blind_r11_20261215"
OUT_PNG = OUT_DIR / "H6_DualFacePocketBlock.png"


def _dim_h(ax, x1: float, x2: float, y_feat: float, y_dim: float, label: str, *, color: str = "#1650a8", text_dy: float = 1.8):
    ax.plot([x1, x1], [y_feat, y_dim + (2.0 if y_dim > y_feat else -2.0)], color=color, lw=0.9)
    ax.plot([x2, x2], [y_feat, y_dim + (2.0 if y_dim > y_feat else -2.0)], color=color, lw=0.9)
    ax.annotate("", xy=(x1, y_dim), xytext=(x2, y_dim), arrowprops=dict(arrowstyle="<->", color=color, lw=1.1, mutation_scale=11))
    ax.text(0.5 * (x1 + x2), y_dim + text_dy, label, color=color, fontsize=10.2, fontweight="bold", ha="center", va="bottom" if text_dy >= 0 else "top")


def _dim_v(ax, y1: float, y2: float, x_feat: float, x_dim: float, label: str, *, color: str = "#1650a8", text_dx: float = 2.0, ha: str = "left"):
    ax.plot([x_feat, x_dim + (2.0 if x_dim > x_feat else -2.0)], [y1, y1], color=color, lw=0.9)
    ax.plot([x_feat, x_dim + (2.0 if x_dim > x_feat else -2.0)], [y2, y2], color=color, lw=0.9)
    ax.annotate("", xy=(x_dim, y1), xytext=(x_dim, y2), arrowprops=dict(arrowstyle="<->", color=color, lw=1.1, mutation_scale=11))
    ax.text(x_dim + text_dx, 0.5 * (y1 + y2), label, color=color, fontsize=10.2, fontweight="bold", ha=ha, va="center")


def generate_h6_drawing(out_path: Path = OUT_PNG) -> Path:
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    fig = plt.figure(figsize=(16.5, 10.5), dpi=180, facecolor="white")
    ax = fig.add_axes([0.02, 0.02, 0.96, 0.96])
    ax.set_xlim(0, 330)
    ax.set_ylim(0, 210)
    ax.set_aspect("equal")
    ax.axis("off")

    # Outer sheet border + title bar + bottom technical note bar
    ax.add_patch(Rectangle((4, 4), 322, 202, fill=False, ec="#111111", lw=1.8))
    ax.plot([4, 326], [193, 193], color="#666666", lw=0.9)
    ax.plot([4, 326], [24, 24], color="#666666", lw=0.9)

    ax.text(9, 198.5, "机械零件工程图 · H6_DualFacePocketBlock · 多向加工沉孔型腔阀块", fontsize=13.2, fontweight="bold", va="center", color="#111111")
    ax.text(321, 198.5, "单位: mm  |  第一角投影 (GB/T 4458)  |  材料: 45 钢(调质)  |  无倒角/无圆角", fontsize=10.0, va="center", ha="right", color="#333333")

    # =========================================================================
    # VIEW 1 (Left): TOP VIEW (XY Plane, Top Face Z=24), scale 1:1 -> origin at (30, 56)
    # =========================================================================
    ox, oy = 30.0, 56.0
    W, H = 120.0, 76.0
    ax.text(ox + W / 2, oy + H + 52.0, "俯视图（XY 平面 · 顶面 Z=24）", fontsize=12, fontweight="bold", ha="center", color="#111111")

    # Outer contour
    ax.add_patch(Rectangle((ox, oy), W, H, fill=False, ec="#111111", lw=2.0))
    # Centered rectangular top pocket: X=[36..84] (48), Y=[22..54] (32)
    ax.add_patch(Rectangle((ox + 36, oy + 22), 48, 32, fill=True, fc="#f6f9ff", ec="#111111", lw=1.6))

    # Centerlines
    ax.plot([ox - 5, ox + W + 5], [oy + 38, oy + 38], color="#c0392b", lw=0.9, ls="-.")
    ax.plot([ox + 60, ox + 60], [oy - 4, oy + H + 4], color="#c0392b", lw=0.8, ls="-.")

    # 2x counterbored through holes at (20, 38) and (100, 38): Ø10 through + Ø16 CB
    for hx in (20.0, 100.0):
        ax.add_patch(Circle((ox + hx, oy + 38), 8.0, fill=False, ec="#111111", lw=1.5))
        ax.add_patch(Circle((ox + hx, oy + 38), 5.0, fill=False, ec="#111111", lw=1.3))
        ax.plot([ox + hx, ox + hx], [oy + 27, oy + 49], color="#c0392b", lw=0.8, ls="-.")

    # Hidden dashed lines for right-side +X horizontal blind hole: Ø8, depth 11 (X=109..120), Y=34..42
    ax.plot([ox + 109, ox + 120], [oy + 34, oy + 34], color="#9a3412", lw=1.1, ls="--")
    ax.plot([ox + 109, ox + 120], [oy + 42, oy + 42], color="#9a3412", lw=1.1, ls="--")
    ax.plot([ox + 109, ox + 109], [oy + 34, oy + 42], color="#9a3412", lw=1.1, ls="--")

    # Section A-A cut plane markers cleanly outside contour (vertical arrows + A above cut line so zero overlap!)
    ax.plot([ox - 9, ox - 1], [oy + 38, oy + 38], color="#7d26cd", lw=2.0)
    ax.annotate("", xy=(ox - 6, oy + 47), xytext=(ox - 6, oy + 38), arrowprops=dict(arrowstyle="->", color="#7d26cd", lw=1.5))
    ax.text(ox - 6, oy + 48.5, "A", color="#7d26cd", fontsize=11.0, fontweight="bold", ha="center", va="bottom")

    ax.plot([ox + W + 1, ox + W + 9], [oy + 38, oy + 38], color="#7d26cd", lw=2.0)
    ax.annotate("", xy=(ox + W + 6, oy + 47), xytext=(ox + W + 6, oy + 38), arrowprops=dict(arrowstyle="->", color="#7d26cd", lw=1.5))
    ax.text(ox + W + 6, oy + 48.5, "A", color="#7d26cd", fontsize=11.0, fontweight="bold", ha="center", va="bottom")

    # Coordinate origin O(0,0,0) triad at bottom-left corner
    ax.annotate("", xy=(ox + 17, oy), xytext=(ox, oy), arrowprops=dict(arrowstyle="->", color="#d62828", lw=1.9))
    ax.annotate("", xy=(ox, oy + 17), xytext=(ox, oy), arrowprops=dict(arrowstyle="->", color="#1f8a3b", lw=1.9))
    ax.text(ox + 18, oy - 3.3, "+X", color="#d62828", fontsize=9.5, fontweight="bold")
    ax.text(ox - 5.2, oy + 16, "+Y", color="#1f8a3b", fontsize=9.5, fontweight="bold")
    ax.text(ox - 2, oy - 6.8, "O(0,0,0)", color="#111111", fontsize=9.5, fontweight="bold", ha="center")

    # Clean GB Dimension lines on Top View (zero overlaps!)
    _dim_h(ax, ox, ox + 120, oy + H, oy + H + 19, "120")
    _dim_h(ax, ox + 20, ox + 100, oy + H, oy + H + 10, "80")
    _dim_h(ax, ox, ox + 20, oy + H, oy + H + 10, "20")
    _dim_h(ax, ox + 36, ox + 84, oy + 22, oy - 13, "型腔宽 48", text_dy=-5.8)
    _dim_h(ax, ox, ox + 36, oy, oy - 13, "36", text_dy=-5.8)
    _dim_v(ax, oy, oy + 76, ox + W, ox + W + 24, "76")
    _dim_v(ax, oy, oy + 38, ox, ox - 15, "38", text_dx=-1.8, ha="right")
    _dim_v(ax, oy + 22, oy + 54, ox + 84, ox + W + 12, "32")
    _dim_v(ax, oy, oy + 22, ox + 84, ox + W + 12, "22")

    # Leaders placed cleanly in open whitespace ABOVE 120 dim line, BELOW Top View title (zero crossing!)
    ax.annotate(
        "2×沉头通孔: 通孔 Ø10\n顶面沉孔 Ø16 × 深 8",
        xy=(ox + 20, oy + 38 + 8.0),
        xytext=(ox + 2, oy + H + 34),
        fontsize=9.2, fontweight="bold", color="#1650a8",
        bbox=dict(boxstyle="round,pad=0.32", fc="#ffffff", ec="#1650a8", lw=1.0),
        arrowprops=dict(arrowstyle="->", color="#1650a8", lw=1.15),
    )
    ax.annotate(
        "顶面矩形盲型腔\n48 × 32 × 深 7 (留底 17)",
        xy=(ox + 66, oy + 54),
        xytext=(ox + 68, oy + H + 34),
        fontsize=9.2, fontweight="bold", color="#0f6b47",
        bbox=dict(boxstyle="round,pad=0.32", fc="#ffffff", ec="#0f6b47", lw=1.0),
        arrowprops=dict(arrowstyle="->", color="#0f6b47", lw=1.15),
    )

    # =========================================================================
    # VIEW 2 (Top-Right): SECTION A-A (XZ Plane at Y=38), scale 1:1 -> origin at (186, 130)
    # =========================================================================
    sx, sy = 186.0, 130.0
    T = 24.0
    ax.text(sx + W / 2, sy + T + 30.0, "A-A 全剖视图（沿 Y=38，XZ 平面）", fontsize=12, fontweight="bold", ha="center", color="#111111")

    p1 = [(sx + 0, sy + 0), (sx + 15, sy + 0), (sx + 15, sy + 16), (sx + 12, sy + 16), (sx + 12, sy + 24), (sx + 0, sy + 24)]
    p2 = [
        (sx + 25, sy + 0), (sx + 95, sy + 0), (sx + 95, sy + 16), (sx + 92, sy + 16),
        (sx + 92, sy + 24), (sx + 84, sy + 24), (sx + 84, sy + 17), (sx + 36, sy + 17),
        (sx + 36, sy + 24), (sx + 28, sy + 24), (sx + 28, sy + 16), (sx + 25, sy + 16),
    ]
    p3 = [
        (sx + 105, sy + 0), (sx + 120, sy + 0), (sx + 120, sy + 6), (sx + 109, sy + 6),
        (sx + 109, sy + 14), (sx + 120, sy + 14), (sx + 120, sy + 24), (sx + 108, sy + 24),
        (sx + 108, sy + 16), (sx + 105, sy + 16),
    ]
    for pts in (p1, p2, p3):
        ax.add_patch(Polygon(pts, closed=True, facecolor="#ffffff", edgecolor="#111111", lw=1.7, hatch="////"))

    ax.plot([sx + 15, sx + 25], [sy + 0, sy + 0], color="#111111", lw=1.2)
    ax.plot([sx + 95, sx + 105], [sy + 0, sy + 0], color="#111111", lw=1.2)
    ax.plot([sx + 12, sx + 28], [sy + 24, sy + 24], color="#111111", lw=1.0)
    ax.plot([sx + 92, sx + 108], [sy + 24, sy + 24], color="#111111", lw=1.0)
    ax.plot([sx + 36, sx + 84], [sy + 24, sy + 24], color="#111111", lw=1.0)
    for hx in (20.0, 100.0):
        ax.plot([sx + hx, sx + hx], [sy - 4, sy + T + 4], color="#c0392b", lw=0.8, ls="-.")
    ax.plot([sx + 104, sx + 124], [sy + 10, sy + 10], color="#c0392b", lw=0.8, ls="-.")

    ax.annotate("", xy=(sx, sy + 15), xytext=(sx, sy), arrowprops=dict(arrowstyle="->", color="#1d4ed8", lw=1.7))
    ax.text(sx - 4.8, sy + 12.5, "+Z", color="#1d4ed8", fontsize=9.2, fontweight="bold", ha="right")
    ax.text(sx - 1.5, sy - 5.2, "Z=0", color="#111111", fontsize=8.8, fontweight="bold", ha="center")

    _dim_h(ax, sx + 12, sx + 28, sy + T, sy + T + 10, "Ø16")
    _dim_h(ax, sx + 15, sx + 25, sy, sy - 10, "Ø10", text_dy=-5.5)
    _dim_v(ax, sy + 16, sy + 24, sx + 12, sx - 11, "深 8", text_dx=-1.8, ha="right")
    _dim_v(ax, sy + 17, sy + 24, sx + 54, sx + 54, "型腔深 7", color="#0f6b47", text_dx=2.5)
    _dim_v(ax, sy, sy + 24, sx + W, sx + W + 6.5, "24", text_dx=2.0)
    _dim_h(ax, sx + 109, sx + 120, sy + 6, sy - 10, "侧孔深 11", color="#9a3412", text_dy=-5.5)

    # =========================================================================
    # VIEW 3 (Bottom-Right): RIGHT SIDE VIEW (Looking at +X face X=120, YZ Plane) -> origin at (204, 49)
    # =========================================================================
    rx, ry = 204.0, 49.0
    ax.text(rx + H / 2, ry + T + 24.0, "右视图（+X 端面 X=120，YZ 平面）", fontsize=12, fontweight="bold", ha="center", color="#111111")
    ax.add_patch(Rectangle((rx, ry), H, T, fill=False, ec="#111111", lw=1.9))
    ax.add_patch(Circle((rx + 38, ry + 10), 4.0, fill=True, fc="#fff7ed", ec="#9a3412", lw=1.6))
    ax.plot([rx + 30, rx + 46], [ry + 10, ry + 10], color="#c0392b", lw=0.8, ls="-.")
    ax.plot([rx + 38, rx + 38], [ry - 3, ry + T + 3], color="#c0392b", lw=0.8, ls="-.")
    ax.plot([rx + 22, rx + 54], [ry + 17, ry + 17], color="#444444", lw=1.0, ls="--")
    ax.plot([rx + 22, rx + 22], [ry + 17, ry + 24], color="#444444", lw=1.0, ls="--")
    ax.plot([rx + 54, rx + 54], [ry + 17, ry + 24], color="#444444", lw=1.0, ls="--")

    _dim_h(ax, rx, rx + 38, ry, ry - 9.5, "Y=38", color="#9a3412", text_dy=-5.5)
    _dim_v(ax, ry, ry + 10, rx + H, rx + H + 9, "Z=10", color="#9a3412")
    ax.annotate(
        "右侧面(+X, X=120)盲孔\nØ8 × 深 11 (沿 -X 至 X=109)",
        xy=(rx + 38 + 3.0, ry + 10 + 3.0),
        xytext=(rx + 46, ry + T + 6.5),
        fontsize=9.0, fontweight="bold", color="#9a3412",
        bbox=dict(boxstyle="round,pad=0.3", fc="#ffffff", ec="#9a3412", lw=1.0),
        arrowprops=dict(arrowstyle="->", color="#9a3412", lw=1.2),
    )

    # Bottom technical requirements block
    ax.text(
        9, 14.0,
        "技术要求：1. 世界原点 O(0,0,0) 在底面左下角（X∈[0,120], Y∈[0,76], Z∈[0,24]）；"
        "2. 顶面(Z=24)加工 2×阶梯沉头通孔（Ø10 贯通 + Ø16×深 8）与居中矩形盲型腔（48×32×深 7）；\n"
        "3. 右侧面(X=120)在 Y=38, Z=10 处沿 -X 钻入盲孔 Ø8×深 11（平底，X=109..120）；"
        "4. 锐边去毛刺，严禁添加未标注的圆角或倒角。",
        fontsize=9.5, va="center", color="#222222", linespacing=1.45,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=180, facecolor="white")
    plt.close(fig)
    return out_path


if __name__ == "__main__":
    p = generate_h6_drawing()
    digest = sha256(p.read_bytes()).hexdigest()
    print(json.dumps({"path": str(p), "bytes": p.stat().st_size, "sha256": digest}, ensure_ascii=False))
