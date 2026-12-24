"""Real ICWPressure and ICWForce torque API; no equivalent-force substitution."""
import math
from bridge.sw_session import cast
from mechanics import load_cases
from . import runtime as sim
from .static_benchmark import checked_code

def torque_axis(model,target):
    axis='xyz'.index(target['axis']);found=[]
    for body in cast(model,'IPartDoc').GetBodies2(0,False) or ():
        for raw in cast(body,'IBody2').GetFaces() or ():
            face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
            if not surface.IsCylinder():continue
            p=list(surface.CylinderParams)
            if len(p)!=7 or abs(abs(p[axis+3])-1)>1e-8 or abs(p[6]-target['radii_m'][1])>1e-8 or any(abs(p[i]-target['center_m'][i])>1e-8 for i in range(3) if i!=axis):continue
            found.append((face,{'point_m':p[:3],'axis':p[3:6],'radius_m':p[6]}))
    if len(found)!=1:raise RuntimeError('扭矩外圆柱参考必须唯一，实际'+str(len(found)))
    return found[0]

def apply(manager,model,loaded,entities,case,target):
    load=case['load'];expected=load_cases.wrench(case,target)
    if load['type']=='pressure':
        obj,_=sim.object_and_error(manager.AddPressure(0,entities(loaded),None,0));pressure=sim.cast(obj,'ICWPressure')
        pressure.PressureBeginEdit();pressure.Unit=0;pressure.Value=load['pressure_Pa'];pressure.ReverseDirection2=False;pressure.IncludeNonUniformDistribution2=False
        checked_code(pressure.PressureEndEdit(),'端面压力提交')
        data={'load_api':'ICWPressure','load_readback':{'type':'pressure','pressure_Pa':float(pressure.Value),'distribution':'uniform_normal_inward'},'pressure_type':pressure.PressureType,'reverse_direction':pressure.ReverseDirection2,'nonuniform':pressure.IncludeNonUniformDistribution2,'force_unit':pressure.Unit}
    elif load['distribution']=='remote_distributed_torsion':
        _,proof=torque_axis(model,target);center=target['center_m']
        obj,_=sim.object_and_error(manager.AddRemoteLoad(0,entities(loaded),2,*center,0));remote=sim.cast(obj,'ICWRemoteLoad')
        remote.RemoteLoadBeginEdit();remote.ConnectionType=1;remote.WeightingFactor=0;remote.ForceUnit=0;remote.MomentUnit=0;remote.SetReferenceCoordinateSystem2(True,None)
        remote.SetForceOrTranslationValues2(False,False,0.,False,0.,False,0.);t=load['torque_Nm'];remote.SetMomentOrRotationValues2(True,t[0]!=0,t[0],t[1]!=0,t[1],t[2]!=0,t[2]);checked_code(remote.RemoteLoadEndEdit(),'分布远程纯力矩提交')
        force_values=list(remote.GetForceOrTranslationValues2(False,False,0.,False,0.,False,0.));moment_values=list(remote.GetMomentOrRotationValues2(False,False,0.,False,0.,False,0.));moment,_=load_cases.remote_components(moment_values)
        data={'load_api':'ICWRemoteLoad','load_readback':{'type':'torque','torque_Nm':moment,'distribution':'remote_distributed_torsion'},'force_unit':remote.ForceOrTranslationUnit,'moment_unit':remote.MomentOrRotationUnit,'location_unit':remote.LocationUnit,'remote_location_m':list(remote.GetLocationValues(0.,0.,0.)),'remote_type':remote.LoadType,'distributed_coupling':remote.AllowDistributedCoupling2,'remote_force_components':force_values,'remote_moment_components':moment_values,'torque_axis_proof':proof,'weighting_factor_requested':0,'global_coordinates_requested':True}
    else:
        reference,proof=torque_axis(model,target);axis='xyz'.index(target['axis']);scalar=load['torque_Nm'][axis]/proof['axis'][axis]
        obj,_=sim.object_and_error(manager.AddForce(2,entities(loaded),reference,0));force=sim.cast(obj,'ICWForce')
        force.ForceBeginEdit();force.ForceType=2;force.Unit=0;force.SetReferenceGeometry(reference);force.NormalForceOrTorqueValue=scalar;force.IncludeNonUniformDistribution2=False
        checked_code(force.ForceEndEdit(),'圆截面扭矩提交')
        readback=[float(force.NormalForceOrTorqueValue)*v for v in proof['axis']]
        data={'load_api':'ICWForceTorque','load_readback':{'type':'torque','torque_Nm':readback,'distribution':'circular_torsion'},'force_type':force.ForceType,'nonuniform':force.IncludeNonUniformDistribution2,'force_unit':force.Unit,'torque_axis_proof':proof}
    data.update(**expected)
    if data['force_unit']!=0 or not load_cases.readback_matches(data,case,target):raise RuntimeError('表面载荷类型/数值/方向/单位/分布回读不符: '+repr(data))
    return data
