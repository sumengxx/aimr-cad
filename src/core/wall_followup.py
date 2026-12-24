"""Explicit neighboring probes and one-sided surface-normal thickness on sampled CAD faces."""
import copy
import csv
import hashlib
import json
import math
import shutil
from collections import Counter
from pathlib import Path

from . import artifacts, section_checks, wall_checks


def _intervals(observation):
    pairs=observation['material_intervals_mm']; previous=-1.; result=[]
    for pair in pairs:
        if (len(pair)!=2 or not all(wall_checks._number(v) for v in pair)
                or not 0<=pair[0]<pair[1] or pair[0]<=previous):
            raise ValueError('Invalid normal-ray material intervals')
        result.append(list(pair)); previous=pair[1]
    return result


def normal_thickness(seed, observer, bounds_mm, tolerance_mm=.001):
    result={'seed':seed,'measurement_status':'unavailable','status':'unverified'}
    try:
        point=seed['point_mm']; normal=section_checks.unit_vector(seed['outward_normal'])
        if len(point)!=3 or not all(wall_checks._number(v) for v in point):raise ValueError('Invalid surface point')
        span=2*math.dist(bounds_mm[:3],bounds_mm[3:])+10
        if not math.isfinite(span) or span<=10:raise ValueError('Invalid CAD envelope')
        start=[p+span*n for p,n in zip(point,normal)]; inward=[-n for n in normal]
        far=[p-span*n for p,n in zip(point,normal)]
        forward=_intervals(observer(start,inward)); reverse=_intervals(observer(far,normal))
        reverse=sorted([[2*span-high,2*span-low] for low,high in reverse])
        if not section_checks.compare_intervals(forward,reverse,tolerance_mm):
            raise ValueError('Normal-ray forward/reverse intervals disagree')
        matches=[(low,high) for low,high in forward if abs(low-span)<=tolerance_mm]
        if len(matches)!=1:raise ValueError('No unique material entry at the sampled face')
        low,high=matches[0]
        result.update(measurement_status='measured',thickness_mm=high-low,
                      entry_point_mm=[p+d*low for p,d in zip(start,inward)],
                      exit_point_mm=[p+d*high for p,d in zip(start,inward)],
                      entry_error_mm=abs(low-span),outward_normal=normal,
                      forward_material_mm=forward,reverse_material_mm=reverse)
    except Exception as exc:result['error']=str(exc)
    return result


