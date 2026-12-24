"""Six source-topology native parts and 12 mates, one DOF."""
import argparse,json,math,os,site,sys,time,traceback,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w,api_functions as api
from core.six_bar_press import state as analytic
from core.slider_crank import capsule
from core.native_feature_state import snapshot
from bridge.sw_session import SWSession,cast
from assembly.session import AssemblySession
from assembly.verification import _faces
from build_slider_crank_live import plane,transform,world
from probe_motion_live import processes
OUT=ROOT/'output/motion_practice/six_bar_press_20261030';NATIVE=OUT/'native';ASM=NATIVE/'six_bar_press.sldasm'
PLAN=ROOT/'examples/six_bar_press.json';PENDING=ROOT/'output/assembly_reconstruction/native_call_pending.json'
P=w.read(PLAN)['parameters'];A=P['a_m']*1000;B=P['b_m']*1000;C=P['c_m']*1000;D=P['d_m']*1000;K=P['k_m']*1000;H=P['handle_extension_m']*1000;L=P['rod_m']*1000;X=P['slider_x_m']*1000
Y0=P['y_bottom_m']*1000-145;Y1=(P['y_bottom_m']+P['stroke_m'])*1000+45

def rect(x,y,w,h):return dict(type='rect',x=x,y=y,w=w,h=h)
def circle(x,y,r):return dict(type='circle',cx=x,cy=y,r=r)
def cylinder(c,x,y,r):
    found=[]
    for f,s in _faces(c):
        if s.IsCylinder():
            a=list(s.CylinderParams)
            if abs(a[0]*1000-x)<.001 and abs(a[1]*1000-y)<.001 and abs(a[6]*1000-r)<.001:found.append(f)
    if len(found)!=1:raise RuntimeError('CYLINDER '+str((c.Name2,x,y,r,len(found))))
    return found[0]

def volume(name):
    cap=lambda length,r:2*r*length+math.pi*r*r
    overlap_eye=4*math.sqrt(49-16)+49*math.asin(4/7)
    return dict(ground=540*500*10+540*15*60+math.pi*36*(16+40)+2*10*10*68+2*10*(Y1-Y0)*10-2*10*10*10-70*15*10,
                left=(cap(A,8)-math.pi*6.1**2)*6+math.pi*9*16,
                handle=(cap(H+B,8)-math.pi*3.1**2)*6+math.pi*9*(15+26),
                right=(cap(C,7)-math.pi*(6.1**2+3.1**2))*6-20*2*6,
                rod=(cap(L,7)-math.pi*3.1**2)*6+math.pi*9*18,
                ram=(math.pi*49+8*75+30*60+10*40-overlap_eye-40-math.pi*3.1**2)*10)[name]

def check(model,name):
    actual=api.volume_m3(model)*1e9;health=snapshot(model);bodies=api.body_count(model)
    if bodies!=1 or abs(actual-volume(name))>.05 or not health['healthy']:raise RuntimeError('PART_CHECK '+str((name,actual,volume(name),bodies,health['healthy'])))
    return dict(volume_mm3=actual,expected_volume_mm3=volume(name),bodies=bodies,health=health)

