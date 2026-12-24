# -*- coding: utf-8 -*-
"""Closed nominal geometry for gripper Sheet 2 parts P1/P2/P3.

All source dimensions come from 练习/17050529267F683FF1776E40DB5127C8.jpg
(SHA256 792bba5ad7b6010388da895d4fd454ec3cf15dc3053098b6be2238fbb501a835).
Every number is either a direct drawing value or a *derived* value from a
stated tangency/offset construction.  Derived values are listed in
DERIVED and repeated in the build reports.

Part coordinates, all mm:
  P1  front profile XY, extrusion Z -20..+20. Origin = outer face of the
      left wall at the Ø10 bore axis, mid-height.
  P2  plan profile XY, extrusion Z -12.5..+12.5. Origin = left Ø8 hole.
  P3  front profile XY, extrusion Z -20..+20. Origin = second Ø8 hole
      centre, bottom edge at y=0.
"""
import math

# ---------------------------------------------------------------- P1 ----
P1_W = 105.0
P1_H = 143.0                 # derived: 9 + 19.55 + 85.9 + 19.55 + 9
P1_R = 9.0                   # 6xR9
P1_LEFT_WALL = 30.85         # derived: 105 - 54.15 - 20
P1_RIGHT_WALL = 20.0
P1_WINDOW_W = 54.15
P1_ARM_TL = 10.0
P1_ARM_TR = 18.0
P1_ARM_BL = 10.0
P1_ARM_BR = 18.0
P1_HOLE_DX = 16.35
P1_HOLE_DY = 19.55
P1_RIGHT_HOLE_SPAN = 85.9
P1_DEPTH = 40.0

P1_A = (79.65, 62.5)         # derived: 96 - 16.35 ; 71.5 - 9
P1_B = (96.0, 42.95)         # derived: 105 - 9 ; 62.5 - 19.55
P1_C = (96.0, -42.95)
P1_D = (79.65, -62.5)
P1_TLC = (9.0, 40.0)         # left wall corner arc centres
P1_BLC = (9.0, -40.0)

P1_SLOT = {'x': 4.0, 'y': -25.0, 'w': 10.0, 'h': 50.0}   # 4 / 10 / 50
P1_BOTTOM_WINDOW = {'x': 10.0, 'y': -12.5, 'w': 85.0, 'h': 25.0,
                    'depth': 14.4}   # derived: front-window bbox from drawing
P1_BORE24 = {'diameter': 24.0, 'depth': 3.0}
P1_BORE10 = {'diameter': 10.0, 'depth': P1_LEFT_WALL}
P1_POCKET = {'x': 85.0, 'size': 25.0, 'depth': 10.0}

DERIVED = {
    'p1_height': P1_H,
    'p1_left_wall_thickness': P1_LEFT_WALL,
    'p1_hole_x_top_bottom': P1_A[0],
    'p1_hole_y_upper_right': P1_B[1],
    'p1_bottom_window_depth': P1_BOTTOM_WINDOW['depth'],
    'p1_window_apex': None,
    'p2_inner_corner': None,
    'p3_fillet_centre': None,
    'p3_tip_intersection': None,
    'p3_top_tangent': None,
    'p3_left_tangent': None,
}


def _unit(p, q):
    dx, dy = q[0] - p[0], q[1] - p[1]
    n = math.hypot(dx, dy)
    return dx / n, dy / n


def _add(p, v, s=1.0):
    return (p[0] + v[0] * s, p[1] + v[1] * s)


def _intersect(p1, d1, p2, d2):
    """Intersection of two infinite lines p+t*d."""
    den = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(den) < 1e-12:
        raise ValueError('parallel lines')
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    t = (dx * d2[1] - dy * d2[0]) / den
    return (p1[0] + d1[0] * t, p1[1] + d1[1] * t)


def _angle(center, p):
    return math.atan2(p[1] - center[1], p[0] - center[0])


