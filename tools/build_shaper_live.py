"""Guarded, resumable six-part shaper geometry; no Motion/structural solve."""
import argparse,json,math,os,site,sys,time,traceback,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w,api_functions as api
from core.shaper_kinematics import state as motion
from core.slider_crank import capsule
from core.native_feature_state import snapshot
from bridge.sw_session import SWSession,cast
from assembly.session import AssemblySession
from assembly.verification import _faces,interference
from build_slider_crank_live import plane,transform,world
from probe_motion_live import processes
OUT=ROOT/'output/motion_practice/shaper_20261029';NATIVE=OUT/'native';ASM=NATIVE/'shaper.sldasm'
PLAN=ROOT/'examples/shaper_practice.json';PENDING=ROOT/'output/assembly_reconstruction/native_call_pending.json'
P=w.read(PLAN)['parameters'];MM={k:v*1000 for k,v in P.items() if k.endswith('_m')}
R,D,L,ROD,H=(MM[k] for k in ('r_m','d_m','lever_m','rod_m','height_m'))
LOW=D-R-15;HIGH=D+R+15


def rect(x,y,wid,hei):return dict(type='rect',x=x,y=y,w=wid,h=hei)
def circle(x,y,r):return dict(type='circle',cx=x,cy=y,r=r)
def shifted(profile,x):
    result=json.loads(json.dumps(profile));result['start'][0]+=x
    for seg in result['segments']:
        seg['to'][0]+=x
        if 'center' in seg:seg['center'][0]+=x
    return result


def cylinder(c,x,y,r):
    found=[]
    for f,s in _faces(c):
        if s.IsCylinder():
            a=list(s.CylinderParams)
            if abs(a[0]*1000-x)<.001 and abs(a[1]*1000-y)<.001 and abs(a[6]*1000-r)<.001:found.append(f)
    if len(found)!=1:raise RuntimeError('CYLINDER_IDENTITY '+str((c.Name2,x,y,r,len(found))))
    return found[0]


def expected_volume(name):
    cap=lambda length,r:2*r*length+math.pi*r*r
    return dict(ground=560*(H+75)*10+math.pi*25*28+math.pi*36*16+20*50*60+2*375*9.8*16,
                crank=(cap(R,9)-math.pi*6.1**2)*6+math.pi*9*18,
                block=(20*9.8-math.pi*3.1**2)*8,
                lever=(cap(L,14)-math.pi*5.1**2-cap(HIGH-LOW,5))*12+math.pi*9*12,
                rod=(cap(ROD,7)-math.pi*3.1**2)*6+math.pi*9*14,
                ram=(40*30-math.pi*3.1**2)*12)[name]


def check_part(model,name):
    volume=api.volume_m3(model)*1e9;health=snapshot(model);bodies=api.body_count(model)
    if bodies!=1 or abs(volume-expected_volume(name))>.05 or not health['healthy']:
        raise RuntimeError('PART_CHECK '+str((name,volume,expected_volume(name),bodies,health['healthy'])))
    return dict(volume_mm3=volume,expected_volume_mm3=expected_volume(name),bodies=bodies,health=health)


def part(base,name):
    path=NATIVE/(name+'.sldprt');existed=path.exists()
    if not existed:
        model=base.new_part();base.exercise_unsaved_title=model.GetTitle()
        def boss(profile,depth,start,label):
            ft=api.extrude_profile_at(model,'front',profile,depth,start);ft.Name=label;api.rebuild(model)
        def cut(profile,depth,start,label):
            ft=api.cut_profile_from_plane(model,'front',profile,depth_mm=depth,start_mm=start);ft.Name=label;api.rebuild(model)
        if name=='ground':
            boss(rect(-190,-35,560,H+75),10,-20,'Foundation')
            boss(circle(0,0,5),28,-10,'LeverPivot_A')
            boss(circle(0,D,6),16,-10,'CrankPivot_C')
            boss(rect(335,H-25,20,50),60,-10,'GuideSupport')
            boss(rect(-40,H-25,385,9.8),16,32,'LowerGuide')
            boss(rect(-40,H+15.2,385,9.8),16,32,'UpperGuide')
        elif name=='crank':
            boss(capsule(R,9),6,0,'Crank_CB');cut(circle(0,0,6.1),6,6,'Bore_C');boss(circle(R,0,3),18,6,'Pin_B')
        elif name=='block':
            boss(rect(-10,-4.9,20,9.8),8,8,'SlidingBlock_B');cut(circle(0,0,3.1),8,16,'Bore_B')
        elif name=='lever':
            boss(capsule(L,14),12,6,'SlottedLever_AP');cut(circle(0,0,5.1),12,18,'Bore_A')
            cut(shifted(capsule(HIGH-LOW,5),LOW),12,18,'WorkingSlot');boss(circle(L,0,3),12,18,'Pin_P')
        elif name=='rod':
            boss(capsule(ROD,7),6,24,'ConnectingRod_PR');cut(circle(0,0,3.1),6,30,'Bore_P');boss(circle(ROD,0,3),14,30,'Pin_R')
        else:
            boss(rect(-20,-15,40,30),12,32,'Ram_R');cut(circle(0,0,3.1),12,44,'Bore_R')
        colors=dict(ground=[.58,.63,.68],crank=[.9,.25,.12],block=[.35,.65,.85],lever=[.95,.65,.12],rod=[.2,.65,.45],ram=[.15,.45,.85])
        model.MaterialPropertyValues=colors[name]+[1.,.8,.4,.3,0.,0.]
        check_part(model,name)
        if not base.save_as(path):raise RuntimeError('PART_SAVE '+name)
        base.app.CloseDoc(model.GetTitle());base.exercise_unsaved_title=None
    before=w.sha(path);model=cast(base.app.OpenDoc6(str(path),1,3,'',0,0),'IModelDoc2');result=check_part(model,name);base.app.CloseDoc(model.GetTitle())
    if w.sha(path)!=before:raise RuntimeError('PART_READONLY_HASH_CHANGED')
    return dict(path=str(path),sha256=before,reopened=result,mode='reused_existing' if existed else 'created_native')