def part(base,name):
    path=NATIVE/(name+'.sldprt');existed=path.exists()
    if not existed:
        model=base.new_part();base.exercise_unsaved_title=model.GetTitle()
        def boss(profile,depth,start,label):
            f=api.extrude_profile_at(model,'front',profile,depth,start);f.Name=label;api.rebuild(model)
        def cut(profile,depth,start,label):
            f=api.cut_profile_from_plane(model,'front',profile,depth_mm=depth,start_mm=start);f.Name=label;api.rebuild(model)
        if name=='ground':
            boss(rect(-250,-25,540,500),10,-50,'BackFrame')
            boss(rect(-250,-25,540,15),60,-40,'BaseFoot')
            boss(circle(0,0,6),16,-40,'LeftPivot_A');boss(circle(D,0,6),40,-40,'RightPivot_D')
            for x,label in ((X-25.2,'Left'),(X+15.2,'Right')):
                boss(rect(x,Y1-10,10,10),68,-40,label+'OverheadPost')
                boss(rect(x,Y0,10,Y1-Y0),10,18,label+'Guide')
            cut(rect(X-15,-25,70,20),10,-10,'HandleGripClearance')
        elif name=='left':
            boss(capsule(A,8),6,-30,'Left_A_P');cut(circle(0,0,6.1),6,-24,'Bore_A');boss(circle(A,0,3),16,-24,'Pin_P')
        elif name=='handle':
            boss(capsule(H+B,8),6,-18,'Handle_H_P_Q_C');cut(circle(H,0,3.1),6,-12,'Bore_P')
            boss(circle(H+B,0,3),15,-12,'Pin_C');boss(circle(H+K,0,3),26,-12,'Pin_Q')
        elif name=='right':
            boss(capsule(C,7),6,-6,'Right_D_C');cut(circle(0,0,6.1),6,0,'Bore_D');cut(circle(C,0,3.1),6,0,'Bore_C')
            cut(rect(C-35,5,20,4),6,0,'PinQ_Clearance')
        elif name=='rod':
            boss(capsule(L,7),6,6,'Rod_Q_E');cut(circle(0,0,3.1),6,12,'Bore_Q');boss(circle(L,0,3),18,12,'Pin_E')
        elif name=='ram':
            boss(circle(0,0,7),10,18,'Eye_E');boss(rect(-4,-75,8,75),10,18,'RamNeck')
            boss(rect(-15,-130,30,60),10,18,'RamSlide');boss(rect(-5,-170,10,40),10,18,'RamTool');cut(circle(0,0,3.1),10,28,'Bore_E')
        colors=dict(ground=[.6,.64,.69],left=[.95,.7,.15],handle=[.6,.3,.8],right=[.95,.7,.15],rod=[.2,.5,.9],ram=[.9,.35,.55])
        model.MaterialPropertyValues=colors[name]+[1,.8,.4,.3,0,0];check(model,name)
        if not base.save_as(path):raise RuntimeError('PART_SAVE '+name)
        base.app.CloseDoc(model.GetTitle());base.exercise_unsaved_title=None
    before=w.sha(path);model=cast(base.app.OpenDoc6(str(path),1,3,'',0,0),'IModelDoc2');info=check(model,name);base.app.CloseDoc(model.GetTitle())
    if w.sha(path)!=before:raise RuntimeError('PART_REOPEN_HASH')
    return dict(path=str(path),sha256=before,reopened=info,mode='reused_existing' if existed else 'created_native')

def components(model):
    return {Path(cast(c,'IComponent2').GetPathName()).stem:cast(c,'IComponent2') for c in cast(model,'IAssemblyDoc').GetComponents(True) or ()}

def collisions(model):
    mgr=cast(cast(model,'IAssemblyDoc').InterferenceDetectionManager,'IInterferenceDetectionMgr')
    try:
        mgr.TreatCoincidenceAsInterference=False;mgr.IgnoreHiddenBodies=False;mgr.IncludeMultibodyPartInterferences=True;rows=[]
        for raw in mgr.GetInterferences() or ():
            item=cast(raw,'IInterference');names=sorted(Path(cast(c,'IComponent2').GetPathName()).stem for c in item.Components or ())
            rows.append(dict(parts=names,volume_mm3=float(item.Volume)*1e9,expected_process_pair=False))
        if mgr.GetInterferenceCount()!=len(rows):raise RuntimeError('INTERFERENCE_RECORD_COUNT')
        if any(not row['expected_process_pair'] for row in rows):raise RuntimeError('UNEXPECTED_INTERFERENCE '+str(rows))
        return rows
    finally:mgr.Done()

