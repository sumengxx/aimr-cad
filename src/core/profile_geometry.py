# -*- coding: utf-8 -*-
"""Closed 2D line/arc paths in millimetres; sampling never defines CAD geometry."""
from __future__ import annotations

import math

TOL = 1e-6
TAU = 2 * math.pi


def _point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("座標必須是 [x,y]")
    if any(isinstance(v, bool) for v in value):
        raise ValueError("座標必須是有限數值")
    point = [float(v) for v in value]
    if not all(math.isfinite(v) for v in point):
        raise ValueError("座標必須是有限數值")
    return point


def segments(profile):
    start = tuple(profile["start"])
    for raw in profile["segments"]:
        end = tuple(raw["to"])
        item = {**raw, "start": start, "end": end}
        if raw["type"] == "arc":
            cx, cy = raw["center"]
            a = math.atan2(start[1] - cy, start[0] - cx)
            b = math.atan2(end[1] - cy, end[0] - cx)
            sweep = -((a - b) % TAU) if raw["clockwise"] else (b - a) % TAU
            item.update(radius=math.dist(start, raw["center"]), angle=a, sweep=sweep)
        yield item
        start = end


def _arc_fraction(arc, angle):
    delta = ((arc["angle"] - angle) % TAU if arc["sweep"] < 0
             else (angle - arc["angle"]) % TAU)
    # atan2 and modulo can place an identical start point just below 2*pi.
    if TAU - delta < 1e-10:
        delta = 0.0
    return delta / abs(arc["sweep"])


def _on_arc(arc, point, *, interior=False):
    cx, cy = arc["center"]
    if abs(math.dist(point, (cx, cy)) - arc["radius"]) > TOL:
        return False
    t = _arc_fraction(arc, math.atan2(point[1] - cy, point[0] - cx))
    return (1e-9 < t < 1 - 1e-9) if interior else (-1e-9 <= t <= 1 + 1e-9)


