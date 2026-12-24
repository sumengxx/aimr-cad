"""Bounded case transfer and geometric candidate comparison; no mechanical ranking."""
import itertools
import json
from pathlib import Path
from . import parameters,workflow_runner as w
from parts.stepped_flange_fixture import template,expected_volume

CATALOG=w.ROOT/'requirements/cases/stepped_flange_v1.json'


def _bound_file(root,item):
    relative=Path(item['path']);path=(root/relative).resolve()
    if relative.is_absolute() or not path.is_relative_to(root.resolve()):raise ValueError('CASE_PATH_BOUNDARY')
    if not path.is_file() or w.sha(path)!=item['sha256']:raise ValueError('CASE_EVIDENCE_CHANGED: '+str(relative))
    return path


def load_catalog(path=CATALOG,root=w.ROOT):
    root=Path(root).resolve();data=w.read(path);t=template()
    if data['schema_version']!=1 or data['id']!='m4_stepped_flange_geometry_cases':raise ValueError('UNSUPPORTED_CASE_CATALOG')
    if data['template_sha256']!=parameters.digest(t):raise ValueError('CASE_TEMPLATE_CHANGED')
    _bound_file(root,data['source_state']);ids=set();rows=[]
    for row in data['cases']:
        if row['id'] in ids:raise ValueError('DUPLICATE_CASE_ID')
        ids.add(row['id'])
        if row['family']!=t['id'] or row['kind']!='controlled_geometry_benchmark' or row['geometry_status']!='passed':
            raise ValueError('INAPPLICABLE_SOURCE_CASE')
        paths={k:_bound_file(root,v) for k,v in row['evidence'].items()}
        if set(paths)!={'trace','report','measurements','native','stage_receipt'}:raise ValueError('INCOMPLETE_CASE_EVIDENCE')
        trace=w.read(paths['trace']);report=w.read(paths['report']);measurement=w.read(paths['measurements'])
        if trace['template_sha256']!=data['template_sha256'] or row['values']!=trace['values']:
            raise ValueError('CASE_PARAMETER_IDENTITY_MISMATCH')
        if not report['accepted'] or not measurement['ok'] or Path(report['saved']).resolve()!=paths['native']:
            raise ValueError('SOURCE_GEOMETRY_NOT_VERIFIED')
        if row['engineering_accepted'] or row['material'] is not None or row['load_cases']:
            raise ValueError('GEOMETRY_CASE_CANNOT_SUPPLY_ENGINEERING_INPUTS')
        rows.append({**row,'trace':trace})
    if not rows:raise ValueError('EMPTY_CASE_CATALOG')
    return data,rows


def validate_request(request):
    required={'schema_version','name','family','purpose','interface','variants','envelope'}
    t=template();definitions=t['parameters']
    if not isinstance(request,dict) or set(request)!=required or request['schema_version']!=1:
        raise ValueError('INVALID_CASE_REQUEST')
    if request['family']!=t['id'] or request['purpose']!='controlled_geometry_benchmark':
        raise ValueError('UNSUPPORTED_DESIGN_SCOPE')
    if not isinstance(request['name'],str) or not request['name'].strip() or len(request['name'])>100:raise ValueError('INVALID_NAME')
    fixed=request['interface'];variants=request['variants'];limits=request['envelope']
    if not isinstance(fixed,dict) or not fixed or set(fixed)-set(definitions):raise ValueError('INVALID_INTERFACE')
    if not isinstance(variants,dict) or not variants or set(variants)-set(definitions) or set(fixed)&set(variants):
        raise ValueError('INVALID_VARIANTS')
    def valid_value(name,value):
        spec=definitions[name]
        return parameters.number(value) and spec['min']<=value<=spec['max']
    if any(not valid_value(k,v) for k,v in fixed.items()):raise ValueError('INTERFACE_OUT_OF_FAMILY_BOUNDS')
    count=1
    for name,values in variants.items():
        if not isinstance(values,list) or not values or any(not valid_value(name,v) for v in values):raise ValueError('VARIANT_OUT_OF_FAMILY_BOUNDS')
        if len(set(values))!=len(values):raise ValueError('DUPLICATE_VARIANT_VALUE')
        count*=len(values)
    if count>64:raise ValueError('CANDIDATE_LIMIT_64')
    if not isinstance(limits,dict) or set(limits)!={'outer_d_max','total_h_max'}:
        raise ValueError('INVALID_GEOMETRY_ENVELOPE')
    if any(not parameters.number(v) or v<=0 for v in limits.values()):raise ValueError('INVALID_GEOMETRY_LIMIT')
    return request