def components(model):
    return {Path(cast(c,'IComponent2').GetPathName()).stem:cast(c,'IComponent2') for c in cast(model,'IAssemblyDoc').GetComponents(True) or ()}


def observe(app,model):
    cs=components(model);s=motion(0,P)
    points=dict(A=world(app,cs['lever'],[0,0,0]),C=world(app,cs['crank'],[0,0,0]),
                B=world(app,cs['crank'],[R/1000,0,0]),Bblock=world(app,cs['block'],[0,0,0]),
                P=world(app,cs['lever'],[L/1000,0,0]),Prod=world(app,cs['rod'],[0,0,0]),
                R=world(app,cs['rod'],[ROD/1000,0,0]),Rram=world(app,cs['ram'],[0,0,0]))
    pairs=[(points['A'][:2],(0,0)),(points['C'][:2],(0,D/1000)),(points['B'][:2],points['Bblock'][:2]),
           (points['P'][:2],points['Prod'][:2]),(points['R'][:2],points['Rram'][:2]),(points['Rram'][:2],s['R_m']),
           (points['B'][:2],s['B_m']),(points['P'][:2],s['P_m'])]
    error=max(math.dist(a,b) for a,b in pairs)*1000;health=snapshot(model)
    if error>.02 or not health['healthy'] or not cs['ground'].IsFixed() or any(c.IsFixed() for n,c in cs.items() if n!='ground'):
        raise RuntimeError('ASSEMBLY_CHECK '+str((error,health['healthy'],points)))
    return dict(points_m=points,max_closure_mm=error,health=health,fixed={n:bool(c.IsFixed()) for n,c in cs.items()},
                interference=interference(cast(model,'IAssemblyDoc')))


def close_own(app):
    docs=[cast(d,'IModelDoc2') for d in app.GetDocuments() or ()]
    rows=[(d.GetPathName(),d.GetTitle(),d.GetType()) for d in docs]
    for path,title,_ in sorted(rows,key=lambda r:r[2]!=2):
        if path and Path(path).resolve().is_relative_to(NATIVE) and app.GetOpenDocumentByName(path) is not None:app.CloseDoc(title)