def followup(parent, observer, bounds_mm, *, offset_mm=.05, normal_limit=80):
    if not wall_checks._number(offset_mm) or not 0<offset_mm<=1:raise ValueError('Neighbor offset must be in (0,1] mm')
    if type(normal_limit) is not int or not 1<=normal_limit<=500:raise ValueError('Normal sample limit must be 1..500')
    cache={}; rechecks=[]; neighborhoods=[]
    def cached(origin,direction):
        key=tuple(origin)+tuple(direction)
        if key not in cache:cache[key]=observer(origin,direction)
        return cache[key]
    # Re-read original rays for actual CAD normals, preserving the original record verbatim.
    for index,row in enumerate(parent['observation']['samples']):
        direction=[0.,0.,0.];direction['xyz'.index(row['axis'])]=1.
        try:
            observed=cached(row['origin_mm'],direction)
            rechecks.append({'parent_index':index,'read_status':'read','face_hits':len(observed.get('face_hits',[]))})
        except Exception as exc:rechecks.append({'parent_index':index,'read_status':'unavailable','error':str(exc)})
        if row['measurement_status']!='unavailable':continue
        offsets=[(du*offset_mm,dv*offset_mm) for du,dv in [(-1,-1),(-1,0),(-1,1),(0,-1),(0,1),(1,-1),(1,0),(1,1)]]
        plan={'schema_version':1,'requirements_id':parent['observation']['requirements_id'],
              'revision':'P3-explicit-neighborhood-v1','groups':[
                  {'id':f'N{index}_{i}','axis':row['axis'],'u_mm':[row['u_mm']+du],
                   'v_mm':[row['v_mm']+dv],'minimum_mm':None} for i,(du,dv) in enumerate(offsets)]}
        sampled=wall_checks.sample(plan,cached,bounds_mm)
        for sample,offset in zip(sampled['samples'],offsets):sample['offset_uv_mm']=list(offset)
        neighborhoods.append({'parent_index':index,'original':copy.deepcopy(row),'samples':sampled['samples'],
                              'measurements':dict(Counter(x['measurement_status'] for x in sampled['samples'])),
                              'original_status_preserved':True})
    candidates={}
    for key,observation in cache.items():
        for hit in observation.get('face_hits',[]):
            signature=tuple(round(v,6) for v in hit['point_mm']+hit['outward_normal'])
            candidates.setdefault(signature,{**hit,'source_ray_origin_mm':list(key[:3]),'source_ray_direction':list(key[3:])})
    ordered=sorted(candidates.values(),key=lambda x:hashlib.sha256(json.dumps(x,sort_keys=True).encode()).hexdigest())
    normals=[normal_thickness(seed,observer,bounds_mm) for seed in ordered[:normal_limit]]
    measured=[row for row in normals if row['measurement_status']=='measured']
    summary={'original_unknown_count':len(neighborhoods),'neighbor_ray_count':8*len(neighborhoods),
             'neighbor_measurements':dict(Counter(x['measurement_status'] for group in neighborhoods for x in group['samples'])),
             'parents_with_available_neighbors':sum(any(x['measurement_status']!='unavailable' for x in group['samples']) for group in neighborhoods),
             'normal_candidates':len(ordered),'normal_samples':len(normals),'normal_measured':len(measured),
             'normal_unknown':len(normals)-len(measured),
             'minimum_sampled_normal_mm':min((row['thickness_mm'] for row in measured),default=None),
             'acceptance_status':'unverified','minimum_required_mm':None}
    return {'schema_version':1,'summary':summary,'primary_rechecks':rechecks,'neighborhoods':neighborhoods,
            'normal_samples':normals,'settings':{'offset_mm':offset_mm,'normal_limit':normal_limit,
            'normal_direction_consistency_mm':.001},
            'scope':'One-sided face-normal entry-to-first-exit distance at listed sampled boundary points; not global minimum thickness or manufacturing acceptance. Neighboring rays never replace the original ambiguous ray.'}


def write_evidence(directory,parent_path,report_path,result):
    parent,files=wall_checks.load_evidence(parent_path,report_path)
    directory=Path(directory);directory.mkdir(exist_ok=False)
    value=copy.deepcopy(parent);value['followup']=result
    value['parent_wall_report_sha256']=artifacts.sha256_file(parent_path)
    value['code_at_followup']=artifacts.code_provenance()
    for path in files[1:3]:shutil.copy2(path,directory/path.name)
    settings=directory/'followup_settings.json';settings.write_text(json.dumps(result['settings'],indent=2)+'\n',encoding='utf-8')
    normals=directory/'normal_samples.csv'
    with normals.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['index','point_mm','outward_normal','thickness_mm','measurement_status','error'])
        for index,row in enumerate(result['normal_samples']):
            writer.writerow([index,json.dumps(row['seed']['point_mm']),json.dumps(row['seed']['outward_normal']),
                             row.get('thickness_mm',''),row['measurement_status'],row.get('error','')])
    neighbors=directory/'neighborhood_samples.csv'
    with neighbors.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['parent_index','axis','u_mm','v_mm','offset_uv_mm','measurement_status','chords','error'])
        for group in result['neighborhoods']:
            for row in group['samples']:
                writer.writerow([group['parent_index'],row['axis'],row['u_mm'],row['v_mm'],json.dumps(row['offset_uv_mm']),
                                 row['measurement_status'],json.dumps(row['chords']),row.get('error','')])
    value['attachments']=value['attachments'][:2]+[
        {'role':role,'path':path.name,'sha256':artifacts.sha256_file(path)} for role,path in
        [('normal_samples_csv',normals),('neighborhood_samples_csv',neighbors),('followup_settings',settings)]]
    path=directory/'wall_report.json';path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    wall_checks.load_evidence(path,report_path)
    return path
