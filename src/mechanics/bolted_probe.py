"""Independent SI equilibrium/kinematics audit for the bounded M3 bolt probe.

This audits numerical evidence. It deliberately cannot grant engineering or
workflow acceptance, and never replaces a missing result with zero.
"""
import math
from .assembly_contract import points
from .single_part import cross

POLICY={'preload_relative':.02,'force_balance_N':.1,'moment_balance_Nm':.001,
        'load_path_N':1.,'zero_shear_N':2.,'penetration_m':2e-8,
        'drive_error_m':1e-10,'large_drive_m':1e-6,'minimum_slip_fraction':.5,
        'jacobian_max':10.,'convergence_relative':.02,'convergence_force_abs_N':2.,
        'solid_stress_limit_Pa':125e6,'bolt_stress_limit_Pa':400e6}

# Interface-node identity tolerance, not a physical acceptance threshold.
# FFEPlus writes result coordinates as float32; coincident lower/upper nodes
# can differ by ~8.7e-9 m. 10 nm is still well below the 20 nm penetration
# threshold and only decides whether two monitor rows are the same location.
MONITOR_POSITION_TOL_M = 1e-8

def _monitor_positions_match(a,b):
    return math.dist(a,b) <= MONITOR_POSITION_TOL_M

def vector(values,n):
    if not isinstance(values,(tuple,list)) or len(values)!=n or any(type(v) not in (int,float) or not math.isfinite(v) for v in values):
        raise ValueError('MALFORMED_NUMERIC_RESULT')
    return list(values)

def force(values):
    values=vector(values,4)
    if abs(math.hypot(*values[:3])-values[3])>max(.01,abs(values[3])*1e-6):raise ValueError('FORCE_RESULTANT_MISMATCH')
    return values

