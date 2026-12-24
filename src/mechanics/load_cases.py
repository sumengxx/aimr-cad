"""Versioned surface loads and independent resultants in global SI coordinates."""
import math
from . import requirements as r,face_targets as faces

def validate(load):
    if not isinstance(load,dict):raise ValueError('载荷必须为明确对象')
    kind=load.get('type')
    if kind=='pressure':
        r.keys(load,('type','pressure_Pa','distribution'),('type','pressure_Pa','distribution'),'pressure')
        r.positive(load['pressure_Pa'],'压力Pa')
        if load['distribution']!='uniform_normal_inward':raise ValueError('当前只支持明确的均匀内向端面压力')
    elif kind=='torque':
        r.keys(load,('type','torque_Nm','distribution'),('type','torque_Nm','distribution'),'torque')
        if not r.vector(load['torque_Nm']) or math.hypot(*load['torque_Nm'])<=0 or load['distribution'] not in ('circular_torsion','remote_distributed_torsion'):raise ValueError('扭矩必须为明确的非零SI向量与圆截面分布')
    else:raise ValueError('未知v2载荷类型')

def wrench(case,target):
    if 'force_N' in case:return {'force_N':case['force_N'],'torque_Nm':[0.,0.,0.]}
    load=case['load'];validate(load);faces.validate(target)
    if load['type']=='pressure':force=[-load['pressure_Pa']*target['area_m2']*v for v in target['normal']];torque=[0.,0.,0.]
    else:
        axis='xyz'.index(target['axis']);torque=load['torque_Nm'];force=[0.,0.,0.]
        if faces.kind(target)!='annulus' or any(torque[i]!=0 for i in range(3) if i!=axis):raise ValueError('当前扭矩必须沿环面轴线')
    if not r.vector(force) or not r.vector(torque):raise ValueError('载荷合力/力矩非有限')
    return {'force_N':force,'torque_Nm':torque}

def readback_matches(setup,case,target):
    actual=setup.get('load_readback');load=case['load']
    try:validate(actual)
    except (ValueError,TypeError):return False
    if actual['type']!=load['type'] or actual['distribution']!=load['distribution']:return False
    if load['type']=='pressure':
        if abs(actual['pressure_Pa']-load['pressure_Pa'])>max(load['pressure_Pa']*1e-10,1e-8):return False
    elif math.dist(actual['torque_Nm'],load['torque_Nm'])>1e-8:return False
    expected=wrench(case,target)
    if not r.vector(setup.get('torque_Nm')) or math.dist(expected['torque_Nm'],setup['torque_Nm'])>1e-8:return False
    if case['load']['type']=='pressure':
        return setup.get('load_api')=='ICWPressure' and type(setup.get('pressure_type')) is int and setup['pressure_type']==0 and setup.get('reverse_direction') is False and setup.get('nonuniform') is False
    proof=setup.get('torque_axis_proof',{});axis='xyz'.index(target['axis'])
    axis_ok=(isinstance(proof,dict) and r.vector(proof.get('axis')) and abs(abs(proof['axis'][axis])-1)<1e-8
            and r.vector(proof.get('point_m')) and all(abs(proof['point_m'][i]-target['center_m'][i])<1e-8 for i in range(3) if i!=axis)
            and r.number(proof.get('radius_m')) and abs(proof['radius_m']-target['radii_m'][1])<1e-8)
    if not axis_ok:return False
    if load['distribution']=='circular_torsion':return setup.get('load_api')=='ICWForceTorque' and type(setup.get('force_type')) is int and setup['force_type']==2 and setup.get('nonuniform') is False
    if setup.get('load_api')!='ICWRemoteLoad' or setup.get('distributed_coupling') is not True or any(type(setup.get(k)) is not int or setup[k]!=v for k,v in (('remote_type',0),('moment_unit',0),('location_unit',2))) or not r.vector(setup.get('remote_location_m')) or math.dist(setup['remote_location_m'],target['center_m'])>1e-8:return False
    try:
        force,force_enabled=remote_components(setup['remote_force_components']);moment,moment_enabled=remote_components(setup['remote_moment_components'])
        return not force_enabled and moment_enabled and math.hypot(*force)==0 and math.dist(moment,load['torque_Nm'])<1e-8
    except (ValueError,KeyError,TypeError):return False

def remote_components(values):
    if not isinstance(values,(tuple,list)) or len(values)!=7 or any(type(values[i]) is not bool for i in (0,1,3,5)) or any(not r.number(values[i]) for i in (2,4,6)):raise ValueError('远程载荷分量布局不可验证')
    if any(not values[i] and values[i+1]!=0 for i in (1,3,5)):raise ValueError('禁用分量非零')
    return [values[i+1] if values[0] and values[i] else 0. for i in (1,3,5)],values[0]
