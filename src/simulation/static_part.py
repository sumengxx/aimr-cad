"""M2 adapter: resolve unique analytic end faces, then run every static case."""
import math,shutil
from pathlib import Path
from bridge.sw_session import cast
from core import api_functions as api,workflow_runner as w
from mechanics import requirements as r,single_part as joint,face_targets as targets_contract,load_cases
from . import runtime as sim
from .static_benchmark import material,checked_code,array_result

def resolve_end(model,target):
    found=[];axis='xyz'.index(target['axis'])
    for body in cast(model,'IPartDoc').GetBodies2(0,False) or ():
        for raw in cast(body,'IBody2').GetFaces() or ():
            face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
            if not surface.IsPlane() or math.dist(list(face.Normal),target['normal'])>1e-8:continue
            box=list(face.GetBox())
            if any(abs(box[i]-target['coordinate_m'])>1e-8 for i in (axis,axis+3)) or abs(face.GetArea()-target['area_m2'])>1e-10:continue
            if targets_contract.kind(target)=='rectangle':
                points=[]
                for raw_edge in face.GetEdges() or ():
                    edge=cast(raw_edge,'IEdge');curve=cast(edge.GetCurve(),'ICurve')
                    if not curve.IsLine():break
                    a,b=edge.GetStartVertex(),edge.GetEndVertex()
                    if a is None or b is None:break
                    points.append([list(cast(v,'IVertex').GetPoint()) for v in (a,b)])
                else:
                    proof=targets_contract.rectangle_proof(list(face.Normal),points,float(face.GetArea()))
                    if targets_contract.proof_matches(proof,target):found.append((face,proof))
                continue
            circles=[]
            for edge in face.GetEdges() or ():
                curve=cast(cast(edge,'IEdge').GetCurve(),'ICurve')
                if not curve.IsCircle():break
                p=list(curve.CircleParams)
                if math.dist(p[:3],target['center_m'])>1e-8 or abs(abs(p[3+axis])-1)>1e-8:break
                circles.append(float(p[6]))
            else:
                if len(circles)==2 and max(abs(a-b) for a,b in zip(sorted(circles),target['radii_m']))<1e-8:
                    found.append((face,{'normal':list(face.Normal),'center_m':list(target['center_m']),'area_m2':float(face.GetArea()),'radii_m':sorted(circles)}))
    if len(found)!=1:raise RuntimeError(f'解析端面必须唯一匹配，实际{len(found)}个')
    return found[0]

def loads(study,model,case,targets):
    import pythoncom
    from win32com.client import VARIANT
    fixed,fixed_proof=resolve_end(model,targets[case['fixed_target']]);loaded,load_proof=resolve_end(model,targets[case['load_target']])
    faces=lambda f:VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_VARIANT,[f])
    manager=sim.cast(study.LoadsAndRestraintsManager,'ICWLoadsAndRestraintsManager')
    obj,_=sim.object_and_error(manager.AddRestraint(0,faces(fixed),None,0));restraint=sim.cast(obj,'ICWRestraint')
    if 'load' in case:
        from .surface_loads import apply
        data=apply(manager,model,loaded,faces,case,targets[case['load_target']])
        if restraint.RestraintType!=0:raise RuntimeError('固定约束回读不符')
        data.update(fixed_type=restraint.RestraintType,fixed_target=case['fixed_target'],load_target=case['load_target'],fixed_proof=fixed_proof,load_proof=load_proof,targets_verified=True)
        return fixed,data
    obj,_=sim.object_and_error(manager.AddForce(1,faces(loaded),None,0));force=sim.cast(obj,'ICWForce')
    force.ForceBeginEdit();force.Unit=0;normal=targets[case['load_target']]['normal']
    inward=-sum(a*b for a,b in zip(normal,case['force_N']))
    normal_mode=inward>0 and math.dist([-inward*v for v in normal],case['force_N'])<1e-10
    if normal_mode:force.NormalForceOrTorqueValue=inward
    else:
        plane=cast(cast(model,'IPartDoc').FeatureByName(api.select_plane(model,'front')),'IFeature');model.ClearSelection2(True)
        force.ForceType=0;force.SetReferenceGeometry(plane);force.SetForceComponentValues2(*[v!=0 for v in case['force_N']],*case['force_N'])
    checked_code(force.ForceEndEdit(),'载荷提交')
    if normal_mode:vector=[-float(force.NormalForceOrTorqueValue)*v for v in normal]
    else:
        values=force.GetForceComponentValues2(False,False,False,0.,0.,0.)
        if not isinstance(values,tuple) or len(values)!=6:raise RuntimeError('分量回读不可验证')
        vector=[float(values[i+3]) if values[i] else 0. for i in range(3)]
    if math.dist(vector,case['force_N'])>1e-8 or force.Unit!=0 or restraint.RestraintType!=0:raise RuntimeError('载荷/约束回读不符')
    return fixed,{'force_N':vector,'fixed_type':restraint.RestraintType,'force_unit':force.Unit,'fixed_target':case['fixed_target'],'load_target':case['load_target'],'fixed_proof':fixed_proof,'load_proof':load_proof,'targets_verified':True}

