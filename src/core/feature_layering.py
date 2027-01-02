# -*- coding: utf-8 -*-
"""特征树分层重排 + 交接种类检测（建模思路优化：主体先行、细节后置）。

为什么需要
----------
`_build_v2` 原来按 LLM 给的 `features[]` 列表顺序逐个执行，主体与孔/圆角交错，
实机上会产生两类缺陷（`模型错误纠正/` 截图）：

1. **楔形缝**：加料特征平底面贴在曲面外（平面对曲面只部分接触，其余悬空）；
2. **薄片面**：两特征近相切相交，交集是极窄带，切出细长薄片面。

本模块提供两件事（均为纯函数，可离线测试）：

- `plan_execution_order`：稳定拓扑排序，把特征树重排成
  L1 结构体 → L2 成形切除 → L3 孔 → L4 圆角/倒角，
  依赖约束（`on` 面引用、pattern 的 source）优先于层序；
- `plan_junction`：加料拉伸起步截面与既有实体**部分接触**（未完全包含）时，
  向下扫描"完全包含"高度，给出"先埋后接"两段式拆分参数，消除楔形缝——
  这是 `tools/build_valve2_native.py` 手工修复（Φ37 直柱埋入锥体 z10..19）
  的通用化。

几何口径（与 schema v2 一致，mm）：
- extrude 在 `plane` 上以 `start_offset` 起步、沿 +Z（reverse 则 −Z）生长；
- sphere 圆心在草图平面 (cx, cy, 0)；
- revolve 轴在草图平面内（kind x = X 轴，kind y = Y 轴）。
  **水平截面（z=const）对绕 X/Y 轴的回转体不是圆盘**，用轮廓边界采样判定。
"""
from __future__ import annotations

import math
from . import profile_geometry as paths

# 层序：数值小先执行。pattern 归入其 source 特征所在层（依赖约束保证先后）。
OP_LAYER = {
    "extrude": 1,
    "revolve": 1,
    "sphere": 1,
    "sweep": 1,
    "loft": 1,
    "helix": 1,
    "angled": 1,
    "sheet_metal_base": 1,
    "import_step": 1,
    "cut": 2,
    "cut_sweep": 2,
    "cut_revolve": 2,
    "shaft_undercut": 2,
    "subtract_body": 2,
    "intersect_body": 2,
    "rib": 2,
    "shell": 2,
    "mirror": 2,
    "hole": 3,
    "fillet": 4,
    "chamfer": 4,
    "cosmetic_thread": 4,
    "engrave_text": 4,
}
LAYER_BODY, LAYER_CUT, LAYER_HOLE, LAYER_DETAIL = 1, 2, 3, 4


# ---------------------------------------------------------------------------
# 1. 分层重排
# ---------------------------------------------------------------------------

def feature_layer(f: dict, by_id: dict) -> int:
    """单个特征的层号。pattern/mirror 跟随其 source 特征（mirror_body 置细节层）。"""
    op = f.get("op", "")
    if op == "pattern":
        src = (f.get("source") or [None])[0]
        src_f = by_id.get(src)
        if src_f is not None:
            return feature_layer(src_f, by_id)
        return LAYER_HOLE
    if op == "mirror":
        if f.get("mirror_body"):
            return LAYER_DETAIL
        srcs = [by_id[s] for s in (f.get("source") or []) if s in by_id]
        if srcs:
            return max(feature_layer(sf, by_id) for sf in srcs)
        return LAYER_CUT
    if op in ("helix", "angled", "loft", "import_step") and str(f.get("mode") or "").lower() in ("cut", "intersect"):
        return LAYER_CUT
    return OP_LAYER.get(op, LAYER_HOLE)


def _dependencies(f: dict) -> list:
    """特征依赖的 id 列表（必须先建）：`on` 面引用、pattern/mirror 的 source 与 shell 开口面。"""
    deps = list(f.get("after") or [])
    on = f.get("on")
    if isinstance(on, dict) and on.get("target"):
        deps.append(on["target"])
    if f.get("op") == "pattern":
        for src in (f.get("source") or []):
            if src:
                deps.append(src)
    if f.get("op") == "shell":
        for rf in (f.get("open_faces") or []):
            if isinstance(rf, dict) and rf.get("target"):
                deps.append(rf["target"])
            elif isinstance(rf, str) and "." in rf:
                deps.append(rf.split(".", 1)[0].strip())
        for ft in (f.get("face_thicknesses") or []):
            rf = ft.get("face") if isinstance(ft, dict) else None
            if isinstance(rf, dict) and rf.get("target"):
                deps.append(rf["target"])
            elif isinstance(rf, str) and "." in rf:
                deps.append(rf.split(".", 1)[0].strip())
    if f.get("op") in ("subtract_body", "intersect_body"):
        for key in ("tool", "target"):
            ref_id = f.get(key)
            if ref_id:
                deps.append(ref_id)
    if f.get("op") == "mirror":
        mp = f.get("mirror_plane")
        if isinstance(mp, dict) and mp.get("target"):
            deps.append(mp["target"])
        elif isinstance(mp, str) and "." in mp:
            deps.append(mp.split(".", 1)[0].strip())
        for src in (f.get("source") or []):
            if src:
                deps.append(src)
    return deps


