"""Involute reference gears with explicit, unresolved root and hole-location limits."""
import hashlib
import json
import math
from pathlib import Path
from .pump_assembly import load_catalog

ROOT=Path(__file__).resolve().parents[2]
SPEC=ROOT/'requirements/pump_gears.json'


def load_spec():
    s=json.loads(SPEC.read_text(encoding='utf-8'));path=(ROOT/s['source']['path']).resolve()
    if not path.is_relative_to(ROOT) or hashlib.sha256(path.read_bytes()).hexdigest()!=s['source']['sha256']:
        raise ValueError('DRAWING_SOURCE_CHANGED')
    if s['id']!='pump_gears' or s['part_ids']!=[3,6]:raise ValueError('GEAR_IDENTITY')
    parts={p['id']:p for p in load_catalog()['parts']}
    for n in (3,6):
        if parts[n]['confirmed_gear_data']!={k:v for k,v in s['drawing_parameters'].items() if k!='driver_radial_hole_mm'}:
            raise ValueError('GEAR_DRAWING_PARAMETERS_CHANGED')
    return s


def parameters():
    s=load_spec();d=s['drawing_parameters'];pitch=d['pitch_diameter_mm']/2
    base=pitch*math.cos(math.radians(d['pressure_angle_deg']));tip=d['tip_diameter_mm']/2
    alpha=math.radians(d['pressure_angle_deg']);half=math.pi/(2*d['teeth'])+math.tan(alpha)-alpha
    return dict(pitch=pitch,base=base,tip=tip,root=s['reference_profile']['root_diameter_mm']/2,
                half_base=half,phase=math.pi/d['teeth'],tmax=math.sqrt((tip/base)**2-1),teeth=d['teeth'],width=d['width_mm'])


def flank(t,side):
    p=parameters();a=p['phase']+side*p['half_base'];x=p['base']*(math.cos(t)+t*math.sin(t));y=-side*p['base']*(math.sin(t)-t*math.cos(t))
    return [x*math.cos(a)-y*math.sin(a),x*math.sin(a)+y*math.cos(a)]


def expressions(side):
    p=parameters();a=p['phase']+side*p['half_base'];c=math.cos(a);s=math.sin(a);b=p['base']
    # Equation-driven curves use document length units on the installed mm template.
    x=f'{b:.16g}*((cos(t)+t*sin(t))*({c:.16g})-({-side})*(sin(t)-t*cos(t))*({s:.16g}))'
    y=f'{b:.16g}*((cos(t)+t*sin(t))*({s:.16g})+({-side})*(sin(t)-t*cos(t))*({c:.16g}))'
    return x,y


def recipe(number):
    if number not in (3,6):raise ValueError('GEAR_IDENTITY')
    s=load_spec();p=parameters()
    return dict(id='pump_gear_'+str(number),part_id=number,name=('主动齿轮' if number==3 else '从动齿轮')+'-渐开线参考件-齿根待定',
                parameters=p,equations={str(k):expressions(k) for k in (-1,1)},unresolved=s['unresolved'][:1]+(s['unresolved'][1:] if number==3 else []))


def expected_volume():
    p=parameters();b,r,a,h,t=p['base'],p['root'],p['tip'],p['half_base'],p['tmax']
    tooth=h*(b*b-r*r)+b*b*(h*t*t-2*t**3/3+(t*t+1)*math.atan(t)-t)
    return (math.pi*(r*r-8*8)+p['teeth']*tooth)*p['width']


def section_requirements(number):
    p=parameters();probes=[]
    def at(name,r,a,solid=True,intervals=None):
        probes.append(dict(id=name,origin_mm=[r*math.cos(a),r*math.sin(a),-5],direction=[0,0,1],
                           expected_material_mm=intervals if intervals is not None else [[5,25]] if solid else []))
    for k in range(p['teeth']):
        at(f'tooth_{k}',p['pitch'],p['phase']+2*math.pi*k/p['teeth'])
        at(f'gap_{k}',p['pitch'],2*math.pi*k/p['teeth'],False)
    for radius in (p['base']+.5,p['pitch'],p['tip']-.3):
        t=math.sqrt((radius/p['base'])**2-1);half=p['half_base']-(t-math.atan(t))
        for side in (-1,1):
            at(f'flank_inside_{radius}_{side}',radius,p['phase']+side*(half-.001),True)
            at(f'flank_outside_{radius}_{side}',radius,p['phase']+side*(half+.001),False)
    at('tip_inside',p['tip']-.1,p['phase']);at('tip_outside',p['tip']+.1,p['phase'],False)
    at('bore_inside',7.5,1,False);at('bore_outside',9,1)
    at('radial_hole' if number==3 else 'root_solid',13,0,intervals=[[5,13],[17,25]] if number==3 else [[5,25]])
    at('hole_width_outside',math.hypot(13,2.2),math.atan2(2.2,13))
    return dict(tolerance_mm=.01,probes=probes)


def review(actual,number):
    p=parameters();errors=[];scan=actual.get('surfaces',{})
    if actual.get('bodies')!=1:errors.append('BODY_COUNT')
    if not scan.get('complete'):errors.append('SURFACES_UNVERIFIED')
    if abs(actual.get('dims_mm',[0,0,0])[2]-20)>.01:errors.append('WIDTH')
    if actual.get('sections',{}).get('status')!='passed':errors.append('INVOLUTE_AND_TOOTH_SECTIONS')
    for radius in (8,p['root'],p['tip']):
        if not any(abs(c['radius_mm']-radius)<.002 and abs(c['axis'][2]-1)<1e-6 and math.hypot(*c['origin_mm'][:2])<.001 for c in scan.get('cylinders',[])):
            errors.append('GEAR_CYLINDER')
    if number==3 and not any(abs(c['radius_mm']-2)<.001 and abs(c['axis'][0]-1)<1e-6
                             and abs(c['origin_mm'][1])<.001 and abs(c['origin_mm'][2]-10)<.001 for c in scan.get('cylinders',[])):
        errors.append('DRIVER_RADIAL_HOLE')
    return dict(geometry_status='failed' if errors else 'passed',errors=errors,requirements_status='needs_review',
                reference_volume_without_radial_hole_mm3=expected_volume(),unresolved=recipe(number)['unresolved'],
                scope='Nominal involute flanks, 11 teeth, width and bores; reference root joins are not manufacturing tooth-root acceptance.')
