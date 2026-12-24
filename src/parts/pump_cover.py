"""Source-bound cover base stage; unfinished features prevent full-part acceptance."""
import hashlib
import json
import math
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
SPEC=ROOT/'requirements/pump_cover.json'


def load_spec():
    spec=json.loads(SPEC.read_text(encoding='utf-8'));path=(ROOT/spec['source']['path']).resolve()
    if not path.is_relative_to(ROOT) or hashlib.sha256(path.read_bytes()).hexdigest()!=spec['source']['sha256']:
        raise ValueError('DRAWING_SOURCE_CHANGED')
    if spec['id']!='pump_cover' or spec['part_id']!=4:raise ValueError('WRONG_PART_IDENTITY')
    return spec


def base_profile():
    d=load_spec()['base_dimensions_mm'];r=d['side_radius'];f=d['unmarked_corner_radius'];h=d['height']/2
    center=d['width']/2-r;cy=h-f;cx=center+math.sqrt((r-f)**2-cy**2)
    tx=center+(cx-center)*r/(r-f);ty=cy*r/(r-f)
    return dict(type='path',start=[-cx,h],segments=[
        dict(type='line',to=[cx,h]),
        dict(type='arc',to=[tx,ty],center=[cx,cy],clockwise=True),
        dict(type='arc',to=[tx,-ty],center=[center,0],clockwise=True),
        dict(type='arc',to=[cx,-h],center=[cx,-cy],clockwise=True),
        dict(type='line',to=[-cx,-h]),
        dict(type='arc',to=[-tx,-ty],center=[-cx,-cy],clockwise=True),
        dict(type='arc',to=[-tx,ty],center=[-center,0],clockwise=True),
        dict(type='arc',to=[-cx,h],center=[-cx,cy],clockwise=True)])


def instruction():
    spec=load_spec();d=spec['base_dimensions_mm'];features=[dict(id='BASE',op='extrude',profile=base_profile(),depth=d['thickness'])]
    positions=[[x*d['bolt_spacing_x']/2,y*d['bolt_spacing_y']/2] for x in (-1,1) for y in (-1,1)]
    for i,(x,y) in enumerate(positions,1):
        features.append(dict(id=f'PAD{i}',op='extrude',profile=dict(type='circle',cx=x,cy=y,r=d['pad_diameter']/2),
                             start_offset=d['thickness'],depth=d['pad_total_height']-d['thickness']))
    features.append(dict(id='BOLT_HOLES',op='hole',positions=positions,diameter=d['through_hole_diameter'],through=True,
                         start_offset=d['pad_total_height'],after=[f'PAD{i}' for i in range(1,5)]))
    return dict(version='2.0',unit='mm',name='齿轮泵-04-泵盖-底板安装孔阶段',features=features,review_reasons=spec['unresolved'])


def expected_volume():
    # Integrate the dimensioned boundary analytically, independently of path segments.
    d=load_spec()['base_dimensions_mm'];r=d['side_radius'];f=d['unmarked_corner_radius'];h=d['height']/2
    center=d['width']/2-r;cy=h-f;cx=center+math.sqrt((r-f)**2-cy**2);ty=cy*r/(r-f)
    primitive=lambda radius,y:(y*math.sqrt(max(0,radius**2-y**2))+radius**2*math.asin(y/radius))/2
    area=4*(center*ty+primitive(r,ty)+cx*(h-ty)+primitive(f,f)-primitive(f,ty-cy))
    pad_height=d['pad_total_height']-d['thickness']
    return area*d['thickness']+math.pi*(d['pad_diameter']**2*pad_height-d['through_hole_diameter']**2*d['pad_total_height'])


def section_requirements():
    probes=[]
    for x in (-34,34):
        for y in (-25,25):
            probes.extend([dict(origin_mm=[x,y,-2],direction=[0,0,1],expected_material_mm=[]),
                           dict(origin_mm=[x+4,y,-2],direction=[0,0,1],expected_material_mm=[[2,12]])])
    probes.extend([dict(origin_mm=[0,0,-2],direction=[0,0,1],expected_material_mm=[[2,10]]),
                   dict(origin_mm=[45,0,-2],direction=[0,0,1],expected_material_mm=[[2,10]])])
    return dict(tolerance_mm=.005,probes=probes)


def review_geometry(actual):
    expected=expected_volume();errors=[];dims=actual.get('dims_mm',[])
    if actual.get('bodies')!=1:errors.append('BODY_COUNT')
    if len(dims)!=3 or any(not math.isfinite(v) or abs(v-e)>.01 for v,e in zip(dims,[98,65,10])):errors.append('BASE_ENVELOPE')
    volume=actual.get('volume_mm3',float('nan'));tolerance=max(1e-5,expected*2e-6)
    if not math.isfinite(volume) or abs(volume-expected)>tolerance:errors.append('INDEPENDENT_VOLUME')
    scan=actual.get('surfaces',{})
    if not scan.get('complete'):errors.append('SURFACES_UNVERIFIED')
    for x in (-34,34):
        for y in (-25,25):
            for radius in (3.5,7.5):
                if not any(abs(c['radius_mm']-radius)<.001 and abs(c['axis'][2]-1)<1e-5
                           and math.hypot(c['origin_mm'][0]-x,c['origin_mm'][1]-y)<.001 for c in scan.get('cylinders',[])):
                    errors.append('INSTALLATION_CYLINDER')
    if actual.get('sections',{}).get('status')!='passed':errors.append('INSTALLATION_SECTIONS')
    return dict(geometry_status='failed' if errors else 'passed',errors=errors,expected_volume_mm3=expected,
                volume_tolerance_mm3=tolerance,requirements_status='needs_review',unresolved=load_spec()['unresolved'],
                scope='Cover base, four pads and four through holes only; not the complete cover.')