def generate(request,catalog_path=CATALOG,root=w.ROOT):
    validate_request(request);catalog,cases=load_catalog(catalog_path,root);t=template()
    def score(case):
        return sum(abs(case['values'][k]-v)/(t['parameters'][k]['max']-t['parameters'][k]['min'] or 1)
                   for k,v in request['interface'].items())
    choices=sorted(cases,key=lambda c:(score(c),c['id']));source=choices[0]
    keys=sorted(request['variants']);candidates=[];rejected=[]
    for index,values in enumerate(itertools.product(*(request['variants'][k] for k in keys)),1):
        overrides={**request['interface'],**dict(zip(keys,values))};cid=f'C{index:02d}'
        try:
            trace=parameters.resolve(t,overrides,parent=source['trace']);v=trace['values'];bounds=request['envelope']
            if v['outer_d']>bounds['outer_d_max'] or v['total_h']>bounds['total_h_max']:
                raise ValueError('REQUEST_ENVELOPE_EXCEEDED')
        except ValueError as exc:
            rejected.append(dict(id=cid,overrides=overrides,reason=str(exc)));continue
        trace['instruction']['name']='M4-法兰座-'+cid
        trace['instruction']['review_reasons']=['受控案例迁移候选：未指定参数继承P6测试案例，非客户图纸；材料、载荷和力学验收未提供。']
        trace['instruction_sha256']=parameters.digest(trace['instruction'])
        inherited={k:v[k] for k in t['parameters'] if k not in overrides}
        margins=[dict(label=r['label'],value_mm=parameters.evaluate(r['expression'],v)) for r in t['constraints']]
        candidates.append(dict(id=cid,source_case=source['id'],trace=trace,inherited_parameters=inherited,
            fixed_interface=dict(request['interface']),overrides=overrides,
            estimated_volume_mm3=expected_volume(v),outer_hole_material_margin_mm=v['outer_d']/2-v['bolt_pcd']/2-v['bolt_d']/2-v['fillet_r'],
            geometric_margins=margins,geometry_status='planned',requirements_status='needs_review',
            mechanical_status='not_run',engineering_accepted=False))
    def dominates(a,b):
        av,am=a['estimated_volume_mm3'],a['outer_hole_material_margin_mm']
        bv,bm=b['estimated_volume_mm3'],b['outer_hole_material_margin_mm']
        return av<=bv and am>=bm and (av<bv or am>bm)
    for candidate in candidates:
        candidate['geometric_pareto']=not any(dominates(other,candidate) for other in candidates)
    return dict(schema_version=1,status='geometry_candidates_ready' if candidates else 'no_feasible_geometry',
        scope='Bounded synthetic flange geometry case transfer; no stiffness, stress, preload or customer-design acceptance.',
        request=request,request_sha256=parameters.digest(request),catalog_sha256=w.sha(catalog_path),
        template_sha256=parameters.digest(t),source_case=source['id'],source_evidence=source['evidence'],
        case_selection=[dict(id=c['id'],normalized_interface_distance=score(c)) for c in choices],
        candidates=candidates,rejected=rejected,mechanical_status='not_run',engineering_accepted=False,
        comparison_basis=['minimum nominal geometric volume','maximum mounting-hole outer-edge material margin'],
        missing_engineering_inputs=['material and state','loads and combinations','supports and contacts','engineering acceptance criteria'])