def observe(app,model):
    cs=components(model);g=analytic(0,P);pts=g['points_m']
    checks=[(world(app,cs['left'],[A/1000,0,0])[:2],pts['P']),(world(app,cs['handle'],[H/1000,0,0])[:2],pts['P']),
            (world(app,cs['handle'],[(H+B)/1000,0,0])[:2],pts['C']),(world(app,cs['right'],[C/1000,0,0])[:2],pts['C']),
            (world(app,cs['handle'],[(H+K)/1000,0,0])[:2],pts['Q']),(world(app,cs['rod'],[0,0,0])[:2],pts['Q']),
            (world(app,cs['rod'],[L/1000,0,0])[:2],pts['E']),(world(app,cs['ram'],[0,0,0])[:2],pts['E'])]
    err=max(math.dist(a,b) for a,b in checks)*1000;health=snapshot(model)
    if err>.02 or not health['healthy'] or not cs['ground'].IsFixed() or any(c.IsFixed() for k,c in cs.items() if k!='ground'):raise RuntimeError('ASSEMBLY_CHECK '+str((err,health['healthy'])))
    return dict(max_closure_mm=err,health=health,interferences=collisions(model),topology='6R+1P, F=1,12 native mate features')

def close_own(app):
    rows=[(cast(d,'IModelDoc2').GetPathName(),cast(d,'IModelDoc2').GetTitle(),cast(d,'IModelDoc2').GetType()) for d in app.GetDocuments() or ()]
    for path,title,_ in sorted(rows,key=lambda row:row[2]!=2):
        if path and Path(path).resolve().is_relative_to(NATIVE) and app.GetOpenDocumentByName(path) is not None:app.CloseDoc(title)

