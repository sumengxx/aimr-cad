"""M2-C: one persisted study per file, empty-document Simulation isolation."""
import gc,math,shutil,traceback
from pathlib import Path
from bridge.sw_session import cast
from core import workflow_runner as w
from mechanics import single_part as joint,requirements as r,load_cases
from . import runtime as sim
from .static_benchmark import material,checked_code,array_result

def reset_when_empty(session):
    if session.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN: 仿真会话隔离要求无其他打开文档')
    dll=str(sim.SIM_DIR/'cosworks.dll');unloaded=session.app.UnloadAddIn(dll)
    if type(unloaded) is not int or unloaded!=0:raise RuntimeError('仿真插件隔离卸载失败: '+repr(unloaded))
    loaded=session.app.LoadAddIn(dll)
    if type(loaded) is not int or loaded not in (0,2):
        restored=session.app.LoadAddIn(dll)
        raise RuntimeError('仿真隔离重载失败；恢复加载返回: '+repr(restored))
    return {'policy':'reload_when_no_documents','unload_status':unloaded,'load_status':loaded}

def solve(session,inputs,geometry,directory):
    from .static_part import loads
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=False);spec=inputs['mechanical'];config=inputs['config']
    if r.validate(spec)['requirements_status']!='complete' or geometry['geometry_status']!='passed' or config.get('simulation_session_policy')!='reload_when_no_documents':raise RuntimeError('表面载荷需求、几何或隔离策略未通过')
    data={'schema_version':1,'backend':'solidworks_simulation','kind':'finite_element','input_sha256':r.input_hash(spec,geometry['model_binding']),'joint_input_fingerprint':inputs['fingerprint'],'cases':[],'mechanical_status':'not_run','session_isolation':[]};owned_plugin=False
    try:
        if session.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN: 不自动关闭其他文档')
        initial_callback,initial_cosmos,initial=sim.connect(session.app,allow_load=False)
        if not initial.get('callback_available'):
            initial_callback,initial_cosmos,initial=sim.connect(session.app);owned_plugin=initial.get('loaded_by_us',False)
        data['initial_connection']=initial
        initial_callback=initial_cosmos=None;gc.collect()
        for case in spec['cases']:
            wr=load_cases.wrench(case,config['targets'][case['load_target']]);force=wr['force_N'];row={'case_id':case['id'],'solver_status':'running','solver_error':None,'setup_verified':False,'meshes':[],'setup_readback':[],'artifacts':[]};data['cases'].append(row)
            for index,size in enumerate(config['mesh_sizes_mm']):
                session.close_current();isolation=reset_when_empty(session);data['session_isolation'].append({'case':case['id'],'mesh':index+1,**isolation})
                folder=directory/case['id']/f'mesh_{index+1}';folder.mkdir(parents=True);native=folder/'analysis_model.sldprt';shutil.copy2(geometry['native'],native)
                model=cast(session.app.OpenDoc6(str(native),1,1,'',0,0),'IModelDoc2')
                if model is None:raise RuntimeError('独立研究副本打开失败')
                session.model=model;session.app.ActivateDoc2(model.GetTitle(),False,0);callback,cosmos,connection=sim.connect(session.app,allow_load=False)
                if cosmos is None:raise RuntimeError('隔离后的仿真接口不可用')
                manager=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager');obj,_=sim.object_and_error(manager.CreateNewStudy3(f'M2_{case["id"]}_{index+1}',0,0,0));study=sim.cast(obj,'ICWStudy')
                props=material(study,spec['material']);fixed,setup=loads(study,model,case,config['targets']);setup['material']=props
                options=sim.cast(study.StaticStudyOptions,'ICWStaticStudyOptions');options.SolverType=7;options.UseSoftSpring2=False;options.UseInertialRelief2=False;options.LargeDisplacement2=False;options.ResultFolder=str(folder)
                mesh=sim.cast(study.Mesh,'ICWMesh');mesh.Quality=1;mesh.JacobianPoints=16
                setup.update(analysis_type=study.AnalysisType,mesh_type=study.MeshType,material_units=0,material_model=0,options={'solver_type':options.SolverType,'soft_spring':options.UseSoftSpring2,'inertial_relief':options.UseInertialRelief2,'large_displacement':options.LargeDisplacement2,'mesh_quality':mesh.Quality})
                if setup['analysis_type']!=0 or setup['mesh_type']!=0 or setup['options']!={'solver_type':7,'soft_spring':False,'inertial_relief':False,'large_displacement':False,'mesh_quality':1}:raise RuntimeError('研究/求解器选项回读不符')
                row['setup_readback'].append(setup);print(case['id'],'isolated mesh',size,'mm',flush=True);checked_code(study.CreateMesh(0,size,size/20),'生成网格');counts={'nodes':int(mesh.NodeCount),'elements':int(mesh.ElementCount)}
                if min(counts.values())<=0:raise RuntimeError('空网格')
                support=mesh.GetNodeDataFromEntity(fixed,0)
                if not isinstance(support,tuple) or len(support)!=2 or type(support[1]) is not int or support[1]<=0 or len(support[0])!=support[1]*4:raise RuntimeError('固定节点数据布局无效')
                row['solver_error']=study.RunAnalysis();checked_code(row['solver_error'],'真实隔离静力求解');results=sim.cast(study.Results,'ICWResults');stress=array_result(results.GetMinMaxStress(9,0,1,None,0,0),'应力');disp=array_result(results.GetMinMaxDisplacement(3,1,None,2,0),'位移');reactions=array_result(results.GetReactionForcesAndMoments(1,None,0,0),'反力')
                if len(stress)!=4 or len(disp)!=4 or len(reactions)%9:raise RuntimeError('结果布局无效')
                raw={'stress':stress,'displacement':disp,'reaction_by_node':reactions,'reaction_stride':9,'stress_unit':'Pa','displacement_unit':'m','reaction_force_unit':'N','support_nodes_m':list(support[0]),'coordinate_unit':'m','reaction_moment_unit':'Nm'};moment,outside=joint.reaction_moment(raw,force,zero_force_abs_N=spec['policy']['zero_force_balance_abs_N']);w.atomic(folder/'raw_results.json',raw)
                level={'size_m':size/1000,'mesh_error':0,'solver_error':row['solver_error'],**counts,'worst_jacobian':float(mesh.GetWorstJacobianRatio()),'max_von_mises_Pa':stress[3],'max_displacement_m':disp[3],'reaction_force_N':[math.fsum(reactions[j+i] for j in range(0,len(reactions),9)) for i in (1,2,3)],'reaction_moment_Nm':moment,'free_node_reaction_l1_N':outside,'raw_results_path':str(folder/'raw_results.json'),'analysis_native':str(native)};row['meshes'].append(level)
                if not session.save_as(native):raise RuntimeError('独立研究原生件保存失败')
                session.close_current();paths=[native,folder/'raw_results.json']+list(folder.glob('*.CWR'))+list(folder.glob('*.cwr'));paths=sorted(set(paths));row['artifacts'].extend({'path':str(p),'sha256':w.sha(p)} for p in paths)
                callback=cosmos=manager=obj=study=mesh=results=fixed=model=None;gc.collect()
                w.atomic(directory/'partial.json',data);print(case['id'],'results',level,flush=True)
            row.update(solver_status='success',solver_error=0,setup_verified=True)
        data['assessment']=joint.assess(inputs,geometry,data);data['mechanical_status']=data['assessment']['mechanical_status']
    except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc(),mechanical_status='unverified')
    finally:
        session.close_current()
        if owned_plugin:
            try:data['restore_unloaded_plugin']=session.app.UnloadAddIn(str(sim.SIM_DIR/'cosworks.dll'))
            except Exception as exc:data['plugin_restore_error']=str(exc)
        data['member_bindings']=sim.BINDINGS;w.atomic(directory/'evidence.json',data)
    return data