def _arc_seg(center, radius, start, end, clockwise, anchor=None):
    """Path arc segment; radius is checked against both endpoints."""
    for p in (start, end):
        r = math.hypot(p[0] - center[0], p[1] - center[1])
        if abs(r - radius) > 1e-6:
            raise ValueError(f'arc radius mismatch {r} != {radius}')
    seg = {'type': 'arc', 'to': [round(end[0], 6), round(end[1], 6)],
           'center': [round(center[0], 6), round(center[1], 6)],
           'clockwise': bool(clockwise)}
    return seg


def p1_outer_path():
    """Outer 105 x 143 frame profile, six R9 corners, clockwise."""
    A, B, C, D = P1_A, P1_B, P1_C, P1_D
    TLC, BLC = P1_TLC, P1_BLC
    R = P1_R
    # outward normals of the four equal-radius centre lines
    n_tl = (-(A[1] - TLC[1]) / math.dist(TLC, A), (A[0] - TLC[0]) / math.dist(TLC, A))
    n_tr = (-(B[1] - A[1]) / math.dist(A, B), (B[0] - A[0]) / math.dist(A, B))
    n_br = ((D[1] - C[1]) / math.dist(C, D), -(D[0] - C[0]) / math.dist(C, D))
    n_bl = ((BLC[1] - D[1]) / math.dist(D, BLC), -(BLC[0] - D[0]) / math.dist(D, BLC))
    # force the intended outward quadrant
    if n_tl[1] < 0:
        n_tl = (-n_tl[0], -n_tl[1])
    if n_tr[0] < 0:
        n_tr = (-n_tr[0], -n_tr[1])
    if n_br[0] < 0:
        n_br = (-n_br[0], -n_br[1])
    if n_bl[1] > 0:
        n_bl = (-n_bl[0], -n_bl[1])

    t_tlc = _add(TLC, n_tl, R)
    t_a1 = _add(A, n_tl, R)
    t_a2 = _add(A, n_tr, R)
    t_b2 = _add(B, n_tr, R)
    t_b3 = (P1_W, B[1])
    t_c3 = (P1_W, C[1])
    t_c4 = _add(C, n_br, R)
    t_d4 = _add(D, n_br, R)
    t_d5 = _add(D, n_bl, R)
    t_blc5 = _add(BLC, n_bl, R)

    start = (0.0, -40.0)
    segs = []
    # left wall upward
    segs.append({'type': 'line', 'to': [0.0, 40.0]})
    segs.append(_arc_seg(TLC, R, (0.0, 40.0), t_tlc, True))
    segs.append({'type': 'line', 'to': [round(t_a1[0], 6), round(t_a1[1], 6)]})
    segs.append(_arc_seg(A, R, t_a1, t_a2, True))
    segs.append({'type': 'line', 'to': [round(t_b2[0], 6), round(t_b2[1], 6)]})
    segs.append(_arc_seg(B, R, t_b2, t_b3, True))
    segs.append({'type': 'line', 'to': [P1_W, round(C[1], 6)]})
    segs.append(_arc_seg(C, R, t_c3, t_c4, True))
    segs.append({'type': 'line', 'to': [round(t_d4[0], 6), round(t_d4[1], 6)]})
    segs.append(_arc_seg(D, R, t_d4, t_d5, True))
    segs.append({'type': 'line', 'to': [round(t_blc5[0], 6), round(t_blc5[1], 6)]})
    segs.append(_arc_seg(BLC, R, t_blc5, (0.0, -40.0), True))
    return {'type': 'path', 'start': [start[0], start[1]], 'segments': segs}


def _line_through(p, d):
    return (p, d)


def _offset_line(p, d, n, off):
    return ((p[0] + n[0] * off, p[1] + n[1] * off), d)