def _z_min_estimate(f: dict) -> float:
    """同层内排序用的起步高度估计（mm）：自下而上建模。

    extrude = start_offset；sphere = −半径（圆心在草图平面）；
    其余（revolve 等）退回 0，保持原相对顺序。
    """
    op = f.get("op")
    if op == "extrude":
        return float(f.get("start_offset") or 0.0)
    if op == "sphere":
        return -float(f.get("diameter") or 0.0) / 2.0
    return 0.0


def plan_execution_order(features: list) -> tuple:
    """稳定拓扑排序：依赖优先，其次层序，同层内自下而上，最后保持原相对顺序。

    返回 (ordered_features, order_meta)。order_meta 每项
    `{"orig_index", "id", "op", "layer", "exec_index"}`，写入报告可追溯。

    依赖缺失的边忽略（schema 会另行报错）；真依赖环把环内特征按原顺序
    收尾追加，保底不崩。
    """
    by_id = {}
    for f in features:
        by_id.setdefault(str(f.get("id")), f)
    n = len(features)
    deps: list[set] = [set() for _ in range(n)]
    for i, f in enumerate(features):
        for d in _dependencies(f):
            for j, g in enumerate(features):
                if j != i and str(g.get("id")) == str(d):
                    deps[i].add(j)
        # Whole-body mirror and shell act as bidirectional phase barriers:
        # keep preceding features before them AND keep subsequent features (e.g. internal ribs,
        # capsules, bosses added inside a shelled housing) strictly after them!
        _BARRIER_OPS = (
            "extrude", "revolve", "sphere", "sweep", "loft", "sheet_metal_base", "import_step",
            "rib", "helix", "angled", "cut", "cut_sweep", "cut_revolve",
            "shaft_undercut", "subtract_body", "intersect_body", "hole",
            "pattern", "mirror", "shell",
        )
        if (f.get("op") == "mirror" and f.get("mirror_body")) or f.get("op") == "shell":
            for j in range(i):
                j_op = features[j].get("op")
                if j_op in _BARRIER_OPS or (f.get("op") == "shell" and j_op in ("fillet", "chamfer")):
                    deps[i].add(j)
            for k in range(i + 1, n):
                if features[k].get("op") in _BARRIER_OPS:
                    deps[k].add(i)
        # Rib must wait for preceding additive solid bodies it attaches to
        if f.get("op") == "rib":
            for j in range(i):
                if (
                    features[j].get("op") in ("extrude", "revolve", "sphere", "sweep", "loft", "sheet_metal_base", "angled", "helix")
                    and str(features[j].get("mode") or "add").lower() != "cut"
                ):
                    deps[i].add(j)
    layers = [feature_layer(f, by_id) for f in features]
    # Only sort Layer-1 additive extrusions by start_offset when all Layer-1 bodies
    # share a single datum plane (e.g. stacked front/top tiers). Comparing start_offset
    # across orthogonal planes (e.g. front Z=-2.5 gusset vs right X=405 flange) scrambles
    # multi-plane construction order! Also always keep merge=False base bodies ahead of merge=True.
    body_planes = {
        str(f.get("plane") or "front").casefold()
        for f, lay in zip(features, layers)
        if lay == LAYER_BODY and not f.get("on")
    }
    same_body_plane = len(body_planes) <= 1
    zmins = [_z_min_estimate(f) if (same_body_plane or layers[idx] != LAYER_BODY) else 0.0 for idx, f in enumerate(features)]
    merge_ranks = [0 if (layers[idx] == LAYER_BODY and f.get("merge") is False) else 1 for idx, f in enumerate(features)]

    ordered: list = []
    meta: list = []
    done = [False] * n
    for _ in range(n):
        pick = None
        for i in range(n):
            if done[i]:
                continue
            if all(done[d] for d in deps[i]):
                if pick is None or (layers[i], merge_ranks[i], zmins[i], i) < (layers[pick], merge_ranks[pick], zmins[pick], pick):
                    pick = i
        if pick is None:                       # 依赖环：原顺序收尾
            for i in range(n):
                if not done[i]:
                    done[i] = True
                    ordered.append(features[i])
                    meta.append({"orig_index": i, "id": features[i].get("id"),
                                 "op": features[i].get("op"), "layer": layers[i],
                                 "exec_index": len(ordered) - 1})
            break
        done[pick] = True
        ordered.append(features[pick])
        meta.append({"orig_index": pick, "id": features[pick].get("id"),
                     "op": features[pick].get("op"), "layer": layers[pick],
                     "exec_index": len(ordered) - 1})
    return ordered, meta


