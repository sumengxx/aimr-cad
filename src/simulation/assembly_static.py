"""Actual two-component assemblies and explicitly scoped Simulation interfaces."""
import gc,math,shutil,traceback
from pathlib import Path
from bridge.sw_session import cast
from assembly.session import AssemblySession
from core import workflow_runner as w,api_functions as api,builder,validator
from mechanics import assembly_contract as contract
from . import runtime as sim
from .static_surface import reset_when_empty
from .static_benchmark import checked_code,array_result

def array(values,*,doubles=False):
    import pythoncom
    from win32com.client import VARIANT
    return VARIANT(pythoncom.VT_ARRAY|(pythoncom.VT_R8 if doubles else pythoncom.VT_VARIANT),values)

def face_map(component):
    """Local analytic faces mapped to the owning assembly instance, never part context."""
    faces={};proof={};part=cast(component.GetModelDoc2(),'IPartDoc')
    for body in part.GetBodies2(0,False) or ():
        for raw in cast(body,'IBody2').GetFaces() or ():
            f=cast(raw,'IFace2');surf=cast(f.GetSurface(),'ISurface');n=list(f.Normal)
            if not surf.IsPlane() or sum(abs(v)>1e-8 for v in n)!=1:raise RuntimeError('非轴对齐平面超出M3基准')
            axis=max(range(3),key=lambda i:abs(n[i]));key='xyz'[axis]+('+' if n[axis]>0 else '-')
            if key in faces or len(f.GetEdges() or ())!=4:raise RuntimeError('组件面不唯一/非矩形')
            for edge in f.GetEdges():
                if not cast(cast(edge,'IEdge').GetCurve(),'ICurve').IsLine():raise RuntimeError('组件矩形边非直线')
            mapped=cast(component.GetCorrespondingEntity(f),'IFace2')
            if mapped is None or cast(cast(mapped,'IEntity').GetComponent(),'IComponent2').Name2!=component.Name2:raise RuntimeError('面未映射到正确装配实例')
            faces[key]=mapped;proof[key]={'normal':n,'box_m':list(f.GetBox()),'area_m2':float(f.GetArea())}
    if set(faces)!={'x+','x-','y+','y-','z+','z-'}:raise RuntimeError('组件面集不完整')
    return faces,proof

def snapshot(model):
    assembly=cast(model,'IAssemblyDoc');rows=[]
    for raw in assembly.GetComponents(True) or ():
        c=cast(raw,'IComponent2');path=Path(c.GetPathName()).resolve();part=cast(c.GetModelDoc2(),'IModelDoc2')
        if part is None:raise RuntimeError('轻化/未解析组件不能验收')
        bodies=cast(part,'IPartDoc').GetBodies2(0,False) or ();scan=validator.scan_surfaces(part);_,bounds=api.read_part_box_m(part);faces,proof=face_map(c)
        row={'id':path.stem,'name':c.Name2,'path':str(path),'sha256':w.sha(path),'transform':list(cast(c.Transform2,'IMathTransform').ArrayData),'suppressed':bool(c.IsSuppressed()),'fixed':bool(c.IsFixed()),'body_count':len(bodies),'faces':scan['faces'],'planar_faces':scan['planar'],'edge_count':sum(len(cast(b,'IBody2').GetEdges() or ()) for b in bodies),'local_bounds_m':list(bounds),'volume_m3':api.volume_m3(part),'face_proofs':proof}
        rows.append(row)
    return {'components':sorted(rows,key=lambda x:x['id'])}

def make_assembly(directory,inputs,parts):
    a=AssemblySession(visible=False)
    try:
        a.new_assembly()
        for comp in inputs['config']['components']:
            c=cast(a.add_component(str(parts[comp['id']])),'IComponent2');t=cast(a.app.GetMathUtility(),'IMathUtility').CreateTransform(array(contract.transform(comp['translation_m']),doubles=True));c.Transform2=t
            if not a.fix_component(c):raise RuntimeError('CAD定位固定回读失败')
        native=Path(directory)/'assembly.sldasm'
        if not a.save(native)[0]:raise RuntimeError('装配保存失败')
        return a,native
    except Exception:a.close();raise

