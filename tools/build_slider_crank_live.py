"""One caller, resumable native geometry then native Motion study for an owned exercise."""
import argparse,json,math,site,sys,time,traceback,shutil,importlib.util,csv
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w,slider_crank as kin
OUT=ROOT/'output/motion_practice/slider_crank_20261029'
NATIVE=OUT/'native';ASM=NATIVE/'slider_crank.sldasm'
PLAN=ROOT/'examples/slider_crank_practice.json'
PENDING=ROOT/'output/assembly_reconstruction/native_call_pending.json'

def mm_module():
    spec=importlib.util.spec_from_file_location('practice_motion',OUT/'swmotionstudy_generated.py')
    m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m);return m

def mc(obj,name):
    if obj is None:return None
    import pythoncom
    cls=getattr(MM,name)
    # These generated interfaces derive from IDispatch. Keep the requested dual
    # interface view instead of returning the object's different default view.
    return cls(obj._oleobj_.QueryInterface(str(cls.CLSID),pythoncom.IID_IDispatch))

def circle(x,y,r):return {'type':'circle','cx':x,'cy':y,'r':r}
def rect(x,y,width,height):return {'type':'rect','x':x,'y':y,'w':width,'h':height}

def part(base,name):
    from core import api_functions as a
    from core.native_feature_state import snapshot
    from bridge.sw_session import cast
    path=NATIVE/(name+'.sldprt');existed=path.exists()
    def check(model):
        v=a.volume_m3(model)*1e9;expected={
            'base':96000+math.pi*25*14+35200+16000,
            'crank':(25*18+math.pi*9**2-math.pi*5.1**2)*6+math.pi*3**2*17,
            'rod':(100*14+math.pi*7**2-math.pi*3.1**2)*6+math.pi*3**2*10,
            'slider':25*19.6*12-math.pi*3.1**2*12}[name]
        health=snapshot(model)
        result={'volume_mm3':v,'expected_volume_mm3':expected,'bodies':a.body_count(model),'health':health}
        if result['bodies']!=1 or abs(v-expected)>.01 or not health['healthy']:raise RuntimeError('PART_CHECK_FAILED '+name+' '+str(result))
        return result
    if not path.exists():
        model=base.new_part()
        def boss(profile,depth,start=0,label='Boss'):
            a.rebuild(model);ft=a.extrude_profile_at(model,'front',profile,depth,start);ft.Name=label;return ft
        def hole(x,r,start):
            ft=a.cut_profile_from_plane(model,'front',circle(x,0,r),depth_mm=6 if name in ('crank','rod') else 12,start_mm=start);ft.Name='PivotBore'
        if name=='base':
            boss(rect(-35,-40,200,80),6,-14,'Foundation')
            boss(circle(0,0,5),14,-8,'FixedPivot')
            boss(rect(50,-18,100,8),22,-8,'GuideLeft')
            boss(rect(50,10,100,8),22,-8,'GuideRight')
            boss(rect(50,-10,100,20),8,-8,'GuideFloor')
        elif name=='crank':
            boss(kin.capsule(25,9),6,label='Crank25');hole(0,5.1,6)
            boss(circle(25,0,3),17,6,'CrankPin')
        elif name=='rod':
            boss(kin.capsule(100,7),6,label='Rod100');hole(0,3.1,6)
            boss(circle(100,0,3),10,-10,'SliderPin')
        else:boss(rect(-12.5,-9.8,25,19.6),12,label='Slider');hole(0,3.1,12)
        colors={'base':[.58,.64,.70],'crank':[.90,.28,.12],'rod':[.96,.72,.10],'slider':[.12,.55,.88]}
        model.MaterialPropertyValues=colors[name]+[1.,.8,.4,.3,0.,0.]
        a.rebuild(model);check(model)
        if not base.save_as(path):raise RuntimeError('PART_SAVE_FAILED '+name)
        base.close_current()
    sha=w.sha(path);raw=base.app.OpenDoc6(str(path),1,3,'',0,0)
    if raw is None:raise RuntimeError('PART_REOPEN_FAILED '+name)
    model=cast(raw,'IModelDoc2');result=check(model);base.app.CloseDoc(model.GetTitle())
    if w.sha(path)!=sha:raise RuntimeError('PART_REOPEN_HASH_CHANGED')
    return {'path':str(path),'sha256':sha,'reopened':result,'mode':'reused_existing' if existed else 'created_native'}