def _line_distance(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.dist(point, (a[0] + t * dx, a[1] + t * dy))


def distance_to_path(profile, x, y):
    point = (x, y)
    distances = []
    for seg in segments(profile):
        if seg["type"] == "line":
            distances.append(_line_distance(point, seg["start"], seg["end"]))
        else:
            cx, cy = seg["center"]
            angle = math.atan2(y - cy, x - cx)
            if _arc_fraction(seg, angle) <= 1 + 1e-9:
                distances.append(abs(math.dist(point, (cx, cy)) - seg["radius"]))
            else:
                distances.append(min(math.dist(point, seg["start"]), math.dist(point, seg["end"])))
    return min(distances)


def contains_point(profile, x, y):
    """Exact line/circle ray intersections, with lower endpoints included once."""
    if distance_to_path(profile, x, y) <= TOL:
        return True
    crossings = 0
    for seg in segments(profile):
        ax, ay = seg["start"]
        bx, by = seg["end"]
        if seg["type"] == "line":
            if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
                crossings += 1
            continue
        cx, cy = seg["center"]
        # Split only at analytic Y extrema. Each piece is monotone, so the
        # same half-open crossing rule as a line handles tangential endpoints
        # correctly. An interior tangency contributes zero or two crossings.
        cuts = [(0.0, ay), (1.0, by)]
        for theta, ordinate in ((math.pi / 2, cy + seg["radius"]),
                                (3 * math.pi / 2, cy - seg["radius"])):
            t = _arc_fraction(seg, theta)
            if 1e-9 < t < 1 - 1e-9:
                cuts.append((t, ordinate))
        cuts.sort()
        for (t0, y0), (t1, y1) in zip(cuts, cuts[1:]):
            if (y0 > y) == (y1 > y):
                continue
            mid = seg["angle"] + seg["sweep"] * (t0 + t1) / 2
            root = math.sqrt(max(0, seg["radius"] ** 2 - (y - cy) ** 2))
            hit_x = cx + (root if math.cos(mid) > 0 else -root)
            if hit_x > x:
                crossings += 1
    return bool(crossings % 2)


def extrema_points(profile, directions=((1, 0), (0, 1))):
    """Include analytic support points of arcs, not just their endpoints."""
    points = [tuple(profile["start"])]
    for seg in segments(profile):
        points.append(seg["end"])
        if seg["type"] != "arc":
            continue
        cx, cy = seg["center"]
        for vx, vy in directions:
            theta = math.atan2(vy, vx)
            for angle in (theta, theta + math.pi):
                if _arc_fraction(seg, angle) <= 1 + 1e-9:
                    points.append((cx + seg["radius"] * math.cos(angle),
                                   cy + seg["radius"] * math.sin(angle)))
    return points


def path_bounds(profile):
    pts = extrema_points(profile)
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def sample_path(profile, per_line=8, max_angle=5.0, sagitta=0.01):
    """Conservative-purpose samples for estimates only, with analytic extrema."""
    points = []
    for seg in segments(profile):
        local = []
        if seg["type"] == "line":
            n = max(1, per_line)
            for i in range(n):
                t = i / n
                local.append((t, tuple(a + t * (b - a) for a, b in zip(seg["start"], seg["end"]))))
        else:
            r = seg["radius"]
            step = min(math.radians(max_angle), 2 * math.acos(max(-1, 1 - min(sagitta / r, 1))))
            n = max(2, math.ceil(abs(seg["sweep"]) / max(step, 1e-6)))
            if n > 100000:
                raise ValueError("圓弧采樣預算超限，請縮小模型尺寸")
            cx, cy = seg["center"]
            for i in range(n):
                angle = seg["angle"] + seg["sweep"] * i / n
                local.append((i / n, (cx + r * math.cos(angle), cy + r * math.sin(angle))))
            for angle in (0, math.pi / 2, math.pi, 3 * math.pi / 2):
                t = _arc_fraction(seg, angle)
                if t < 1:
                    local.append((t, (cx + r * math.cos(angle), cy + r * math.sin(angle))))
        for _, point in sorted(local, key=lambda item: item[0]):
            if not points or math.dist(points[-1], point) > TOL:
                points.append(point)
    return points


def signed_area(profile):
    total = 0.0
    for seg in segments(profile):
        ax, ay = seg["start"]
        bx, by = seg["end"]
        if seg["type"] == "line":
            total += ax * by - ay * bx
        else:
            cx, cy = seg["center"]
            total += cx * (by - ay) - cy * (bx - ax) + seg["radius"] ** 2 * seg["sweep"]
    return total / 2


def _tangent(seg, at_end=False):
    if seg["type"] == "line":
        dx, dy = (b - a for a, b in zip(seg["start"], seg["end"]))
    else:
        point = seg["end"] if at_end else seg["start"]
        rx, ry = (p - c for p, c in zip(point, seg["center"]))
        sign = -1 if seg["clockwise"] else 1
        dx, dy = -ry * sign, rx * sign
    length = math.hypot(dx, dy)
    return dx / length, dy / length


def corner_points(profile):
    parts = list(segments(profile))
    return [part["end"] for i, part in enumerate(parts)
            if sum(a * b for a, b in zip(_tangent(part, True),
                   _tangent(parts[(i + 1) % len(parts)]))) < 1 - 1e-8]


def _intersections(a, b):
    """Return (intersection points, overlapping interiors) for trimmed segments."""
    if a["type"] == "arc" and b["type"] == "line":
        return _intersections(b, a)
    if a["type"] == "line" and b["type"] == "line":
        p, q = a["start"], b["start"]
        u = tuple(e - s for s, e in zip(p, a["end"]))
        v = tuple(e - s for s, e in zip(q, b["end"]))
        cross = lambda x, y: x[0] * y[1] - x[1] * y[0]
        det = cross(u, v)
        diff = tuple(y - x for x, y in zip(p, q))
        if abs(det) < 1e-12:
            pts = [x for x in (p, a["end"], q, b["end"])
                   if _line_distance(x, p, a["end"]) <= TOL and _line_distance(x, q, b["end"]) <= TOL]
            return pts, bool(pts and max(math.dist(x, pts[0]) for x in pts) > TOL)
        t, s = cross(diff, v) / det, cross(diff, u) / det
        return ([(p[0] + t * u[0], p[1] + t * u[1])] if -1e-9 <= t <= 1 + 1e-9
                and -1e-9 <= s <= 1 + 1e-9 else []), False
    if a["type"] == "line":
        p, e = a["start"], a["end"]
        dx, dy = e[0] - p[0], e[1] - p[1]
        fx, fy = p[0] - b["center"][0], p[1] - b["center"][1]
        aa, bb = dx * dx + dy * dy, 2 * (fx * dx + fy * dy)
        cc = fx * fx + fy * fy - b["radius"] ** 2
        disc = bb * bb - 4 * aa * cc
        if disc < -1e-8:
            return [], False
        roots = [(-bb + sign * math.sqrt(max(0, disc))) / (2 * aa) for sign in (-1, 1)]
        pts = [(p[0] + t * dx, p[1] + t * dy) for t in roots if -1e-9 <= t <= 1 + 1e-9]
        return [p for p in pts if _on_arc(b, p)], False
    c1, c2, r1, r2 = a["center"], b["center"], a["radius"], b["radius"]
    d = math.dist(c1, c2)
    if d <= TOL and abs(r1 - r2) <= TOL:
        def middle(seg):
            th = seg["angle"] + seg["sweep"] / 2
            return (seg["center"][0] + seg["radius"] * math.cos(th),
                    seg["center"][1] + seg["radius"] * math.sin(th))
        overlap = any(_on_arc(b, p, interior=True) for p in (a["start"], a["end"], middle(a)))
        overlap |= any(_on_arc(a, p, interior=True) for p in (b["start"], b["end"], middle(b)))
        return [p for p in (a["start"], a["end"]) if _on_arc(b, p)], overlap
    if d < 1e-12 or d > r1 + r2 + TOL or d < abs(r1 - r2) - TOL:
        return [], False
    along = (r1 * r1 - r2 * r2 + d * d) / (2 * d)
    height = math.sqrt(max(0, r1 * r1 - along * along))
    ux, uy = (c2[0] - c1[0]) / d, (c2[1] - c1[1]) / d
    base = (c1[0] + along * ux, c1[1] + along * uy)
    pts = [(base[0] - sign * height * uy, base[1] + sign * height * ux) for sign in (-1, 1)]
    return [p for p in pts if _on_arc(a, p) and _on_arc(b, p)], False


def _solve_arc_center_from_radius(
    p0: list[float],
    p1: list[float],
    radius: float,
    clockwise: bool,
    large_arc: bool = False,
) -> list[float]:
    """Analytically compute exact arc center from endpoints, radius, and sweep direction."""
    if isinstance(radius, bool) or not isinstance(radius, (int, float)) or not math.isfinite(radius) or radius <= TOL:
        raise ValueError("圓弧 radius 必須為大於 0 的有限數值")
    r = float(radius)
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    chord = math.hypot(dx, dy)
    if chord <= TOL:
        raise ValueError("圓弧起終點重合，無法由 radius 唯一確定圓心")
    half = chord * 0.5
    if half > r + 1e-4:
        raise ValueError(f"圓弧起終點弦長 ({chord:.4f} mm) 超過直徑 2R ({2.0 * r:.4f} mm)，無法構成半徑 R={r:g} 的圓弧")
    h = math.sqrt(max(0.0, r * r - half * half))
    mx, my = (p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5
    # Unit left normal of chord p0 -> p1
    nx, ny = -dy / chord, dx / chord
    # Short CCW arc has center on LEFT of chord; short CW arc has center on RIGHT.
    use_left = (not clockwise) ^ bool(large_arc)
    sgn = 1.0 if use_left else -1.0
    return [mx + sgn * h * nx, my + sgn * h * ny]


def rounded_polygon_to_path(raw: dict) -> dict:
    """Compile `{"type": "rounded_polygon", "points": [[x, y], [x, y, r], ...]}` into a canonical closed `path`.

    Supports both convex and concave vertices; automatically computes exact tangent trim points,
    arc centers, and CW/CCW sweep directions without manual trigonometry.
    """
    pts_raw = raw.get("points")
    if not isinstance(pts_raw, list) or not (3 <= len(pts_raw) <= 128):
        raise ValueError("rounded_polygon.points 需要 3 至 128 個頂點")
    default_r = raw.get("radius", 0.0)
    if isinstance(default_r, bool) or not isinstance(default_r, (int, float)) or not math.isfinite(default_r) or default_r < 0:
        raise ValueError("rounded_polygon.radius 必須為 >= 0 的有限數值")
    default_r = float(default_r)

    verts: list[tuple[float, float, float]] = []
    for idx, item in enumerate(pts_raw):
        if isinstance(item, dict):
            x, y = _point([item.get("x"), item.get("y")])
            rv = item.get("r", item.get("radius", default_r))
        elif isinstance(item, (list, tuple)) and len(item) in (2, 3):
            x, y = _point(item[:2])
            rv = item[2] if len(item) == 3 else default_r
        else:
            raise ValueError(f"rounded_polygon.points[{idx}] 必須為 [x,y] 或 [x,y,r]")
        if isinstance(rv, bool) or not isinstance(rv, (int, float)) or not math.isfinite(rv) or rv < 0:
            raise ValueError(f"rounded_polygon.points[{idx}] 圓角半徑必須 >= 0")
        verts.append((x, y, float(rv)))

    if len(verts) >= 2 and math.hypot(verts[0][0] - verts[-1][0], verts[0][1] - verts[-1][1]) <= TOL:
        verts.pop()
    n = len(verts)
    if n < 3:
        raise ValueError("rounded_polygon 至少需要 3 個不重複頂點")

    # Compute tangent entry/exit points and arc centers per vertex
    edge_lens: list[float] = []
    for i in range(n):
        p_cur = verts[i]
        p_nxt = verts[(i + 1) % n]
        L = math.hypot(p_nxt[0] - p_cur[0], p_nxt[1] - p_cur[1])
        if L <= TOL:
            raise ValueError(f"rounded_polygon 頂點 {i} 與 {(i + 1) % n} 重合")
        edge_lens.append(L)

    trims: list[float] = [0.0] * n
    corners: list[dict] = []
    for i in range(n):
        px, py, _ = verts[(i - 1) % n]
        vx, vy, r = verts[i]
        nx, ny, _ = verts[(i + 1) % n]
        l_prev = edge_lens[(i - 1) % n]
        l_next = edge_lens[i]
        ux, uy = (px - vx) / l_prev, (py - vy) / l_prev  # vector toward prev vertex
        wx, wy = (nx - vx) / l_next, (ny - vy) / l_next  # vector toward next vertex
        dot = max(-1.0, min(1.0, ux * wx + uy * wy))
        theta = math.acos(dot)
        if r <= TOL or theta >= math.pi - 1e-5 or theta <= 1e-5:
            corners.append({"kind": "sharp", "pt": [vx, vy]})
            continue
        tan_half = math.tan(theta * 0.5)
        sin_half = math.sin(theta * 0.5)
        t_dist = r / tan_half
        trims[i] = t_dist
        t_in = [vx + t_dist * ux, vy + t_dist * uy]
        t_out = [vx + t_dist * wx, vy + t_dist * wy]
        bx, by = ux + wx, uy + wy
        blen = math.hypot(bx, by)
        if blen <= 1e-12:
            corners.append({"kind": "sharp", "pt": [vx, vy]})
            trims[i] = 0.0
            continue
        dc = r / sin_half
        center = [vx + dc * (bx / blen), vy + dc * (by / blen)]
        # Travel direction entering vertex is (-ux, -uy), leaving is (wx, wy).
        cross = (-ux) * wy - (-uy) * wx
        clockwise = cross < 0.0
        corners.append({"kind": "fillet", "t_in": t_in, "t_out": t_out, "center": center, "clockwise": clockwise})

    for i in range(n):
        need = trims[i] + trims[(i + 1) % n]
        if need > edge_lens[i] + 1e-4:
            raise ValueError(
                f"rounded_polygon 邊 {i}→{(i + 1) % n} 長度 {edge_lens[i]:.3f} mm 小於兩端圓角切距之和 {need:.3f} mm，請減小相鄰圓角半徑"
            )

    # Assemble canonical closed path starting at corner 0's entry point
    start = corners[0]["t_in"] if corners[0]["kind"] == "fillet" else corners[0]["pt"]
    segs: list[dict] = []
    cur = start[:]
    for i in range(n):
        c = corners[i]
        if c["kind"] == "fillet":
            if math.dist(cur, c["t_in"]) > TOL:
                segs.append({"type": "line", "to": c["t_in"][:]})
                cur = c["t_in"][:]
            segs.append({
                "type": "arc",
                "to": c["t_out"][:],
                "center": c["center"][:],
                "clockwise": c["clockwise"],
            })
            cur = c["t_out"][:]
        else:
            if math.dist(cur, c["pt"]) > TOL:
                segs.append({"type": "line", "to": c["pt"][:]})
                cur = c["pt"][:]
    if math.dist(cur, start) > TOL:
        segs.append({"type": "line", "to": start[:]})

    return normalize_path({"type": "path", "start": start, "segments": segs})


def tangent_hull_to_path(raw: dict) -> dict:
    """Compile `{"type": "tangent_hull", "circles": [{"cx":..,"cy":..,"r":..}, {"cx":..,"cy":..,"r":..}]}`
    into an exact outer-common-tangent closed `path` (obround slot when r1==r2, tapered lever arm when r1!=r2).
    """
    circs = raw.get("circles")
    if not isinstance(circs, list) or len(circs) != 2:
        raise ValueError("tangent_hull.circles 目前需要恰好 2 個圓 {cx, cy, r}")
    parsed: list[tuple[float, float, float]] = []
    for idx, c in enumerate(circs):
        if not isinstance(c, dict):
            raise ValueError(f"tangent_hull.circles[{idx}] 必須為對象")
        cx, cy = _point([c.get("cx"), c.get("cy")])
        rv = c.get("r", c.get("radius"))
        if isinstance(rv, bool) or not isinstance(rv, (int, float)) or not math.isfinite(rv) or rv <= TOL:
            raise ValueError(f"tangent_hull.circles[{idx}].r 必須 > 0")
        parsed.append((cx, cy, float(rv)))

    (x1, y1, r1), (x2, y2, r2) = parsed
    dx, dy = x2 - x1, y2 - y1
    d = math.hypot(dx, dy)
    if d <= abs(r1 - r2) + 1e-4:
        raise ValueError(f"tangent_hull 兩圓心距 ({d:.4f}) 必須大於半徑差 ({abs(r1 - r2):.4f})")
    phi = math.atan2(dy, dx)
    cos_a = max(-1.0, min(1.0, (r1 - r2) / d))
    alpha = math.acos(cos_a)
    th_p = phi + alpha
    th_m = phi - alpha

    p1m = [x1 + r1 * math.cos(th_m), y1 + r1 * math.sin(th_m)]
    p2m = [x2 + r2 * math.cos(th_m), y2 + r2 * math.sin(th_m)]
    p2p = [x2 + r2 * math.cos(th_p), y2 + r2 * math.sin(th_p)]
    p1p = [x1 + r1 * math.cos(th_p), y1 + r1 * math.sin(th_p)]

    return normalize_path({
        "type": "path",
        "start": p1m,
        "segments": [
            {"type": "line", "to": p2m},
            {"type": "arc", "to": p2p, "center": [x2, y2], "clockwise": False},
            {"type": "line", "to": p1p},
            {"type": "arc", "to": p1m, "center": [x1, y1], "clockwise": False},
        ],
    })


def heal_inverted_path_arcs(raw: dict) -> dict | None:
    """Attempt safe deterministic repair when a closed `path` self-intersects solely because corner arcs
    had inverted `clockwise` flags (>180° balloon loops). Returns normalized path or None."""
    if not isinstance(raw, dict) or raw.get("type") != "path":
        return None
    segs = raw.get("segments")
    if not isinstance(segs, list) or not any(isinstance(s, dict) and s.get("type") == "arc" for s in segs):
        return None
    try:
        start = _point(raw.get("start"))
    except Exception:
        return None

    # Measure sweep of each valid arc to locate >180° major-arc candidates
    major_indices: list[int] = []
    arc_indices: list[int] = []
    prev = start
    for idx, item in enumerate(segs):
        if not isinstance(item, dict):
            return None
        try:
            end = _point(item.get("to"))
        except Exception:
            return None
        if item.get("type") == "arc" and isinstance(item.get("clockwise"), bool):
            arc_indices.append(idx)
            if item.get("center") is not None:
                try:
                    cx, cy = _point(item.get("center"))
                    a = math.atan2(prev[1] - cy, prev[0] - cx)
                    b = math.atan2(end[1] - cy, end[0] - cx)
                    sweep = ((a - b) % TAU) if item["clockwise"] else ((b - a) % TAU)
                    if sweep > math.pi + 1e-4:
                        major_indices.append(idx)
                except Exception:
                    pass
        prev = end

    if not major_indices:
        return None

    # Candidate 1: flip only >180° arcs. Candidate 2: flip all arcs (handles inverted 180° semicircles too).
    # Pick the valid non-self-intersecting candidate with highest arc-junction tangent alignment (tie-break: area).
    best_norm = None
    best_key = None
    seen_sets: list[frozenset[int]] = []
    for flip_set in (frozenset(major_indices), frozenset(arc_indices)):
        if flip_set in seen_sets:
            continue
        seen_sets.append(flip_set)
        trial_segs = []
        for idx, item in enumerate(segs):
            c = dict(item)
            if idx in flip_set:
                c["clockwise"] = not bool(c["clockwise"])
            trial_segs.append(c)
        try:
            norm = normalize_path({"type": "path", "start": start, "segments": trial_segs, "tangent_joins": raw.get("tangent_joins", [])})
        except Exception:
            continue
        parts = list(segments(norm))
        n_parts = len(parts)
        smooth_score = 0.0
        for i, seg in enumerate(parts):
            if seg["type"] != "arc":
                continue
            t_prev = _tangent(parts[(i - 1) % n_parts], at_end=True)
            t_in = _tangent(seg, at_end=False)
            t_out = _tangent(seg, at_end=True)
            t_next = _tangent(parts[(i + 1) % n_parts], at_end=False)
            smooth_score += (t_prev[0] * t_in[0] + t_prev[1] * t_in[1]) + (t_out[0] * t_next[0] + t_out[1] * t_next[1])
        key = (round(smooth_score, 4), round(abs(signed_area(norm)), 4))
        if best_key is None or key > best_key:
            best_key = key
            best_norm = norm
    return best_norm


def _intersect_offset_loci(loc_a: dict, loc_b: dict) -> list[tuple[float, float]]:
    """Intersect two infinite 2D offset primitives (line or circle) for exact fillet center solving."""
    if loc_a["kind"] == "circle" and loc_b["kind"] == "line":
        return _intersect_offset_loci(loc_b, loc_a)

    if loc_a["kind"] == "line" and loc_b["kind"] == "line":
        px, py = loc_a["p"]
        ux, uy = loc_a["u"]
        qx, qy = loc_b["p"]
        vx, vy = loc_b["u"]
        det = ux * vy - uy * vx
        if abs(det) <= 1e-12:
            return []
        dx, dy = qx - px, qy - py
        t = (dx * vy - dy * vx) / det
        return [(px + t * ux, py + t * uy)]

    if loc_a["kind"] == "line" and loc_b["kind"] == "circle":
        px, py = loc_a["p"]
        ux, uy = loc_a["u"]
        cx, cy = loc_b["c"]
        r = loc_b["r"]
        fx, fy = px - cx, py - cy
        # |f + t*u|^2 = r^2  (|u| == 1)
        b_coef = 2.0 * (fx * ux + fy * uy)
        c_coef = fx * fx + fy * fy - r * r
        disc = b_coef * b_coef - 4.0 * c_coef
        if disc < -1e-7:
            return []
        root = math.sqrt(max(0.0, disc))
        ts = [(-b_coef - root) * 0.5]
        if root > 1e-9:
            ts.append((-b_coef + root) * 0.5)
        return [(px + t * ux, py + t * uy) for t in ts]

    # circle-circle
    (x1, y1), r1 = loc_a["c"], loc_a["r"]
    (x2, y2), r2 = loc_b["c"], loc_b["r"]
    dx, dy = x2 - x1, y2 - y1
    d = math.hypot(dx, dy)
    if d <= 1e-9 or d > r1 + r2 + 1e-6 or d < abs(r1 - r2) - 1e-6:
        return []
    a = (r1 * r1 - r2 * r2 + d * d) / (2.0 * d)
    h2 = max(0.0, r1 * r1 - a * a)
    h = math.sqrt(h2)
    mx, my = x1 + a * dx / d, y1 + a * dy / d
    rx, ry = -dy * h / d, dx * h / d
    if h <= 1e-9:
        return [(mx, my)]
    return [(mx + rx, my + ry), (mx - rx, my - ry)]


def _seg_offset_locus(seg: dict, side: float, r: float) -> dict | None:
    """Return infinite offset locus (line or circle) at signed distance `side * r` to the left of `seg`."""
    if seg["type"] == "line":
        ax, ay = seg["start"]
        bx, by = seg["end"]
        dx, dy = bx - ax, by - ay
        ln = math.hypot(dx, dy)
        if ln <= TOL:
            return None
        ux, uy = dx / ln, dy / ln
        nx, ny = -uy, ux  # left unit normal
        return {"kind": "line", "p": (ax + side * r * nx, ay + side * r * ny), "u": (ux, uy)}
    cx, cy = seg["center"]
    inward = 1.0 if not seg["clockwise"] else -1.0
    r_off = seg["radius"] - side * inward * r
    if r_off <= TOL:
        return None
    return {"kind": "circle", "c": (cx, cy), "r": r_off}


def _seg_tangent_foot(seg: dict, cf: tuple[float, float]) -> tuple[tuple[float, float], float, tuple[float, float]] | None:
    """Return `(foot_point, param_t_in_0_1, unit_tangent_at_foot)` for candidate fillet center `cf`."""
    if seg["type"] == "line":
        ax, ay = seg["start"]
        bx, by = seg["end"]
        dx, dy = bx - ax, by - ay
        ln = math.hypot(dx, dy)
        if ln <= TOL:
            return None
        ux, uy = dx / ln, dy / ln
        t = ((cf[0] - ax) * ux + (cf[1] - ay) * uy) / ln
        return (ax + t * dx, ay + t * dy), t, (ux, uy)
    cx, cy = seg["center"]
    vx, vy = cf[0] - cx, cf[1] - cy
    dist = math.hypot(vx, vy)
    if dist <= 1e-9:
        return None
    ang = math.atan2(vy, vx)
    px, py = cx + seg["radius"] * math.cos(ang), cy + seg["radius"] * math.sin(ang)
    t = _arc_fraction(seg, ang)
    sgn = -1.0 if seg["clockwise"] else 1.0
    tx, ty = -math.sin(ang) * sgn, math.cos(ang) * sgn
    return (px, py), t, (tx, ty)


def _seg_arc_length(seg: dict) -> float:
    if seg["type"] == "line":
        return math.dist(seg["start"], seg["end"])
    return abs(seg["sweep"]) * seg["radius"]


def _expand_path_fillets(raw: dict) -> dict:
    """Expand per-segment `fillet_r` (at vertex `seg[i].end -> seg[i+1].start`) into exact G1-tangent arcs.

    Handles all four 2D corner combinations analytically: line-line, line-arc, arc-line, and arc-arc.
    """
    start = _point(raw.get("start"))
    items = raw.get("segments")
    if not isinstance(items, list) or not 2 <= len(items) <= 256:
        raise ValueError("path.segments 需要 2 至 256 段")

    # First resolve all raw segment centers/radii into clean unfilleted geometry
    base_segs: list[dict] = []
    fillet_rs: list[float] = []
    prev = start
    for i, item in enumerate(items):
        if not isinstance(item, dict) or item.get("type") not in ("line", "arc"):
            raise ValueError(f"segments[{i}] 僅支援 line / arc")
        end = _point(item.get("to"))
        if i == len(items) - 1 and math.dist(end, start) <= TOL:
            end = start[:]
        if math.dist(prev, end) <= TOL:
            raise ValueError(f"segments[{i}] 長度為零；整圓請使用 circle 或兩段圓弧")
        fr_raw = item.get("fillet_r", 0.0)
        if fr_raw is None:
            fr_raw = 0.0
        if isinstance(fr_raw, bool) or not isinstance(fr_raw, (int, float)) or not math.isfinite(fr_raw) or fr_raw < 0:
            raise ValueError(f"segments[{i}].fillet_r 必須為非負有限數")
        fillet_rs.append(float(fr_raw))
        seg = {"type": item["type"], "to": end}
        if item["type"] == "arc":
            cw = item.get("clockwise")
            if not isinstance(cw, bool):
                side = str(item.get("side") or "").strip().lower()
                if side == "left":
                    cw = True
                elif side == "right":
                    cw = False
                else:
                    raise ValueError(f"segments[{i}].clockwise 必須明確指定布林值")
            if item.get("center") is not None:
                center = _point(item.get("center"))
                r = math.dist(prev, center)
                if r <= TOL or abs(math.dist(end, center) - r) > max(TOL, r * 1e-9):
                    if item.get("radius") is not None:
                        center = _solve_arc_center_from_radius(prev, end, item["radius"], cw, bool(item.get("large_arc", False)))
                    else:
                        raise ValueError(f"segments[{i}] 圓弧端點半徑不一致或半徑為零")
            elif item.get("radius") is not None:
                center = _solve_arc_center_from_radius(prev, end, item["radius"], cw, bool(item.get("large_arc", False)))
            else:
                raise ValueError(f"segments[{i}] 圓弧必須提供 center 或 radius")
            seg.update(center=center, clockwise=cw)
        base_segs.append(seg)
        prev = end

    if math.dist(prev, start) > TOL:
        raise ValueError("path 必須首尾閉合，最後一段 to 必須回到 start")

    parts = list(segments({"type": "path", "start": start, "segments": base_segs}))
    n = len(parts)
    trim_start = [0.0] * n
    trim_end = [1.0] * n
    pt_start = [list(p["start"]) for p in parts]
    pt_end = [list(p["end"]) for p in parts]
    corner_fillets: list[dict | None] = [None] * n

    for i in range(n):
        r = fillet_rs[i]
        if r <= TOL:
            continue
        j = (i + 1) % n
        seg_a, seg_b = parts[i], parts[j]
        t_a = _tangent(seg_a, at_end=True)
        t_b = _tangent(seg_b, at_end=False)
        cross = t_a[0] * t_b[1] - t_a[1] * t_b[0]
        dot = t_a[0] * t_b[0] + t_a[1] * t_b[1]
        if abs(cross) <= 1e-6:
            if dot > 0.0:
                continue  # Already G1 tangent
            raise ValueError(f"segments[{i}] 與 segments[{j}] 夾角為 180° 折返，無法添加 R{r:g} 圓角")

        side = 1.0 if cross > 0.0 else -1.0
        fillet_cw = side < 0.0
        loc_a = _seg_offset_locus(seg_a, side, r)
        loc_b = _seg_offset_locus(seg_b, side, r)
        if loc_a is None or loc_b is None:
            raise ValueError(f"segments[{i}]→segments[{j}] 的圓角半徑 R{r:g} 超過相鄰圓弧半徑")

        cands = _intersect_offset_loci(loc_a, loc_b)
        len_a, len_b = _seg_arc_length(seg_a), _seg_arc_length(seg_b)
        best = None
        for cf in cands:
            fa = _seg_tangent_foot(seg_a, cf)
            fb = _seg_tangent_foot(seg_b, cf)
            if fa is None or fb is None:
                continue
            ta_pt, ta, tan_a = fa
            tb_pt, tb, tan_b = fb
            if abs(math.dist(cf, ta_pt) - r) > 1e-3 or abs(math.dist(cf, tb_pt) - r) > 1e-3:
                continue
            if not (-1e-6 <= ta <= 1.0 + 1e-6 and -1e-6 <= tb <= 1.0 + 1e-6):
                continue
            ta = max(0.0, min(1.0, ta))
            tb = max(0.0, min(1.0, tb))
            if math.dist(ta_pt, tb_pt) <= TOL:
                continue
            a_in = math.atan2(ta_pt[1] - cf[1], ta_pt[0] - cf[0])
            a_out = math.atan2(tb_pt[1] - cf[1], tb_pt[0] - cf[0])
            sweep = ((a_in - a_out) % TAU) if fillet_cw else ((a_out - a_in) % TAU)
            if sweep <= 1e-6 or sweep >= math.pi + 1e-3:
                continue
            # Check exact G1 tangent direction at both entry and exit of fillet arc
            f_sgn = -1.0 if fillet_cw else 1.0
            ft_in = (-math.sin(a_in) * f_sgn, math.cos(a_in) * f_sgn)
            ft_out = (-math.sin(a_out) * f_sgn, math.cos(a_out) * f_sgn)
            if (tan_a[0] * ft_in[0] + tan_a[1] * ft_in[1]) < 0.995:
                continue
            if (tan_b[0] * ft_out[0] + tan_b[1] * ft_out[1]) < 0.995:
                continue
            trim_cost = (1.0 - ta) * len_a + tb * len_b
            if best is None or trim_cost < best[0]:
                best = (trim_cost, ta, tb, list(ta_pt), list(tb_pt), [cf[0], cf[1]], fillet_cw)

        if best is None:
            raise ValueError(f"segments[{i}]→segments[{j}] 無法求解有效 R{r:g} 相切圓角（可能半徑過大超出段長）")

        _, ta, tb, ta_pt, tb_pt, cf_pt, f_cw = best
        trim_end[i] = ta
        pt_end[i] = ta_pt
        trim_start[j] = tb
        pt_start[j] = tb_pt
        corner_fillets[i] = {
            "type": "arc",
            "from": ta_pt,
            "to": tb_pt,
            "center": cf_pt,
            "clockwise": f_cw,
        }

    for k in range(n):
        if trim_start[k] > trim_end[k] + 1e-5:
            raise ValueError(
                f"path.segments[{k}] 兩端圓角切點重疊（t_start={trim_start[k]:.4f} > t_end={trim_end[k]:.4f}），請減小相鄰 fillet_r"
            )

    # Assemble expanded closed segment list (omitting zero-length trimmed remnants cleanly)
    out_segs: list[dict] = []
    out_start = pt_start[0][:]
    for k in range(n):
        if trim_end[k] - trim_start[k] > 1e-6 and math.dist(pt_start[k], pt_end[k]) > TOL:
            if parts[k]["type"] == "line":
                out_segs.append({"type": "line", "to": pt_end[k][:]})
            else:
                out_segs.append({
                    "type": "arc",
                    "to": pt_end[k][:],
                    "center": list(parts[k]["center"]),
                    "clockwise": bool(parts[k]["clockwise"]),
                })
        cf_seg = corner_fillets[k]
        if cf_seg is not None:
            out_segs.append({
                "type": "arc",
                "to": cf_seg["to"][:],
                "center": cf_seg["center"][:],
                "clockwise": cf_seg["clockwise"],
            })

    if not out_segs:
        raise ValueError("path 圓角展開後無有效段")
    # Ensure exact closure on the final segment
    out_segs[-1]["to"] = out_start[:]
    return {"type": "path", "start": out_start, "segments": out_segs, "tangent_joins": []}


def normalize_path(raw):
    items_raw = raw.get("segments")
    if isinstance(items_raw, list) and any(
        isinstance(it, dict) and it.get("fillet_r") not in (None, 0, 0.0) for it in items_raw
    ):
        raw = _expand_path_fillets(raw)
    start = _point(raw.get("start"))
    items = raw.get("segments")
    if not isinstance(items, list) or not 2 <= len(items) <= 256:
        raise ValueError("path.segments 需要 2 至 256 段")
    output = {"type": "path", "start": start, "segments": []}
    previous = start
    for i, item in enumerate(items):
        if not isinstance(item, dict) or item.get("type") not in ("line", "arc"):
            raise ValueError(f"segments[{i}] 僅支援 line / arc")
        end = _point(item.get("to"))
        if i == len(items) - 1 and math.dist(end, start) <= TOL:
            end = start[:]
        if math.dist(previous, end) <= TOL:
            raise ValueError(f"segments[{i}] 長度為零；整圓請使用 circle 或兩段圓弧")
        seg = {"type": item["type"], "to": end}
        if item["type"] == "arc":
            cw = item.get("clockwise")
            if not isinstance(cw, bool):
                side = str(item.get("side") or "").strip().lower()
                if side == "left":
                    cw = True
                elif side == "right":
                    cw = False
                else:
                    raise ValueError(f"segments[{i}].clockwise 必須明確指定布林值")
            if item.get("center") is not None:
                center = _point(item.get("center"))
                r = math.dist(previous, center)
                if r <= TOL or abs(math.dist(end, center) - r) > max(TOL, r * 1e-9):
                    if item.get("radius") is not None:
                        center = _solve_arc_center_from_radius(previous, end, item["radius"], cw, bool(item.get("large_arc", False)))
                    else:
                        raise ValueError(f"segments[{i}] 圓弧端點半徑不一致或半徑為零")
            elif item.get("radius") is not None:
                center = _solve_arc_center_from_radius(previous, end, item["radius"], cw, bool(item.get("large_arc", False)))
            else:
                raise ValueError(f"segments[{i}] 圓弧必須提供 center 或 radius")
            seg.update(center=center, clockwise=cw)
        output["segments"].append(seg)
        previous = end
    if math.dist(previous, start) > TOL:
        raise ValueError("path 必須首尾閉合，最後一段 to 必須回到 start")
    parts = list(segments(output))
    for i, a in enumerate(parts):
        for j in range(i + 1, len(parts)):
            b = parts[j]
            pts, overlap = _intersections(a, b)
            allowed = []
            if j == i + 1:
                allowed.append(a["end"])
            if i == 0 and j == len(parts) - 1:
                allowed.append(a["start"])
            if overlap or any(not any(math.dist(p, q) <= TOL for q in allowed) for p in pts):
                raise ValueError(f"path 自交或重疊: segments[{i}] / segments[{j}]")
    if abs(signed_area(output)) <= TOL * TOL:
        raise ValueError("path 封閉面積必須大於零")
    joins = raw.get("tangent_joins", [])
    if joins is None:
        joins = []
    if not isinstance(joins, list):
        raise ValueError("tangent_joins 必須是段索引陣列")
    for index in joins:
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(parts):
            raise ValueError("tangent_joins 索引超出範圍")
        a, b = _tangent(parts[index], True), _tangent(parts[(index + 1) % len(parts)])
        if sum(x * y for x, y in zip(a, b)) < 1 - 1e-8:
            raise ValueError(f"segments[{index}] 與下一段不相切")
    output["tangent_joins"] = sorted(set(joins))
    return output
