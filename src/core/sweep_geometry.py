"""Finite, tangent open 3D line/three-point-arc paths for native sweep cuts."""
from __future__ import annotations
import math

TOL = 1e-6
def sub(a,b):return [x-y for x,y in zip(a,b)]
def dot(a,b):return sum(x*y for x,y in zip(a,b))
def cross(a,b):return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]
def unit(a):
    length=math.sqrt(dot(a,a))
    if length<TOL:raise ValueError('Degenerate sweep direction')
    return [v/length for v in a]
def point(value):
    if not isinstance(value,(list,tuple)) or len(value)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) for v in value):raise ValueError('Sweep coordinates must be finite XYZ')
    return list(map(float,value))

def arc_geometry(start,mid,end):
    u,v=sub(mid,start),sub(end,start);n=cross(u,v);n2=dot(n,n)
    if min(math.dist(start,mid),math.dist(mid,end),math.dist(start,end))<TOL or n2<TOL**4:raise ValueError('Three distinct non-collinear arc points required')
    a,b=cross(v,n),cross(n,u)
    center=[start[i]+(dot(u,u)*a[i]+dot(v,v)*b[i])/(2*n2) for i in range(3)]
    radius=math.dist(start,center);normal=unit(n)
    r0,r1,rm=map(unit,(sub(start,center),sub(end,center),sub(mid,center)))
    angle=lambda v:math.atan2(dot(normal,cross(r0,v)),dot(r0,v))%(2*math.pi)
    sweep,half=angle(r1),angle(rm)
    if not 1e-9<half<sweep-1e-9:raise ValueError('Arc midpoint is not inside the directed arc')
    return dict(center=center,radius=radius,normal=normal,sweep=sweep,length=radius*sweep,
                tangent_start=unit(cross(normal,r0)),tangent_end=unit(cross(normal,r1)))

def segments(path):
    start=path['start']
    for raw in path['segments']:
        end=raw['to'];kind=raw['type']
        item={**raw,'start':start,'end':end}
        if kind=='line':
            tangent=unit(sub(end,start));item.update(length=math.dist(start,end),tangent_start=tangent,tangent_end=tangent)
        else:item.update(arc_geometry(start,raw['mid'],end))
        yield item;start=end

def normalize_path(value):
    if not isinstance(value,dict) or set(value)!={'start','segments'}:raise ValueError('Sweep path requires start and segments')
    start=point(value['start']);raw=value['segments']
    if not isinstance(raw,list) or not 1<=len(raw)<=128:raise ValueError('Sweep requires 1..128 path segments')
    clean=[]
    for s in raw:
        if not isinstance(s,dict):raise ValueError('Invalid sweep segment')
        kind=s.get('type');keys={'type','to','mid'} if kind=='arc' else {'type','to'}
        if kind not in ('line','arc') or set(s)!=keys:raise ValueError('Sweep supports line or three-point arc segments')
        row=dict(type=kind,to=point(s['to']))
        if kind=='arc':row['mid']=point(s['mid'])
        clean.append(row)
    path=dict(start=start,segments=clean);previous=None
    for segment in segments(path):
        if previous is not None and dot(previous['tangent_end'],segment['tangent_start'])<1-1e-8:raise ValueError('Sweep path must be tangent at every internal junction')
        previous=segment
    if math.dist(start,clean[-1]['to'])<TOL:raise ValueError('Only open sweep paths are currently supported')
    return path

def profile_uv(plane,p):
    if plane=='front':return [p[0],p[1]]
    if plane=='top':return [p[0],-p[2]]
    if plane=='right':return [-p[2],p[1]]
    raise ValueError('Unsupported sweep profile plane')

def validate_start(plane,path,start_offset=0.0):
    axis={'front':2,'top':1,'right':0}[plane]
    if abs(path['start'][axis]-float(start_offset))>TOL:raise ValueError('Sweep profile must start on its profile plane (plane + start_offset)')
    if abs(next(segments(path))['tangent_start'][axis])<1-1e-8:raise ValueError('Sweep must start perpendicular to the profile plane')

def path_length(path):return sum(s['length'] for s in segments(path))