def faces(component):
    from assembly.verification import _faces
    return _faces(component)

def cylinder(component,x,r):
    for f,s in faces(component):
        if s.IsCylinder():
            p=list(s.CylinderParams)
            if abs(p[6]-r/1000)<1e-7 and abs(p[0]-x/1000)<1e-7 and abs(p[1])<1e-7:return f
    raise RuntimeError('CYLINDER_NOT_FOUND '+str((component.Name2,x,r)))

def plane(component,axis,value):
    candidates=[]
    for f,s in faces(component):
        if s.IsPlane():
            b=list(f.GetBox())
            if abs(b[axis]-value/1000)<1e-6 and abs(b[axis+3]-value/1000)<1e-6:candidates.append(f)
    if not candidates:raise RuntimeError('PLANE_NOT_FOUND '+str((component.Name2,axis,value)))
    return max(candidates,key=lambda f:f.GetArea())

def transform(app,c,angle,xyz):
    import pythoncom
    from win32com.client import VARIANT
    from bridge.sw_session import cast
    co,si=math.cos(angle),math.sin(angle)
    data=[co,si,0.,-si,co,0.,0.,0.,1.,*xyz,1.,0.,0.,0.]
    u=cast(app.GetMathUtility(),'IMathUtility');c.Transform2=u.CreateTransform(VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,data))

def components(model):
    from bridge.sw_session import cast
    return {Path(cast(c,'IComponent2').GetPathName()).stem:cast(c,'IComponent2') for c in cast(model,'IAssemblyDoc').GetComponents(True) or ()}

def world(app,c,p):
    from assembly.verification import _point
    from bridge.sw_session import cast
    return _point(app,p,cast(c.Transform2,'IMathTransform'))

def observe(app,model):
    from core import api_functions as a
    from bridge.sw_session import cast
    cs=components(model);pts={'O':world(app,cs['crank'],[0,0,0]),'B':world(app,cs['crank'],[.025,0,0]),
       'Br':world(app,cs['rod'],[0,0,0]),'C':world(app,cs['rod'],[.1,0,0]),'S':world(app,cs['slider'],[0,0,0])}
    e=max(math.dist(pts['B'][:2],pts['Br'][:2]),math.dist(pts['C'][:2],pts['S'][:2]),abs(pts['S'][1]),math.dist(pts['O'][:2],[0,0]),
          abs(pts['O'][2]),abs(pts['Br'][2]-.016),abs(pts['C'][2]-.016),abs(pts['S'][2]))*1000
    if e>.02:raise RuntimeError('LOOP_CLOSURE_FAILED '+str(pts))
    from core.native_feature_state import snapshot
    health=snapshot(model)
    if not health['healthy']:raise RuntimeError('ASSEMBLY_FEATURE_ERROR '+str(health))
    return {'points_m':pts,'max_loop_error_mm':e,'fixed_base':bool(cs['base'].IsFixed()),'moving_fixed':{k:bool(v.IsFixed()) for k,v in cs.items() if k!='base'},'health':health,
       'transforms':{k:list(cast(c.Transform2,'IMathTransform').ArrayData) for k,c in cs.items()}}

def close_owned(app):
    from bridge.sw_session import cast
    docs=[cast(d,'IModelDoc2') for d in app.GetDocuments() or ()]
    # Closing an assembly can invalidate its part COM objects. Cache strings first.
    rows=[(str(d.GetPathName() or ''),d.GetTitle(),d.GetType()) for d in docs]
    rows.sort(key=lambda row:row[2]!=2)
    for path,title,_ in rows:
        if path and Path(path).resolve().is_relative_to(NATIVE) and app.GetOpenDocumentByName(path) is not None:app.CloseDoc(title)