def p1_window_path():
    """Front window: 54.15 wide, inner sides offset 10/18 from the arms."""
    A, B, C, D = P1_A, P1_B, P1_C, P1_D
    TLC, BLC = P1_TLC, P1_BLC
    # centre-line outward normals (same as outer path)
    d_tl = _unit(TLC, A)
    d_tr = _unit(A, B)
    d_br = _unit(C, D)
    d_bl = _unit(D, BLC)
    n_tl = (-d_tl[1], d_tl[0])
    n_tr = (-d_tr[1], d_tr[0])
    n_br = (d_br[1], -d_br[0])
    n_bl = (d_bl[1], -d_bl[0])
    if n_tl[1] < 0:
        n_tl = (-n_tl[0], -n_tl[1])
    if n_tr[0] < 0:
        n_tr = (-n_tr[0], -n_tr[1])
    if n_br[0] < 0:
        n_br = (-n_br[0], -n_br[1])
    if n_bl[1] > 0:
        n_bl = (-n_bl[0], -n_bl[1])
    # outer tangent is +R*n; inside the material is (R - arm)
    l_tl = _offset_line(TLC, d_tl, n_tl, P1_R - P1_ARM_TL)
    l_tr = _offset_line(A, d_tr, n_tr, P1_R - P1_ARM_TR)
    l_br = _offset_line(C, d_br, n_br, P1_R - P1_ARM_BR)
    l_bl = _offset_line(D, d_bl, n_bl, P1_R - P1_ARM_BL)
    xl = P1_LEFT_WALL
    xr = P1_W - P1_RIGHT_WALL

    def cross_x(line, x):
        p, d = line
        t = (x - p[0]) / d[0]
        return (x, p[1] + d[1] * t)

    p1 = cross_x(l_tl, xl)
    p2 = _intersect(l_tl[0], l_tl[1], l_tr[0], l_tr[1])
    p3 = cross_x(l_tr, xr)
    p4 = cross_x(l_br, xr)
    p5 = _intersect(l_br[0], l_br[1], l_bl[0], l_bl[1])
    p6 = cross_x(l_bl, xl)
    pts = [p1, p2, p3, p4, p5, p6]
    DERIVED['p1_window_apex'] = [round(p2[0], 4), round(p2[1], 4)]
    segs = [{'type': 'line', 'to': [round(p[0], 6), round(p[1], 6)]}
            for p in pts[1:]]
    segs.append({'type': 'line', 'to': [round(p1[0], 6), round(p1[1], 6)]})
    return {'type': 'path', 'start': [round(p1[0], 6), round(p1[1], 6)],
            'segments': segs}


# ---------------------------------------------------------------- P2 ----
P2_A = (0.0, 0.0)
P2_B = (34.72, 0.0)
P2_C = (55.61, 54.24)
P2_R = 8.0
P2_HEIGHT = 25.0
P2_SLOT_W = 5.0
P2_SLOT_DEPTH = 25.15


def p2_plan_path():
    """L link outline (clockwise), width 16, three R8 ends."""
    A, B, C, R = P2_A, P2_B, P2_C, P2_R
    u = _unit(B, C)
    n = (-u[1], u[0])                 # left normal of the B->C leg
    if n[0] > 0:                       # left side is up-left
        n = (-n[0], -n[1])
    c_left = _add(C, n, R)
    b_left = _add(B, n, R)
    c_right = _add(C, n, -R)
    b_right = _add(B, n, -R)
    # intersection of the inner (upper) edges of the two legs
    d_ab = (1.0, 0.0)
    l_ab = (A[0], A[1] + R)           # y=8
    inner = _intersect((A[0], R), d_ab, b_left, u)
    DERIVED['p2_inner_corner'] = [round(inner[0], 4), round(inner[1], 4)]
    start = (0.0, R)
    segs = [
        {'type': 'line', 'to': [round(inner[0], 6), round(inner[1], 6)]},
        {'type': 'line', 'to': [round(c_left[0], 6), round(c_left[1], 6)]},
        _arc_seg(C, R, c_left, c_right, True),
        {'type': 'line', 'to': [round(b_right[0], 6), round(b_right[1], 6)]},
        _arc_seg(B, R, b_right, (B[0], B[1] - R), True),
        {'type': 'line', 'to': [round(A[0], 6), round(A[1] - R, 6)]},
        _arc_seg(A, R, (A[0], A[1] - R), (A[0], A[1] + R), True),
    ]
    return {'type': 'path', 'start': [start[0], start[1]], 'segments': segs}


