"""Finish a frozen explicit edge subset; unaffected sharp edges remain intentional."""
import math
from bridge.sw_session import cast
from . import edge_blend_checks as blend


class FinishRefused(RuntimeError):pass


def face_targets(model, point_mm, expected_edges=None, *, surface_kind='plane', radius_mm=None, sharp_only=False):
    if (not isinstance(point_mm,list) or len(point_mm)!=3 or
            any(type(v) not in (int,float) or not math.isfinite(v) for v in point_mm)):
        raise ValueError('FINITE_SOURCE_FACE_POINT_REQUIRED')
    bodies=cast(model,'IPartDoc').GetBodies2(0,False)
    if len(bodies)!=1:raise FinishRefused('ONE_SOLID_REQUIRED')
    matches=[]
    for raw in cast(bodies[0],'IBody2').GetFaces() or ():
        face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
        if surface_kind=='plane':
            if not surface.IsPlane():continue
        elif surface_kind=='cylinder':
            if not surface.IsCylinder():continue
            params=list(surface.CylinderParams)
            if radius_mm is None or abs(float(params[6])*1000-radius_mm)>.005:continue
        else:raise ValueError('SOURCE_SURFACE_KIND_REQUIRED')
        q=list(face.GetClosestPointOn(*[v/1000 for v in point_mm]) or ())[:3]
        if len(q)==3 and math.dist(point_mm,[v*1000 for v in q])<.001:matches.append(face)
    if len(matches)!=1:raise FinishRefused('SOURCE_PLANAR_FACE_NOT_UNIQUE')
    edges=list(matches[0].GetEdges() or ())
    if expected_edges is not None and len(edges)!=expected_edges:raise FinishRefused('SOURCE_FACE_EDGE_COUNT_CHANGED: '+str(len(edges)))
    targets=[]
    for raw in edges:
        edge=cast(raw,'IEdge');data=cast(edge.GetCurveParams3(),'ICurveParamData')
        lo,hi=float(data.UMinValue),float(data.UMaxValue)
        if not math.isfinite(lo+hi) or hi<=lo:raise FinishRefused('EDGE_PARAMETER_RANGE_UNVERIFIED')
        points=[list(edge.Evaluate2(lo+(hi-lo)*f,0))[:3] for f in blend.FRACTIONS]
        if sharp_only:
            faces=[cast(raw,'IFace2') for raw in edge.GetTwoAdjacentFaces2() or ()]
            if len(faces)!=2:raise FinishRefused('TWO_ADJACENT_FACES_REQUIRED')
            angles=[]
            for p in points:
                normals=[]
                for face in faces:
                    normal=blend.evaluation(cast(face.GetSurface(),'ISurface'),p)[:3]
                    if face.FaceInSurfaceSense():normal=[-v for v in normal]
                    normals.append(normal)
                angles.append(blend.angle_degrees(*normals))
            if all(a<=blend.SMOOTH_ANGLE_DEG for a in angles):continue
            if not all(a>blend.SMOOTH_ANGLE_DEG for a in angles):raise FinishRefused('MIXED_SHARP_SURFACE_EDGE')
        targets.append(dict(points_mm=[[float(v)*1000 for v in p] for p in points]))
    blend.validate_targets(targets)
    return targets


def source_surface_targets(model, group):
    targets={}
    for point in group['face_points_mm']:
        rows=face_targets(model,point,surface_kind=group['surface_kind'],radius_mm=group.get('surface_radius_mm'),sharp_only=True)
        for row in rows:targets[blend.edge_key(row['points_mm'])]=row
    result=list(targets.values());blend.validate_targets(result)
    if len(result)>128:raise FinishRefused('SOURCE_SURFACE_EDGE_SCOPE_TOO_LARGE')
    return result


def match_targets(edges, targets, tolerance_mm=.005):
    blend.validate_targets(targets)
    selected=[]
    for target in targets:
        matches=[]
        for i,raw in enumerate(edges):
            edge=cast(raw,'IEdge')
            for p in target['points_mm']:
                q=list(edge.GetClosestPointOn(*[v/1000 for v in p]) or ())[:3]
                if len(q)!=3 or not all(math.isfinite(v) for v in q):
                    raise FinishRefused('UNVERIFIED_EDGE_CLOSEST_POINT')
                if math.dist(p,[v*1000 for v in q])>tolerance_mm:break
            else:matches.append(i)
        if len(matches)!=1:raise FinishRefused('FROZEN_EDGE_TARGET_NOT_UNIQUE: '+str(matches))
        if matches[0] in selected:raise FinishRefused('DUPLICATE_NATIVE_EDGE_TARGET')
        selected.append(matches[0])
    return [edges[i] for i in selected]


def fillet_coverage(feature,targets,radius_mm,tolerance_mm=.005,*,faces_override=None):
    blend.validate_targets(targets)
    feature=cast(feature,'IFeature')
    data=cast(feature.GetDefinition(),'ISimpleFilletFeatureData2')
    actual_radius=float(data.DefaultRadius)*1000
    edge_count=int(data.GetEdgeCount())
    faces=[cast(f,'IFace2') for f in (faces_override if faces_override is not None else feature.GetFaces() or ())]
    if not faces:raise FinishRefused('FILLET_HAS_NO_NATIVE_FACES')
    rows=[]
    for target in targets:
        samples=[]
        for p in target['points_mm']:
            candidates=[]
            for face in faces:
                q=list(face.GetClosestPointOn(*[v/1000 for v in p]) or ())[:3]
                if len(q)!=3 or not all(math.isfinite(v) for v in q):
                    raise FinishRefused('UNVERIFIED_FILLET_CLOSEST_POINT')
                candidates.append((math.dist(p,[v*1000 for v in q]),face,q))
            _,face,q=min(candidates,key=lambda c:c[0])
            values=blend.evaluation(cast(face.GetSurface(),'ISurface'),q)
            samples.append(blend.sample_result(p,[v*1000 for v in q],values[9:11],radius_mm,tolerance_mm))
        rows.append(dict(passed=all(s['passed'] for s in samples),samples=samples))
    return dict(ok=abs(actual_radius-radius_mm)<=tolerance_mm and edge_count==len(targets) and all(r['passed'] for r in rows),
        radius_mm=actual_radius,definition_edge_count=edge_count,requested_edges=len(targets),
        covered_edges=sum(r['passed'] for r in rows),edges=rows,
        scope='Explicit frozen source edge subset; three interior samples with native blend-face principal radii')


def measure_selected(model,check):
    part=cast(model,'IPartDoc');feature=cast(part.FeatureByName(check['feature_name']),'IFeature')
    if feature is None:raise FinishRefused('BOUND_FILLET_FEATURE_MISSING')
    faces=[]
    for name in check['coverage_features']:
        descendant=cast(part.FeatureByName(name),'IFeature')
        if descendant is None:raise FinishRefused('BOUND_COVERAGE_FEATURE_MISSING')
        faces.extend(list(descendant.GetFaces() or ()))
    result=fillet_coverage(feature,check['targets'],check['radius_mm'],check['tolerance_mm'],faces_override=faces)
    result.update(status='passed' if result['ok'] else 'failed',coverage_scope='selected_edges',
                  contract_digest=blend.contract_digest(check))
    return result