def build(base,state):
    from core import api_functions as a
    from assembly.session import AssemblySession
    from bridge.sw_session import cast
    from build_m4_cases_live import preview
    NATIVE.mkdir(exist_ok=True)
    previous=w.read(OUT/'build_state.json') if (OUT/'build_state.json').exists() else {}
    if ASM.exists() and previous.get('initial'):state['initial']=previous['initial']
    state['parts']={}
    for name in ['base','crank','rod','slider']:
        state['parts'][name]=part(base,name);w.atomic(OUT/'build_state.json',state);print('PART '+name,flush=True)
    if not ASM.exists():
        s=AssemblySession(base_session=base,visible=True);s.new_assembly();base.exercise_unsaved_title=s.model.GetTitle();cs={}
        for name in state['parts']:cs[name]=cast(s.add_component(str(NATIVE/(name+'.sldprt'))),'IComponent2')
        s.clear_selection();cs['base'].Select4(False,None,False);s.assembly.UnfixComponent()
        transform(s.app,cs['base'],0.,[0.,0.,0.]);s.fix_component(cs['base'])
        for name in ['crank','rod','slider']:
            s.clear_selection();cs[name].Select4(False,None,False);s.assembly.UnfixComponent()
        theta=math.pi/4;b,c,beta=kin.position(theta)
        transform(s.app,cs['crank'],theta,[0.,0.,0.]);transform(s.app,cs['rod'],beta,[*b,.016]);transform(s.app,cs['slider'],0.,[*c,0.])
        a.rebuild(s.model)
        entity=lambda c,f:cast(c.GetCorresponding(f),'IEntity')
        def mate(kind,ca,fa,cb,fb,d=None,flip=False):
            return s.add_mate(kind,entity(cs[ca],fa),entity(cs[cb],fb),distance_mm=d,flip=flip)
        for name,z in [('crank',14),('rod',30),('slider',14)]:mate('distance','base',plane(cs['base'],2,-14),name,plane(cs[name],2,0),z,True)
        mate('distance','base',plane(cs['base'],1,-10),'slider',plane(cs['slider'],1,-9.8),.2)
        mate('concentric','base',cylinder(cs['base'],0,5),'crank',cylinder(cs['crank'],0,5.1))
        mate('concentric','crank',cylinder(cs['crank'],25,3),'rod',cylinder(cs['rod'],0,3.1))
        mate('concentric','rod',cylinder(cs['rod'],100,3),'slider',cylinder(cs['slider'],0,3.1))
        a.rebuild(s.model);state['native_mates_created']=len(s.mate_features);state['initial']=observe(s.app,s.model)
        if any(state['initial']['moving_fixed'].values()):raise RuntimeError('MOVING_LINK_FIXED')
        if not s.save(ASM)[0]:raise RuntimeError('ASSEMBLY_SAVE_FAILED')
        base.exercise_unsaved_title=None
        preview(s.model,OUT/'assembly.png');close_owned(base.app)
    sha=w.sha(ASM);raw=base.app.OpenDoc6(str(ASM),2,3,'',0,0);model=cast(raw,'IModelDoc2')
    state['reopened']=observe(base.app,model);close_owned(base.app)
    if w.sha(ASM)!=sha:raise RuntimeError('REOPEN_CHANGED_ASSEMBLY')
    state.update(stage='native_geometry_completed',assembly=str(ASM),assembly_sha256=sha,finished_at=w.now(),native_motion='not_run');w.atomic(OUT/'build_state.json',state)