# ---------------------------------------------------------------- P3 ----
P3_H1 = (-10.69, 51.87)      # 7.33 + 3.36 left of the datum; 27 + 24.87 up
P3_H2 = (0.0, 27.0)
P3_HEAD_R = 8.0
P3_CORNER_X = -3.36
P3_R43 = 43.0
P3_R43_C = (70.0, -30.0)
P3_TIP_LOW = (115.0, 5.0)
P3_TIP_HIGH = (113.35, 11.0)
P3_TIP_R = 5.0
P3_DEPTH = 40.0
P3_SLOT_W = 25.0
P3_SLOT_DEPTH = 25.0


def _tangent_from_point(P, circle, r, side):
    """Tangent point on circle from external point; side=-1 left, +1 right.

    The chord of contact lies r^2/d from the *centre*, so the tangent points
    are C + (r^2/d)u +/- (r*sqrt(d^2-r^2)/d) * perp(u).
    """
    C = circle
    dx, dy = P[0] - C[0], P[1] - C[1]
    d = math.hypot(dx, dy)
    if d <= r:
        raise ValueError('point inside circle')
    a = r * r / d
    h = r * math.sqrt(d * d - r * r) / d
    ux, uy = dx / d, dy / d
    px, py = C[0] + ux * a, C[1] + uy * a
    nx, ny = -uy, ux
    return (px + side * nx * h, py + side * ny * h)


def _external_tangent(c1, r1, c2, r2, upper):
    """Upper external tangent points of two circles (r1 >= r2 possible)."""
    dx, dy = c2[0] - c1[0], c2[1] - c1[1]
    d = math.hypot(dx, dy)
    ux, uy = dx / d, dy / d
    # rotated unit normal such that the line keeps both circles on one side
    nx, ny = -uy, ux
    if (ny < 0) == upper:   # want ny > 0 for upper
        nx, ny = -nx, -ny
    # tangent points offset by r along the same normal
    return (_add(c1, (nx, ny), r1), _add(c2, (nx, ny), r2))


def _circle_intersections(c1, r1, c2, r2, pick_right):
    dx, dy = c2[0] - c1[0], c2[1] - c1[1]
    d = math.hypot(dx, dy)
    a = (r1 * r1 - r2 * r2 + d * d) / (2 * d)
    h = math.sqrt(max(r1 * r1 - a * a, 0.0))
    mx, my = c1[0] + dx * a / d, c1[1] + dy * a / d
    nx, ny = -dy / d, dx / d
    p = (mx + nx * h, my + ny * h)
    q = (mx - nx * h, my - ny * h)
    return max((p, q), key=lambda t: t[0]) if pick_right else min((p, q), key=lambda t: t[0])


