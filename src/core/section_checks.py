"""Independent material intervals along exact CAD rays; no inference from build parameters."""
import math
from bridge.sw_session import cast


def unit_vector(value):
    if len(value)!=3 or not all(math.isfinite(v) for v in value):raise ValueError('Invalid ray vector')
    length=math.sqrt(sum(v*v for v in value))
    if length<1e-12:raise ValueError('Zero ray direction')
    return [v/length for v in value]


def _crossings(hits,direction):
    """Collapse only duplicate reports of one smooth face-to-face seam crossing."""
    groups=[]
    for hit in sorted(hits,key=lambda h:h[0]):
        if (groups and abs(hit[0]-groups[-1][0][0])<=1e-7
                and math.dist(hit[3],groups[-1][0][3])<=1e-7):
            groups[-1].append(hit)
        else:groups.append([hit])
    for group in groups:
        first=group[0]
        if len(group)>1:
            allowed=(17,20) if first[1] else (33,36)
            if any(hit[1]!=first[1] or hit[2] not in allowed for hit in group):
                raise ValueError('Conflicting coincident ray hits')
            faces=[hit for hit in group if hit[2] in (17,33)]
            if len(faces)<2:raise ValueError('Unconfirmed coincident edge crossing')
            normals=[unit_vector(hit[4]) for hit in faces]
            for normal in normals:
                dot=sum(a*b for a,b in zip(normal,direction))
                if (math.dist(normal,normals[0])>1e-7
                        or (dot>=-1e-8 if first[1] else dot<=1e-8)):
                    raise ValueError('Non-smooth or grazing coincident crossing')
        yield first[0],first[1]


def decode(count,raw,origin,direction,body_count):
    """Options NORMALS|ENTRY_EXIT produces nine doubles per hit, in SI units."""
    direction=unit_vector(direction)
    values=list(raw or ())
    if type(count) is not int or count<0 or len(values)!=9*count:
        raise ValueError('Incomplete ray intersection output')
    events={index:[] for index in range(body_count)}
    for index in range(count):
        item=values[index*9:index*9+9]
        if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in item):
            raise ValueError('Invalid ray hit')
        body,ray,flags=map(int,item[:3])
        if [body,ray,flags]!=item[:3] or body not in events or ray!=0:
            raise ValueError('Unexpected ray or body index')
        entering,exiting=bool(flags&16),bool(flags&32)
        if entering==exiting or flags&2:raise ValueError('Ambiguous or grazing ray hit')
        point=[v*1000 for v in item[3:6]]
        delta=[a-b for a,b in zip(point,origin)]
        distance=sum(a*b for a,b in zip(delta,direction))
        if distance < -1e-5 or math.dist(delta,[distance*v for v in direction])>.001:
            raise ValueError('Hit not on the requested positive ray')
        events[body].append((max(0.,distance),entering,flags,point,item[6:9]))
    intervals=[]
    for hits in events.values():
        start=None
        for distance,entering in _crossings(hits,direction):
            if entering:
                if start is not None:raise ValueError('Duplicate entry or origin inside material')
                start=distance
            else:
                if start is None or distance<=start:raise ValueError('Unpaired exit')
                intervals.append([start,distance]);start=None
        if start is not None:raise ValueError('Unpaired entry')
    merged=[]
    for low,high in sorted(intervals):
        if merged and low<=merged[-1][1]+1e-6:merged[-1][1]=max(merged[-1][1],high)
        else:merged.append([low,high])
    return merged


def face_hits(count, raw, direction):
    """Only simple face hits provide usable normals; edge/vertex/grazing seeds are excluded."""
    direction=unit_vector(direction); hits=[]
    for i in range(count):
        item=raw[i*9:i*9+9]; flags=int(item[2])
        if not flags&1 or flags&(2|4|8):continue
        normal=unit_vector(item[6:9]); dot=sum(a*b for a,b in zip(normal,direction))
        if abs(dot)<1e-8:continue
        entering=bool(flags&16)
        if (entering and dot>0) or (not entering and dot<0):normal=[-v for v in normal]
        hits.append({'body':int(item[0]),'point_mm':[v*1000 for v in item[3:6]],
                     'outward_normal':normal,'entering':entering,'flags':flags})
    return hits


def _prepare(model):
    bodies=[cast(body,'IBody2') for body in cast(model,'IPartDoc').GetBodies2(0,False) or ()]
    if not bodies:raise ValueError('No solid bodies')
    boxes=[]
    for body in bodies:
        fault=cast(body.Check3,'IFaultEntity')
        if fault is None or fault.Count!=0:raise ValueError('Solid validity unavailable')
        boxes.append(list(body.GetBodyBox()))
    return bodies,boxes,cast(model.Extension,'IModelDocExtension')


def _trace(model,origin,direction,prepared, *, include_hits=False):
    import pythoncom
    from win32com.client import VARIANT
    bodies,boxes,ext=prepared
    for box in boxes:
        if all(box[i]*1000-1e-4<=origin[i]<=box[i+3]*1000+1e-4 for i in range(3)):
            raise ValueError('Ray origin must be outside each solid envelope')
    array=lambda items:VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,list(items))
    typed_bodies=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_DISPATCH,bodies)
    count=ext.RayIntersections(typed_bodies,array(v/1000 for v in origin),array(direction),5,0.,1e-8,True)
    raw=model.GetRayIntersectionsPoints()
    result={'origin_mm':list(origin),'direction':direction,'intersection_count':count,
            'material_intervals_mm':decode(count,raw,origin,direction,len(bodies))}
    if include_hits:result['face_hits']=face_hits(count,list(raw or ()),direction)
    return result


def observer(model):
    """Reuse body checks within one observation; discard before any model change/reopen."""
    prepared=None
    def observe(origin,direction, *, include_hits=False):
        nonlocal prepared
        direction=unit_vector(direction)
        if len(origin)!=3 or not all(math.isfinite(v) for v in origin):raise ValueError('Invalid ray origin')
        if prepared is None:prepared=_prepare(model)
        return _trace(model,origin,direction,prepared,include_hits=include_hits)
    return observe


def trace(model,origin,direction, *, include_hits=False):
    return observer(model)(origin,direction,include_hits=include_hits)


def compare_intervals(actual,expected,tolerance):
    if len(actual)!=len(expected):return False
    return all(len(pair)==2 and low<high and max(abs(a-b) for a,b in zip(pair,target))<=tolerance
               for pair,target in zip(actual,expected) for low,high in [target])


def evaluate_group(check,observer):
    probes=[]
    for spec in check['probes']:
        try:
            measured=observer(spec['origin_mm'],spec['direction'])
            actual=measured['material_intervals_mm']
            if 'window_mm' in spec:
                low,high=spec['window_mm']
                actual=[[max(low,a),min(high,b)] for a,b in actual if max(low,a)<min(high,b)-1e-7]
            ok=compare_intervals(actual,spec['expected_material_mm'],check['tolerance_mm'])
            probes.append({'status':'passed' if ok else 'failed','expected':spec,
                           'actual_material_mm':actual,'observation':measured})
        except Exception as exc:
            probes.append({'status':'unverified','expected':spec,'error':str(exc)})
    statuses={p['status'] for p in probes}
    return {'status':'failed' if 'failed' in statuses else 'unverified' if 'unverified' in statuses else 'passed',
            'probes':probes,'scope':'material intervals on specified rays, not an unrestricted whole-cavity proof'}
