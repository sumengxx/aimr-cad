"""Local STEP wall exceptions supported by shared B-rep edges and planes."""

import math


def opens_into_recess(a: dict, b: dict, planes: list[dict]) -> bool:
    """Require a through passage, a common mouth and a lower, interrupted recess floor."""
    port, recess = sorted((a, b), key=lambda h: h["diameter_mm"])
    if not port["is_through"] or recess["is_through"] or recess["sweep_deg"] >= 359.9:
        return False
    if recess["entry_side"] not in ("min", "max") or not port["_edges"] & recess["_edges"]:
        return False
    mouth = 1 if recess["entry_side"] == "max" else 0
    end = recess["span_mm"][mouth]
    bottom = recess["span_mm"][1 - mouth]
    if abs(port["span_mm"][mouth] - end) > 0.01:
        return False
    if (port["span_mm"][1 - mouth] - bottom) * (1 if mouth else -1) >= -0.01:
        return False

    def joined(level: float) -> bool:
        return any(p["axis"] == port["axis"] and abs(p["level_mm"] - level) <= 0.01
                   and p["_edges"] & port["_edges"] and p["_edges"] & recess["_edges"]
                   for p in planes)
    return joined(end) and joined(bottom)


def flush_spotface(h: dict, holes: list[dict], bosses: list[dict], planes: list[dict]) -> bool:
    """Only a shallow annulus trimmed by the same outer arc at its shoulder."""
    if (not h.get("is_counterbore_step") or h["depth_mm"] > 3
            or abs(h["min_edge_wall_mm"]) > 0.0001 or h["entry_side"] not in ("min", "max")):
        return False
    inner = 1 if h["entry_side"] == "min" else 0
    shoulder = h["span_mm"][inner]

    def joins(c: dict) -> bool:
        return (c["axis"] == h["axis"] and "center_2d_mm" in c
                and math.dist(c["center_2d_mm"], h["center_2d_mm"]) <= 0.001
                and abs(c["span_mm"][1 - inner] - shoulder) <= 0.001)

    for boss in bosses:
        if not joins(boss) or abs(boss["diameter_mm"] - h["diameter_mm"]) > 0.001:
            continue
        if boss["sweep_deg"] >= 359.9:
            continue
        for bore in holes:
            if not joins(bore) or not bore["is_through"] or bore["diameter_mm"] >= h["diameter_mm"]:
                continue
            for plane in planes:
                if plane["axis"] != h["axis"] or abs(plane["level_mm"] - shoulder) > 0.001:
                    continue
                if not all(plane["_edges"] & c["_edges"] for c in (h, boss, bore)):
                    continue
                expected = math.pi * (h["diameter_mm"] ** 2 - bore["diameter_mm"] ** 2) / 4
                if abs(plane["area_mm2"] - expected) <= 0.01:
                    return True
    return False


def split_half_bore_info(
    model,
    h: dict,
    planes: list[dict],
    bounds: list[float],
) -> tuple[int, set[int]] | None:
    """Detect a genuine 180-deg split-housing half-bore saddle landing orthogonally on an outer flat split plane.

    Returns ``(open_side_idx, seam_edge_tags)`` where ``open_side_idx`` is the single outer-plane index
    in ``bounds`` (0..5) on which the semicircle opens, or ``None`` if not a true split half-bore.
    Accidental grazing breakouts or curved-boss breakouts fail these invariants and remain caught.
    """
    if h.get("kind") != "hole" or h.get("axis") not in ("x", "y", "z"):
        return None
    sweep = float(h.get("sweep_deg") or 0.0)
    if not (178.5 <= sweep <= 181.5):
        return None
    ax_i = "xyz".index(h["axis"])
    center = h.get("center_mm")
    if not center or len(center) != 3:
        return None
    rad = float(h["diameter_mm"]) * 0.5
    perp = [k for k in range(3) if k != ax_i]
    h_edges = h.get("_edges") or set()
    if not h_edges:
        return None

    for p_ax in perp:
        q_ax = perp[1] if perp[0] == p_ax else perp[0]
        p_name = "xyz"[p_ax]
        for is_max in (False, True):
            side = p_ax + (3 if is_max else 0)
            plane_lvl = bounds[side]
            if abs(float(center[p_ax]) - plane_lvl) > 0.015:
                continue
            # Require actual outer flat mating plane(s) at this split level sharing both diameter edges
            mating_edges: set[int] = set()
            for pf in planes:
                if pf["axis"] == p_name and abs(pf["level_mm"] - plane_lvl) <= 0.015:
                    mating_edges.update(pf["_edges"])
            shared = h_edges & mating_edges
            if len(shared) < 2:
                continue
            hit_lo = False
            hit_hi = False
            ortho_edges: set[int] = set()
            for edge in shared:
                bb = model.getBoundingBox(1, edge)
                if bb[ax_i + 3] - bb[ax_i] < 0.01:
                    continue
                if abs(bb[p_ax] - plane_lvl) > 0.02 or abs(bb[p_ax + 3] - plane_lvl) > 0.02:
                    continue
                neighbors = model.getAdjacencies(1, edge)[0]
                if len(neighbors) != 2:
                    continue
                lo, hi = model.getParametrizationBounds(1, edge)
                pt = model.getValue(1, edge, [0.5 * (lo[0] + hi[0])])
                normals = [model.getNormal(tag, model.getParametrization(2, tag, pt)) for tag in neighbors]
                # Orthogonal intersection (|n_cyl · n_plane| ~ 0) proves semicircle center lies on split plane
                if abs(sum(a * b for a, b in zip(*normals))) > 0.03:
                    continue
                q_mid = 0.5 * (bb[q_ax] + bb[q_ax + 3])
                if abs(q_mid - (float(center[q_ax]) - rad)) <= 0.08:
                    hit_lo = True
                    ortho_edges.add(edge)
                elif abs(q_mid - (float(center[q_ax]) + rad)) <= 0.08:
                    hit_hi = True
                    ortho_edges.add(edge)
            if hit_lo and hit_hi:
                return side, ortho_edges
    return None


