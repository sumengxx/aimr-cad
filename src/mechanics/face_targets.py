"""Bounded analytic end-face contracts; proof uses geometry, never face indices."""
import math
from . import requirements as r

def kind(target):return target.get('shape','annulus')

def validate(target):
    common=('axis','coordinate_m','normal','area_m2','center_m')
    shape=kind(target) if isinstance(target,dict) else None
    extra=('radii_m',) if shape=='annulus' else ('shape','bounds_m') if shape=='rectangle' else ()
    r.keys(target,common+extra,common+extra,'face target')
    if shape not in ('annulus','rectangle') or target['axis'] not in ('x','y','z'):raise ValueError('未知端面形状或轴向')
    axis='xyz'.index(target['axis']);normal=target['normal'];center=target['center_m']
    if not r.vector(normal) or abs(normal[axis])!=1 or any(normal[i]!=0 for i in range(3) if i!=axis) or not r.number(target['coordinate_m']) or not r.vector(center) or center[axis]!=target['coordinate_m']:raise ValueError('端面法向、位置或中心不一致')
    r.positive(target['area_m2'],'端面面积')
    if shape=='annulus':
        radii=target['radii_m']
        if not isinstance(radii,list) or len(radii)!=2 or not all(r.number(v) for v in radii) or not 0<radii[0]<radii[1]:raise ValueError('环形半径无效')
        area=math.pi*(radii[1]**2-radii[0]**2)
    else:
        bounds=target['bounds_m']
        if not isinstance(bounds,list) or len(bounds)!=2 or not all(r.vector(v) for v in bounds):raise ValueError('矩形端面边界无效')
        lo,hi=bounds
        if lo[axis]!=hi[axis] or lo[axis]!=target['coordinate_m'] or any(lo[i]>=hi[i] for i in range(3) if i!=axis) or math.dist([(a+b)/2 for a,b in zip(lo,hi)],center)>1e-12:raise ValueError('矩形端面边界/中心不一致')
        area=math.prod(hi[i]-lo[i] for i in range(3) if i!=axis)
    if abs(area-target['area_m2'])>max(area*1e-10,1e-14):raise ValueError('端面尺寸与面积不一致')

def proof_matches(actual,expected):
    if not isinstance(actual,dict) or actual.get('shape','annulus')!=kind(expected):return False
    for key in ('normal','center_m'):
        if not r.vector(actual.get(key)) or math.dist(actual[key],expected[key])>1e-8:return False
    if not r.number(actual.get('area_m2')) or abs(actual['area_m2']-expected['area_m2'])>1e-10:return False
    if kind(expected)=='annulus':
        values=actual.get('radii_m')
        return isinstance(values,list) and len(values)==2 and all(r.number(v) for v in values) and math.dist(values,expected['radii_m'])<=1e-8
    bounds=actual.get('bounds_m')
    return isinstance(bounds,list) and len(bounds)==2 and all(r.vector(v) for v in bounds) and all(math.dist(a,b)<=1e-8 for a,b in zip(bounds,expected['bounds_m']))

def contains(target,point):
    if not r.vector(point):return False
    axis='xyz'.index(target['axis']);tol=1e-7
    if abs(point[axis]-target['coordinate_m'])>tol:return False
    if kind(target)=='rectangle':return all(a-tol<=p<=b+tol for a,p,b in zip(target['bounds_m'][0],point,target['bounds_m'][1]))
    rho=math.sqrt(sum((point[i]-target['center_m'][i])**2 for i in range(3) if i!=axis))
    return target['radii_m'][0]-tol<=rho<=target['radii_m'][1]+tol

def rectangle_proof(normal,points,area):
    """Exactly four straight edges must connect the four axis-aligned corners."""
    if len(points)!=4 or any(len(pair)!=2 or not all(r.vector(p) for p in pair) for pair in points):return None
    unique=[];edges=set();degrees={}
    for pair in points:
        ids=[]
        for p in pair:
            matches=[i for i,v in enumerate(unique) if math.dist(p,v)<1e-8]
            if not matches:unique.append(p);matches=[len(unique)-1]
            ids.append(matches[0])
        if ids[0]==ids[1] or tuple(sorted(ids)) in edges:return None
        edges.add(tuple(sorted(ids)))
        for i in ids:degrees[i]=degrees.get(i,0)+1
        if sum(abs(a-b)>1e-8 for a,b in zip(*pair))!=1:return None
    if len(unique)!=4 or set(degrees.values())!={2}:return None
    lo=[min(p[i] for p in unique) for i in range(3)];hi=[max(p[i] for p in unique) for i in range(3)]
    center=[(a+b)/2 for a,b in zip(lo,hi)]
    return {'shape':'rectangle','normal':list(normal),'center_m':center,'area_m2':area,'bounds_m':[lo,hi]}
