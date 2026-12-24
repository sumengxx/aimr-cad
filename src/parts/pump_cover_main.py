"""Pump-cover main-body recipe and independent, drawing-based section probes."""
import hashlib
import json
import math
from pathlib import Path
from . import pump_cover

ROOT=Path(__file__).resolve().parents[2]
SPEC=ROOT/'requirements/pump_cover_main.json'


def load_spec():
    spec=json.loads(SPEC.read_text(encoding='utf-8'))
    source=(ROOT/spec['source']['path']).resolve()
    if not source.is_relative_to(ROOT) or hashlib.sha256(source.read_bytes()).hexdigest()!=spec['source']['sha256']:
        raise ValueError('DRAWING_SOURCE_CHANGED')
    if hashlib.sha256(pump_cover.SPEC.read_bytes()).hexdigest()!=spec['base_spec_sha256']:
        raise ValueError('BASE_SPEC_CHANGED')
    if spec['id']!='pump_cover_main' or spec['part_id']!=4:raise ValueError('WRONG_PART_IDENTITY')
    pump_cover.load_spec()
    return spec


def _axis_cylinder(fid,radius,low,high,axis,center_z=0,cut=False):
    # Existing native right-plane basis is u=-Z, v=Y. The axis lies on a profile edge.
    if axis=='x':
        profile=dict(type='rect',x=low,y=0,w=high-low,h=radius);point=[(low+high)/2,0];plane='front'
    else:
        profile=dict(type='rect',x=-center_z-radius,y=low,w=radius,h=high-low);point=[-center_z,(low+high)/2];plane='right'
    return dict(id=fid,op='revolve_edge',plane=plane,profile=profile,axis_point=point,cut=cut)


def recipe():
    s=load_spec();d=s['dimensions_mm'];b=pump_cover.load_spec()['base_dimensions_mm']
    nodes=[dict(id='BASE',op='extrude',plane='front',profile=pump_cover.base_profile(),start=-5,depth=8)]
    for i,(x,y) in enumerate([(x,y) for x in (-34,34) for y in (-25,25)],1):
        nodes.append(dict(id=f'PAD{i}',op='extrude',plane='front',profile=dict(type='circle',cx=x,cy=y,r=7.5),start=3,depth=2))
    nodes.extend([
        dict(id='SR15_END',op='sphere',center=[d['bulb_x'],0],radius=15),
        _axis_cylinder('TRANSVERSE_ARCH',15,d['bulb_x'],0,'x'),
        _axis_cylinder('LONGITUDINAL_RAIL',10,-24,36,'y',5),
        dict(id='BOTTOM_TRIM',op='datum_cut',profile=dict(type='rect',x=-70,y=-60,w=140,h=120),start=-5,depth=20,reverse=False),
        dict(id='R2_PLATE_AND_FEET',op='fillet_group',group='outer_feet'),
        dict(id='R2_REAR',op='fillet_group',group='rear'),
        dict(id='BOLT_HOLES',op='bolt_holes',positions=[[x,y] for x in (-34,34) for y in (-25,25)],diameter=7),
        dict(id='BEARING',op='datum_cut',profile=dict(type='circle',cx=-19.25,cy=0,r=8),start=-5,depth=11,reverse=True),
        _axis_cylinder('M10_DRILL',4.25,3,36,'y',5,True),
        _axis_cylinder('AXIAL_OIL',2.5,-16,3,'y',5,True),
        dict(id='NEAR_OIL',op='datum_cut',profile=dict(type='circle',cx=0,cy=16,r=2.5),start=-5,depth=10,reverse=True),
        dict(id='FAR_OIL',op='datum_cut',profile=dict(type='circle',cx=0,cy=-16,r=2.5),start=-5,depth=16,reverse=True),
        dict(id='INLET_C1',op='inlet_chamfer'),
        dict(id='M10_THREAD',op='cosmetic_thread')])
    return dict(id=s['id'],part_id=4,name='齿轮泵-04-泵盖-主体与油道候选',nodes=nodes,unresolved=s['unresolved'],
                expected_dims_mm=[98,68.5,20],coordinate_convention=s['coordinate_convention'])


