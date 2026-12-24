"""Compare reopened artifacts; passing proves export consistency, not drawing compliance."""
import math
import struct
from collections import Counter
from pathlib import Path
from . import validator


def compare_snapshots(expected, actual, *, dims_tol_mm=.2, volume_rel_tol=1e-6,
                      volume_key='volume_m3'):
    errors=[]
    for side, state in [('source',expected),('reopened',actual)]:
        dims=state.get('dims_mm') or []
        vol=state.get(volume_key)
        if (len(dims)!=3 or not all(math.isfinite(v) and v>0 for v in dims)
                or not isinstance(vol,(int,float)) or not math.isfinite(vol) or vol<=0
                or not isinstance(state.get('bodies'),int) or state['bodies']<1):
            errors.append(side+': unavailable model state')
        scan=state.get('surfaces') or {}
        if not scan.get('available') or not scan.get('complete'):
            errors.append(side+': incomplete surface observation')
    if errors:return {'ok':False,'errors':errors,'status':'unverified'}
    if expected['bodies']!=actual['bodies']:errors.append('body count changed')
    if max(abs(a-b) for a,b in zip(expected['dims_mm'],actual['dims_mm']))>dims_tol_mm:
        errors.append('envelope changed')
    volume_error=abs(actual[volume_key]-expected[volume_key])/expected[volume_key]
    if volume_error>volume_rel_tol:errors.append('volume changed')
    # Check both directions: missing and extra analytical cylinders are both changes.
    for left,right in [(expected,actual),(actual,expected)]:
        for group in left['surfaces'].get('cylinders',[]):
            requirement={'axis':group['axis'],'center_mm':group['origin_mm'],
                         'radii_mm':[group['radius_mm']]}
            match=validator.match_hole(requirement,right['surfaces'].get('cylinders',[]),
                                      radius_tol_mm=.001,position_tol_mm=.01)
            axis_error=(min(math.dist(group['axis'],match['axis']),
                            math.dist(group['axis'],[-v for v in match['axis']]))
                        if match is not None else math.inf)
            if match is None or axis_error>2e-5:
                errors.append('analytical cylinder missing or changed')
                break
    return {'ok':not errors,'status':'passed' if not errors else 'failed','errors':errors,
            'volume_relative_error':volume_error,'dims_tolerance_mm':dims_tol_mm,
            'volume_relative_tolerance':volume_rel_tol,'volume_observation':volume_key}


def binary_stl_stats(path):
    data=Path(path).read_bytes()
    if len(data)<84:raise ValueError('truncated STL')
    count=struct.unpack_from('<I',data,80)[0]
    if not count or len(data)!=84+50*count:raise ValueError('not a complete binary STL')
    lo=[math.inf]*3;hi=[-math.inf]*3;volume=0.0;edges=Counter();winding=Counter()
    raw_edges=Counter();raw_winding=Counter();zero_adjustments=0;maximum_zero_noise=0.0
    # SW may encode a shared zero as 0 on one face and ~4e-16 mm on another.
    # Only numerical zero is canonicalized; nearby nonzero vertices are never welded.
    zero_epsilon_mm=1e-12
    for n in range(count):
        coords=struct.unpack_from('<9f',data,84+50*n+12)
        if not all(math.isfinite(v) for v in coords):raise ValueError('nonfinite STL vertex')
        a,b,c=[tuple(coords[i:i+3]) for i in (0,3,6)]
        for p in (a,b,c):
            for i in range(3):lo[i]=min(lo[i],p[i]);hi[i]=max(hi[i],p[i])
        volume+=(a[0]*(b[1]*c[2]-b[2]*c[1])+a[1]*(b[2]*c[0]-b[0]*c[2])
                 +a[2]*(b[0]*c[1]-b[1]*c[0]))/6
        for p,q in [(a,b),(b,c),(c,a)]:
            key=tuple(sorted((p,q)));raw_edges[key]+=1;raw_winding[key]+=1 if p<q else -1
        normalized=[]
        for point in (a,b,c):
            values=[]
            for value in point:
                if value and abs(value)<=zero_epsilon_mm:
                    zero_adjustments+=1;maximum_zero_noise=max(maximum_zero_noise,abs(value));value=0.0
                values.append(value)
            normalized.append(tuple(values))
        a,b,c=normalized
        for p,q in [(a,b),(b,c),(c,a)]:
            key=tuple(sorted((p,q)));edges[key]+=1;winding[key]+=1 if p<q else -1
    invalid=sum(v!=2 or winding[k]!=0 for k,v in edges.items())
    raw_invalid=sum(v!=2 or raw_winding[k]!=0 for k,v in raw_edges.items())
    return {'triangles':count,'dims_mm':[hi[i]-lo[i] for i in range(3)],
            'volume_mm3':abs(volume),'invalid_mesh_edges':invalid,'raw_invalid_mesh_edges':raw_invalid,
            'closure_method':'exact edge incidence after numerical-zero canonicalization only',
            'zero_coordinate_epsilon_mm':zero_epsilon_mm,'zero_coordinate_adjustments':zero_adjustments,
            'maximum_zero_coordinate_noise_mm':maximum_zero_noise,'unit':'mm'}


def compare_stl(source, mesh):
    volume=source.get('volume_m3')
    if not volume or not source.get('dims_mm'):
        return {'ok':False,'status':'unverified','errors':['source state missing']}
    rel=abs(mesh['volume_mm3']-volume*1e9)/(volume*1e9)
    errors=[]
    if rel>.005:errors.append('mesh volume differs by more than 0.5%')
    if max(abs(a-b) for a,b in zip(source['dims_mm'],mesh['dims_mm']))>.2:
        errors.append('mesh envelope differs by more than 0.2mm')
    if mesh['invalid_mesh_edges']:errors.append('mesh is open or has inconsistent edge winding')
    return {'ok':not errors,'status':'passed' if not errors else 'failed', 'errors':errors,
            'volume_relative_error':rel,'volume_relative_tolerance':.005,
            'dims_tolerance_mm':.2, 'mesh':mesh}