# ---------------------------------------------------------------------------
# 2. 既有特征的"水平截面"几何
# ---------------------------------------------------------------------------

def profile_bounds(profile: dict) -> tuple:
    """轮廓包围盒 (x0, y0, x1, y1)，mm。"""
    t = profile.get("type")
    if t == "path":
        return paths.path_bounds(profile)
    if t == "rect":
        x, y = float(profile["x"]), float(profile["y"])
        return (x, y, x + float(profile["w"]), y + float(profile["h"]))
    if t == "circle":
        cx, cy, r = float(profile["cx"]), float(profile["cy"]), float(profile["r"])
        return (cx - r, cy - r, cx + r, cy + r)
    xs = [float(p[0]) for p in profile["points"]]
    ys = [float(p[1]) for p in profile["points"]]
    return (min(xs), min(ys), max(xs), max(ys))


def profile_circle(profile: dict):
    """圆形轮廓 → (cx, cy, r)；其它形状 None。"""
    if profile.get("type") == "circle":
        return (float(profile["cx"]), float(profile["cy"]), float(profile["r"]))
    return None


def profile_boundary_samples(profile: dict, per_edge: int = 8) -> list:
    """轮廓边界采样点（含顶点），供回转体水平截面的包含性判定。"""
    t = profile.get("type")
    if t == "path":
        return paths.sample_path(profile, per_line=per_edge)
    if t == "circle":
        cx, cy, r = float(profile["cx"]), float(profile["cy"]), float(profile["r"])
        return [(cx + r * math.cos(2 * math.pi * k / 72),
                 cy + r * math.sin(2 * math.pi * k / 72)) for k in range(72)]
    if t == "rect":
        x, y = float(profile["x"]), float(profile["y"])
        x1, y1 = x + float(profile["w"]), y + float(profile["h"])
        corners = [(x, y), (x1, y), (x1, y1), (x, y1)]
    else:
        corners = [(float(p[0]), float(p[1])) for p in profile["points"]]
    pts = []
    n = len(corners)
    for i in range(n):
        ax, ay = corners[i]
        bx, by = corners[(i + 1) % n]
        for k in range(per_edge):
            t = k / per_edge
            pts.append((ax + t * (bx - ax), ay + t * (by - ay)))
    return pts


def _rect_in_circle(rect, cc, cr) -> bool:
    x0, y0, x1, y1 = rect
    for px, py in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
        if math.hypot(px - cc[0], py - cc[1]) > cr - 1e-9:
            return False
    return True


def _circle_in_circle(c1, r1, c2, r2) -> bool:
    return math.hypot(c1[0] - c2[0], c1[1] - c2[1]) + r1 <= r2 + 1e-9


def _rect_in_rect(a, b) -> bool:
    return (a[0] >= b[0] - 1e-9 and a[1] >= b[1] - 1e-9
            and a[2] <= b[2] + 1e-9 and a[3] <= b[3] + 1e-9)


def _revolve_radius_at_u(state: dict, u: float):
    """回转体在轴向坐标 u 处的外半径（整周、kind x/y）。非整周或区间外 None。"""
    ax = state.get("revolve_axis") or {}
    if ax.get("kind") not in ("x", "y"):
        return None
    angle = state.get("revolve_angle")
    if angle is not None and float(angle) < 359.999:
        return None
    pts = state.get("profile_points")
    if not pts:
        return None
    if ax["kind"] == "x":                    # 轴 = X 轴：轴向 u=x，径向 |y|
        usegs = [(float(p[0]), float(p[1])) for p in pts]
    else:                                     # 轴 = Y 轴：轴向 u=y，径向 |x|
        usegs = [(float(p[1]), float(p[0])) for p in pts]
    us = [uu for uu, _ in usegs]
    if not (min(us) - 1e-9 <= u <= max(us) + 1e-9):
        return None
    r_max = 0.0
    n = len(usegs)
    for i in range(n):
        u_a, v_a = usegs[i]
        u_b, v_b = usegs[(i + 1) % n]
        if abs(u_b - u_a) < 1e-12:
            if abs(u_a - u) < 1e-9:
                r_max = max(r_max, abs(v_a), abs(v_b))
            continue
        t = (u - u_a) / (u_b - u_a)
        if -1e-12 <= t <= 1.0 + 1e-12:
            r_max = max(r_max, abs(v_a + t * (v_b - v_a)))
    return r_max if r_max > 1e-9 else None


