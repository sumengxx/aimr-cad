"""Owned offset press + two feed rolls + strip; geometry/basic joints only."""
import argparse,json,math,os,site,sys,time,traceback,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w,api_functions as api
from core.press_feed_kinematics import state as analytic
from core.slider_crank import capsule
from core.native_feature_state import snapshot
from bridge.sw_session import SWSession,cast
from assembly.session import AssemblySession
from assembly.verification import _faces
from build_slider_crank_live import plane,transform,world
from probe_motion_live import processes
OUT=ROOT/'output/motion_practice/press_feed_20261029';NATIVE=OUT/'native';ASM=NATIVE/'press_feed.sldasm'
PLAN=ROOT/'examples/press_feed_practice.json';PENDING=ROOT/'output/assembly_reconstruction/native_call_pending.json'
P=w.read(PLAN)['parameters'];R=P['r_m']*1000;L=P['l_m']*1000;E=P['offset_m']*1000;ST=P['sheet_top_y_m']*1000;SB=ST-2;U=ST+20;D=SB-20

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
    return dict(ground=440*330*10+math.pi*36*(16+2*57.5)+2*10*15*50+2*120*10*20+(60*55-10.2**2)*(SB+250),
                crank=(cap(R,9)-math.pi*6.1**2)*6+math.pi*9*16,
                rod=(cap(L,7)-math.pi*3.1**2)*6+math.pi*9*17,
                punch=(30*40+10*55-math.pi*3.1**2)*10,
                upper=(math.pi*(20**2-6.1**2))*35,lower=(math.pi*(20**2-6.1**2))*35,
                stock=400*2*30)[name]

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
            boss(rect(-340,-260,440,330),10,-50,'BackFrame')
            boss(circle(0,0,6),16,-40,'CrankBearing')
            for y,label in ((U,'UpperRollBearing'),(D,'LowerRollBearing')):boss(circle(-100,y,6),57.5,-40,label)
            for x,label in ((E-25.2,'Left'),(E+15.2,'Right')):
                boss(rect(x,-195,10,15),50,-40,label+'GuidePost');boss(rect(x,-185,10,125),20,-10,label+'Guide')
            boss(rect(E-30,-250,60,SB+250),55,-40,'DieBlock')
            cut(rect(E-5.1,-250,10.2,SB+250),10.2,5.1,'DieOpening')
        elif name=='crank':
            boss(capsule(R,9),6,-30,'Crank_OA');cut(circle(0,0,6.1),6,-24,'Bore_O');boss(circle(R,0,3),16,-24,'Pin_A')
        elif name=='rod':
            boss(capsule(L,7),6,-18,'Rod_AB');cut(circle(0,0,3.1),6,-12,'Bore_A');boss(circle(L,0,3),17,-12,'Pin_B')
        elif name=='punch':
            boss(rect(-15,-25,30,40),10,-5,'PunchSlide');boss(rect(-5,-80,10,55),10,-5,'PunchTool')
            cut(circle(0,0,3.1),10,5,'Bore_B')
        elif name in ('upper','lower'):
            boss(circle(0,0,20),35,-17.5,'FeedRoll_D40');cut(circle(0,0,6.1),35,17.5,'RollBearingBore')
        else:boss(rect(0,0,400,2),30,-15,'RigidStrip_400x30x2')
        colors=dict(ground=[.6,.64,.69],crank=[.9,.3,.12],rod=[.95,.7,.15],punch=[.18,.5,.85],upper=[.2,.65,.5],lower=[.2,.65,.5],stock=[.85,.45,.18])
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
            rows.append(dict(parts=names,volume_mm3=float(item.Volume)*1e9,expected_process_pair=names==['punch','stock']))
        if mgr.GetInterferenceCount()!=len(rows):raise RuntimeError('INTERFERENCE_RECORD_COUNT')
        if any(not row['expected_process_pair'] for row in rows):raise RuntimeError('UNEXPECTED_INTERFERENCE '+str(rows))
        return rows
    finally:mgr.Done()

def observe(app,model):
    cs=components(model);s=analytic(0,P)['press']
    pts=dict(O=world(app,cs['crank'],[0,0,0]),A=world(app,cs['crank'],[R/1000,0,0]),
             Arod=world(app,cs['rod'],[0,0,0]),B=world(app,cs['rod'],[L/1000,0,0]),
             Bpunch=world(app,cs['punch'],[0,0,0]),stock=world(app,cs['stock'],[0,0,0]))
    pairs=[(pts['O'][:2],(0,0)),(pts['A'][:2],s['A_m']),(pts['A'][:2],pts['Arod'][:2]),(pts['B'][:2],pts['Bpunch'][:2]),(pts['Bpunch'][:2],s['B_m']),(pts['stock'][:2],(-.3,SB/1000))]
    err=max(math.dist(a,b) for a,b in pairs)*1000;health=snapshot(model)
    if err>.02 or not health['healthy'] or not cs['ground'].IsFixed() or any(c.IsFixed() for n,c in cs.items() if n!='ground'):raise RuntimeError('ASSEMBLY_CHECK '+str((err,health['healthy'])))
    return dict(points_m=pts,max_closure_mm=err,health=health,interferences=collisions(model),coupling_state='basic_joints_only; gear/rack coupling still required')

