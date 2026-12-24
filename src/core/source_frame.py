"""Explicit source-page handedness transform; all lengths and ray parameters stay fixed."""
import copy


def reflect_x(spec, identity):
    result=copy.deepcopy(spec);result['id']=identity
    result['source_frame']=dict(transform='reflect_world_x',matrix=[-1,0,0,0,1,0,0,0,1],
        lengths_and_ray_distances='unchanged',basis='Explicit source-page handedness correction')
    def vector(p):return [-p[0],*p[1:]]
    for c in result['checks']:
        metric=c['metric']
        if metric=='cylinder':c['axis']=vector(c['axis']);c['center_mm']=vector(c['center_mm'])
        elif metric=='ray_group':
            for p in c['probes']:p['origin_mm']=vector(p['origin_mm']);p['direction']=vector(p['direction'])
        elif metric=='cosmetic_thread_group':
            for p in c['threads']:p['center_mm']=vector(p['center_mm']);p['axis']=vector(p['axis'])
        elif metric=='edge_blend_group':
            for p in c['targets']:p['points_mm']=[vector(q) for q in p['points_mm']]
        elif metric not in ('envelope','volume','body_count','surface_count','manual'):
            raise ValueError('UNSUPPORTED_SOURCE_FRAME_METRIC: '+metric)
    return result


def reflected_circle_sketch(before,after,tolerance_mm=.005):
    if before['id']!=after['id'] or after['status']!=3:return False
    old={tuple(s['id']):s for s in before['segments']};new={tuple(s['id']):s for s in after['segments']}
    if old.keys()!=new.keys():return False
    for key,s in old.items():
        if s['type']!=1 or new[key]['type']!=1:return False
        expected=list(s['geometry_mm']);expected[0]=-expected[0]
        if len(expected)!=len(new[key]['geometry_mm']) or any(abs(a-b)>tolerance_mm for a,b in zip(expected,new[key]['geometry_mm'])):return False
    return True
