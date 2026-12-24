"""Explicitly simplified, flattened GB93 split-washer reference and assembly layout."""
import hashlib
import json
import math
from pathlib import Path
from . import pump_hardware

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / 'requirements/pump_spring_washer.json'


def load_spec():
    data = json.loads(SPEC.read_text(encoding='utf-8'))
    if data['id'] != 'pump_spring_washer_reference' or data['part_id'] != 9:
        raise ValueError('WRONG_WASHER_IDENTITY')
    source = ROOT / 'requirements/sources/pump_full_set/page3.pdf'
    if hashlib.sha256(source.read_bytes()).hexdigest() != data['source_page3_sha256']:
        raise ValueError('DRAWING_SOURCE_CHANGED')
    d = data['dimensions_mm']
    values = [d[k] for k in ('inner_diameter', 'radial_width', 'thickness', 'reference_split_width')]
    if any(not math.isfinite(v) or v <= 0 for v in values) or d['reference_split_width'] >= d['inner_diameter']:
        raise ValueError('INVALID_WASHER_DIMENSIONS')
    if abs(d['thickness'] - pump_hardware.load_spec()['washer_9_spacing_reference_mm']) > 1e-9:
        raise ValueError('WASHER_STACK_MISMATCH')
    return data


def instruction():
    s = load_spec(); d = s['dimensions_mm']
    ri = d['inner_diameter'] / 2; ro = ri + d['radial_width']
    return dict(version='2.0', unit='mm', name='齿轮泵-09-M6弹簧垫圈-压平开口参考',
                review_reasons=s['assumptions'], features=[
        dict(id='OUTER', op='extrude', profile=dict(type='circle', cx=0, cy=0, r=ro), depth=d['thickness']),
        dict(id='BORE', op='cut', profile=dict(type='circle', cx=0, cy=0, r=ri), through_all=True),
        # The slot's profile center is inside the bore; do not pick a face there.
        dict(id='SPLIT', op='cut', from_plane=True, start_offset=d['thickness'],
             profile=dict(type='rect', x=0, y=-d['reference_split_width']/2,
                          w=ro+1, h=d['reference_split_width']), through_all=True)])


def expected_geometry():
    d = load_spec()['dimensions_mm']; ri = d['inner_diameter']/2; ro = ri+d['radial_width']
    a = d['reference_split_width']/2
    def strip(radius):
        return a*math.sqrt(radius*radius-a*a)+radius*radius*math.asin(a/radius)
    removed_area = strip(ro)-strip(ri)
    return dict(volume_mm3=(math.pi*(ro*ro-ri*ri)-removed_area)*d['thickness'],
                dims_mm=[ro+math.sqrt(ro*ro-a*a), 2*ro, d['thickness']],
                inner_radius_mm=ri, outer_radius_mm=ro)


def sections():
    t = load_spec()['dimensions_mm']['thickness']; material = [[1, 1+t]]
    probes = []
    for name, x, y, expected in [('bore', 0, 0, []), ('split', 4, 0, []),
                                ('back', -4, 0, material), ('side', 0, 4, material),
                                ('above_split', 4, .6, material), ('below_split', 4, -.6, material),
                                ('outside', 5, 0, [])]:
        probes.append(dict(id=name, origin_mm=[x,y,-1], direction=[0,0,1], expected_material_mm=expected))
    return dict(tolerance_mm=.005, probes=probes)


def review(actual):
    expected = expected_geometry(); errors = []
    if actual.get('bodies') != 1: errors.append('BODY_COUNT')
    dims = actual.get('dims_mm', [])
    if len(dims) != 3 or any(not math.isfinite(a) or abs(a-b)>.01 for a,b in zip(dims,expected['dims_mm'])):
        errors.append('NOMINAL_ENVELOPE')
    volume = actual.get('volume_mm3', float('nan'))
    if not math.isfinite(volume) or abs(volume-expected['volume_mm3']) > max(.002, expected['volume_mm3']*2e-6):
        errors.append('INDEPENDENT_VOLUME')
    if actual.get('sections',{}).get('status') != 'passed': errors.append('SECTIONS')
    return dict(geometry_status='failed' if errors else 'passed', errors=errors,
                expected=expected, requirements_status='needs_review', engineering_accepted=False,
                unresolved=load_spec()['assumptions'])


def part_id(key):
    return int(key.split('_')[0])


def poses():
    result = pump_hardware.poses()
    for i in range(1,5):
        bolt = result[f'8_{i}']
        result[f'9_{i}'] = dict(at=[*bolt['at'][:2],52], rotation=bolt['rotation'][:])
    return result


def mates():
    from .pump_core import cylinder, plane
    result = pump_hardware.mates()
    for i in range(1,5):
        key = f'9_{i}'
        result.extend([
            dict(id=key+'_axis', kind='concentric', a=cylinder(f'8_{i}',[0,0,0],radius=3),
                 b=cylinder(key,[0,0,0],radius=load_spec()['dimensions_mm']['inner_diameter']/2), distance=None, flip=False),
            dict(id=key+'_cover_contact', kind='coincident', a=plane('4',5), b=plane(key,0), distance=None, flip=False)])
    return result