def p3_profile_path():
    """Jaw profile (counter-clockwise), R43 undercut and twin R5 tip."""
    H1, H2 = P3_H1, P3_H2
    Q = (P3_CORNER_X, 0.0)
    # left edge: lower tangent from Q to the R8 head
    t_left = _tangent_from_point(Q, H1, P3_HEAD_R, +1)
    if t_left[0] > H1[0]:
        t_left = _tangent_from_point(Q, H1, P3_HEAD_R, -1)
    d_left = _unit(Q, t_left)
    # bottom-left R5 fillet: centre 5 above y=0 and 5 inside the left edge
    n_in = (d_left[1], -d_left[0])
    if n_in[0] < 0:
        n_in = (-n_in[0], -n_in[1])
    # inside of the material is to the right of Q->t_left (positive x side)
    if n_in[0] < 0:
        n_in = (-n_in[0], -n_in[1])
    fil_c = _intersect((0.0, 5.0), (1.0, 0.0),
                       _add(Q, n_in, P3_TIP_R), d_left)
    fil_c = (fil_c[0], 5.0)
    # tangent on the left edge and on the bottom edge
    t_fil_left = (fil_c[0] - n_in[0] * P3_TIP_R, fil_c[1] - n_in[1] * P3_TIP_R)
    t_fil_bot = (fil_c[0], 0.0)
    DERIVED['p3_fillet_centre'] = [round(fil_c[0], 4), round(fil_c[1], 4)]
    # R43 bottom intersections
    half = math.sqrt(P3_R43 ** 2 - (P3_R43_C[1]) ** 2)
    x43a = P3_R43_C[0] - half
    x43b = P3_R43_C[0] + half
    # top edge: upper external tangent head -> upper tip circle
    t_head_top, t_tip_top = _external_tangent(H1, P3_HEAD_R,
                                              P3_TIP_HIGH, P3_TIP_R, True)
    DERIVED['p3_top_tangent'] = [round(t_head_top[0], 4), round(t_head_top[1], 4)]
    # tip circle intersection on the outer (right) side
    t_tip_mid = _circle_intersections(P3_TIP_LOW, P3_TIP_R,
                                      P3_TIP_HIGH, P3_TIP_R, True)
    DERIVED['p3_tip_intersection'] = [round(t_tip_mid[0], 4), round(t_tip_mid[1], 4)]
    DERIVED['p3_left_tangent'] = [round(t_left[0], 4), round(t_left[1], 4)]

    start = (round(t_fil_bot[0], 6), 0.0)
    segs = [
        # bottom-left fillet -> bottom edge (the fillet is the first arc)
        {'type': 'line', 'to': [round(x43a, 6), 0.0]},
        _arc_seg(P3_R43_C, P3_R43, (x43a, 0.0), (x43b, 0.0), True),
        {'type': 'line', 'to': [P3_TIP_LOW[0], 0.0]},
        _arc_seg(P3_TIP_LOW, P3_TIP_R, (P3_TIP_LOW[0], 0.0), t_tip_mid, False),
        _arc_seg(P3_TIP_HIGH, P3_TIP_R, t_tip_mid, t_tip_top, False),
        {'type': 'line', 'to': [round(t_head_top[0], 6), round(t_head_top[1], 6)]},
        _arc_seg(H1, P3_HEAD_R, t_head_top, t_left, False),
        {'type': 'line', 'to': [round(t_fil_left[0], 6), round(t_fil_left[1], 6)]},
        _arc_seg(fil_c, P3_TIP_R, t_fil_left, t_fil_bot, False),
    ]
    return {'type': 'path', 'start': [start[0], start[1]], 'segments': segs}


# ------------------------------------------------------------ validate ----
def sample_path(profile, per_arc=24):
    """Sample a path into a closed polyline (debug/validation only)."""
    pts = [tuple(profile['start'])]
    cur = pts[0]
    for seg in profile['segments']:
        nxt = tuple(seg['to'])
        if seg['type'] == 'line':
            pts.append(nxt)
        else:
            c = tuple(seg['center'])
            a0 = _angle(c, cur)
            a1 = _angle(c, nxt)
            if seg['clockwise']:
                while a1 > a0:
                    a1 -= 2 * math.pi
            else:
                while a1 < a0:
                    a1 += 2 * math.pi
            for i in range(1, per_arc + 1):
                a = a0 + (a1 - a0) * i / per_arc
                pts.append((c[0] + math.hypot(cur[0]-c[0], cur[1]-c[1]) * math.cos(a),
                            c[1] + math.hypot(cur[0]-c[0], cur[1]-c[1]) * math.sin(a)))
        cur = nxt
    return pts


def _selftest():
    from shapely.geometry import Polygon
    out = {}
    for name, fn in (('p1_outer', p1_outer_path), ('p1_window', p1_window_path),
                     ('p2', p2_plan_path), ('p3', p3_profile_path)):
        path = fn()
        pts = sample_path(path)
        poly = Polygon(pts)
        out[name] = {'points': len(pts), 'valid': poly.is_valid,
                     'area_mm2': round(poly.area, 2),
                     'bounds': [round(v, 3) for v in poly.bounds],
                     'closed': math.dist(pts[0], pts[-1]) < 1e-6}
    out['derived'] = DERIVED
    return out


if __name__ == '__main__':
    import json
    print(json.dumps(_selftest(), ensure_ascii=False, indent=2))
