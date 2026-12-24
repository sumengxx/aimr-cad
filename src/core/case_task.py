"""Task applicability and fixed gates for the bounded static locator experiment.

This is a geometry-only function contract, not automatic function recognition or
general bearing, rotating-shaft, manufacturing or mechanical qualification.
"""
import math
from . import case_design, case_registry, parameters


def validate(task):
    required={'schema_version','id','scope','function','family','parameter_origin',
              'fixed_parameters','outer_d_candidates_mm','envelope',
              'minimum_mounting_edge_margin_mm','shaft','mounting_hole_count',
              'nominal_radial_clearance_mm','acceptance_tolerance_mm','ranking','engineering_inputs'}
    if not isinstance(task,dict) or set(task)!=required or task['schema_version']!=1:
        raise ValueError('EXPLICIT_STATIC_TASK_REQUIRED')
    if (task['scope']!='controlled_static_geometry_design'
            or task['parameter_origin']!='assistant_defined_controlled_task'
            or not isinstance(task['id'],str) or not task['id'].strip()):
        raise ValueError('CONTROLLED_TASK_SCOPE_REQUIRED')
    if task['ranking']!=['minimum_native_volume','maximum_edge_margin']:
        raise ValueError('FIXED_COMPARISON_BASIS_REQUIRED')
    fixed=task['fixed_parameters']
    expected=set(case_design.template()['parameters'])-{'outer_d'}
    if not isinstance(fixed,dict) or set(fixed)!=expected:
        raise ValueError('ALL_NONVARIANT_DIMENSIONS_MUST_BE_FIXED')
    for value in [*fixed.values(),task['minimum_mounting_edge_margin_mm'],
                  task['nominal_radial_clearance_mm'],task['acceptance_tolerance_mm']]:
        if not parameters.number(value) or value<=0:raise ValueError('FINITE_POSITIVE_TASK_DIMENSIONS_REQUIRED')
    shaft=task['shaft']
    if not isinstance(shaft,dict) or set(shaft)!={'diameter_mm','length_mm','axial_origin_mm'}:
        raise ValueError('EXPLICIT_SHAFT_DATUM_REQUIRED')
    if any(not parameters.number(v) for v in shaft.values()) or min(shaft['diameter_mm'],shaft['length_mm'])<=0:
        raise ValueError('FINITE_SHAFT_DIMENSIONS_REQUIRED')
    if (abs((fixed['bore_d']-shaft['diameter_mm'])/2-task['nominal_radial_clearance_mm'])>1e-9
            or abs(shaft['diameter_mm']-(fixed['bore_d']-.2))>1e-9
            or abs(shaft['length_mm']-(fixed['base_t']+fixed['neck_h']+fixed['tip_h']+4))>1e-9
            or shaft['axial_origin_mm']!=0):
        raise ValueError('SHAFT_OUTSIDE_SUPPORTED_STATIC_CONTRACT')
    if task['acceptance_tolerance_mm']>.01:
        raise ValueError('TASK_TOLERANCE_MAY_NOT_EXCEED_0_01_MM')
    if set(task['engineering_inputs'])!={'material','loads','supports_and_contacts','performance_limits'}:
        raise ValueError('EXPLICIT_ENGINEERING_INPUT_STATUS_REQUIRED')
    if any(v is not None for v in task['engineering_inputs'].values()):
        raise ValueError('ENGINEERING_INPUTS_REQUIRE_SEPARATE_QUALIFICATION')
    request=dict(schema_version=1,name=task['id'],family='stepped_flange_fixture_v1',
                 purpose='controlled_geometry_benchmark',interface=fixed,
                 variants={'outer_d':task['outer_d_candidates_mm']},envelope=task['envelope'])
    case_design.validate_request(request)
    return request


def applicability(task,rows):
    """Filter function/structure before any nearest-parameter ranking."""
    result=[]
    for row in rows:
        case=row['case'];reasons=[]
        if task['function']!='coaxial_shaft_location':reasons.append('FUNCTION_NOT_VERIFIED')
        if task['family']!=case['family'] or case['family']!='stepped_flange_fixture_v1':
            reasons.append('STRUCTURE_OR_INTERFACE_TOPOLOGY_INCOMPATIBLE')
        if type(task['mounting_hole_count']) is not int or task['mounting_hole_count']!=4:
            reasons.append('MOUNTING_PATTERN_INCOMPATIBLE')
        features={f['id']:f for f in row['trace']['instruction']['features']}
        if case['family']=='stepped_flange_fixture_v1':
            if features.get('BOLT_PATTERN',{}).get('count')!=4 or features.get('BORE',{}).get('op')!='hole':
                reasons.append('RECORDED_FEATURE_CONTRACT_MISSING')
        result.append(dict(id=case['id'],family=case['family'],geometry_applicable=not reasons,
                           reasons=reasons,engineering_accepted=False))
    return result


def geometry_gate(task,values):
    fixed=task['fixed_parameters'];t=1e-8;checks=[]
    def add(name,actual,expected,ok):
        checks.append(dict(name=name,actual=actual,expected=expected,passed=bool(ok)))
    add('fixed_parameters',{k:values[k] for k in fixed},fixed,
        all(abs(values[k]-v)<=t for k,v in fixed.items()))
    limits=task['envelope']
    add('envelope',[values['outer_d'],values['total_h']],limits,
        values['outer_d']<=limits['outer_d_max']+t and values['total_h']<=limits['total_h_max']+t)
    margin=(values['outer_d']-fixed['bolt_pcd']-fixed['bolt_d'])/2-fixed['fillet_r']
    add('mounting_edge_margin_mm',margin,task['minimum_mounting_edge_margin_mm'],
        margin+t>=task['minimum_mounting_edge_margin_mm'])
    return dict(passed=all(c['passed'] for c in checks),checks=checks,edge_margin_mm=margin)


