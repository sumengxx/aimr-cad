"""Frozen sharp-edge inventory and sampled constant-radius blend coverage.

ISurface.EvaluateAtPoint returns normal and two principal curvatures (SW2024).
Coverage is sampled at three interior parameters per original edge. It is not
a proof over every surface point or of a drawing's unspecified edge scope.
"""
import hashlib,json,math
from bridge.sw_session import cast

FRACTIONS=(.2,.5,.8)
SMOOTH_ANGLE_DEG=.1


def unit(values):
    if len(values)!=3 or not all(math.isfinite(v) for v in values):
        raise ValueError('INVALID_SURFACE_NORMAL')
    length=math.sqrt(sum(v*v for v in values))
    if length<1e-12:raise ValueError('ZERO_SURFACE_NORMAL')
    return [v/length for v in values]


def angle_degrees(a,b):
    a,b=unit(a),unit(b)
    return math.degrees(math.acos(max(-1.,min(1.,sum(x*y for x,y in zip(a,b))))))


def evaluation(surface,point_m):
    values=list(surface.EvaluateAtPoint(*point_m) or ())
    if len(values)!=11 or not all(math.isfinite(v) for v in values):
        raise RuntimeError('UNVERIFIED_SURFACE_EVALUATION')
    unit(values[:3])
    return values


def edge_key(points):
    forward=tuple(tuple(round(v,6) for v in p) for p in points)
    return min(forward,tuple(reversed(forward)))


def inspect(model):
    bodies=list(cast(model,'IPartDoc').GetBodies2(0,False) or ())
    if len(bodies)!=1:raise RuntimeError('ONE_SOLID_BODY_REQUIRED')
    selected=[];rows=[];seen=set()
    for number,raw in enumerate(cast(bodies[0],'IBody2').GetEdges() or (),1):
        edge=cast(raw,'IEdge');curve=cast(edge.GetCurve(),'ICurve')
        data=cast(edge.GetCurveParams3(),'ICurveParamData')
        lo,hi=float(data.UMinValue),float(data.UMaxValue)
        if not math.isfinite(lo+hi) or hi<=lo:raise RuntimeError('INVALID_EDGE_PARAMETER_INTERVAL')
        faces=[cast(f,'IFace2') for f in edge.GetTwoAdjacentFaces2() or ()]
        if len(faces)!=2:raise RuntimeError('TWO_ADJACENT_FACES_REQUIRED')
        points=[];angles=[]
        for t in FRACTIONS:
            # GetCurveParams3 describes the trimmed edge parameterization. The
            # underlying ICurve can use a different origin/sense/range.
            p=list(edge.Evaluate2(lo+(hi-lo)*t,0) or ())[:3]
            if len(p)!=3 or not all(math.isfinite(v) for v in p):raise RuntimeError('UNVERIFIED_EDGE_POINT')
            nearest=list(edge.GetClosestPointOn(*p) or ())[:3]
            if len(nearest)!=3 or math.dist(p,nearest)>1e-8:raise RuntimeError('SAMPLE_NOT_ON_TRIMMED_EDGE')
            normals=[]
            for face in faces:
                n=evaluation(cast(face.GetSurface(),'ISurface'),p)[:3]
                if face.FaceInSurfaceSense():n=[-v for v in n]
                normals.append(n)
            points.append([v*1000 for v in p]);angles.append(angle_degrees(*normals))
        key=edge_key(points)
        if key in seen:raise RuntimeError('DUPLICATE_EDGE_INVENTORY')
        seen.add(key)
        sharp=all(a>SMOOTH_ANGLE_DEG for a in angles)
        smooth=all(a<=SMOOTH_ANGLE_DEG for a in angles)
        status='sharp' if sharp else ('smooth' if smooth else 'mixed')
        row=dict(index=number,points_mm=points,angles_deg=angles,status=status,
                 curve_kind='line' if curve.IsLine() else ('circle' if curve.IsCircle() else 'other'))
        rows.append(row)
        if sharp:selected.append(edge)
    if not rows:raise RuntimeError('EMPTY_EDGE_INVENTORY')
    result=dict(complete=all(r['status']!='mixed' for r in rows),edges=rows,
                sharp_count=len(selected),smooth_count=sum(r['status']=='smooth' for r in rows),
                mixed_count=sum(r['status']=='mixed' for r in rows),angle_threshold_deg=SMOOTH_ANGLE_DEG)
    return result,selected


