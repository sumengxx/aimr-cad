"""Nominal external spur involute with explicit root-circle termination."""
import math


def profile(teeth, pitch, tip, root, pressure_deg, width):
    alpha = math.radians(pressure_deg)
    base = pitch * math.cos(alpha)
    if type(teeth) is not int or teeth < 3 or not 0 < alpha < math.pi/2 or not 0 < root < pitch < tip or width <= 0:
        raise ValueError("Invalid spur gear dimensions")
    t_min = math.sqrt(max(0.0, (root/base)**2-1))
    t_max = math.sqrt((tip/base)**2-1)
    half_base = math.pi/(2*teeth) + math.tan(alpha) - alpha
    half_tip = half_base - t_max + math.atan(t_max)
    half_root = half_base - t_min + math.atan(t_min)
    if not 0 < half_tip < half_root < math.pi/teeth:
        raise ValueError("Invalid tip or root tooth thickness")
    return dict(teeth=teeth, pitch=pitch, tip=tip, root=root, base=base, width=width,
                half_base=half_base, phase=math.pi/teeth, tmin=max(t_min, 1e-6), tmax=t_max)


def flank(p, t, side):
    angle = p["phase"] + side * p["half_base"]
    x = p["base"] * (math.cos(t) + t * math.sin(t))
    y = -side * p["base"] * (math.sin(t) - t * math.cos(t))
    return [x * math.cos(angle) - y * math.sin(angle), x * math.sin(angle) + y * math.cos(angle)]


def expressions(p, side):
    angle = p["phase"] + side * p["half_base"]
    c, s, b = math.cos(angle), math.sin(angle), p["base"]
    x = f"{b:.16g}*((cos(t)+t*sin(t))*({c:.16g})-({-side})*(sin(t)-t*cos(t))*({s:.16g}))"
    y = f"{b:.16g}*((cos(t)+t*sin(t))*({s:.16g})+({-side})*(sin(t)-t*cos(t))*({c:.16g}))"
    return x, y


def tooth_sketch(model, p, *, join_radius=None):
    """Create a closed profile with native equation-driven flanks."""
    from bridge.sw_session import cast
    from core import api_functions as api

    api.select_plane(model, "front")
    sketch = cast(model.SketchManager, "ISketchManager")
    sketch.InsertSketch(True)
    records = []
    for side in (-1, 1):
        x, y = expressions(p, side)
        spline = sketch.CreateEquationSpline2(
            x, y, "", format(p["tmin"], ".16f"), format(p["tmax"], ".16f"),
            False, 0, 0, 0, True, True)
        if spline is None:
            raise RuntimeError("EQUATION_SPLINE_NULL")
        segment = cast(spline, "ISketchSegment")
        curve = cast(segment.GetCurve(), "ICurve")
        domain = list(curve.GetEndParams())
        if len(domain) != 5 or domain[0] is not True:
            raise RuntimeError("EQUATION_PARAMETER_DOMAIN_UNAVAILABLE")
        actual = [list(curve.Evaluate2(float(t), 0))[:3] for t in domain[1:3]]
        expected = [flank(p, p[key], side) + [0] for key in ("tmin", "tmax")]
        errors = [math.dist([c*1000 for c in point], target) for point, target in zip(actual, expected)]
        if max(errors) > .001 or int(segment.GetType()) in (0, 1):
            raise RuntimeError("NATIVE_INVOLUTE_NOT_VERIFIED")
        records.append(dict(side=side, x_expression=x, y_expression=y, native_segment_type=int(segment.GetType()),
                            native_domain=domain, endpoints_m=actual, endpoint_errors_mm=errors))
    tip_left, tip_right = (flank(p, p["tmax"], side) for side in (-1, 1))
    flank_roots = [flank(p, p["tmin"], side) for side in (-1, 1)]
    radius = p["root"] if join_radius is None else join_radius
    roots = [[radius*math.cos(math.atan2(y, x)), radius*math.sin(math.atan2(y, x))]
             for x, y in flank_roots]
    with api._exact_sketch(sketch):
        for a, b in zip(roots, flank_roots):
            if math.dist(a, b) > .000001:
                if sketch.CreateLine(a[0]/1000, a[1]/1000, 0, b[0]/1000, b[1]/1000, 0) is None:
                    raise RuntimeError("TOOTH_JOIN_LINE_NULL")
        for a, b, direction in ((tip_left, tip_right, 1), (roots[1], roots[0], -1)):
            if sketch.CreateArc(0, 0, 0, a[0]/1000, a[1]/1000, 0, b[0]/1000, b[1]/1000, 0, direction) is None:
                raise RuntimeError("TOOTH_ARC_NULL")
    sketch.InsertSketch(True)
    return api.last_sketch_name(model), records


def extrude_tooth(model, p):
    """Extrude equation-driven native flanks, a tip arc and a root-circle join."""
    from core import api_functions as api

    name, records = tooth_sketch(model, p)
    if not api._select_sketch(model, name):
        raise RuntimeError("TOOTH_SKETCH_SELECTION_FAILED")
    return api.boss_extrude(model, p["width"]), records