def metrics(evidence,raw):
    boundaries=raw['boundaries'];coords={};sets={};u={}
    if set(boundaries)!={'bottom','top','lower','upper'}:raise ValueError('BOUNDARY_SET_MISMATCH')
    for key,row in boundaries.items():
        ns=points(row['nodes'],4);sets[key]=ns
        for node,xyz in ns.items():
            if node in coords and math.dist(coords[node],xyz)>1e-9:raise ValueError('NODE_COORDINATE_CONFLICT')
            coords[node]=xyz
        u[key]={axis:points(row['displacements'][axis],2) for axis in 'xyz'}
        if any(set(value)!=set(ns) for value in u[key].values()):raise ValueError('DISPLACEMENT_NODE_MISMATCH')
    reactions=points(raw['reaction'],9);support=set(sets['bottom'])|set(sets['top'])
    if not set(coords)<=set(reactions):raise ValueError('REACTION_NODES_MISSING')
    reaction=[math.fsum(v[i] for v in reactions.values()) for i in range(3)]
    moment=[[],[],[]]
    for node in support:
        value=cross(coords[node],reactions[node][:3])
        for i in range(3):moment[i].append(value[i]+reactions[node][4+i])
    boundary_forces={k:[math.fsum(reactions[n][i] for n in group) for i in range(3)] for k,group in sets.items()}
    connector=vector(evidence['connector_forces'],16)
    for offset in (0,4,8,12):force(connector[offset:offset+4])
    upper=boundaries['upper']['forces'];lower=boundaries['lower']['forces']
    normal_upper=force(upper['normal']);normal_lower=force(lower['normal'])
    friction_upper=force(upper['friction']) if 'friction' in upper else None
    friction_lower=force(lower['friction']) if 'friction' in lower else None
    # From the upper free-body balance: drive + contact - bolt = 0.
    inferred=[connector[i]-boundary_forces['top'][i] for i in (0,1)]
    def grid(ns):
        result={}
        for node,xyz in ns.items():
            key=tuple(round(v,8) for v in xyz)
            if key in result:raise ValueError('DUPLICATE_INTERFACE_LOCATION')
            result[key]=node
        return result
    a,b=grid(sets['lower']),grid(sets['upper']);shared=sorted(set(a)&set(b));corners=[];samples=[]
    for xyz in shared:
        if not _monitor_positions_match(sets['lower'][a[xyz]],sets['upper'][b[xyz]]):raise ValueError('MONITOR_POSITION_MISMATCH')
        slip=[u['upper'][axis][b[xyz]][0]-u['lower'][axis][a[xyz]][0] for axis in 'xyz']
        samples.append(slip)
        if abs(abs(xyz[0])-.01)<1e-9 and abs(abs(xyz[1])-.01)<1e-9:corners.append(slip)
    if len(corners)!=4 or not samples:raise ValueError('SLIP_MONITORS_MISSING')
    drive=evidence['arguments']['ux'];sign=1 if drive>=0 else -1
    area=math.pi*.005**2/4;axial=connector[7]/area;bending=32*connector[11]/(math.pi*.005**3);shear=4*connector[3]/(3*area)
    bolt_vm=math.sqrt((abs(axial)+abs(bending))**2+3*shear**2)
    return {'reaction_N':reaction,'moment_Nm':[math.fsum(x) for x in moment],
            'free_reaction_l1_N':math.fsum(math.hypot(*v[:3]) for n,v in reactions.items() if n not in support),
            'free_moment_l1_Nm':math.fsum(math.hypot(*v[4:7]) for n,v in reactions.items() if n not in support),
            'boundary_reactions_N':boundary_forces,'bolt_force_N':connector[:8],
            'bolt_bending_Nm':connector[8:12],'bolt_section_vm_upper_Pa':bolt_vm,
            'normal_N':normal_upper,'normal_opposition_error_N':math.dist(normal_upper[:3],[-v for v in normal_lower[:3]]),
            'friction_upper_N':friction_upper,'friction_lower_N':friction_lower,
            'friction_inferred_upper_xy_N':inferred,
            'common_monitor_count':len(shared),'interface_node_counts':[len(a),len(b)],
            'corner_slips_m':corners,'monitor_gap_range_m':[min(v[2] for v in samples),max(v[2] for v in samples)],
            'corner_signed_slip_range_m':[min(sign*v[0] for v in corners),max(sign*v[0] for v in corners)],
            'drive_error_m':max(abs(v[0]-drive) for v in u['top']['x'].values()),
            'fixed_displacement_error_m':max(abs(v[0]) for axis in 'xyz' for v in u['bottom'][axis].values()),
            'solid_stress_Pa':vector(evidence['stress'],4)[3],
            'displacement_m':vector(evidence['displacement'],4)[3]}

