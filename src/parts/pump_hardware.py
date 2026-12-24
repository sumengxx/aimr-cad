"""Source-bound nominal fastener envelopes; not manufacturing-thread acceptance."""
import hashlib,json,math
from pathlib import Path
from . import pump_core
ROOT=Path(__file__).resolve().parents[2];SPEC=ROOT/'requirements/pump_hardware.json'


def load_spec():
    data=json.loads(SPEC.read_text(encoding='utf-8'))
    if data['id']!='pump_hardware_reference':raise ValueError('WRONG_HARDWARE_IDENTITY')
    if hashlib.sha256((ROOT/'requirements/sources/pump_full_set/page3.pdf').read_bytes()).hexdigest()!=data['source_page3_sha256']:raise ValueError('DRAWING_SOURCE_CHANGED')
    return data


def hexagon(across_flats):
    radius=across_flats/math.sqrt(3)
    return dict(type='polygon',points=[[radius*math.cos(math.pi/6+i*math.pi/3),radius*math.sin(math.pi/6+i*math.pi/3)] for i in range(6)])


def instruction(number):
    s=load_spec();b=s['bolt'];n=s['nut']
    if number==8:
        features=[dict(id='SHAFT',op='extrude',profile=dict(type='circle',cx=0,cy=0,r=b['diameter_mm']/2),depth=b['under_head_length_mm']),
                  dict(id='HEAD',op='extrude',profile=hexagon(b['head_across_flats_mm']),start_offset=b['under_head_length_mm'],depth=b['head_height_mm'])]
        name='齿轮泵-08-M6x20-螺栓名义包络参考'
    elif number==12:
        features=[dict(id='HEX',op='extrude',profile=hexagon(n['across_flats_mm']),depth=n['height_mm']),
                  dict(id='M10',op='hole',type='threaded',spec='M10',on='HEX.top',positions=[[0,0]],through=True,thread_depth=n['height_mm'])]
        name='齿轮泵-12-M10-螺母名义参考'
    else:raise ValueError('UNSUPPORTED_HARDWARE_ID')
    return dict(version='2.0',unit='mm',name=name,features=features,review_reasons=s['unresolved'])


def sections(number):
    if number==8:
        rows=[(0,0,[[2,26]]),(4,0,[[22,26]]),(5.4,0,[]),(0,5.3,[[22,26]])]
    else:rows=[(0,0,[]),(4,0,[]),(4.5,0,[[2,10.4]]),(5,0,[[2,10.4]]),(8.5,0,[]),(0,9,[[2,10.4]])]
    return dict(tolerance_mm=.005,probes=[dict(origin_mm=[x,y,-2],direction=[0,0,1],expected_material_mm=intervals) for x,y,intervals in rows])


def review(number,actual):
    s=load_spec();errors=[]
    if number==8:
        b=s['bolt'];expected=math.pi*(b['diameter_mm']/2)**2*b['under_head_length_mm']+math.sqrt(3)/2*b['head_across_flats_mm']**2*b['head_height_mm'];dims=[10,20/math.sqrt(3),24]
    else:
        n=s['nut'];expected=(math.sqrt(3)/2*n['across_flats_mm']**2-math.pi/4*n['tap_bore_reference_mm']**2)*n['height_mm'];dims=[16,32/math.sqrt(3),8.4]
    if actual.get('bodies')!=1:errors.append('BODY_COUNT')
    if len(actual.get('dims_mm',[]))!=3 or any(abs(a-b)>.01 for a,b in zip(actual.get('dims_mm',[]),dims)):errors.append('NOMINAL_ENVELOPE')
    volume=actual.get('volume_mm3',float('nan'))
    if not math.isfinite(volume) or abs(volume-expected)>max(.002,expected*2e-6):errors.append('INDEPENDENT_VOLUME')
    if actual.get('sections',{}).get('status')!='passed':errors.append('SECTIONS')
    return dict(geometry_status='failed' if errors else 'passed',errors=errors,expected_volume_mm3=expected,requirements_status='needs_review',unresolved=s['unresolved'])


def poses():
    result={str(n):p for n,p in pump_core.poses().items()};gap=load_spec()['washer_9_spacing_reference_mm']
    for i,(x,y) in enumerate([(26,-25),(26,25),(94,-25),(94,25)],1):result[f'8_{i}']=dict(at=[x,y,52+gap-20],rotation=pump_core.IDENTITY)
    rotate=[1,0,0,0,0,-1,0,1,0]
    result['13']=dict(at=[60,36,52],rotation=rotate);result['12']=dict(at=[60,38,52],rotation=rotate)
    return result


def mates():
    result=[{**m,'a':{**m['a'],'part':str(m['a']['part'])},'b':{**m['b'],'part':str(m['b']['part'])}} for m in pump_core.mates()]
    def add(name,kind,a,b,distance=None):result.append(dict(id=name,kind=kind,a=a,b=b,distance=distance,flip=False))
    for i,(x,y) in enumerate([(-34,-25),(-34,25),(34,-25),(34,25)],1):
        key=f'8_{i}';add(key+'_axis','concentric',pump_core.cylinder('4',[x,y,0],radius=3.5),pump_core.cylinder(key,[0,0,0],radius=3))
        add(key+'_head_spacing','distance',pump_core.plane('4',5),pump_core.plane(key,20),load_spec()['washer_9_spacing_reference_mm'])
    add('13_axis','concentric',pump_core.cylinder('4',[0,0,5],axis=1,radius=4.25),pump_core.cylinder('13',[0,0,0],radius=5.25))
    add('13_cover_contact','coincident',pump_core.plane('4',36,axis=1),pump_core.plane('13',0))
    add('12_axis','concentric',pump_core.cylinder('13',[0,0,0],radius=5.25),pump_core.cylinder('12',[0,0,0],radius=4.25))
    add('12_washer_contact','coincident',pump_core.plane('13',2),pump_core.plane('12',0))
    return result