def exterior_breakouts(
    model,
    cylinders: list[dict],
    planes: list[dict],
    bounds: list[float],
    *,
    allowed_split_edges: set[int] | None = None,
) -> list[dict]:
    """Check raw walls before the hole sweep cutoff can discard a broken bore."""
    exterior = set()
    for face in planes:
        axis = "xyz".index(face["axis"])
        side = axis + (3 if face["outward_sign"] > 0 else 0)
        if abs(face["level_mm"] - bounds[side]) <= 0.01:
            exterior.update(face["_edges"])
    curved = set().union(*(face["edges"] for face in cylinders if face["kind"] == "boss"))
    exterior.update(curved)
    split_ok = allowed_split_edges or set()

    failures = []
    for face in cylinders:
        if face["kind"] != "hole" or face["axis"] not in ("x", "y", "z"):
            continue
        axis = "xyz".index(face["axis"])
        # External profile arcs can terminate at an outer flat. A scallop
        # centered outside the stock is not evidence of an internal bore.
        center = face["axis_point"]
        outside = any(not bounds[k] - 0.001 <= center[k] <= bounds[k+3] + 0.001
                      for k in range(3) if k != axis)
        for edge in face["edges"] & exterior:
            if edge in split_ok and edge not in curved:
                continue
            if outside and edge not in curved:
                continue
            bb = model.getBoundingBox(1, edge)
            edge_span = bb[axis + 3] - bb[axis]
            if edge_span < 0.01:
                continue
            # A small concave corner fillet (<= 105 deg sweep, e.g. R3 rib-to-hood blend)
            # sitting on a curved perpendicular surface produces a tiny end-cap contact rim
            # (<< axial fillet length), not a lateral bore side-wall breakout.
            f_span = float(face.get("span_hi", 0.0)) - float(face.get("span_lo", 0.0))
            f_sweep = math.degrees(abs(float(face.get("u_hi", 0.0)) - float(face.get("u_lo", 0.0))))
            if edge in curved and f_sweep <= 105.0 and f_span > 1.0 and edge_span < min(0.5, 0.15 * f_span):
                continue
            # A tangent fillet also has a common edge. Require a sharp
            # intersection, with distinct surface normals at the edge.
            neighbors = model.getAdjacencies(1, edge)[0]
            if len(neighbors) != 2:
                continue
            lo, hi = model.getParametrizationBounds(1, edge)
            point = model.getValue(1, edge, [(lo[0]+hi[0])/2])
            normals = [model.getNormal(tag, model.getParametrization(2, tag, point)) for tag in neighbors]
            dot_n = abs(sum(a*b for a, b in zip(*normals)))
            if dot_n > 0.99999:
                continue
            # A split-housing internal arch/saddle whose cylinder center lies strictly on a flat
            # outer mating plane meets that flat plane orthogonally (|n_cyl · n_plane| ~ 0).
            # Accidental side breakouts either hit a curved boss or intersect non-orthogonally with
            # their center offset inside the stock, so they remain caught.
            if edge not in curved and dot_n <= 0.02:
                on_flat_split = any(
                    abs(center[k] - bounds[k + (3 if hi_s else 0)]) <= 0.015
                    and abs(point[k] - bounds[k + (3 if hi_s else 0)]) <= 0.015
                    for k in range(3) if k != axis
                    for hi_s in (False, True)
                )
                if on_flat_split:
                    continue
            failures.append({"axis": face["axis"], "diameter_mm": round(face["diameter_mm"], 4),
                             "point_mm": [round(float(x), 4) for x in point]})
            break
    return failures


def is_planar_bevel(model, tag: int, edges: list, axes: tuple[int, int], length: float) -> bool:
    """A planar bevel bridges two perpendicular stock faces along its long edges."""
    supports = set()
    for dim, edge in edges:
        if dim != 1 or model.getType(1, edge) != "Line":
            continue
        if model.occ.getMass(1, edge) < length * 0.5:
            continue
        for neighbor in model.getAdjacencies(1, edge)[0]:
            if neighbor == tag or model.getType(2, neighbor) != "Plane":
                continue
            uv = model.getParametrizationBounds(2, neighbor)[0]
            normal = model.getNormal(neighbor, uv)
            supports.update(axis for axis in axes if abs(normal[axis]) > 0.999)
    return len(supports) == 2