def build(session,inputs,directory):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=False);parts={};reports=[];a=None
    try:
        for comp in inputs['config']['components']:
            name=comp['id'];report=builder.build(inputs['instructions'][name],session=session,out_dir=directory/name,preview=True)
            if not report.get('save_ok') or not report.get('accepted'):raise RuntimeError('组件主建模失败')
            original=Path(report['saved']);session.close_current();dest=directory/(name+'.sldprt');shutil.copy2(original,dest);parts[name]=dest;reports.append(report)
        a,native=make_assembly(directory,inputs,parts);snap=snapshot(a.model);errors=contract.geometry_errors(snap,inputs)
        # Pure geometry STEP export, followed by actual file existence check.
        step=directory/'assembly.step';result=a.model.SaveAs4(str(step),0,1,0,0)
        if not isinstance(result,tuple) or result[0] is not True or not step.is_file():raise RuntimeError('装配STEP导出失败')
        a.close();a=None;gc.collect()
        # Read-only native re-open establishes actual references, transforms and geometry.
        model=cast(session.app.OpenDoc6(str(native),2,1,'',0,0),'IModelDoc2');session.model=model;reopened=snapshot(model)
        errors+=contract.geometry_errors(reopened,inputs)
        if reopened!=snap:errors.append('ASSEMBLY_REOPEN_MISMATCH')
        session.close_current()
        for d in session.documents():
            doc=cast(d,'IModelDoc2')
            if Path(doc.GetPathName()).resolve() in set(parts.values()):session.app.CloseDoc(doc.GetTitle())
        w.atomic(directory/'build_reports.json',reports);w.atomic(directory/'assembly_reopen.json',reopened)
        geometry={'geometry_status':'failed' if errors else 'passed','errors':sorted(set(errors)),'input_fingerprint':inputs['fingerprint'],'native':str(native),'snapshot':snap,'parts':{k:str(v) for k,v in parts.items()},'artifacts':[{'path':str(p),'sha256':w.sha(p)} for p in [native,*parts.values(),step,directory/'build_reports.json',directory/'assembly_reopen.json']]}
        w.atomic(directory/'geometry.json',geometry);return geometry
    finally:
        if a:a.close()
        session.close_current()

def materials(study,inputs):
    spec=inputs['config']['material'];mgr=sim.cast(study.SolidManager,'ICWSolidManager');out={}
    if mgr.ComponentCount!=2:raise RuntimeError('仿真实际组件数不为2')
    for i in range(2):
        c=sim.cast(sim.object_and_error(mgr.GetComponentAt(i,0))[0],'ICWSolidComponent');name=c.ComponentName.rsplit('-',1)[0]
        if name not in ('lower','upper') or name in out or c.SolidBodyCount!=1:raise RuntimeError('仿真材料组件身份/实体数不符')
        b=sim.cast(sim.object_and_error(c.GetSolidBodyAt(0,0))[0],'ICWSolidBody');m=sim.cast(b.GetDefaultMaterial(),'ICWMaterial');m.MaterialName=spec['id'];m.MaterialUnits=0;m.ModelType=0;expected={'EX':spec['E_Pa'],'NUXY':spec['nu'],'DENS':spec['density_kg_m3'],'SIGYLD':spec['yield_Pa']}
        for k,v in expected.items():m.SetPropertyByName2(k,v,False)
        checked_code(b.SetSolidBodyMaterial(m),'组件材料应用');actual=sim.cast(b.GetSolidBodyMaterial(),'ICWMaterial');props={}
        for k,v in expected.items():
            x=actual.GetPropertyByName2(0,k,False)
            if not isinstance(x,tuple) or len(x)!=2 or x[1] is not False or abs(x[0]-v)>max(abs(v)*1e-8,1e-12):raise RuntimeError('组件材料实际回读不符')
            props[k]=float(x[0])
        out[name]={'unit':actual.MaterialUnits,'model':actual.ModelType,'properties':props}
    return out

