"""Real, bounded single-solid linear-static calibration studies in Simulation."""
import math,shutil
from pathlib import Path
from bridge.sw_session import SWSession,cast
from core import api_functions as api,workflow_runner as w,brep_compare
from mechanics import requirements,benchmarks
from . import runtime as sim

def checked_code(code,label):
    if type(code) is not int or code!=0:raise RuntimeError(f'{label} 失败: {code!r}')

def array_result(raw,label):
    data,error=sim.object_and_error(raw)
    if not isinstance(data,(tuple,list)) or not data or not all(type(v) in (int,float) and math.isfinite(v) for v in data):raise RuntimeError(label+' 结果不可读')
    return [float(v) for v in data]

def end_face(model,z,normal):
    found=[]
    for b in cast(model,'IPartDoc').GetBodies2(0,False) or ():
        for raw in cast(b,'IBody2').GetFaces() or ():
            f=cast(raw,'IFace2');surface=cast(f.GetSurface(),'ISurface');box=list(f.GetBox())
            if surface.IsPlane() and max(abs(box[i]-z) for i in (2,5))<1e-8 and abs(f.Normal[2]-normal)<1e-8:found.append(f)
    if len(found)!=1 or abs(found[0].GetArea()-.0001)>1e-10:raise RuntimeError('基准端面身份或面积不符')
    return found[0]

def material(study,spec):
    manager=sim.cast(study.SolidManager,'ICWSolidManager')
    if manager.ComponentCount!=1:raise RuntimeError('基准要求一个组件')
    raw,_=sim.object_and_error(manager.GetComponentAt(0,0));component=sim.cast(raw,'ICWSolidComponent')
    if component.SolidBodyCount!=1:raise RuntimeError('基准要求单实体')
    raw,_=sim.object_and_error(component.GetSolidBodyAt(0,0));body=sim.cast(raw,'ICWSolidBody');mat=sim.cast(body.GetDefaultMaterial(),'ICWMaterial')
    mat.MaterialName=spec['id'];mat.MaterialUnits=0;mat.ModelType=0
    values={'EX':spec['E_Pa'],'NUXY':spec['nu'],'DENS':spec['density_kg_m3'],'SIGYLD':spec['yield_Pa']}
    for name,value in values.items():mat.SetPropertyByName2(name,value,False)
    checked_code(body.SetSolidBodyMaterial(mat),'材料应用')
    actual=sim.cast(body.GetSolidBodyMaterial(),'ICWMaterial');readback={}
    if actual.MaterialUnits!=0 or actual.ModelType!=0:raise RuntimeError('材料单位或模型回读不符')
    for name,value in values.items():
        raw=actual.GetPropertyByName2(0,name,False)
        if not isinstance(raw,tuple) or len(raw)!=2 or raw[1] is not False:raise RuntimeError('材料回读格式/温度依赖状态无效')
        measured=float(raw[0]);readback[name]=measured
        if abs(measured-value)>max(abs(value)*1e-8,1e-12):raise RuntimeError('材料属性未按输入应用: '+name)
    return readback

def apply_loads(study,model,case):
    import pythoncom
    from win32com.client import VARIANT
    fixed=end_face(model,0.,-1.);loaded=end_face(model,.1,1.)
    faces=lambda face:VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_VARIANT,[face])
    manager=sim.cast(study.LoadsAndRestraintsManager,'ICWLoadsAndRestraintsManager')
    raw,_=sim.object_and_error(manager.AddRestraint(0,faces(fixed),None,0));restraint=sim.cast(raw,'ICWRestraint')
    raw,_=sim.object_and_error(manager.AddForce(1,faces(loaded),None,0));force=sim.cast(raw,'ICWForce')
    force.ForceBeginEdit();force.Unit=0
    normal=case['force_N'][:2]==[0,0] and case['force_N'][2]<0
    if normal:force.NormalForceOrTorqueValue=-case['force_N'][2]
    else:
        plane=cast(cast(model,'IPartDoc').FeatureByName(api.select_plane(model,'front')),'IFeature')
        model.ClearSelection2(True)
        force.ForceType=0;force.SetReferenceGeometry(plane)
        force.SetForceComponentValues2(*[v!=0 for v in case['force_N']],*case['force_N'])
    checked_code(force.ForceEndEdit(),'力编辑')
    if normal:vector=[0.,0.,-float(force.NormalForceOrTorqueValue)]
    else:
        components=force.GetForceComponentValues2(False,False,False,0.,0.,0.)
        if not isinstance(components,tuple) or len(components)!=6:raise RuntimeError('力分量回读无效')
        vector=[float(components[i+3]) if components[i] else 0. for i in range(3)]
    if math.dist(vector,case['force_N'])>1e-8 or force.Unit!=0 or restraint.RestraintType!=0:raise RuntimeError('载荷/约束回读不符')
    return {'material':None,'force_N':vector,'force_type':force.ForceType,'normal_force_value':force.NormalForceOrTorqueValue if normal else None,'fixed_type':restraint.RestraintType,'force_unit':force.Unit,'fixed_target':'z_min','load_target':'z_max','entity_area_m2':loaded.GetArea(),'targets_verified':True}

