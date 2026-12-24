"""Source-bound core placement and mate references for the gear-pump drawing."""
import hashlib
import json
from pathlib import Path
from . import pump_cover

ROOT=Path(__file__).resolve().parents[2]
SPEC=ROOT/'requirements/pump_core_layout.json'
IDENTITY=[1,0,0,0,1,0,0,0,1]


def load_spec():
    data=json.loads(SPEC.read_text(encoding='utf-8'))
    if data['id']!='pump_core_layout':raise ValueError('WRONG_LAYOUT_IDENTITY')
    for n in (3,4,5):
        path=ROOT/f'requirements/sources/pump_full_set/page{n}.pdf'
        if hashlib.sha256(path.read_bytes()).hexdigest()!=data[f'source_page{n}_sha256']:raise ValueError('DRAWING_SOURCE_CHANGED')
    return data


def layout():
    d=load_spec()['dimensions_mm'];gasket=d['assembly_height']-d['body_depth']-d['cover_height']
    cover_bottom=d['body_depth']+gasket;tail=d['assembly_height']-d['assembly_length'];large=tail+d['driver_length']
    gear_center=large-d['driver_hole_from_large_end'];gear_bottom=gear_center-d['gear_width']/2
    return dict(gasket_thickness=gasket,cover_bottom=cover_bottom,driver_tail=tail,driver_large_end=large,
                gear_center=gear_center,gear_bottom=gear_bottom,gear_top=gear_bottom+d['gear_width'])


def poses():
    d=layout()
    return {2:dict(at=[0,0,0],rotation=IDENTITY),4:dict(at=[60,0,d['cover_bottom']+5],rotation=IDENTITY),
            1:dict(at=[40.75,0,d['driver_large_end']],rotation=[1,0,0,0,-1,0,0,0,-1]),
            7:dict(at=[79.25,0,0],rotation=IDENTITY),3:dict(at=[40.75,0,d['gear_bottom']],rotation=IDENTITY),
            6:dict(at=[79.25,0,d['gear_bottom']],rotation=IDENTITY),
            5:dict(at=[40.75+14.875-10,0,d['gear_center']],rotation=[0,0,1,0,-1,0,1,0,0]),
            10:dict(at=[60,0,41],rotation=IDENTITY)}


def gasket_instruction():
    features=[dict(id='BASE',op='extrude',profile=pump_cover.base_profile(),depth=layout()['gasket_thickness'])]
    for i,x in enumerate((-19.25,19.25)):
        features.append(dict(id=f'CAVITY{i}',op='cut',profile=dict(type='circle',cx=x,cy=0,r=22.75),through=True))
    features.append(dict(id='BOLTS',op='hole',diameter=7,positions=[[x,y] for x in (-34,34) for y in (-25,25)],through=True))
    return dict(version='2.0',unit='mm',name='齿轮泵-10-垫片-配合面推导参考件',features=features,
                review_reasons=['厚度由62-41-20=1推导；轮廓、孔位和齿腔开口由配合面推定，待原图复核。'])


def cylinder(part,point,axis=2,radius=None):return dict(part=part,kind='cylinder',point=point,axis=axis,radius=radius)
def plane(part,coordinate,axis=2):return dict(part=part,kind='plane',coordinate=coordinate,axis=axis)


def mates():
    d=layout();items=[]
    def add(name,kind,a,b,distance=None,flip=False):items.append(dict(id=name,kind=kind,a=a,b=b,distance=distance,flip=flip))
    add('cover_bolt_axis_0','concentric',cylinder(2,[26,25,0]),cylinder(4,[-34,25,0],radius=3.5))
    add('cover_side_orientation','parallel',plane(2,30,axis=1),plane(4,30,axis=1))
    add('cover_gap_1','distance',plane(2,41),plane(4,-5),d['gasket_thickness'])
    add('driver_axis','concentric',cylinder(2,[40.75,0,0],radius=8),cylinder(1,[0,0,0],radius=8))
    add('driver_axial_53','distance',plane(2,0),plane(1,0),d['driver_large_end'],flip=True)
    add('follower_axis','concentric',cylinder(2,[79.25,0,0],radius=8),cylinder(7,[0,0,0],radius=8))
    add('follower_back','coincident',plane(2,0),plane(7,0))
    add('driver_gear_axis','concentric',cylinder(1,[0,0,0],radius=8),cylinder(3,[0,0,0],radius=8))
    add('driver_gear_front','coincident',plane(4,-5),plane(3,20))
    # Axial location is already set by the end face; only lock radial-hole direction here.
    add('driver_gear_pin_direction','parallel',cylinder(1,[0,0,21],axis=0,radius=2),cylinder(3,[0,0,10],axis=0,radius=2))
    add('follower_gear_axis','concentric',cylinder(7,[0,0,0],radius=8),cylinder(6,[0,0,0],radius=8))
    add('follower_gear_front','coincident',plane(4,-5),plane(6,20))
    add('pin_axis','concentric',cylinder(3,[0,0,10],axis=0,radius=2),cylinder(5,[0,0,0],radius=2))
    add('pin_reference_insertion','distance',plane(1,-2,axis=0),plane(5,0),6.875)
    add('gasket_bolt_axis_0','concentric',cylinder(2,[26,25,0]),cylinder(10,[-34,25,0],radius=3.5))
    add('gasket_side_orientation','parallel',plane(2,30,axis=1),plane(10,30,axis=1))
    add('gasket_body_contact','coincident',plane(2,41),plane(10,0))
    return items
