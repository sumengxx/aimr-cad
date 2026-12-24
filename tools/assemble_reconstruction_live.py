"""Guarded reference assembly from JSON poses, mates and reviewed part evidence."""
import argparse,json,math,shutil,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools'),str(ROOT)]
from core import workflow_runner as w

def local_path(value):
    p=(ROOT/value).resolve()
    if not p.is_relative_to(ROOT):raise ValueError('WORKSPACE_BOUNDARY')
    return p

def load_plan(path):
    p=local_path(path);plan=w.read(p);rows={};ids=set()
    if ('part_run' in plan)==('part_runs' in plan):raise ValueError('ONE_PART_SOURCE_FORM_REQUIRED')
    sources=[local_path(v) for v in (plan['part_runs'] if 'part_runs' in plan else [plan['part_run']])]
    if not sources or len(set(sources))!=len(sources):raise ValueError('UNIQUE_PART_RUNS_REQUIRED')
    items=[]
    for source in sources:
        state=w.read(source)
        if state['stage'] not in ('completed','completed_with_rejections'):raise ValueError('COMPLETED_PART_RUN_REQUIRED')
        items.extend(state['items'])
    if len({r['id'] for r in items})!=len(items):raise ValueError('DUPLICATE_PART_ID')
    state={'items':items}
    accepted={r['id']:r for r in state['items'] if r['status']=='nominal_geometry_passed' and r['read_only_reopen_verified']}
    review=set(plan.get('reference_review_parts',[]))
    for row in state['items']:
        if row['id'] not in review:continue
        report=w.read(local_path(row['report']));v=report['validation'];d=row['observed']['drawing_requirements']
        warnings=[f for f in v['findings'] if f['severity'] in ('warning','error')]
        if (row['status']!='needs_review' or not row['read_only_reopen_verified'] or not v['ok'] or not v['verified']
                or not d['ok'] or not d['verified'] or not warnings
                or any(f['code']!='DRAWING_REQUIREMENT_UNVERIFIED' or f['requirement']['critical']
                       or f['requirement']['expected']['metric']!='manual' for f in warnings)):
            raise ValueError('REFERENCE_REVIEW_REQUIRES_ONLY_NONCRITICAL_MANUAL_ITEMS')
        accepted[row['id']]=row
    if not review.issubset(accepted):raise ValueError('UNKNOWN_REVIEW_PART')
    if not 1<=len(plan['components'])<=64:raise ValueError('COMPONENT_LIMIT')
    for c in plan['components']:
        if c['id'] in ids or not c['id'].isascii() or not c['id'].isalnum():raise ValueError('COMPONENT_ID')
        ids.add(c['id']);r=c['rotation'];a=c['at_mm']
        if len(r)!=9 or len(a)!=3 or not all(type(v) in (int,float) and math.isfinite(v) for v in r+a):raise ValueError('FINITE_POSE_REQUIRED')
        det=r[0]*(r[4]*r[8]-r[5]*r[7])-r[1]*(r[3]*r[8]-r[5]*r[6])+r[2]*(r[3]*r[7]-r[4]*r[6])
        if abs(det-1)>1e-8 or any(abs(sum(r[3*i+k]*r[3*j+k] for k in range(3))-(i==j))>1e-8 for i in range(3) for j in range(3)):raise ValueError('PROPER_ROTATION_REQUIRED')
        row=accepted[c['part_id']];native=local_path(row['native'])
        if w.sha(native)!=row['sha256']:raise ValueError('PART_SOURCE_CHANGED')
        rows[c['part_id']]=row
    if sum(bool(c['fixed']) for c in plan['components'])!=1:raise ValueError('ONE_FIXED_BASE_REQUIRED')
    if len({m['id'] for m in plan['mates']})!=len(plan['mates']):raise ValueError('DUPLICATE_MATE')
    for m in plan['mates']:
        if m['kind'] not in ('coincident','concentric','parallel','distance'):raise ValueError('MATE_KIND')
        for end in ('a','b'):
            if m[end]['component'] not in ids:raise ValueError('UNKNOWN_COMPONENT')
    return plan,rows,{str(v):w.sha(v) for v in [p,*sources]}

def classify_interferences(records,expected,tolerance=.02):
    wanted={frozenset(e['components']):e['volume_mm3'] for e in expected}
    if len(wanted)!=len(expected) or any(len(k)!=2 or not math.isfinite(v) or v<=0 for k,v in wanted.items()):raise ValueError('EXPLICIT_UNIQUE_OVERLAP_PAIRS_REQUIRED')
    seen=set();rows=[]
    for raw in records:
        key=frozenset(raw['components']);target=wanted.get(key)
        matched=target is not None and key not in seen and not raw['possible_only'] and abs(raw['volume_mm3']-target)<=tolerance
        if matched:seen.add(key)
        rows.append({**raw,'classification':'nominal_thread_envelope' if matched else 'unresolved_interference','expected_volume_mm3':target})
    return dict(count=len(rows),records=rows,thread_envelope_count=len(seen),unresolved_count=sum(r['classification']=='unresolved_interference' for r in rows),missing_expected_pairs=[sorted(k) for k in wanted if k not in seen],scope='All raw overlaps retained; matching nominal thread envelopes is not physical thread or tolerance acceptance.')