def solve(session,inputs,geometry,directory):
    if inputs['mechanical']['schema_version']==2:
        from .static_surface import solve as solve_surface
        return solve_surface(session,inputs,geometry,directory)
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=False);spec=inputs['mechanical'];config=inputs['config']
    if r.validate(spec)['requirements_status']!='complete' or geometry['geometry_status']!='passed':raise RuntimeError('需求或几何门禁未通过，不启动求解')
    data={'schema_version':1,'backend':'solidworks_simulation','kind':'finite_element','input_sha256':r.input_hash(spec,geometry['model_binding']),'joint_input_fingerprint':inputs['fingerprint'],'cases':[],'mechanical_status':'not_run'};connection={}
    analysis=directory/'analysis_model.sldprt';shutil.copy2(geometry['native'],analysis)
    try:
        model=cast(session.app.OpenDoc6(str(analysis),1,1,'',0,0),'IModelDoc2')
        if model is None:raise RuntimeError('分析副本打开失败')
        session.model=model;session.app.ActivateDoc2(model.GetTitle(),False,0)
        _,cosmos,connection=sim.connect(session.app);data['connection']=connection
        if cosmos is None:raise RuntimeError('完整Simulation插件不可用')
        manager=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager')
        for case in spec['cases']:
            wrench=load_cases.wrench(case,config['targets'][case['load_target']]);applied_force=wrench['force_N']
            row={'case_id':case['id'],'solver_status':'running','solver_error':None,'setup_verified':False,'meshes':[],'setup_readback':[],'artifacts':[]};data['cases'].append(row)
            for index,size in enumerate(config['mesh_sizes_mm']):
                folder=directory/case['id']/f'mesh_{index+1}';folder.mkdir(parents=True)
                obj,_=sim.object_and_error(manager.CreateNewStudy3(f'M2_{case["id"]}_{index+1}',0,0,0));study=sim.cast(obj,'ICWStudy')
                props=material(study,spec['material']);fixed,setup=loads(study,model,case,config['targets']);setup['material']=props
                options=sim.cast(study.StaticStudyOptions,'ICWStaticStudyOptions');options.SolverType=7;options.UseSoftSpring2=False;options.UseInertialRelief2=False;options.LargeDisplacement2=False;options.ResultFolder=str(folder)
                mesh=sim.cast(study.Mesh,'ICWMesh');mesh.Quality=1;mesh.JacobianPoints=16
                setup.update(analysis_type=study.AnalysisType,mesh_type=study.MeshType,material_units=0,material_model=0,options={'solver_type':options.SolverType,'soft_spring':options.UseSoftSpring2,'inertial_relief':options.UseInertialRelief2,'large_displacement':options.LargeDisplacement2,'mesh_quality':mesh.Quality})
                if setup['analysis_type']!=0 or setup['mesh_type']!=0 or setup['options']!={'solver_type':7,'soft_spring':False,'inertial_relief':False,'large_displacement':False,'mesh_quality':1}:raise RuntimeError('研究类型/求解选项回读不符')
                row['setup_readback'].append(setup)
                print(case['id'],'mesh',size,'mm',flush=True);checked_code(study.CreateMesh(0,size,size/20),'生成网格')
                counts={'nodes':int(mesh.NodeCount),'elements':int(mesh.ElementCount)}
                if min(counts.values())<=0:raise RuntimeError('空网格')
                support=mesh.GetNodeDataFromEntity(fixed,0)
                if not isinstance(support,tuple) or len(support)!=2 or type(support[1]) is not int or support[1]<=0 or len(support[0])!=support[1]*4:raise RuntimeError('固定节点坐标布局不明')
                print(case['id'],'solve',counts,flush=True);row['solver_error']=study.RunAnalysis();checked_code(row['solver_error'],'真实静力求解')
                results=sim.cast(study.Results,'ICWResults');stress=array_result(results.GetMinMaxStress(9,0,1,None,0,0),'应力');disp=array_result(results.GetMinMaxDisplacement(3,1,None,2,0),'位移');reactions=array_result(results.GetReactionForcesAndMoments(1,None,0,0),'反力')
                if len(stress)!=4 or len(disp)!=4 or len(reactions)%9:raise RuntimeError('结果布局不明')
                raw={'stress':stress,'displacement':disp,'reaction_by_node':reactions,'reaction_stride':9,'stress_unit':'Pa','displacement_unit':'m','reaction_force_unit':'N','support_nodes_m':list(support[0]),'coordinate_unit':'m','reaction_moment_unit':'Nm'}
                moment,outside=joint.reaction_moment(raw,applied_force,zero_force_abs_N=spec['policy'].get('zero_force_balance_abs_N'));w.atomic(folder/'raw_results.json',raw)
                reaction=[math.fsum(reactions[j+i] for j in range(0,len(reactions),9)) for i in (1,2,3)]
                level={'size_m':size/1000,'mesh_error':0,'solver_error':row['solver_error'],**counts,'worst_jacobian':float(mesh.GetWorstJacobianRatio()),'max_von_mises_Pa':stress[3],'max_displacement_m':disp[3],'reaction_force_N':reaction,'reaction_moment_Nm':moment,'free_node_reaction_l1_N':outside,'raw_results_path':str(folder/'raw_results.json')}
                row['meshes'].append(level);w.atomic(directory/'partial.json',data)
                if not session.save_as(analysis):raise RuntimeError('研究原生件保存失败')
                print(case['id'],'results',level,flush=True)
            row.update(solver_status='success',solver_error=0,setup_verified=True)
        # A shared native file is hashed only after every case has been saved.
        for row in data['cases']:
            paths=[analysis]+[p for p in (directory/row['case_id']).rglob('*') if p.is_file() and (p.suffix.lower()=='.cwr' or p.name=='raw_results.json')]
            row['artifacts']=[{'path':str(p),'sha256':w.sha(p)} for p in sorted(paths)]
        data['assessment']=joint.assess(inputs,geometry,data);data['mechanical_status']=data['assessment']['mechanical_status']
    except Exception as exc:
        import traceback
        data.update(error=str(exc),traceback=traceback.format_exc(),mechanical_status='unverified')
    finally:
        session.close_current()
        if connection.get('loaded_by_us'):
            try:data['unload_status']=session.app.UnloadAddIn(connection['dll'])
            except Exception as exc:data['unload_error']=str(exc)
        data['member_bindings']=sim.BINDINGS;w.atomic(directory/'evidence.json',data)
    return data