def motion(base,state):
    from bridge.sw_session import cast
    from build_m4_cases_live import preview
    from PIL import Image
    checkpoint=OUT/'geometry_checkpoint.sldasm'
    if not checkpoint.exists():shutil.copyfile(ASM,checkpoint)
    model=cast(base.app.OpenDoc6(str(ASM),2,1,'',0,0),'IModelDoc2');cs=components(model)
    mgr=mc(cast(model.Extension,'IModelDocExtension').GetMotionStudyManager(),'IMotionStudyManager')
    study=mc(mgr.CreateMotionStudy(),'IMotionStudy');study.Name='SliderCrank_30RPM';study.Activate()
    support=study.GetSupportedStudyTypes();state['supported_before']=support
    before_mask=support[-1] if isinstance(support,tuple) else support
    if not before_mask&4:
        state['addin_load_return']=base.app.LoadAddIn(r'D:\solidworks\SOLIDWORKS (2)\cmotionsw.dll')
        # Add-in loading may invalidate MotionStudy wrappers. Reacquire them.
        model=cast(base.app.GetOpenDocumentByName(str(ASM)),'IModelDoc2');cs=components(model)
        mgr=mc(cast(model.Extension,'IModelDocExtension').GetMotionStudyManager(),'IMotionStudyManager')
        study=mc(mgr.GetMotionStudy('SliderCrank_30RPM'),'IMotionStudy')
        support=study.GetSupportedStudyTypes()
    state['supported_after']=support
    mask=support[-1] if isinstance(support,tuple) else support
    kind=4 if mask&4 else (2 if mask&2 else 1)
    state['study_type']=kind;state['study_mode']={4:'Motion Analysis',2:'Basic Motion',1:'Animation'}[kind]
    study.StudyType=kind
    mgr=mc(cast(model.Extension,'IModelDocExtension').GetMotionStudyManager(),'IMotionStudyManager')
    study=mc(mgr.GetMotionStudy('SliderCrank_30RPM'),'IMotionStudy');study.Activate()
    if study.StudyType!=kind:raise RuntimeError('STUDY_TYPE_NOT_ACCEPTED')
    ref=cast(cs['crank'].GetCorresponding(cylinder(cs['crank'],0,5.1)),'IEntity');ref.Select4(False,None)
    motor=cast(study.CreateDefinition(78),'ISimulationMotorFeatureData')
    study.SetTime(0.)
    motor.DirectionReference=ref;motor.Location=ref;motor.RelativeComponent=cs['base'];motor.ConstantSpeedMotor(30.)
    # This SW2024 installation stores the rotational Velocity field in rad/s.
    # Preserve the documented RPM call, then explicitly set the verified field.
    motor.Velocity=math.pi
    ft=study.CreateFeature(motor)
    if ft is None:raise RuntimeError('ROTARY_MOTOR_CREATE_FAILED')
    state['motor_feature']=cast(ft,'IFeature').Name;model.ClearSelection2(True)
    study.SetDuration(2.);state['calculate_return']=study.Calculate();state['stage']='native_motion_calculated';w.atomic(OUT/'motion_state.json',state)
    if state['calculate_return'] is not True:raise RuntimeError('MOTION_CALCULATE_RETURNED_FALSE')
    results=mc(study.GetResults(kind),'IMotionStudyResults')
    if results is None:raise RuntimeError('MOTION_RESULTS_UNAVAILABLE')
    def vector(raw,interface):return list(cast(raw,interface).ArrayData)
    angular=vector(results.GetAngularVelocity(.1,cs['crank']),'IMathVector')
    sign=1 if angular[2]>0 else -1
    if abs(abs(angular[2])-math.pi)>.01:raise RuntimeError('ROTARY_SPEED_MISMATCH '+str(angular))
    state['result_read_method']='IMotionStudyResults direct component COM position and linear velocity; requested dual interface preserved'
    state['calibrated_global_z_omega_rad_s']=angular[2];state['reference_direction_sign']=sign
    rows=[]
    for i in range(101):
        t=i*.02;p=vector(results.GetCMPosition(t,cs['slider']),'IMathPoint');v=vector(results.GetLinearVelocity(t,cs['slider']),'IMathVector')
        expected=kin.motion(math.pi/4+sign*math.pi*t,sign*math.pi)
        rows.append({'t_s':t,'x_native_mm':p[0]*1000,'x_expected_mm':expected['slider_m'][0]*1000,'y_native_mm':p[1]*1000,'vx_native_mm_s':v[0]*1000,'vx_expected_mm_s':expected['velocity_m_s']*1000})
    pe=max(abs(r['x_native_mm']-r['x_expected_mm']) for r in rows);ve=max(abs(r['vx_native_mm_s']-r['vx_expected_mm_s']) for r in rows[1:-1])
    state.update(sample_count=len(rows),position_max_error_mm=pe,velocity_max_error_mm_s=ve)
    with (OUT/'motion_comparison.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    w.atomic(OUT/'motion_samples.json',rows)
    if pe>.05 or ve>1:raise RuntimeError('INDEPENDENT_MOTION_COMPARISON_FAILED')
    study.SetTime(0.);preview(model,OUT/'assembly.png')
    saved=model.SaveAs4(str(ASM),0,1,0,0)
    if isinstance(saved,tuple):saved=saved[0]
    if saved is False:raise RuntimeError('MOTION_ASSEMBLY_SAVE_FAILED')
    state['study_name']=study.Name
    avi=mc(mgr.CreateAVIParameter(),'IAVIParameter');avi.FramePerSecond=25.;avi.SaveEntireAnimation=True
    state['avi_export_return']=study.SaveToAVI(str(OUT/'slider_crank_motion.avi'),avi)
    state.update(stage='native_motion_verified',finished_at=w.now(),assembly_sha256=w.sha(ASM),forces='not_requested_not_verified')
    close_owned(base.app);w.atomic(OUT/'motion_state.json',state)

def main():
    p=argparse.ArgumentParser();p.add_argument('--phase',choices=['build','motion'],required=True);p.add_argument('--native-pid',type=int,required=True);args=p.parse_args()
    global MM
    MM=mm_module();state={'stage':'preflight','phase':args.phase,'started_at':w.now(),'native_pid':args.native_pid,'plan':w.read(PLAN)}
    frozen={'sources':w.sources(),'worker_sha256':w.sha(__file__),'plan_sha256':w.sha(PLAN),
            'helpers':{str(p):w.sha(p) for p in [ROOT/'tools/probe_motion_live.py',ROOT/'tools/build_m4_cases_live.py',OUT/'swmotionstudy_generated.py']}};owned=False;base=None
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            from probe_motion_live import processes
            from bridge.sw_session import SWSession
            require_clear(ROOT)
            if PENDING.exists():raise RuntimeError('ASSEMBLY_GUARD_ACTIVE')
            rows=processes();state['processes_before']=rows
            if [r['ProcessId'] for r in rows if r['Name'].lower()=='sldworks.exe']!=[args.native_pid]:raise RuntimeError('EXACT_NATIVE_PID_REQUIRED')
            if any(r['Name'].lower() not in ('sldworks.exe','python.exe','pythonw.exe') for r in rows):raise RuntimeError('SOLVER_PROCESS_ACTIVE')
            if any(r['Name'].lower() in ('python.exe','pythonw.exe') and r['ProcessId']!=__import__('os').getpid() for r in rows):raise RuntimeError('OTHER_PYTHON_REQUIRES_REVIEW')
            try:base=SWSession.attach_existing(args.native_pid,visible=True)
            except Exception as exc:
                # Some COM-launched SW instances do not publish the standard ROT name.
                # Class binding is accepted only if it returns the exact preflight PID.
                from win32com.client import Dispatch
                from bridge.sw_session import cast
                app=cast(Dispatch('SldWorks.Application'),'ISldWorks')
                actual_pid=app.GetProcessID()
                if actual_pid!=args.native_pid:raise RuntimeError('CLASS_BIND_RETURNED_DIFFERENT_PID') from exc
                state['binding_fallback']='class_binding_same_exact_pid';base=SWSession(visible=True,app=app)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with PENDING.open('x',encoding='utf-8') as f:json.dump({'token':uuid4().hex,'run':str(OUT),'worker':str(Path(__file__)),'phase':args.phase,'pid':args.native_pid},f)
            owned=True;w.atomic(OUT/(args.phase+'_source_binding.json'),frozen)
            (build if args.phase=='build' else motion)(base,state)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
            if (w.sources()!=frozen['sources'] or w.sha(__file__)!=frozen['worker_sha256'] or w.sha(PLAN)!=frozen['plan_sha256']
                or any(w.sha(p)!=h for p,h in frozen['helpers'].items())):raise RuntimeError('FROZEN_SOURCES_CHANGED')
            PENDING.rename(OUT/(args.phase+'_native_operation_completed_'+str(time.time_ns())+'.json'));owned=False
            print(json.dumps({'stage':state['stage'],'phase':args.phase},ensure_ascii=False),flush=True);return 0
    except Exception as exc:
        state.update(stage='needs_review',error=str(exc),traceback=traceback.format_exc(),guard_retained=owned)
        if owned and base is not None:
            # Only calls that have returned reach this handler. Preserve all saved parts.
            try:
                if getattr(base,'exercise_unsaved_title',None):base.app.CloseDoc(base.exercise_unsaved_title)
                if base.model is not None and not base.model.GetPathName():base.app.CloseDoc(base.model.GetTitle())
                close_owned(base.app)
                if not base.app.GetDocuments() and base.app.ActiveDoc is None:
                    PENDING.rename(OUT/(args.phase+'_failed_returned_and_closed_'+str(time.time_ns())+'.json'));owned=False;state['guard_retained']=False
            except Exception:pass
        w.atomic(OUT/(args.phase+'_state.json'),state);print(state['traceback'],flush=True);return 1

if __name__=='__main__':raise SystemExit(main())
