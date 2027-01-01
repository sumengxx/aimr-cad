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

def _polyline_3d_to_segments(value):
    """Expand a 3D multi-bend polyline `{points: [[x,y,z],...], bend_radius: R | bend_radii: [...]}`
    into exact C1-tangent 3D line + three-point circular arc segments."""
    raw_pts = value.get('points')
    if not isinstance(raw_pts, list) or len(raw_pts) < 2 or len(raw_pts) > 65:
        raise ValueError('3D sweep polyline requires 2..65 XYZ points')
    pts = [point(p) for p in raw_pts]
    n_pts = len(pts)
    if n_pts == 2:
        if math.dist(pts[0], pts[1]) < TOL:
            raise ValueError('3D sweep polyline endpoints must be distinct')
        return dict(start=pts[0], segments=[dict(type='line', to=pts[1])])

    n_corners = n_pts - 2
    if 'bend_radii' in value and value['bend_radii'] is not None:
        rr = value['bend_radii']
        if not isinstance(rr, list) or len(rr) != n_corners:
            raise ValueError(f'bend_radii length ({len(rr) if isinstance(rr, list) else type(rr).__name__}) must equal internal corner count ({n_corners})')
        radii = [float(r) for r in rr]
    elif 'bend_radius' in value and value['bend_radius'] is not None:
        radii = [float(value['bend_radius'])] * n_corners
    else:
        raise ValueError('3D sweep polyline with >= 3 points requires bend_radius or bend_radii')
    if any(not math.isfinite(r) or r < 0.0 for r in radii):
        raise ValueError('3D sweep bend_radius values must be finite and >= 0')

    dirs, lens = [], []
    for a, b in zip(pts[:-1], pts[1:]):
        ln = math.dist(a, b)
        if ln < TOL:
            raise ValueError('3D sweep polyline contains zero-length segment')
        dirs.append(unit(sub(b, a)))
        lens.append(ln)

    setbacks = [0.0] * n_pts
    corners = [None] * n_pts
    for i in range(1, n_pts - 1):
        u_in = dirs[i - 1]
        u_out = dirs[i]
        cos_th = max(-1.0, min(1.0, dot(u_in, u_out)))
        theta = math.acos(cos_th)
        r = radii[i - 1]
        if theta < 1e-5 or r <= 1e-6:
            if theta >= 1e-5 and r <= 1e-6:
                raise ValueError(f'3D sweep corner {i} turns {math.degrees(theta):.1f} deg and requires bend_radius > 0 for C1 tangency')
            continue
        if theta > math.pi - 1e-3:
            raise ValueError(f'3D sweep corner {i} reverses ~180 deg; split into two 90 deg bends')
        sb = r * math.tan(0.5 * theta)
        setbacks[i] = sb
        bis = unit(sub(u_out, u_in))
        t_in = [pts[i][k] - sb * u_in[k] for k in range(3)]
        t_out = [pts[i][k] + sb * u_out[k] for k in range(3)]
        c_dist = r / math.cos(0.5 * theta)
        mid_off = c_dist - r
        mid = [pts[i][k] + mid_off * bis[k] for k in range(3)]
        corners[i] = (t_in, mid, t_out)

    for leg_idx, ln in enumerate(lens):
        used_len = setbacks[leg_idx] + setbacks[leg_idx + 1]
        if used_len > ln + 1e-5:
            raise ValueError(
                f'3D sweep leg {leg_idx} length ({ln:.3f} mm) is shorter than adjacent bend setbacks '
                f'({setbacks[leg_idx]:.3f} + {setbacks[leg_idx+1]:.3f} = {used_len:.3f} mm); reduce bend_radius'
            )

    segs = []
    cur = pts[0]
    for i in range(1, n_pts - 1):
        c_data = corners[i]
        if c_data is None:
            if math.dist(cur, pts[i]) > 1e-5:
                segs.append(dict(type='line', to=pts[i]))
                cur = pts[i]
            continue
        t_in, mid, t_out = c_data
        if math.dist(cur, t_in) > 1e-5:
            segs.append(dict(type='line', to=t_in))
        segs.append(dict(type='arc', mid=mid, to=t_out))
        cur = t_out
    if math.dist(cur, pts[-1]) > 1e-5:
        segs.append(dict(type='line', to=pts[-1]))
    return dict(start=pts[0], segments=segs)


def normalize_path(value):
    if isinstance(value, dict) and 'points' in value:
        allowed_poly = {'points', 'bend_radius', 'bend_radii'}
        extra = set(value) - allowed_poly
        if extra:
            raise ValueError(f'3D sweep polyline has unsupported keys: {sorted(extra)}')
        value = _polyline_3d_to_segments(value)
    if not isinstance(value,dict) or set(value)!={'start','segments'}:raise ValueError('Sweep path requires start and segments (or 3D points + bend_radius)')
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