def observe_interferences(assembly,components,expected):
    from bridge.sw_session import cast
    names={str(c.Name2):key for key,c in components.items()};manager=cast(assembly.InterferenceDetectionManager,'IInterferenceDetectionMgr');rows=[]
    try:
        manager.TreatCoincidenceAsInterference=False;manager.IgnoreHiddenBodies=False;manager.IncludeMultibodyPartInterferences=True
        for raw in manager.GetInterferences() or ():
            item=cast(raw,'IInterference');rows.append(dict(components=[names[str(cast(c,'IComponent2').Name2)] for c in item.Components or ()],volume_mm3=float(item.Volume)*1e9,possible_only=bool(item.IsPossibleInterference)))
        if manager.GetInterferenceCount()!=len(rows):raise RuntimeError('INCOMPLETE_INTERFERENCE_RECORDS')
    finally:manager.Done()
    result=classify_interferences(rows,expected)
    if result['unresolved_count'] or result['missing_expected_pairs']:raise RuntimeError('UNEXPECTED_INTERFERENCE: '+str(result))
    return result

def main():
    ap=argparse.ArgumentParser();ap.add_argument('plan');ap.add_argument('--native-pid',type=int);ap.add_argument('--output',required=True);ap.add_argument('--delivery');ap.add_argument('--check-only',action='store_true');args=ap.parse_args()
    plan,rows,bindings=load_plan(args.plan)
    if args.check_only:print(f"{len(plan['components'])} poses, {len(plan['mates'])} mate specifications valid; no CAD access");return 0
    out=local_path(args.output);dest=local_path(args.delivery)
    if not out.is_relative_to(ROOT/'output/reconstruction') or not dest.is_relative_to(ROOT/'deliverables'):raise ValueError('OUTPUT_BOUNDARY')
    out.mkdir(parents=True,exist_ok=False);dest.mkdir(parents=True,exist_ok=False);parts=dest/'parts';parts.mkdir()
    for key,row in rows.items():shutil.copyfile(row['native'],parts/(key+'.sldprt'))
    shutil.copyfile(__file__,out/'worker.py');w.atomic(out/'plan.json',plan)
    source=w.sources();worker_sha=w.sha(__file__);w.atomic(out/'source_manifest.json',dict(sources=source,worker_sha256=worker_sha,input_bindings=bindings))
    state=dict(stage='prepared',started_at=w.now(),pid=args.native_pid,source_digest=w.digest(source),mates_applied=[],engineering_accepted=False,mechanical_status='not_run',open_requirements=plan['open_requirements'],reference_review_parts=plan.get('reference_review_parts',[]))
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
            from m3_native_guard import require_clear
            from bridge.sw_session import SWSession,cast
            from assembly.session import AssemblySession
            from assembly.mate_references import ComponentFaceIndex
            from assembly.verification import _point
            from build_pump_core_live import close_owned
            from core import api_functions as api
            import pythoncom
            from win32com.client import VARIANT
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('PENDING_NATIVE_REQUIRES_REVIEW')
            base=SWSession.attach_existing(args.native_pid,visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with pending.open('x',encoding='utf8') as f:json.dump(dict(token=uuid4().hex,run=str(out),pid=args.native_pid),f)
            s=AssemblySession(visible=True,base_session=base);s.new_assembly();components={};paths={}
            state.update(stage='assembling',owned_title=s.model.GetTitle());w.atomic(out/'state.json',state)
            utility=cast(s.app.GetMathUtility(),'IMathUtility')
            for c in plan['components']:
                p=parts/(c['part_id']+'.sldprt');comp=cast(s.add_component(str(p)),'IComponent2');s.clear_selection()
                if comp.IsFixed():
                    if not comp.Select4(False,None,False):raise RuntimeError('UNFIX_SELECTION')
                    s.assembly.UnfixComponent();s.clear_selection()
                comp.Transform2=cast(utility.CreateTransform(VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,c['rotation']+[v/1000 for v in c['at_mm']]+[1,0,0,0])),'IMathTransform')
                components[c['id']]=comp;paths[c['id']]=p
                if c['fixed'] and not s.fix_component(comp):raise RuntimeError('FIX_BASE_FAILED')
            refs={key:ComponentFaceIndex(c) for key,c in components.items()}
            def snapshot():
                obs=[]
                for c in plan['components']:
                    comp=components[c['id']];t=cast(comp.Transform2,'IMathTransform');data=list(t.ArrayData)
                    if max(abs(a-b) for a,b in zip(data[:9],c['rotation']))>1e-5 or math.dist([v*1000 for v in _point(s.app,[0,0,0],t)],c['at_mm'])>.01:raise RuntimeError('DRAWING_POSE_CHANGED: '+c['id'])
                    if Path(comp.GetPathName()).resolve()!=paths[c['id']].resolve():raise RuntimeError('DEPENDENCY_CHANGED')
                    obs.append(dict(id=c['id'],transform=data,fixed=bool(comp.IsFixed()),constraint_status=int(comp.GetConstrainedStatus())))
                    if obs[-1]['fixed']!=c['fixed'] or obs[-1]['constraint_status'] not in (2,3):raise RuntimeError('INVALID_CONSTRAINT_STATUS')
                mates=[];f=cast(s.model.FirstFeature(),'IFeature')
                while f is not None:
                    if f.GetTypeName2()=='MateGroup':
                        child=cast(f.GetFirstSubFeature(),'IFeature')
                        while child is not None:
                            raw=child.GetSpecificFeature2()
                            if raw is not None:
                                mate=cast(raw,'IMate2');mates.append(dict(name=str(child.Name),type=int(mate.Type),entities=int(mate.GetMateEntityCount())))
                            child=cast(child.GetNextSubFeature(),'IFeature')
                    f=cast(f.GetNextFeature(),'IFeature')
                if len(mates)!=len(plan['mates']) or any(m['entities']!=2 for m in mates):raise RuntimeError('NATIVE_MATE_COUNT')
                return dict(components=obs,mates=mates,interference=observe_interferences(s.assembly,components,plan.get('expected_thread_overlaps',[])))
            for m in plan['mates']:
                state.update(stage='mating',current_mate=m['id']);w.atomic(out/'state.json',state)
                s.app.ActivateDoc2(s.model.GetTitle(),False,0)
                feature=s.add_mate(m['kind'],refs[m['a']['component']].entity(m['a']),refs[m['b']['component']].entity(m['b']),flip=m.get('flip',False),distance_mm=m.get('distance_mm'))
                api.set_feature_name(feature,m['id']);state['mates_applied'].append(m['id']);print(m['id']+': applied',flush=True)
            api.rebuild(s.model);before=snapshot();w.atomic(out/'before_save.json',before)
            path=dest/'assembly.sldasm'
            if not s.save(path)[0]:raise RuntimeError('ASSEMBLY_SAVE_FAILED')
            sha=w.sha(path);state.update(saved=str(path),sha256=sha);w.atomic(out/'state.json',state)
            from run_reconstruct import preview
            preview(s.model,dest/'assembly.png');close_owned(s.app,path,set(paths.values()))
            raw=base.app.OpenDoc6(str(path),2,3,'',0,0);s.model=cast(raw,'IModelDoc2');s.assembly=cast(raw,'IAssemblyDoc')
            if s.model is None:raise RuntimeError('REOPEN_FAILED')
            components={str(cast(c,'IComponent2').Name2):cast(c,'IComponent2') for c in s.assembly.GetComponents(True) or ()}
            if len(components)!=len(plan['components']):raise RuntimeError('REOPEN_COMPONENT_COUNT')
            by_path={key:[] for key in paths}
            for spec in plan['components']:
                candidates=[c for c in components.values() if Path(c.GetPathName()).resolve()==paths[spec['id']].resolve()]
                wanted=spec['at_mm'];found=[c for c in candidates if math.dist([v*1000 for v in _point(s.app,[0,0,0],cast(c.Transform2,'IMathTransform'))],wanted)<.01]
                if len(found)!=1:raise RuntimeError('REOPEN_INSTANCE_IDENTITY')
                by_path[spec['id']]=found[0]
            components=by_path;after=snapshot();w.atomic(out/'after_reopen.json',after);close_owned(s.app,path,set(paths.values()))
            if w.sha(path)!=sha or any(w.sha(parts/(key+'.sldprt'))!=row['sha256'] for key,row in rows.items()):raise RuntimeError('NATIVE_FILES_CHANGED')
            if source!=w.sources() or w.sha(__file__)!=worker_sha or any(w.sha(p)!=h for p,h in bindings.items()):raise RuntimeError('INPUT_OR_IMPLEMENTATION_CHANGED')
            state.update(stage='completed_reference_scope',finished_at=w.now(),component_count=len(plan['components']),native_mate_count=len(plan['mates']),static_interference=after['interference'],read_only_reopen_verified=True,open_documents=[])
            w.atomic(out/'state.json',state);w.atomic(dest/'evidence.json',state);w.atomic(dest/'plan.json',plan);w.atomic(dest/'manifest.json',dict(files=w.inventory(dest)))
            pending.rename(out/'native_operation_completed.json');print('Reference assembly saved/reopened; '+str(after['interference']),flush=True)
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc());w.atomic(out/'state.json',state);print(state['error'],flush=True);return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