def validate_targets(targets):
    if not isinstance(targets,list) or not 1<=len(targets)<=512:raise ValueError('BOUNDED_EDGE_TARGETS_REQUIRED')
    keys=[]
    for row in targets:
        points=row.get('points_mm')
        if (not isinstance(points,list) or len(points)!=len(FRACTIONS) or
                any(len(p)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) for v in p) for p in points)):
            raise ValueError('THREE_FINITE_EDGE_SAMPLES_REQUIRED')
        keys.append(edge_key(points))
    if len(keys)!=len(set(keys)):raise ValueError('DUPLICATE_EDGE_TARGETS')


def contract_digest(check):
    validate_targets(check['targets'])
    value=dict(feature_name=check['feature_name'],radius_mm=check['radius_mm'],
               tolerance_mm=check['tolerance_mm'],targets=[row['points_mm'] for row in check['targets']])
    if check.get('scope')=='selected_edges':value.update(scope='selected_edges',coverage_features=check['coverage_features'])
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def sample_result(point_mm,closest_mm,curvatures,radius_mm,tolerance_mm):
    distance=math.dist(point_mm,closest_mm)
    radii=[1000/abs(k) for k in curvatures if math.isfinite(k) and abs(k)>1e-12]
    radius_ok=any(abs(r-radius_mm)<=tolerance_mm for r in radii)
    return dict(distance_mm=distance,principal_radii_mm=radii,
                passed=1e-4<distance<2*radius_mm and radius_ok)


def measure(model,check):
    if check.get('scope')=='selected_edges':
        from .bound_edge_finishes import measure_selected
        return measure_selected(model,check)
    targets=check['targets'];validate_targets(targets)
    radius=float(check['radius_mm']);tol=float(check['tolerance_mm'])
    feature=cast(cast(model,'IPartDoc').FeatureByName(check['feature_name']),'IFeature')
    if feature is None:raise RuntimeError('BLEND_FEATURE_MISSING')
    definition=cast(feature.GetDefinition(),'ISimpleFilletFeatureData2')
    observed_radius=float(definition.DefaultRadius)*1000
    edge_count=int(definition.GetEdgeCount())
    faces=[cast(f,'IFace2') for f in feature.GetFaces() or ()]
    if not faces:raise RuntimeError('BLEND_FACES_MISSING')
    rows=[]
    for number,target in enumerate(targets,1):
        samples=[]
        for p in target['points_mm']:
            closest=[]
            for face in faces:
                q=list(face.GetClosestPointOn(*[v/1000 for v in p]) or ())
                if len(q)<3 or not all(math.isfinite(v) for v in q[:3]):raise RuntimeError('UNVERIFIED_BLEND_CLOSEST_POINT')
                closest.append((math.dist(p,[v*1000 for v in q[:3]]),face,q[:3]))
            _,face,q=min(closest,key=lambda r:r[0])
            values=evaluation(cast(face.GetSurface(),'ISurface'),q)
            samples.append(sample_result(p,[v*1000 for v in q],values[9:11],radius,tol))
        rows.append(dict(edge_index=number,passed=all(s['passed'] for s in samples),samples=samples))
    remaining,_=inspect(model)
    ok=(abs(observed_radius-radius)<=tol and edge_count==len(targets) and remaining['complete'] and
        remaining['sharp_count']==0 and all(r['passed'] for r in rows))
    return dict(status='passed' if ok else 'failed',ok=ok,contract_digest=contract_digest(check),radius_mm=observed_radius,
                definition_edge_count=edge_count,requested_edges=len(targets),blend_face_count=len(faces),
                covered_edges=sum(r['passed'] for r in rows),edges=rows,remaining_edges=remaining,
                scope='all frozen sharp edges; 3 interior points per original edge with closest blend-face principal radius; no claim of continuous-point proof')