def run(kind,directory,*,mesh_sizes_mm=(5.,3.5,2.5),control='nominal'):
    directory=Path(directory).resolve();directory.mkdir(parents=True,exist_ok=False)
    spec=benchmarks.spec(kind,control);requirements.validate(spec);w.atomic(directory/'requirements.json',spec)
    provenance_files=[w.ROOT/p for p in ('src/simulation/runtime.py','src/simulation/static_benchmark.py','src/mechanics/requirements.py','src/mechanics/benchmarks.py','tools/run_m1_static_live.py')]
    provenance_files += [w.ROOT/p for p in ('src/core/api_functions.py','src/core/brep_compare.py','src/core/workflow_runner.py','src/bridge/sw_session.py')]
    data={'schema_version':1,'kind':'finite_element','backend':'solidworks_simulation','cases':[],'mechanical_status':'not_run','benchmark':kind,'control':control,'started_at':w.now(),'sources':{p.relative_to(w.ROOT).as_posix():w.sha(p) for p in provenance_files}};connection={};s=None;original=None
    for p in provenance_files:
        target=directory/'source'/p.relative_to(w.ROOT);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,target)
    with w.lock(w.ROOT/'output/.p6_cad.lock'):
        try:
            s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None
            model=s.new_part();api.extrude_profile_at(model,'front',{'type':'rect','x':-5,'y':-5,'w':10,'h':10},100)
            brep_compare._body(model);dims,_=api.read_part_box_m(model)
            if max(abs(a-b) for a,b in zip(dims,(.01,.01,.1)))>1e-6:raise RuntimeError('基准几何尺寸不符')
            native=directory/'input_model.sldprt'
            if not s.save_as(native):raise RuntimeError('输入原生件保存失败')
            model_binding=requirements.binding(native,'passed',build_id=directory.name);w.atomic(directory/'model_binding.json',model_binding)
            s.close_current();analysis=directory/'analysis_model.sldprt';shutil.copy2(native,analysis)
            model=cast(s.app.OpenDoc6(str(analysis),1,1,'',0,0),'IModelDoc2');s.model=model;s.app.ActivateDoc2(model.GetTitle(),False,0)
            callback,cosmos,connection=sim.connect(s.app);data['connection']=connection
            if cosmos is None:raise RuntimeError('Simulation不可用')
            connection['dll_sha256']=w.sha(connection['dll']);connection['typelib_sha256']=w.sha(sim.SIM_DIR/'cosworks.tlb')
            doc=sim.cast(cosmos.ActiveDoc,'ICWModelDoc');manager=sim.cast(doc.StudyManager,'ICWStudyManager')
            case=spec['cases'][0];levels=[];setups=[]
            row={'case_id':case['id'],'solver_status':'running','solver_error':None,'setup_verified':False,'meshes':levels,'artifacts':[]};data['cases']=[row];data['input_sha256']=requirements.input_hash(spec,model_binding)
            for index,size in enumerate(mesh_sizes_mm):
                folder=directory/('mesh_'+str(index+1));folder.mkdir()
                raw,_=sim.object_and_error(manager.CreateNewStudy3('M1_'+kind+'_'+str(index+1),0,0,0));study=sim.cast(raw,'ICWStudy')
                props=material(study,spec['material']);setup=apply_loads(study,model,case);setup['material']=props;setups.append(setup)
                options=sim.cast(study.StaticStudyOptions,'ICWStaticStudyOptions');options.SolverType=7;options.UseSoftSpring2=False;options.UseInertialRelief2=False;options.LargeDisplacement2=False;options.ResultFolder=str(folder)
                mesh=sim.cast(study.Mesh,'ICWMesh');mesh.Quality=1;mesh.JacobianPoints=16
                setup.update(analysis_type=study.AnalysisType,mesh_type=study.MeshType,material_units=0,material_model=0,options={'solver_type':options.SolverType,'soft_spring':options.UseSoftSpring2,'inertial_relief':options.UseInertialRelief2,'large_displacement':options.LargeDisplacement2,'mesh_quality':mesh.Quality,'jacobian_points':mesh.JacobianPoints})
                row['setup_readback']=setups
                if setup['analysis_type']!=0 or setup['mesh_type']!=0 or setup['options']!={'solver_type':7,'soft_spring':False,'inertial_relief':False,'large_displacement':False,'mesh_quality':1,'jacobian_points':16}:raise RuntimeError('实际分析类型或求解设置回读不符: '+repr(setup['options']))
                print(kind,'mesh',size,'mm',flush=True);checked_code(study.CreateMesh(0,size,size/20),'网格生成')
                count={'nodes':int(mesh.NodeCount),'elements':int(mesh.ElementCount)}
                if min(count.values())<=0:raise RuntimeError('网格为空')
                jacobian=float(mesh.GetWorstJacobianRatio())
                print(kind,'solve',count,flush=True);code=study.RunAnalysis();checked_code(code,'实际求解')
                results=sim.cast(study.Results,'ICWResults')
                stress=array_result(results.GetMinMaxStress(9,0,1,None,0,0),'应力')
                displacement=array_result(results.GetMinMaxDisplacement(3,1,None,2,0),'位移')
                reactions=array_result(results.GetReactionForcesAndMoments(1,None,0,0),'反力')
                if len(stress)!=4 or len(displacement)!=4 or len(reactions)%9:raise RuntimeError('未知结果数组布局')
                reaction=[sum(reactions[j+i] for j in range(0,len(reactions),9)) for i in (1,2,3)]
                w.atomic(folder/'raw_results.json',{'stress':stress,'displacement':displacement,'reaction_by_node':reactions,'reaction_stride':9,'stress_unit':'Pa','displacement_unit':'m','reaction_force_unit':'N'})
                levels.append({'size_m':size/1000,'mesh_error':0,'solver_error':code,**count,'worst_jacobian':jacobian,'max_von_mises_Pa':stress[3],'max_displacement_m':displacement[3],'reaction_force_N':reaction,'raw_results_path':str(folder/'raw_results.json')})
                row['setup_readback']=setups;w.atomic(directory/'evidence.partial.json',data)
                if not s.save_as(analysis):raise RuntimeError('含研究的原生件保存失败')
                print(kind,'results',levels[-1],flush=True)
            row.update(solver_status='success',solver_error=0,setup_verified=True)
            # Bind only finished files after all study and model writes.
            row['artifacts']=[{'path':str(p),'sha256':w.sha(p)} for p in sorted(directory.rglob('*')) if p.is_file() and (p.name=='analysis_model.sldprt' or p.name=='raw_results.json' or p.suffix.lower()=='.cwr')]
            data['assessment']=requirements.assess(spec,model_binding,data);data['mechanical_status']=data['assessment']['mechanical_status']
            reference=benchmarks.reference(kind,spec);last=levels[-1]
            checks={'displacement_relative_error':abs(last['max_displacement_m']-reference['displacement_m'])/reference['displacement_m']}
            if kind=='axial_bar':checks['stress_relative_error']=abs(last['max_von_mises_Pa']-reference['stress_Pa'])/reference['stress_Pa']
            checks['ok']=all(v<=.03 for k,v in checks.items() if k.endswith('_error'))
            data['analytical_reference']=reference;data['analytical_comparison']=checks
            if w.sha(native)!=model_binding['native_sha256']:raise RuntimeError('不可变输入模型被改写')
            data['benchmark_passed']=data['mechanical_status']=='passed' and checks['ok']
            expected='failed' if control=='overload' else 'passed'
            errors={e for c in data['assessment']['cases'] for e in c['errors']}
            data['validation_passed']=data['mechanical_status']==expected and checks['ok'] and (control!='overload' or errors=={'STRESS_LIMIT'})
        except Exception as exc:
            import traceback
            data.update(error=str(exc),traceback=traceback.format_exc(),benchmark_passed=False,validation_passed=False,mechanical_status='unverified')
        finally:
            if s:
                s.close_current()
                if connection.get('loaded_by_us'):
                    try:data['unload_status']=s.app.UnloadAddIn(connection['dll'])
                    except Exception as exc:data['unload_error']=str(exc)
                if original:s.app.ActivateDoc2(original,False,0)
            data['finished_at']=w.now();data['member_bindings']=sim.BINDINGS;w.atomic(directory/'evidence.json',data)
    return data