def prepare(task,index_path=case_registry.INDEX):
    request=validate(task);rows=case_registry.load(index_path);matrix=applicability(task,rows)
    applicable={r['id'] for r in matrix if r['geometry_applicable']}
    result=dict(task_id=task['id'],task_sha256=parameters.digest(task),applicability=matrix,
                engineering_accepted=False,mechanical_status='not_run')
    if not applicable:return dict(result,status='no_applicable_case',candidates=[],rejected=[])
    plan=case_design.generate(request)
    if plan['source_case'] not in applicable:raise ValueError('NEAREST_CASE_FAILED_FUNCTION_GATE')
    passed=[];rejected=list(plan['rejected'])
    for candidate in plan['candidates']:
        gate=geometry_gate(task,candidate['trace']['values'])
        if gate['passed']:passed.append(dict(candidate,task_gate=gate))
        else:rejected.append(dict(id=candidate['id'],overrides=candidate['overrides'],
                                  reason='TASK_GEOMETRY_GATE_FAILED',task_gate=gate))
    return dict(result,status='task_candidates_ready' if passed else 'no_feasible_task_geometry',
                source_case=plan['source_case'],design_plan=plan,candidates=passed,rejected=rejected)


def evaluate_native(task,values,housing,shaft,assembly):
    """Compare independent native readouts with the frozen task, not recipe labels."""
    tol=task['acceptance_tolerance_mm'];f=task['fixed_parameters'];checks=[]
    def add(name,ok,actual=None):checks.append(dict(name=name,passed=bool(ok),actual=actual))
    gate=geometry_gate(task,values);add('planned_task_geometry',gate['passed'],gate)
    rows=housing.get('checks',[])
    add('independent_housing_checks',housing.get('ok') is True and len(rows)==13
        and all(r.get('status')=='passed' for r in rows))
    def one(label):
        hits=[r['actual'] for r in rows if r['label']==label]
        if len(hits)!=1:raise ValueError('UNIQUE_NATIVE_OBSERVATION_REQUIRED: '+label)
        return hits[0]
    box=one('外径包络与总高');height=f['base_t']+f['neck_h']+f['tip_h']
    add('native_envelope',len(box)==3 and max(abs(a-b) for a,b in zip(box,[values['outer_d']]*2+[height]))<=tol
        and max(box[:2])<=task['envelope']['outer_d_max']+tol and box[2]<=task['envelope']['total_h_max']+tol,box)
    for label,key in [('贯通轴孔','bore_d'),('颈部','neck_d'),('顶部','tip_d')]:
        obs=one(label)
        add('native_'+key,obs is not None and abs(obs['radius_mm']*2-f[key])<=tol,obs)
    holes=[r['actual'] for r in rows if r['label']=='阵列孔轴与半径']
    p=f['bolt_pcd']/2;expected=[[p,0],[0,p],[-p,0],[0,-p]]
    matching=[sum(h is not None and abs(2*h['radius_mm']-f['bolt_d'])<=tol
                  and math.dist(h['origin_mm'][:2],xy)<=tol for h in holes) for xy in expected]
    add('native_mounting_pattern',len(holes)==4 and matching==[1]*4,holes)
    # Material margin is a nominal radial ligament at the filleted lower face,
    # derived from measured envelope and hole surfaces; not a stress criterion.
    margin=min(box[:2])/2-max(math.hypot(*h['origin_mm'][:2])+h['radius_mm'] for h in holes)-f['fillet_r'] if all(holes) else None
    add('native_mounting_edge_margin',margin is not None and margin+tol>=task['minimum_mounting_edge_margin_mm'],margin)
    sd=task['shaft'];dims=shaft.get('dims_mm',[])
    add('native_shaft',shaft.get('ok') is True and len(dims)==3
        and max(abs(a-b) for a,b in zip(dims,[sd['diameter_mm']]*2+[sd['length_mm']]))<=tol,dims)
    add('two_components',assembly.get('component_count')==2)
    add('fixed_housing',assembly.get('fixed_housing') is True)
    add('shaft_underconstrained_rotation_allowed',assembly.get('shaft_constraint_status')==2,
        assembly.get('shaft_constraint_status'))
    mates=assembly.get('mates',[])
    add('two_native_mates',len(mates)==2 and sorted(m['type'] for m in mates)==[0,1]
        and all(m['entities']==2 for m in mates),mates)
    add('axis_and_axial_datum',assembly.get('alignment',{}).get('ok') is True,assembly.get('alignment'))
    clearance=assembly.get('clearance',{}).get('measured_mm',[])
    add('local_radial_clearance',len(clearance)==24 and all(parameters.number(v)
        and abs(v-task['nominal_radial_clearance_mm'])<=tol for v in clearance),clearance)
    add('zero_static_interference',assembly.get('interference',{}).get('count')==0)
    volume=one('解析净体积含两处R2去料')
    add('finite_positive_native_volume',parameters.number(volume) and volume>0,volume)
    return dict(passed=all(c['passed'] for c in checks),checks=checks,native_volume_mm3=volume,
                native_edge_margin_mm=margin,engineering_accepted=False,
                scope='Nominal static geometry and sampled local clearance; not tolerance, full-motion or mechanical acceptance.')


def rank_verified(records):
    passed=[r for r in records if r['task_evaluation']['passed'] is True
            and r.get('read_only_reopen_verified') is True]
    return sorted(passed,key=lambda r:(r['task_evaluation']['native_volume_mm3'],
                                      -r['task_evaluation']['native_edge_margin_mm'],r['id']))