def setup(study,model,case,inputs,assembly_snapshot):
    material_readback=materials(study,inputs)
    comps={Path(cast(c,'IComponent2').GetPathName()).stem:cast(c,'IComponent2') for c in cast(model,'IAssemblyDoc').GetComponents(True)}
    lower,_=face_map(comps['lower']);upper,_=face_map(comps['upper']);faces={'bottom':lower['z-'],'top':upper['z+'],'interface_lower':lower['z+'],'interface_upper':upper['z-']};guides=[lower[k] for k in ('x+','x-','y+','y-')]+[upper[k] for k in ('x+','x-','y+','y-')]
    cm=sim.cast(study.ContactManager,'ICWContactManager');cm.SetGlobalContact(0,0);contact=None;identities=None
    component_contacts=[]
    for index in range(cm.ContactComponentCount):
        global_object=sim.cast(cm.GetContactComponentAt(index),'ICWContactComponent');global_object.ContactComponentBeginEdit();global_object.Option=0;checked_code(global_object.ContactComponentEndEdit(),'兼容交互选项');component_contacts.append({'type':global_object.ContactComponentType,'option':global_object.Option,'global':global_object.GlobalContact2,'state':global_object.State})
    extension=cast(model.Extension,'IModelDocExtension');persist=lambda f:list(extension.GetPersistReference3(f))
    if case['connection'] in ('bonded','no_penetration','free'):
        obj,_=sim.object_and_error(cm.CreateContactSet({'bonded':1,'no_penetration':0,'free':3}[case['connection']],array([faces['interface_lower']]),array([faces['interface_upper']]),0));cs=sim.cast(obj,'ICWContactSet');cs.ContactSetBeginEdit();cs.Options=2 if case['connection']=='bonded' else 0;cs.IncludeFriction2=False;cs.FrictionValue=0.;checked_code(cs.ContactSetEndEdit(),'界面接触编辑')
        # Getter returns entity + selection type, NOT entity + error.
        source,source_type=cs.GetSourceEntityAt(0,0);target,target_type=cs.GetTargetEntityAt(0,0)
        identities={}
        # This installed API returns NSel=0 for real faces. Keep it as raw data;
        # prove the IFace2 instance by component identity and exact persistent reference.
        for role,entity,selection,expected_face,expected_component in [('source',source,source_type,faces['interface_lower'],comps['lower']),('target',target,target_type,faces['interface_upper'],comps['upper'])]:
            face=cast(entity,'IFace2');owner=cast(cast(face,'IEntity').GetComponent(),'IComponent2');actual_ref=persist(face);expected_ref=persist(expected_face)
            if not actual_ref or actual_ref!=expected_ref or owner.Name2!=expected_component.Name2:raise RuntimeError('接触源/目标并非指定装配面')
            identities[role]={'selection_type_raw':selection,'actual_reference':actual_ref,'expected_reference':expected_ref,'component':Path(owner.GetPathName()).stem,'normal':list(face.Normal)}
        contact={'type':cs.ContactSetType,'options':cs.Options,'friction':cs.IncludeFriction2,'coefficient':cs.FrictionValue,'state':cs.State,'source_count':cs.SourceEntityCount,'target_count':cs.TargetEntityCount,'source_component':'lower','source_face':'z+','target_component':'upper','target_face':'z-'}
    lm=sim.cast(study.LoadsAndRestraintsManager,'ICWLoadsAndRestraintsManager');fixed=sim.cast(sim.object_and_error(lm.AddRestraint(0,array([faces['bottom']]),None,0))[0],'ICWRestraint')
    plane=cast(cast(model,'IAssemblyDoc').FeatureByName(api.select_plane(model,'front')),'IFeature');model.ClearSelection2(True)
    top=sim.cast(sim.object_and_error(lm.AddPrescribedDisplacement(array([0.,0.,case['drive_m'],0,0,1]),2,array([faces['top']]),plane,0))[0],'ICWRestraint');types=[]
    for key in ('x+','x-','y+','y-'):
        guide=sim.cast(sim.object_and_error(lm.AddRestraint(3,array([lower[key],upper[key]]),None,0))[0],'ICWRestraint');types.append(guide.RestraintType)
    opt=sim.cast(study.StaticStudyOptions,'ICWStaticStudyOptions');opt.SolverType=7;opt.UseSoftSpring2=False;opt.UseInertialRelief2=False;opt.LargeDisplacement2=False;opt.NoPenetration2=True;opt.ContactPenaltyStiffnessScaleFactor=1.
    mesh=sim.cast(study.Mesh,'ICWMesh');mesh.Quality=1;mesh.JacobianPoints=16;mesh.MesherType=0
    data={'assembly':assembly_snapshot,'global_contact':list(cm.GetGlobalContact(0,0)),'component_contact_count':cm.ContactComponentCount,'component_contacts':component_contacts,'contact_set_count':cm.ContactSetCount,'contact':contact,'contact_entities':identities,'materials':material_readback,'bottom_type':fixed.RestraintType,'top_type':top.RestraintType,'top_unit':top.Unit,'top_translation':list(top.GetTranslationComponentsValues2(False,False,False,0.,0.,0.)),'top_reverse':list(top.GetReverseDirections2(False,False,False,False,False,False)),'guide_types':types,'analysis_type':study.AnalysisType,'mesh_type':study.MeshType,'options':{'solver_type':opt.SolverType,'soft_spring':opt.UseSoftSpring2,'inertial_relief':opt.UseInertialRelief2,'large_displacement':opt.LargeDisplacement2,'mesh_quality':mesh.Quality},'targets_verified':True}
    data['options'].update(mesher_type=mesh.MesherType,contact_accuracy=opt.NoPenetration2,penalty_scale=opt.ContactPenaltyStiffnessScaleFactor)
    # Retain the already acquired interfaces, matching the successful live probe;
    # avoid the repeatedly failing options getter. Internal COM cause is unproven.
    return data,faces,guides,{'contact_manager':cm,'loads_manager':lm,'contact':cs,'fixed':fixed,'top':top,'guide':guide,'plane':plane,'options':opt,'mesh':mesh}