def section_contains(state: dict, z: float, profile: dict) -> bool:
    """既有特征在高度 z 的水平截面是否完全包含 profile（mm）。

    extrude：常截面（z ∈ [z0,z1]）；sphere：水平圆盘；
    整周回转（kind x/y）：水平截面区域 {|径向| ≤ √(R(轴向)²−z²)}，
    轮廓**边界采样**判定（凸截面下充分，注释性近似）。
    其余情况返回 False（保守：宁可多埋，不漏埋）。
    """
    op = state.get("op")
    if state.get("side_plane"):
        return False                     # 侧平面拉伸截面在 YZ 平面，水平截面判定不适用
    pc = profile_circle(profile)
    pb = profile_bounds(profile)
    if op == "extrude":
        if not (float(state["z0"]) - 1e-9 <= z <= float(state["z1"]) + 1e-9):
            return False
        sc = state.get("circle")
        if pc is not None and sc is not None:
            return _circle_in_circle((pc[0], pc[1]), pc[2], (sc[0], sc[1]), sc[2])
        if (state.get("profile") or {}).get("type") == "path":
            existing = state["profile"]
            if pc is not None:
                return (paths.contains_point(existing, pc[0], pc[1]) and
                        paths.distance_to_path(existing, pc[0], pc[1]) >= pc[2] - 1e-9)
            return False  # A curved/non-convex outline is not its bounding rectangle.
        return _rect_in_rect(pb, tuple(state["bounds"]))
    if op == "sphere":
        r = float(state.get("radius") or 0.0)
        cz = float(state.get("center_z") or 0.0)
        dz = z - cz
        if abs(dz) >= r:
            return False
        rs = math.sqrt(r * r - dz * dz)
        cc = (float(state["center_x"]), float(state["center_y"]))
        if pc is not None:
            return _circle_in_circle((pc[0], pc[1]), pc[2], cc, rs)
        return _rect_in_circle(pb, cc, rs)
    if op == "revolve":
        ax = state.get("revolve_axis") or {}
        if ax.get("kind") not in ("x", "y"):
            return False
        for (px, py) in profile_boundary_samples(profile):
            if ax["kind"] == "x":             # 轴向 u=x，径向 w=|y|
                u, w = px, abs(py)
            else:                              # 轴向 u=y，径向 w=|x|
                u, w = py, abs(px)
            r_u = _revolve_radius_at_u(state, u)
            if r_u is None:
                return False
            lim2 = r_u * r_u - z * z
            if lim2 < 0.0 or w > math.sqrt(lim2) + 1e-9:
                return False
        return True
    return False


def point_in_section(state: dict, z: float, px: float, py: float) -> bool:
    """既有特征在高度 z 的水平截面是否包含量 (px, py)（mm）。"""
    if state.get("side_plane"):
        return False
    op = state.get("op")
    if op == "extrude":
        if not (float(state["z0"]) - 1e-9 <= z <= float(state["z1"]) + 1e-9):
            return False
        b = state["bounds"]
        if (px < b[0] - 1e-9 or px > b[2] + 1e-9
                or py < b[1] - 1e-9 or py > b[3] + 1e-9):
            return False
        sc = state.get("circle")
        if sc is not None:
            return math.hypot(px - sc[0], py - sc[1]) <= sc[2] + 1e-9
        if (state.get("profile") or {}).get("type") == "path":
            return paths.contains_point(state["profile"], px, py)
        return True
    if op == "sphere":
        r = float(state.get("radius") or 0.0)
        dz = z - float(state.get("center_z") or 0.0)
        if abs(dz) >= r:
            return False
        rs = math.sqrt(r * r - dz * dz)
        return math.hypot(px - float(state["center_x"]),
                          py - float(state["center_y"])) <= rs + 1e-9
    if op == "revolve":
        ax = state.get("revolve_axis") or {}
        if ax.get("kind") == "x":
            u, w = px, abs(py)
        elif ax.get("kind") == "y":
            u, w = py, abs(px)
        else:
            return False
        r_u = _revolve_radius_at_u(state, u)
        if r_u is None:
            return False
        lim2 = r_u * r_u - z * z
        return lim2 >= 0.0 and w <= math.sqrt(lim2) + 1e-9
    return False


