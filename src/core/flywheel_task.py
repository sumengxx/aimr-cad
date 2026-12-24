"""Nominal Scotch-yoke style flywheel with three staggered six-hole rings."""

import math

FAMILY = "stepped_flywheel"
LABEL = "阶梯飞轮试件"
LIMITATION = "仅生成有标注的名义几何。轮缘和凹台过渡保留直角，圆角及整件验收待确认。"
FIELDS = {
    "outer_d": "轮缘外径", "recess_d": "双侧凹台直径", "recess_depth": "每侧凹台深度",
    "web_t": "腹板厚度", "bore_d": "中心通孔直径",
    "large_d": "减重孔直径", "large_pcd": "减重孔分度圆",
    "outer_hole_d": "外圈孔直径", "outer_hole_pcd": "外圈孔分度圆",
    "hub_d": "轮毂孔直径", "hub_pcd": "轮毂孔分度圆",
}
RINGS = (("LIGHTENING", "large", 90), ("OUTER", "outer_hole", 0), ("HUB", "hub", 90))


def _circle(diameter, x=0, y=0):
    return dict(type="circle", cx=x, cy=y, r=diameter / 2)


def _cut(key, diameter, start, *, x=0, y=0, depth=None, reverse=False):
    return dict(id=key, op="cut", plane="front", from_plane=True, start_offset=start,
                profile=_circle(diameter, x, y), through=depth is None, depth=depth, reverse=reverse)


def plan(params, source, source_sha):
    outer, recess, depth, web, bore = (params[k] for k in ("outer_d", "recess_d", "recess_depth", "web_t", "bore_d"))
    thick = web + 2 * depth
    if not bore < recess < outer:
        raise ValueError("飞轮外径、凹台和中心孔直径须由大到小。")
    if not params["hub_pcd"] < params["large_pcd"] < params["outer_hole_pcd"]:
        raise ValueError("请核对轮毂孔、减重孔和外圈孔的分度圆顺序。")
    features = [
        dict(id="BASE", op="extrude", plane="front", depth=thick, profile=_circle(outer)),
        _cut("UPPER_RECESS", recess, thick, depth=depth),
        _cut("LOWER_RECESS", recess, 0, depth=depth, reverse=True),
        _cut("CENTRE_BORE", bore, thick),
    ]
    holes = [("CENTRE", 0, 0, bore)]
    for feature_id, prefix, phase in RINGS:
        diameter, pcd = params[prefix + "_d"], params[prefix + "_pcd"]
        points = []
        for i in range(6):
            angle = math.radians(phase + i * 60)
            points.append((round(pcd / 2 * math.cos(angle), 9), round(pcd / 2 * math.sin(angle), 9)))
        holes.extend((f"{feature_id}_{i}", x, y, diameter) for i, (x, y) in enumerate(points, 1))
        features.append(_cut(feature_id, diameter, thick, x=points[0][0], y=points[0][1]))
        features.append(dict(id=feature_id + "_PATTERN", op="pattern", type="circular",
                             source=[feature_id], center=[0, 0], count=6, angle=360))
    if any(math.hypot(x, y) + diameter / 2 >= recess / 2 for _, x, y, diameter in holes):
        raise ValueError("孔与凹台边界相交或相切。")
    for i, (_, x, y, diameter) in enumerate(holes):
        if any(math.hypot(x - a, y - b) <= (diameter + other) / 2 + 1e-7
               for _, a, b, other in holes[:i]):
            raise ValueError("飞轮孔位相交或相切，请核对孔径和分度圆。")

    def check(key, label, metric, **details):
        return dict(id=key, label=label, metric=metric, critical=True, tolerance_mm=0.01,
                    source_view="已复核的飞轮正视图与轴向剖面", **details)

    def probe(x, y, span):
        return dict(origin_mm=[x, y, -1], direction=[0, 0, 1], expected_material_mm=span)

    # Place the web/rim probes strictly in material, away from circular edges.
    web_point = ((recess / 2 + max(math.hypot(x, y) + dia / 2 for _, x, y, dia in holes)) / 2, 0)
    rim_point = ((outer + recess) / 4, 0)
    removed = sum((dia / 2) ** 2 for _, _, _, dia in holes) * web
    volume = math.pi * ((outer / 2) ** 2 * thick - 2 * (recess / 2) ** 2 * depth - removed)
    checks = [
        *[check("ENV_" + axis.upper(), label, "envelope", axis=axis, value_mm=value)
          for axis, label, value in (("x", "轮缘外径 X", outer), ("y", "轮缘外径 Y", outer), ("z", "总厚", thick))],
        check("RECESS_D", "凹台直径", "cylinder", axis=[0, 0, 1], center_mm=[0, 0, depth], radius_mm=recess / 2),
        *[check(key, "通孔 " + key, "cylinder", axis=[0, 0, 1], center_mm=[x, y, depth], radius_mm=dia / 2)
          for key, x, y, dia in holes],
        check("THROUGH", "19 条孔轴贯通", "ray_group", probes=[probe(x, y, []) for _, x, y, _ in holes]),
        check("WEB_RIM", "双侧凹台深度、腹板厚度及轮缘厚度", "ray_group",
              probes=[probe(*web_point, [[1 + depth, 1 + depth + web]]), probe(*rim_point, [[1, 1 + thick]])]),
        check("CYLINDERS", "圆柱面数量", "surface_count", surface_kind="cylindrical", count=22),
        check("VOLUME", "标注几何体积", "volume", value_mm3=volume, tolerance_mm3=max(0.01, volume * 1e-5)),
        check("SOLID", "单实体", "body_count", count=1),
    ]
    return (dict(version="2.0", unit="mm", name="flywheel_dimensioned_trial", features=features),
            dict(version=1, id=FAMILY, part=LABEL, revision="v1",
                 sources=[dict(path=source, sha256=source_sha)], checks=checks))