def audit(evidence,raw,policy=None):
    p=POLICY if policy is None else policy;errors=[];pending=[]
    try:m=metrics(evidence,raw)
    except (ValueError,KeyError,TypeError,IndexError) as exc:
        return {'numerical_status':'unverified','mechanical_status':'unverified','engineering_accepted':False,'errors':['RESULTS_UNREADABLE'],'pending':[str(exc)],'metrics':None}
    args=evidence['arguments'];mu=args['mu'];drive=args['ux'];normal=m['normal_N'][2];bolt=m['bolt_force_N']
    if evidence.get('solver_error')!=0 or evidence.get('stage')!='completed':errors.append('SOLVER_NOT_COMPLETED')
    if math.hypot(*m['reaction_N'])>p['force_balance_N']:errors.append('GLOBAL_FORCE_IMBALANCE')
    if math.hypot(*m['moment_Nm'])>p['moment_balance_Nm']:errors.append('GLOBAL_MOMENT_IMBALANCE')
    if m['free_reaction_l1_N']>p['force_balance_N'] or m['free_moment_l1_Nm']>p['moment_balance_Nm']:errors.append('UNEXPLAINED_FREE_NODE_REACTION')
    if m['normal_opposition_error_N']>p['force_balance_N']:errors.append('CONTACT_ACTION_REACTION')
    if normal<=0 or abs(normal-bolt[7])>p['load_path_N']:errors.append('AXIAL_BOLT_CONTACT_PATH')
    if drive==0 and abs(bolt[7]-args['preload'])>p['preload_relative']*args['preload']:errors.append('PRELOAD_REFERENCE')
    if m['drive_error_m']>p['drive_error_m'] or m['fixed_displacement_error_m']>p['drive_error_m']:errors.append('BOUNDARY_DISPLACEMENT')
    if m['monitor_gap_range_m'][0]<-p['penetration_m']:errors.append('CONTACT_PENETRATION')
    friction=m['friction_upper_N']
    if mu>0:
        if friction is None or m['friction_lower_N'] is None:pending.append('FRICTION_RESULT_MISSING')
        else:
            if math.dist(friction[:3],[-v for v in m['friction_lower_N'][:3]])>p['force_balance_N']:errors.append('FRICTION_ACTION_REACTION')
            if math.dist(friction[:2],m['friction_inferred_upper_xy_N'])>p['load_path_N']:errors.append('TRANSVERSE_LOAD_PATH')
            if math.hypot(*friction[:2])>mu*normal+p['load_path_N']:errors.append('COULOMB_BOUND')
    else:
        if math.hypot(*m['friction_inferred_upper_xy_N'])>p['load_path_N']:errors.append('ZERO_FRICTION_PATH')
        if friction is not None and friction[3]>p['load_path_N']:errors.append('ZERO_FRICTION_RESULT')
    if drive==0 and (bolt[3]>p['zero_shear_N'] or math.hypot(*m['friction_inferred_upper_xy_N'])>p['zero_shear_N']):errors.append('PRELOAD_TRANSVERSE_BIAS')
    if abs(drive)>=p['large_drive_m']:
        if m['corner_signed_slip_range_m'][0]<p['minimum_slip_fraction']*abs(drive):errors.append('RELATIVE_SLIP_NOT_DEMONSTRATED')
        if friction is not None and friction[0]*drive>=0:errors.append('FRICTION_DIRECTION')
    if evidence['mesh']['worst_jacobian']>p['jacobian_max']:errors.append('MESH_JACOBIAN')
    if m['solid_stress_Pa']>p['solid_stress_limit_Pa'] or m['bolt_section_vm_upper_Pa']>p['bolt_stress_limit_Pa']:errors.append('STRESS_LIMIT')
    return {'numerical_status':'failed' if errors else ('unverified' if pending else 'passed'),
            'mechanical_status':'unverified','engineering_accepted':False,
            'errors':errors,'pending':pending+['PROBE_ONLY_NOT_FORMAL_ACCEPTANCE'], 'metrics':m}

def convergence(rows,policy=None):
    p=POLICY if policy is None else policy
    if len(rows)<3 or any(r['audit']['numerical_status']!='passed' for r in rows):return ['THREE_VALID_LEVELS_REQUIRED']
    # Compare the three finest levels; extra coarser levels are allowed for a
    # longer refinement series but never weaken the 2% criterion.
    rows=rows[-3:]
    if not rows[0]['mesh_mm']>rows[1]['mesh_mm']>rows[2]['mesh_mm']>0:return ['MESH_SEQUENCE_INVALID']
    a,b=[r['audit']['metrics'] for r in rows[-2:]];errors=[]
    for key,x,y,absolute in [
        ('bolt_axial',a['bolt_force_N'][7],b['bolt_force_N'][7],p['convergence_force_abs_N']),
        ('drive_reaction',a['boundary_reactions_N']['top'][0],b['boundary_reactions_N']['top'][0],p['convergence_force_abs_N']),
        ('friction',a['friction_inferred_upper_xy_N'][0],b['friction_inferred_upper_xy_N'][0],p['convergence_force_abs_N']),
        ('solid_peak_stress',a['solid_stress_Pa'],b['solid_stress_Pa'],1000.),
        ('corner_slip',a['corner_signed_slip_range_m'][0],b['corner_signed_slip_range_m'][0],p['penetration_m'])]:
        if abs(x-y)>max(absolute,p['convergence_relative']*max(abs(x),abs(y))):errors.append('NOT_CONVERGED_'+key.upper())
    return errors