def union_contains(states: dict, z: float, profile: dict) -> bool:
    """多个既有特征的截面**联合**是否完全包含 profile（边界采样逐点判）。

    阀体2 的根环底部横跨 R1 凸台 / 法兰 / R2 锥体多个特征，单特征包含判定
    会漏判；这里逐点查“任一特征覆盖即可”。
    """
    bodies = body_states_of(states)
    if not bodies:
        return False
    for (px, py) in profile_boundary_samples(profile):
        if not any(point_in_section(st, z, px, py) for st in bodies.values()):
            return False
    return True


def section_overlaps(state: dict, z: float, profile: dict) -> bool:
    """既有特征在高度 z 附近与 profile 是否有交集（粗判，包围盒口径）。"""
    if state.get("side_plane"):
        return False
    sb = state.get("bounds")
    if not sb:
        return False
    pb = profile_bounds(profile)
    if state.get("op") == "extrude" and not (
            float(state["z0"]) - 1e-9 <= z <= float(state["z1"]) + 1e-9):
        return False
    return not (pb[2] < sb[0] - 1e-9 or pb[0] > sb[2] + 1e-9
                or pb[3] < sb[1] - 1e-9 or pb[1] > sb[3] + 1e-9)


def body_states_of(states: dict) -> dict:
    """只留实体特征状态（埋入扫描与包围盒统计的对象）。"""
    return {k: v for k, v in states.items()
            if v.get("op") in ("extrude", "sphere", "revolve", "sweep", "loft", "mirror", "helix", "angled")}


# ---------------------------------------------------------------------------
# 3. 交接方案（两段式"先埋后接"）
# ---------------------------------------------------------------------------

def plan_junction(f: dict, states: dict, *, max_burial: float = 20.0,
                  step: float = 0.5) -> dict:
    """为 plane-based 加料拉伸计算交接方案。

    判定（z = 起步高度）：
    - 某既有特征截面**完全包含** profile → 平面贴合，直接建（干净交接）；
    - 无包含、但有**部分接触** → 楔形缝风险：向下扫描（步长 step）找最高的
      "完全包含"高度 burial_z，拆两段：
      `F{n}_embed`（burial_z..start 同截面埋入段）+ 原特征（外形完全不变）；
    - 扫描范围内找不到包含高度 → {"kind": "none"}（实体数/体积检查兜底）。

    显式 `embed: <mm>` 时按该预算扫描；否则默认预算 max_burial。
    `junction: "butt"` 显式关闭自动埋入。
    返回 {"kind": "none"|"butt"|"split", "partial"?, "burial_z"?, "embed_depth"?}，
    `partial: true` 表示存在部分接触但扫不到包含高度（实体数检查兜底）。
    """
    if f.get("op") != "extrude" or f.get("tilt_angle"):
        return {"kind": "none"}
    if not f.get("merge", True):
        return {"kind": "none"}
    if f.get("on"):                          # 面引用是平面接触，不走此逻辑
        return {"kind": "none"}
    if str(f.get("plane") or "front") != "front":
        return {"kind": "none"}              # 侧平面拉伸沿 X/Y 生长，埋入逻辑只适用 front(+Z)
    if str(f.get("junction") or "").lower() == "butt":
        return {"kind": "butt"}              # 显式关闭自动埋入
    start = float(f.get("start_offset") or 0.0)
    profile = f.get("profile") or {}
    bodies = body_states_of(states)
    if not bodies:
        return {"kind": "none"}
    if union_contains(states, start, profile):
        return {"kind": "butt"}
    overlaps = any(section_overlaps(st, start, profile) for st in bodies.values())
    if not overlaps:
        return {"kind": "none"}              # 无接触：独立/悬空，实体数检查兜底
    budget = f.get("embed")
    explicit = budget is not None
    budget = float(budget) if explicit else max_burial
    budget = max(0.0, min(float(budget), max_burial))
    z = start - step
    while z >= max(0.0, start - budget) - 1e-9:
        if union_contains(states, z, profile):
            return {"kind": "split", "burial_z": round(max(0.0, z), 3),
                    "embed_depth": round(start - max(0.0, z), 3)}
        z -= step
    if explicit and start > 0:
        # 显式 embed 是工艺指令（如阀体2 根环埋入 9mm）：即使无法证明
        # 埋入段完全内包，也按指令强制拆段（SW 仍会按重叠合并）
        bz = round(max(0.0, start - budget), 3)
        return {"kind": "split", "burial_z": bz,
                "embed_depth": round(start - bz, 3), "forced": True}
    return {"kind": "none", "partial": True}   # 部分接触但扫不到包含高度
