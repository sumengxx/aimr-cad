"""Independent interior samples of explicit convex, straight, planar R edges.

This is a per-edge radius/axis/trim check, not proof of every end transition or
the drawing's unspecified fillet extent. The pre-operation edge list is frozen.
"""
import math
from bridge.sw_session import cast

AXIAL_FRACTIONS=(.25,.5,.75)
ARC_FRACTIONS=(.2,.5,.8)

def _dot(a,b):return sum(x*y for x,y in zip(a,b))
def _sub(a,b):return [x-y for x,y in zip(a,b)]
def _unit(a):
    if len(a)!=3 or not all(math.isfinite(v) for v in a):raise ValueError('Invalid fillet vector')
    size=math.sqrt(_dot(a,a))
    if size<1e-10:raise ValueError('Degenerate fillet vector')
    return [v/size for v in a]
def _line_distance(point,origin,axis):
    delta=_sub(point,origin);t=_dot(delta,axis)
    return math.dist(delta,[t*v for v in axis])

def target(ends_mm,normals,radius_mm):
    if len(ends_mm)!=2 or any(len(p)!=3 for p in ends_mm) or not all(math.isfinite(v) for p in ends_mm for v in p):raise ValueError('Invalid fillet endpoints')
    if not math.isfinite(radius_mm) or radius_mm<=0:raise ValueError('Invalid fixed radius')
    if len(normals)!=2:raise ValueError('Two adjacent planes required')
    axis=_unit(_sub(ends_mm[1],ends_mm[0]));n1,n2=map(_unit,normals);dot=_dot(n1,n2)
    if any(abs(_dot(n,axis))>1e-6 for n in (n1,n2)) or not -1+1e-6<dot<1-1e-6:raise ValueError('Unsupported planar corner')
    offset=[-radius_mm*(a+b)/(1+dot) for a,b in zip(n1,n2)]
    origin=[a+b for a,b in zip(ends_mm[0],offset)];angle=math.acos(dot)
    samples=[]
    for t in AXIAL_FRACTIONS:
        q=[(1-t)*a+t*b for a,b in zip(*ends_mm)]
        for u in ARC_FRACTIONS:
            radial=[(math.sin((1-u)*angle)*a+math.sin(u*angle)*b)/math.sin(angle) for a,b in zip(n1,n2)]
            samples.append({'axial_fraction':t,'arc_fraction':u,'point_mm':[p+o+radius_mm*n for p,o,n in zip(q,offset,radial)]})
    return {'ends_mm':[list(p) for p in ends_mm],'adjacent_outward_normals':[n1,n2],
            'radius_mm':radius_mm,'axis':axis,'axis_origin_mm':origin,'samples':samples}

def capture(edges,radius_mm):
    result=[]
    for index,raw in enumerate(edges):
        edge=cast(raw,'IEdge');curve=cast(edge.GetCurve(),'ICurve')
        if not curve.IsLine():raise ValueError('Verified straight-edge finishing requires lines')
        points=[[float(v)*1000 for v in cast(p,'IVertex').GetPoint()] for p in (edge.GetStartVertex(),edge.GetEndVertex())]
        faces=[cast(f,'IFace2') for f in edge.GetTwoAdjacentFaces2() or ()]
        if len(faces)!=2 or not all(cast(f.GetSurface(),'ISurface').IsPlane() for f in faces):raise ValueError('Verified finishing requires two adjacent planes')
        item=target(points,[list(f.Normal) for f in faces],float(radius_mm));item['edge_index']=index+1
        result.append(item)
    if not result:raise ValueError('Empty fillet target set')
    # Duplicate targets must not inflate the claimed edge coverage.
    keys=[tuple(sorted(tuple(round(v,6) for v in p) for p in item['ends_mm'])) for item in result]
    if len(set(keys))!=len(keys):raise ValueError('Duplicate fillet edge targets')
    return result

def evaluate(targets,cylinders,closest,*,tolerance_mm=.01):
    if not targets:raise ValueError('No frozen fillet targets')
    if not math.isfinite(tolerance_mm) or not 0<tolerance_mm<=.01:raise ValueError('Invalid measurement tolerance')
    rows=[]
    for item in targets:
        candidates=[]
        for face in cylinders:
            try:
                axis=_unit(face['axis']);radius=float(face['radius_mm'])
                if not math.isfinite(radius):continue
                if abs(radius-item['radius_mm'])<=tolerance_mm and abs(_dot(axis,item['axis']))>=1-1e-8 and _line_distance(item['axis_origin_mm'],face['origin_mm'],axis)<=tolerance_mm:candidates.append(face)
            except (ValueError,TypeError,KeyError):continue
        samples=[]
        for sample in item['samples']:
            distances=[]
            for face in candidates:
                try:
                    q=closest(face,sample['point_mm'])
                    if q is not None and len(q)>=3 and all(math.isfinite(v) for v in q[:3]):distances.append(math.dist(sample['point_mm'],q[:3]))
                except Exception:pass
            distance=min(distances) if distances else None
            samples.append({**sample,'distance_mm':distance,'passed':distance is not None and distance<=tolerance_mm})
        passed=bool(samples) and all(s['passed'] for s in samples)
        rows.append({'edge_index':item['edge_index'],'ends_mm':item['ends_mm'],'radius_mm':item['radius_mm'],
                     'status':'passed' if passed else 'failed','candidate_cylinders':len(candidates),'samples':samples})
    count=sum(row['status']=='passed' for row in rows)
    return {'ok':count==len(rows),'status':'passed' if count==len(rows) else 'failed','covered_edges':count,
            'requested_edges':len(rows),'tolerance_mm':tolerance_mm,'edges':rows,
            'scope':'逐原始直边的3个内部截面×3个弧向点；核对实际R、轴线和裁剪面；不证明端部过渡或未指定整圈范围'}

def measure(model,targets):
    faces={};cylinders=[]
    for body in cast(model,'IPartDoc').GetBodies2(0,False) or ():
        for raw in cast(body,'IBody2').GetFaces() or ():
            face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
            if not surface.IsCylinder():continue
            values=list(surface.CylinderParams)
            key=len(cylinders);faces[key]=face
            cylinders.append({'key':key,'origin_mm':[v*1000 for v in values[:3]],'axis':list(values[3:6]),'radius_mm':values[6]*1000})
    def closest(item,point):
        q=faces[item['key']].GetClosestPointOn(*[v/1000 for v in point])
        return [float(v)*1000 for v in q[:3]] if q else None
    return evaluate(targets,cylinders,closest)

def compare_observations(source,imported):
    """Exchange consistency can pass while an unfinished design remains failed."""
    def signatures(groups):
        return [(g['id'],g['requested_edges'],g['covered_edges'],
                 [(e['edge_index'],e['ends_mm'],e['radius_mm'],e['status'],[s['passed'] for s in e['samples']]) for e in g['edges']]) for g in groups]
    same=bool(source) and signatures(source)==signatures(imported)
    return {'ok':same,'source':source,'imported':imported,
            'design_coverage_ok':bool(source) and all(g['ok'] for g in source) and all(g['ok'] for g in imported),
            'scope':'导出前后逐边采样结果一致性；保持既有失败不等于设计验收通过'}