def build(base,receipt):
    NATIVE.mkdir(exist_ok=True);receipt['parts']={}
    for name in ('ground','crank','block','lever','rod','ram'):
        receipt['parts'][name]=part(base,name);w.atomic(OUT/'build_state.json',receipt);print('PART '+name,flush=True)
    if not ASM.exists():
        session=AssemblySession(base_session=base,visible=True);session.new_assembly();base.exercise_unsaved_title=session.model.GetTitle()
        cs={name:cast(session.add_component(str(NATIVE/(name+'.sldprt'))),'IComponent2') for name in receipt['parts']}
        for name,c in cs.items():
            session.clear_selection();c.Select4(False,None,False);session.assembly.UnfixComponent()
        transform(base.app,cs['ground'],0,[0,0,0]);session.fix_component(cs['ground'])
        s=motion(0,P)
        transform(base.app,cs['crank'],s['theta_rad'],[0,D/1000,0])
        transform(base.app,cs['lever'],s['lever_angle_rad'],[0,0,0]);transform(base.app,cs['block'],s['lever_angle_rad'],[*s['B_m'],0])
        transform(base.app,cs['rod'],s['rod_angle_rad'],[*s['P_m'],0]);transform(base.app,cs['ram'],0,[*s['R_m'],0]);api.rebuild(session.model)
        def mate(kind,ca,fa,cb,fb,d=None,flip=False):
            return session.add_mate(kind,cast(cs[ca].GetCorresponding(fa),'IEntity'),cast(cs[cb].GetCorresponding(fb),'IEntity'),distance_mm=d,flip=flip)
        for name,z in (('crank',0),('block',8),('lever',6),('rod',24),('ram',32)):
            mate('distance','ground',plane(cs['ground'],2,-20),name,plane(cs[name],2,z),20+z,True)
        mate('distance','ground',plane(cs['ground'],1,H-15.2),'ram',plane(cs['ram'],1,-15),.2)
        mate('distance','lever',plane(cs['lever'],1,-5),'block',plane(cs['block'],1,-4.9),.1)
        for ca,xa,ya,ra,cb,xb,yb,rb in [('ground',0,D,6,'crank',0,0,6.1),('ground',0,0,5,'lever',0,0,5.1),
                  ('crank',R,0,3,'block',0,0,3.1),('lever',L,0,3,'rod',0,0,3.1),('rod',ROD,0,3,'ram',0,0,3.1)]:
            mate('concentric',ca,cylinder(cs[ca],xa,ya,ra),cb,cylinder(cs[cb],xb,yb,rb))
        api.rebuild(session.model);receipt['initial']=observe(base.app,session.model);receipt['native_mates_created']=len(session.mate_features)
        if receipt['initial']['interference']['count']!=0:raise RuntimeError('INITIAL_INTERFERENCE')
        if not session.save(ASM)[0]:raise RuntimeError('ASSEMBLY_SAVE_FAILED')
        base.exercise_unsaved_title=None
        from build_m4_cases_live import preview
        preview(session.model,OUT/'assembly.png');close_own(base.app)
    before=w.sha(ASM);model=cast(base.app.OpenDoc6(str(ASM),2,3,'',0,0),'IModelDoc2');receipt['reopened']=observe(base.app,model);close_own(base.app)
    if w.sha(ASM)!=before:raise RuntimeError('ASSEMBLY_REOPEN_HASH_CHANGED')
    if not (OUT/'geometry_checkpoint.sldasm').exists():shutil.copyfile(ASM,OUT/'geometry_checkpoint.sldasm')
    receipt.update(stage='native_geometry_completed',finished_at=w.now(),assembly_sha256=before,native_motion='not_run');w.atomic(OUT/'build_state.json',receipt)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--native-pid',type=int,required=True);args=parser.parse_args()
    receipt=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid);base=None;owned=False
    frozen=dict(sources=w.sources(),plan=w.sha(PLAN),source=w.sha(OUT/'source.jpg'))
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if PENDING.exists():raise RuntimeError('ASSEMBLY_GUARD_ACTIVE')
            rows=processes();receipt['processes_before']=rows
            if [r['ProcessId'] for r in rows if r['Name'].lower()=='sldworks.exe']!=[args.native_pid]:raise RuntimeError('EXACT_PID_REQUIRED')
            if any(r['Name'].lower() not in ('sldworks.exe','python.exe') or r['Name'].lower()=='python.exe' and r['ProcessId']!=os.getpid() for r in rows):raise RuntimeError('OTHER_WORKER_OR_SOLVER')
            try:base=SWSession.attach_existing(args.native_pid,visible=True)
            except Exception:
                from win32com.client import Dispatch
                app=cast(Dispatch('SldWorks.Application'),'ISldWorks')
                if app.GetProcessID()!=args.native_pid:raise RuntimeError('COM_PID_MISMATCH')
                base=SWSession(visible=True,app=app)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with PENDING.open('x',encoding='utf-8') as f:json.dump(dict(worker=__file__,pid=args.native_pid,client_pid=os.getpid(),phase='shaper_geometry',run=str(OUT)),f)
            owned=True;w.atomic(OUT/'geometry_source_binding.json',frozen);build(base,receipt)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('DOCUMENTS_REMAIN')
            if w.sources()!=frozen['sources'] or w.sha(PLAN)!=frozen['plan'] or w.sha(OUT/'source.jpg')!=frozen['source']:raise RuntimeError('FROZEN_INPUT_CHANGED')
            PENDING.rename(OUT/('geometry_completed_'+str(time.time_ns())+'.json'));owned=False;receipt['guard_retained']=False;w.atomic(OUT/'build_state.json',receipt)
            print(json.dumps(dict(stage=receipt['stage'],mates=receipt.get('native_mates_created'),sha256=receipt['assembly_sha256']),ensure_ascii=False));return 0
    except Exception as exc:
        receipt.update(stage='needs_review',error=str(exc),traceback=traceback.format_exc())
        try:
            if owned and base is not None:
                if getattr(base,'exercise_unsaved_title',None):base.app.CloseDoc(base.exercise_unsaved_title)
                close_own(base.app)
                if not base.app.GetDocuments() and base.app.ActiveDoc is None:PENDING.rename(OUT/('geometry_failed_returned_closed_'+str(time.time_ns())+'.json'));owned=False
        except Exception as cleanup:receipt['cleanup_error']=str(cleanup)
        receipt['guard_retained']=owned;w.atomic(OUT/'build_state.json',receipt);print(receipt['traceback'],flush=True);return 1


if __name__=='__main__':raise SystemExit(main())