def node_data(mesh,face):
    raw=mesh.GetNodeDataFromEntity(face,0)
    if not isinstance(raw,tuple) or len(raw)!=2 or type(raw[1]) is not int or raw[1]<=0 or len(raw[0])!=raw[1]*4:raise RuntimeError('网格面节点不完整')
    return list(raw[0])

def extract(study,mesh,faces,guides,case):
    results=sim.cast(study.Results,'ICWResults');raw={'units':{'stress':'Pa','displacement':'m','force':'N','moment':'Nm','coordinate':'m'},'stress':array_result(results.GetMinMaxStress(9,0,1,None,0,0),'应力'),'displacement':array_result(results.GetMinMaxDisplacement(3,1,None,2,0),'位移'),'reaction_by_node':array_result(results.GetReactionForcesAndMoments(1,None,0,0),'反力'),'boundaries':{}}
    for name,face in faces.items():
        row={'nodes':node_data(mesh,face),'u_z':array_result(results.GetDisplacementForEntities(2,1,None,array([face]),2,0),'界面节点位移')}
        if name.startswith('interface'):
            row['freebody']=array_result(results.GetFreeBodyForcesAndMoments(None,None,array([face]),0,0),'界面自由体力')
            if case['connection']=='no_penetration':row['contact_force_N']=array_result(results.GetContactForcesAndFriction(1,None,array([face]),0,0,0),'界面接触合力')
        raw['boundaries'][name]=row
    combined={}
    for f in guides:combined.update(contract.points(node_data(mesh,f),4))
    raw['boundaries']['guides']={'nodes':[v for n,xyz in sorted(combined.items()) for v in [n,*xyz]]}
    return raw

