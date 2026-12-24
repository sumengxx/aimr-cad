"""Drawing-bound driver shaft candidate; drill point remains explicitly unresolved."""
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / 'requirements/pump_driver_shaft.json'


def load_spec():
    spec = json.loads(SPEC.read_text(encoding='utf-8'))
    path = (ROOT / spec['source']['path']).resolve()
    if not path.is_relative_to(ROOT) or hashlib.sha256(path.read_bytes()).hexdigest() != spec['source']['sha256']:
        raise ValueError('DRAWING_SOURCE_CHANGED')
    if spec['id'] != 'pump_driver_shaft' or spec['part_id'] != 1:
        raise ValueError('WRONG_PART_IDENTITY')
    return spec


def instruction():
    spec = load_spec(); d = spec['dimensions_mm']
    shoulder = d['length'] - d['tail_length']
    start = shoulder + d['key_start_from_shoulder']
    radius = d['key_width'] / 2
    end = start + d['key_length']
    # Exact lines and semicircles in world YZ, not a faceted key-slot silhouette.
    slot = dict(type='path', start=[-radius, start + radius], segments=[
        dict(type='line', to=[-radius, end-radius]),
        dict(type='arc', to=[radius, end-radius], center=[0, end-radius], clockwise=True),
        dict(type='line', to=[radius, start+radius]),
        dict(type='arc', to=[-radius, start+radius], center=[0, start+radius], clockwise=True)])
    tail_r = d['tail_diameter']/2
    floor = d['key_floor_from_opposite_tangent'] - tail_r
    return dict(version='2.0', unit='mm', name='齿轮泵-01-主动轴-名义结构候选-钻尖待定',
        review_reasons=spec['unresolved'], features=[
            dict(id='MAIN', op='extrude', profile=dict(type='circle', cx=0, cy=0, r=d['main_diameter']/2), depth=shoulder),
            dict(id='TAIL', op='extrude', profile=dict(type='circle', cx=0, cy=0, r=tail_r), start_offset=shoulder, depth=d['tail_length']),
            dict(id='RADIAL', op='cut', plane='right', from_plane=True, start_offset=d['main_diameter']/2,
                 profile=dict(type='circle', cx=0, cy=d['hole_axial_position'], r=d['hole_diameter']/2), depth=d['hole_cylindrical_depth']),
            dict(id='KEY', op='cut', plane='right', from_plane=True, start_offset=tail_r,
                 profile=slot, depth=tail_r-floor),
            dict(id='C_LARGE', op='chamfer', target='MAIN.bottom_edges', distance=d['end_chamfer'], angle=45),
            dict(id='C_SMALL', op='chamfer', target='TAIL.top_edges', distance=d['end_chamfer'], angle=45)])


def _integrate(f, steps=2048):
    low, high = -math.pi/2, math.pi/2
    h = (high-low)/steps
    return h/3*(f(low)+f(high)+sum((4 if i%2 else 2)*f(low+i*h) for i in range(1,steps)))


def expected_volume():
    d=load_spec()['dimensions_mm']
    r, t, c = d['main_diameter']/2, d['tail_diameter']/2, d['end_chamfer']
    main=d['length']-d['tail_length']
    volume=math.pi*(r*r*main+t*t*d['tail_length']) - math.pi*((r+t)*c*c-2*c**3/3)
    h=d['hole_diameter']/2; floor=r-d['hole_cylindrical_depth']
    hole=_integrate(lambda a:(math.sqrt(r*r-h*h*math.sin(a)**2)-floor)*2*h*h*math.cos(a)**2)
    k=d['key_width']/2; straight=d['key_length']-2*k
    key_floor=d['key_floor_from_opposite_tangent']-t
    key=_integrate(lambda a:(math.sqrt(t*t-k*k*math.sin(a)**2)-key_floor)*(straight+2*k*math.cos(a))*k*math.cos(a))
    return volume-hole-key


def section_requirements():
    # Independent source dimensions, including blind-hole floor and A-A key floor.
    probes=[]
    for name, z, y, low, high in [
        ('main', 10, 0, -8, 8), ('shoulder_large', 61, 0, -8, 8),
        ('shoulder_small', 63, 0, -6, 6), ('hole_floor', 21, 0, -8, -2),
        ('hole_inside', 21, 1, -math.sqrt(63), -2),
        ('hole_outside', 24, 0, -8, 8), ('key_floor', 75, 0, -6, 3.5),
        ('key_before', 65, 0, -6, 6), ('key_after', 84.5, 0, -6, 6),
        ('key_width_outside', 75, 2.1, -math.sqrt(36-2.1**2), math.sqrt(36-2.1**2)),
        ('key_round_end_inside', 67, 1, -math.sqrt(35), 3.5),
        ('key_round_end_outside', 67, 1.8, -math.sqrt(36-1.8**2), math.sqrt(36-1.8**2)),
        ('large_chamfer', 1, 0, -7, 7), ('small_chamfer', 86, 0, -5, 5)]:
        probes.append(dict(id=name, origin_mm=[-10,y,z], direction=[1,0,0], expected_material_mm=[[low+10,high+10]]))
    return dict(tolerance_mm=.005, probes=probes)


def review_geometry(actual):
    expected=expected_volume(); errors=[]
    if actual.get('bodies') != 1: errors.append('BODY_COUNT')
    dims=actual.get('dims_mm',[])
    if len(dims)!=3 or any(not math.isfinite(v) or abs(v-e)>.01 for v,e in zip(dims,[16,16,87])):
        errors.append('DRAWING_ENVELOPE')
    volume=actual.get('volume_mm3',float('nan'))
    # Use the same 2 ppm volume budget as pump_assembly.review_geometry.
    # Native mass integration of intersecting curved surfaces is approximate;
    # the independent section checks still enforce the actual hole/key depths.
    tolerance=max(1e-5,2e-6*expected)
    if not math.isfinite(volume) or abs(volume-expected)>tolerance: errors.append('INDEPENDENT_VOLUME')
    scan=actual.get('surfaces',{})
    if not scan.get('complete'):errors.append('SURFACES_UNVERIFIED')
    if scan.get('conical')!=2:errors.append('END_CHAMFERS')
    for radius,axis,y,z in [(8,2,0,None),(6,2,0,None),(2,0,0,21),(2,0,0,68),(2,0,0,82)]:
        if not any(abs(v['radius_mm']-radius)<.001 and abs(abs(v['axis'][axis])-1)<1e-5
                   and abs(v['origin_mm'][1]-y)<.001 and (z is None or abs(v['origin_mm'][2]-z)<.001)
                   for v in scan.get('cylinders',[])):
            errors.append('DRAWING_CYLINDER')
    if actual.get('sections',{}).get('status')!='passed':errors.append('DRAWING_SECTIONS')
    return dict(geometry_status='failed' if errors else 'passed', errors=errors, expected_volume_mm3=expected,
                volume_tolerance_mm3=tolerance,
                requirements_status='needs_review', unresolved=load_spec()['unresolved'],
                scope='Specified nominal features only; flat drill end candidate is not complete drawing acceptance.')
