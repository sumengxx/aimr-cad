"""Source-bound nominal geometry for the first fully dimensioned pump parts."""
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / 'requirements/pump_assembly_drawing.json'


def load_catalog(path=CATALOG, root=ROOT):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('id') != 'pump_assembly_drawing' or data.get('schema_version') != 1:
        raise ValueError('INVALID_DRAWING_CATALOG')
    for source in data['sources']:
        p = (Path(root) / source['path']).resolve()
        if not p.is_relative_to(Path(root).resolve()):
            raise ValueError('SOURCE_OUTSIDE_PROJECT')
        if hashlib.sha256(p.read_bytes()).hexdigest() != source['sha256']:
            raise ValueError('DRAWING_SOURCE_CHANGED')
    parts = data['parts']
    if len({p['id'] for p in parts}) != len(parts) or sum(p['quantity'] for p in parts) != 23:
        raise ValueError('BOM_IDENTITY_OR_QUANTITY')
    return data


def instruction(part):
    if part['status'] != 'dimensioned_ready':
        raise ValueError('PART_NOT_READY')
    d = part['dimensions'];shape = d['shape']
    if shape == 'sphere':
        features = [dict(id='S1', op='sphere', plane='front', center=[0, 0], diameter=d['diameter_mm'], merge=False)]
    else:
        diameter = d.get('outer_diameter_mm', d.get('diameter_mm'))
        length = d.get('thickness_mm', d.get('length_mm'))
        features = [dict(id='F1', op='extrude', plane='front', profile=dict(type='circle', cx=0, cy=0, r=diameter/2), depth=length)]
        if shape == 'annulus':
            features.append(dict(id='H1', op='cut', plane='front', profile=dict(type='circle', cx=0, cy=0, r=d['inner_diameter_mm']/2), depth=length, through_all=True))
        elif shape == 'chamfered_cylinder':
            for fid, target in [('C1', 'top_edges'), ('C2', 'bottom_edges')]:
                features.append(dict(id=fid, op='chamfer', target='F1.'+target, distance=d['chamfer_mm'], angle=45))
        else:
            raise ValueError('UNSUPPORTED_SHAPE')
    return dict(version='2.0', unit='mm', name=f"齿轮泵-{part['id']:02d}-{part['name']}-原图名义尺寸",
                features=features, drawing=dict(paper='A4', material=part['material_label'], drawing_no=str(part['id'])))


def expected_geometry(part):
    d = part['dimensions'];shape = d['shape']
    if shape == 'sphere':
        dia = d['diameter_mm']
        return dict(dims_mm=[dia]*3, volume_mm3=math.pi*dia**3/6, radii_mm=[], conical=0, spherical=1)
    if shape == 'annulus':
        outer, inner, length = d['outer_diameter_mm'], d['inner_diameter_mm'], d['thickness_mm']
        return dict(dims_mm=[outer, outer, length], volume_mm3=math.pi*(outer**2-inner**2)*length/4,
                    radii_mm=[outer/2, inner/2], conical=0, spherical=0)
    radius, length, chamfer = d['diameter_mm']/2, d['length_mm'], d['chamfer_mm']
    # Subtract the two annular wedges removed by the explicitly drawn 45° chamfers.
    volume = math.pi*radius**2*length - 2*math.pi*(radius*chamfer**2-chamfer**3/3)
    return dict(dims_mm=[radius*2, radius*2, length], volume_mm3=volume,
                radii_mm=[radius], conical=2, spherical=0)


def review_geometry(part, actual):
    expected = expected_geometry(part);errors = []
    if actual.get('bodies') != 1:
        errors.append('BODY_COUNT')
    dims = actual.get('dims_mm', [])
    if len(dims) != 3 or any(not math.isfinite(v) or abs(v-e) > .01 for v, e in zip(dims, expected['dims_mm'])):
        errors.append('DRAWING_ENVELOPE')
    volume = actual.get('volume_mm3')
    if not isinstance(volume, (int, float)) or not math.isfinite(volume) or abs(volume-expected['volume_mm3']) > max(1e-5, 2e-6*expected['volume_mm3']):
        errors.append('ANALYTIC_VOLUME')
    scan = actual.get('surfaces', {})
    if not scan.get('complete'):
        errors.append('SURFACES_UNVERIFIED')
    for key in ('conical', 'spherical'):
        if scan.get(key, 0) != expected[key]:
            errors.append('SURFACE_'+key.upper())
    cylinders = scan.get('cylinders', [])
    for radius in expected['radii_mm']:
        if not any(abs(c['radius_mm']-radius) <= .001 and abs(abs(c['axis'][2])-1) <= 1e-5
                   and math.hypot(*c['origin_mm'][:2]) <= .001 for c in cylinders):
            errors.append('DRAWING_CYLINDER')
    return dict(geometry_status='failed' if errors else 'passed', errors=errors, expected=expected,
                scope='Nominal geometry from dimensioned drawing; manufacturing tolerances and mechanical properties not certified.')