def section_requirements():
    probes=[]
    def vertical(name,x,y,intervals):
        probes.append(dict(id=name,origin_mm=[x,y,-10],direction=[0,0,1],
                           expected_material_mm=[[a+10,b+10] for a,b in intervals]))
    vertical('spherical_end',-30,0,[[-5,math.sqrt(225-10.75**2)]])
    vertical('transverse_crown',-18.5,10,[[-5,math.sqrt(125)]])
    vertical('bearing_floor',-18.25,0,[[6,15]])
    vertical('bearing_outside',-27.75,0,[[-5,math.sqrt(225-8.5**2)]])
    vertical('rail_crown',5,10,[[-5,5+math.sqrt(75)]])
    x=.5;top=5+math.sqrt(100-x*x);inlet=math.sqrt(4.25**2-x*x);oil=math.sqrt(2.5**2-x*x)
    for y in (25,10):vertical(f'm10_bore_{y}',x,y,[[-5,5-inlet],[5+inlet,top]])
    for y in (0,-10):vertical(f'axial_oil_{y}',x,y,[[-5,5-oil],[5+oil,top]])
    vertical('near_oil_connected',x,16,[[5+inlet,top]])
    vertical('far_oil_floor_16',x,-16,[[11,top]])
    vertical('far_oil_outside',x,-20,[[-5,top]])
    for sx in (-1,1):
        for sy in (-1,1):
            vertical(f'bolt_{sx}_{sy}',34*sx,25*sy,[])
            vertical(f'pad_{sx}_{sy}',30*sx,25*sy,[[-5,5]])
    vertical('base_thickness',45,0,[[-5,3]])
    return dict(tolerance_mm=.01,probes=probes)


def finishing_requirements():
    # R2 on the rail's Y=-24 end; C1 is checked in a local material window.
    top=5+math.sqrt((8+math.sqrt(3))**2-.5**2)
    return dict(tolerance_mm=.01,probes=[
        dict(id='rear_r2',origin_mm=[.5,-23,-10],direction=[0,0,1],expected_material_mm=[[5,top+10]]),
        dict(id='inlet_c1',origin_mm=[4.75,40,5.2],direction=[0,-1,0],window_mm=[3,6],expected_material_mm=[[9.25-math.hypot(4.75,.2),6]])])


def expected_threads():
    return dict(tolerance_mm=.01,threads=[dict(spec='M10',apply_thread=0,center_mm=[0,35,5],axis=[0,1,0],
                    diameter_mm=10,depth_mm=23,edge_radius_mm=4.25)])


def plan():
    holes=[]
    for fid,point,axis,radius in [('BEARING',[-19.25,0,-5],[0,0,1],8),
            ('M10_DRILL',[0,36,5],[0,1,0],4.25),('AXIAL_OIL',[0,0,5],[0,1,0],2.5),
            ('NEAR_OIL',[0,16,-5],[0,0,1],2.5),('FAR_OIL',[0,-16,-5],[0,0,1],2.5)]:
        holes.append(dict(feature=fid,index=0,center_mm=point,axis=axis,radii_mm=[radius]))
    for i,(x,y) in enumerate([(x,y) for x in (-34,34) for y in (-25,25)]):
        holes.append(dict(feature='BOLT_HOLES',index=i,center_mm=[x,y,0],axis=[0,0,1],radii_mm=[3.5]))
    return dict(expected_bodies=1,expected_dims_mm=[98,68.5,20],expected_holes=holes,
                order=[n['id'] for n in recipe()['nodes'] if n['op'] not in ('fillet_group','cosmetic_thread')])


def review_geometry(actual):
    errors=[];dims=actual.get('dims_mm',[]);scan=actual.get('surfaces',{})
    if actual.get('bodies')!=1:errors.append('BODY_COUNT')
    if len(dims)!=3 or any(not math.isfinite(v) or abs(v-e)>.02 for v,e in zip(dims,[98,68.5,20])):errors.append('DRAWING_ENVELOPE')
    if not scan.get('complete'):errors.append('SURFACES_UNVERIFIED')
    if actual.get('sections',{}).get('status')!='passed':errors.append('DRAWING_SECTIONS')
    if not any(abs(s['radius_mm']-15)<.001 and math.dist(s['center_mm'],[-19.25,0,0])<.001 for s in actual.get('spheres',[])):
        errors.append('SR15_END')
    for radius,axis,point in [(15,0,[0,0,0]),(10,1,[0,0,5]),(8,2,[-19.25,0,0]),(4.25,1,[0,0,5]),(2.5,1,[0,0,5]),(2.5,2,[0,16,0]),(2.5,2,[0,-16,0])]:
        others=[i for i in range(3) if i!=axis]
        if not any(abs(c['radius_mm']-radius)<.001 and abs(abs(c['axis'][axis])-1)<1e-6
                   and all(abs(c['origin_mm'][i]-point[i])<.001 for i in others) for c in scan.get('cylinders',[])):
            errors.append('DRAWING_CYLINDER')
    if actual.get('thread_review',{}).get('status')!='passed':errors.append('M10_THREAD')
    finishing=actual.get('finishing',{}).get('status')
    return dict(geometry_status='failed' if errors else 'passed',errors=errors,finishing_status=finishing or 'unverified',
                requirements_status='needs_review',unresolved=load_spec()['unresolved'],
                scope='Body, specified cylindrical bores and sampled connections; drill tips and complete R2 coverage not certified.')