def close_own(app):
    rows=[(cast(d,'IModelDoc2').GetPathName(),cast(d,'IModelDoc2').GetTitle(),cast(d,'IModelDoc2').GetType()) for d in app.GetDocuments() or ()]
    for path,title,_ in sorted(rows,key=lambda row:row[2]!=2):
        if path and Path(path).resolve().is_relative_to(NATIVE) and app.GetOpenDocumentByName(path) is not None:app.CloseDoc(title)

def build(base,s):
    NATIVE.mkdir(exist_ok=True);s['parts']={}
    for name in ('ground','crank','rod','punch','upper','lower','stock'):
        s['parts'][name]=part(base,name);w.atomic(OUT/'build_state.json',s);print('PART '+name,flush=True)
    if not ASM.exists():
        a=AssemblySession(base_session=base,visible=True);a.new_assembly();base.exercise_unsaved_title=a.model.GetTitle()
        cs={n:cast(a.add_component(str(NATIVE/(n+'.sldprt'))),'IComponent2') for n in s['parts']}
        for c in cs.values():a.clear_selection();c.Select4(False,None,False);a.assembly.UnfixComponent()
        transform(base.app,cs['ground'],0,[0,0,0]);a.fix_component(cs['ground']);v=analytic(0,P)['press']
        transform(base.app,cs['crank'],v['theta_rad'],[0,0,0]);transform(base.app,cs['rod'],v['rod_angle_rad'],[*v['A_m'],0]);transform(base.app,cs['punch'],0,[*v['B_m'],0])
        transform(base.app,cs['upper'],0,[-.1,U/1000,0]);transform(base.app,cs['lower'],0,[-.1,D/1000,0]);transform(base.app,cs['stock'],0,[-.3,SB/1000,0]);api.rebuild(a.model)
        def mate(kind,ca,fa,cb,fb,d=None,flip=False):
            return a.add_mate(kind,cast(cs[ca].GetCorresponding(fa),'IEntity'),cast(cs[cb].GetCorresponding(fb),'IEntity'),distance_mm=d,flip=flip)
        for name,z in (('crank',-30),('rod',-18),('punch',-5),('upper',-17.5),('lower',-17.5),('stock',-15)):
            mate('distance','ground',plane(cs['ground'],2,-50),name,plane(cs[name],2,z),z+50,True)
        mate('distance','ground',plane(cs['ground'],0,E-15.2),'punch',plane(cs['punch'],0,-15),.2)
        mate('coincident','ground',plane(cs['ground'],1,SB),'stock',plane(cs['stock'],1,0))
        for ca,xa,ya,ra,cb,xb,yb,rb in [('ground',0,0,6,'crank',0,0,6.1),('crank',R,0,3,'rod',0,0,3.1),('rod',L,0,3,'punch',0,0,3.1),
                   ('ground',-100,U,6,'upper',0,0,6.1),('ground',-100,D,6,'lower',0,0,6.1)]:
            mate('concentric',ca,cylinder(cs[ca],xa,ya,ra),cb,cylinder(cs[cb],xb,yb,rb))
        api.rebuild(a.model);s['initial']=observe(base.app,a.model);s['basic_mates_created']=len(a.mate_features)
        if not a.save(ASM)[0]:raise RuntimeError('ASSEMBLY_SAVE')
        base.exercise_unsaved_title=None
        from build_m4_cases_live import preview
        preview(a.model,OUT/'assembly.png');close_own(base.app)
    before=w.sha(ASM);m=cast(base.app.OpenDoc6(str(ASM),2,3,'',0,0),'IModelDoc2');s['reopened']=observe(base.app,m);close_own(base.app)
    if w.sha(ASM)!=before:raise RuntimeError('ASSEMBLY_READONLY_HASH')
    if not (OUT/'geometry_checkpoint.sldasm').exists():shutil.copyfile(ASM,OUT/'geometry_checkpoint.sldasm')
    s.update(stage='basic_geometry_completed_mechanical_coupling_pending',finished_at=w.now(),assembly_sha256=before);w.atomic(OUT/'build_state.json',s)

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
            with PENDING.open('x',encoding='utf-8') as f:json.dump(dict(worker=__file__,pid=args.native_pid,client_pid=os.getpid(),phase='press_feed_geometry',run=str(OUT)),f)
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