def solve(session,inputs,geometry,directory):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=False);data={'backend':'solidworks_simulation','kind':'finite_element','input_fingerprint':inputs['fingerprint'],'geometry_sha256':w.digest(geometry),'cases':[]};a=None;owned_plugin=False
    try:
        if session.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN: 不关闭用户文档，不卸载其仿真插件')
        cb,cosmos,initial=sim.connect(session.app);owned_plugin=initial.get('loaded_by_us',False);data['initial_connection']=initial;cb=cosmos=None;gc.collect()
        for case in inputs['config']['cases']:
            row={'case_id':case['id'],'solver_status':'running','solver_error':None,'meshes':[]};data['cases'].append(row)
            for index,size in enumerate(inputs['config']['mesh_sizes_mm']):
                isolation=reset_when_empty(session);folder=directory/case['id']/f'mesh_{index+1}';folder.mkdir(parents=True);parts={}
                for name,src in geometry['parts'].items():
                    dst=folder/(name+'.sldprt');shutil.copy2(src,dst);parts[name]=dst
                a,native=make_assembly(folder,inputs,parts);session.model=a.model;analysis_snapshot=snapshot(a.model);session.app.ActivateDoc2(a.model.GetTitle(),False,0);cb,cosmos,connection=sim.connect(session.app,allow_load=False)
                manager=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager');obj,_=sim.object_and_error(manager.CreateNewStudy3('M3_'+case['id']+'_'+str(index+1),0,0,0));study=sim.cast(obj,'ICWStudy')
                settings,faces,guides,handles=setup(study,a.model,case,inputs,analysis_snapshot);settings['isolation']=isolation;settings['connection']=connection
                errors=contract.setup_errors(settings,case,inputs)
                if errors:
                    w.atomic(folder/'rejected_setup.json',settings);raise RuntimeError('仿真配置未通过: '+repr(errors))
                opt=handles['options'];opt.ResultFolder=str(folder);mesh=handles['mesh'];w.atomic(folder/'setup.json',settings)
                print(case['id'],'mesh',size,'mm',flush=True);checked_code(study.CreateMesh(0,size,size/20),'装配网格')
                if case['connection'] in ('bonded','no_penetration'):
                    settings['node_pairing']=contract.pair_interface_nodes(node_data(mesh,faces['interface_lower']),node_data(mesh,faces['interface_upper']),case['connection']);w.atomic(folder/'setup.json',settings)
                row['solver_error']=study.RunAnalysis();checked_code(row['solver_error'],'装配真实求解')
                raw=extract(study,mesh,faces,guides,case);w.atomic(folder/'raw_results.json',raw)
                level={'size_mm':size,'nodes':int(mesh.NodeCount),'elements':int(mesh.ElementCount),'worst_jacobian':float(mesh.GetWorstJacobianRatio()),'solver_error':row['solver_error'],'metrics':contract.raw_metrics(raw),'setup':settings,'raw_results_path':str(folder/'raw_results.json'),'analysis_native':str(native)}
                if not a.save(native)[0]:raise RuntimeError('研究原生装配保存失败')
                a.close();a=None;session.model=None
                level['dependencies']=[{'path':str(p),'sha256':w.sha(p),'geometry_sha256':next(c['sha256'] for c in geometry['snapshot']['components'] if c['id']==name)} for name,p in parts.items()]
                paths=[native,*parts.values(),folder/'setup.json',folder/'raw_results.json',*folder.glob('*.CWR'),*folder.glob('*.cwr')];level['artifacts']=[{'path':str(p),'sha256':w.sha(p)} for p in sorted(set(paths))];row['meshes'].append(level)
                print(case['id'],'stress_MPa',level['metrics']['stress_Pa']/1e6,'gap_m',level['metrics']['gap_bounds_m'],'bottom_N',level['metrics']['boundary_reactions_N']['bottom'],'errors',contract.level_errors(level,raw,case,inputs),flush=True)
                cb=cosmos=manager=obj=study=mesh=opt=faces=guides=handles=None;gc.collect();w.atomic(directory/'partial.json',data)
            row.update(solver_status='success',solver_error=0)
        data['assessment']=contract.assess(inputs,geometry,data);data['mechanical_status']=data['assessment']['mechanical_status']
    except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc(),mechanical_status='unverified');print(data['traceback'],flush=True)
    finally:
        if a:a.close();session.model=None
        session.close_current()
        if owned_plugin and not session.documents():data['restore_unloaded_plugin']=session.app.UnloadAddIn(str(sim.SIM_DIR/'cosworks.dll'))
        data['member_bindings']=sim.BINDINGS;w.atomic(directory/'evidence.json',data)
    return data