def build(base,s):
    NATIVE.mkdir(exist_ok=True);s['parts']={}
    for name in ('ground','left','handle','right','rod','ram'):
        s['parts'][name]=part(base,name);w.atomic(OUT/'build_state.json',s);print('PART '+name,flush=True)
    if not ASM.exists():
        a=AssemblySession(base_session=base,visible=True);a.new_assembly();base.exercise_unsaved_title=a.model.GetTitle()
        cs={n:cast(a.add_component(str(NATIVE/(n+'.sldprt'))),'IComponent2') for n in s['parts']}
        for c in cs.values():a.clear_selection();c.Select4(False,None,False);a.assembly.UnfixComponent()
        transform(base.app,cs['ground'],0,[0,0,0]);a.fix_component(cs['ground']);v=analytic(0,P);pts=v['points_m']
        for name,angle,origin in [('left',v['beta_rad'],pts['A']),('handle',v['alpha_rad'],pts['H']),('right',v['gamma_rad'],pts['D']),('rod',v['rod_angle_rad'],pts['Q']),('ram',0,pts['E'])]:
            transform(base.app,cs[name],angle,[*origin,0])
        api.rebuild(a.model)
        def mate(kind,ca,fa,cb,fb,d=None,flip=False):
            return a.add_mate(kind,cast(cs[ca].GetCorresponding(fa),'IEntity'),cast(cs[cb].GetCorresponding(fb),'IEntity'),distance_mm=d,flip=flip)
        for name,z in (('left',-30),('handle',-18),('right',-6),('rod',6),('ram',18)):
            mate('distance','ground',plane(cs['ground'],2,-50),name,plane(cs[name],2,z),z+50,True)
        mate('distance','ground',plane(cs['ground'],0,X-15.2),'ram',plane(cs['ram'],0,-15),.2)
        for ca,xa,ra,cb,xb,rb in [('ground',0,6,'left',0,6.1),('left',A,3,'handle',H,3.1),('handle',H+B,3,'right',C,3.1),('ground',D,6,'right',0,6.1),('handle',H+K,3,'rod',0,3.1),('rod',L,3,'ram',0,3.1)]:
            mate('concentric',ca,cylinder(cs[ca],xa,0,ra),cb,cylinder(cs[cb],xb,0,rb))
        api.rebuild(a.model);s['initial']=observe(base.app,a.model);s['basic_mates_created']=len(a.mate_features)
        a.model.ShowNamedView2('*Front',1);a.model.ViewZoomtofit2()
        if not a.save(ASM)[0]:raise RuntimeError('ASSEMBLY_SAVE')
        base.exercise_unsaved_title=None
        from build_m4_cases_live import preview
        preview(a.model,OUT/'assembly.png');close_own(base.app)
    before=w.sha(ASM);m=cast(base.app.OpenDoc6(str(ASM),2,3,'',0,0),'IModelDoc2');s['reopened']=observe(base.app,m);close_own(base.app)
    if w.sha(ASM)!=before:raise RuntimeError('ASSEMBLY_READONLY_HASH')
    if not (OUT/'geometry_checkpoint.sldasm').exists():shutil.copyfile(ASM,OUT/'geometry_checkpoint.sldasm')
    s.update(stage='geometry_assembly_completed',finished_at=w.now(),assembly_sha256=before);w.atomic(OUT/'build_state.json',s)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--native-pid',type=int,required=True);args=parser.parse_args()
    s=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid);base=None;owned=False
    frozen=dict(sources=w.sources(),plan=w.sha(PLAN),source=w.sha(OUT/'source.jpeg'))
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if PENDING.exists():raise RuntimeError('ASSEMBLY_GUARD_ACTIVE')
            rows=processes();s['processes_before']=rows
            if [x['ProcessId'] for x in rows if x['Name'].lower()=='sldworks.exe']!=[args.native_pid]:raise RuntimeError('EXACT_PID_REQUIRED')
            if any(x['Name'].lower() not in ('sldworks.exe','python.exe') or x['Name'].lower()=='python.exe' and x['ProcessId']!=os.getpid() for x in rows):raise RuntimeError('OTHER_WORKER_OR_SOLVER')
            try:base=SWSession.attach_existing(args.native_pid,visible=True)
            except Exception:
                from win32com.client import Dispatch
                app=cast(Dispatch('SldWorks.Application'),'ISldWorks')
                if app.GetProcessID()!=args.native_pid:raise RuntimeError('COM_PID_MISMATCH')
                base=SWSession(visible=True,app=app)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with PENDING.open('x',encoding='utf-8') as f:json.dump(dict(worker=__file__,pid=args.native_pid,client_pid=os.getpid(),phase='six_bar_geometry',run=str(OUT)),f)
            owned=True;w.atomic(OUT/'geometry_source_binding.json',frozen);build(base,s)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('DOCUMENTS_REMAIN')
            if w.sources()!=frozen['sources'] or w.sha(PLAN)!=frozen['plan'] or w.sha(OUT/'source.jpeg')!=frozen['source']:raise RuntimeError('FROZEN_SOURCE_CHANGED')
            PENDING.rename(OUT/('geometry_completed_'+str(time.time_ns())+'.json'));owned=False;s['guard_retained']=False;w.atomic(OUT/'build_state.json',s)
            print(json.dumps(dict(stage=s['stage'],mates=s.get('basic_mates_created'),sha256=s['assembly_sha256']),ensure_ascii=False));return 0
    except Exception as ex:
        s.update(stage='needs_review',error=str(ex),traceback=traceback.format_exc())
        try:
            if owned and base is not None:
                if getattr(base,'exercise_unsaved_title',None):base.app.CloseDoc(base.exercise_unsaved_title)
                close_own(base.app)
                if not base.app.GetDocuments() and base.app.ActiveDoc is None:PENDING.rename(OUT/('geometry_failed_returned_closed_'+str(time.time_ns())+'.json'));owned=False
        except Exception as cleanup:s['cleanup_error']=str(cleanup)
        s['guard_retained']=owned;w.atomic(OUT/'build_state.json',s);print(s['traceback'],flush=True);return 1

if __name__=='__main__':raise SystemExit(main())
