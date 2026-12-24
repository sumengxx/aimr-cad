"""Portable eight-component pump-core reference assembly, with real native mates."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import shutil
import site
import sys
import traceback
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from parts import pump_core as core
from assembly.mate_references import ComponentFaceIndex


def source_parts():
    root=ROOT/'output/assembly_reconstruction/pump_20261026'
    first={p['id']:p for p in w.read(root/'live_parts_1/state.json')['parts']}
    driver=w.read(root/'second_batch/driver_candidate_verification.json')
    cover=w.read(root/'cover_main/live_3/state.json')
    gears={p['id']:p for p in w.read(root/'gears/live_1/state.json')['parts']}
    body=w.read(w.read(ROOT/'output/p5_pump_fresh/latest_result.json')['report'])
    from core import artifacts
    manifest=Path(body['artifact_manifest'])
    if not artifacts.verify_manifest(manifest)['ok']:raise ValueError('BODY_ARTIFACT_CHANGED')
    body_hash=next(f['sha256'] for f in w.read(manifest)['files'] if f['role']=='sldprt')
    expected={2:body_hash,4:cover['native_sha256'],1:driver['native_sha256'],7:first[7]['native_sha256'],
              3:gears[3]['native_sha256'],6:gears[6]['native_sha256'],5:first[5]['native_sha256']}
    selected={2:body['saved'],4:cover['native'],1:driver['original_native'],7:first[7]['native'],
            3:gears[3]['native'],6:gears[6]['native'],5:first[5]['native']}
    if any(w.sha(path)!=expected[n] for n,path in selected.items()):raise ValueError('COMPONENT_SOURCE_CHANGED')
    return selected


def entity(component,spec):
    """Uncached compatibility entry point for isolated diagnostics."""
    return ComponentFaceIndex(component).entity(spec)


def snapshot(session,paths):
    from bridge.sw_session import cast
    from assembly.verification import _point,interference
    components=[cast(c,'IComponent2') for c in session.assembly.GetComponents(True) or ()]
    if len(components)!=8:raise RuntimeError('CORE_COMPONENT_COUNT')
    reverse={Path(p).resolve():n for n,p in paths.items()};poses=core.poses();rows=[]
    for c in components:
        path=Path(c.GetPathName()).resolve()
        if path not in reverse:raise RuntimeError('UNEXPECTED_COMPONENT_REFERENCE')
        n=reverse[path];t=cast(c.Transform2,'IMathTransform');origin=[v*1000 for v in _point(session.app,[0,0,0],t)]
        if math.dist(origin,poses[n]['at'])>.01:raise RuntimeError('COMPONENT_ORIGIN_CHANGED: '+str(n)+' '+str(origin))
        rows.append(dict(id=n,name=str(c.Name2),path=str(path),origin_mm=origin,transform=list(t.ArrayData),
                         fixed=bool(c.IsFixed()),constraint_status=int(c.GetConstrainedStatus())))
        if rows[-1]['constraint_status'] not in (2,3):raise RuntimeError('INVALID_NATIVE_CONSTRAINT_STATUS: '+str(rows[-1]))
    mates=[];f=cast(session.model.FirstFeature(),'IFeature')
    while f is not None:
        if f.GetTypeName2()=='MateGroup':
            child=cast(f.GetFirstSubFeature(),'IFeature')
            while child is not None:
                raw=child.GetSpecificFeature2()
                if raw is not None:
                    m=cast(raw,'IMate2');mates.append(dict(name=str(child.Name),type=int(m.Type),entities=int(m.GetMateEntityCount())))
                child=cast(child.GetNextSubFeature(),'IFeature')
        f=cast(f.GetNextFeature(),'IFeature')
    wanted=Counter({'concentric':1,'coincident':0,'parallel':3,'distance':5}[m['kind']] for m in core.mates())
    if len(mates)!=17 or Counter(m['type'] for m in mates)!=wanted or any(m['entities']!=2 for m in mates):raise RuntimeError('NATIVE_MATE_READBACK_MISMATCH')
    return dict(components=rows,mates=mates,interference=interference(session.assembly),
                scope='8-part reference core, nominal position and this static phase only; not full-pump or full-motion acceptance')


def close_owned(app,assembly_path,component_paths):
    from bridge.sw_session import cast
    for wanted in [Path(assembly_path).resolve(),*map(lambda p:Path(p).resolve(),component_paths)]:
        for raw in app.GetDocuments() or ():
            doc=cast(raw,'IModelDoc2')
            if doc.GetPathName() and Path(doc.GetPathName()).resolve()==wanted:app.CloseDoc(doc.GetTitle())
    if app.GetDocuments() or app.ActiveDoc is not None:raise RuntimeError('DOCUMENTS_REMAINING_REQUIRE_REVIEW')


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',type=int);ap.add_argument('--directory',required=True);ap.add_argument('--check-only',action='store_true');args=ap.parse_args()
    spec=core.load_spec();parts=source_parts()
    from core.schema import validate_instruction
    validate_instruction(core.gasket_instruction())
    if args.check_only:print('8 core poses and 17 mate references valid; no CAD access');return 0
    if not args.native_pid:raise ValueError('NATIVE_PID_REQUIRED')
    out=Path(args.directory).resolve()
    if not out.is_relative_to(ROOT/'output/assembly_reconstruction'):raise ValueError('OUTPUT_BOUNDARY')
    out.mkdir(parents=True,exist_ok=False);pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    state=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid,source_digest=w.digest(w.sources()),
               spec_sha256=w.sha(core.SPEC),runner_sha256=w.sha(__file__),accepted=False,engineering_accepted=False,
               mechanical_status='not_run',unresolved=spec['unresolved'],mates_applied=[])
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            from bridge.sw_session import SWSession,cast
            from assembly.session import AssemblySession
            from core import builder,api_functions as api,artifacts
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('ASSEMBLY_NATIVE_STATE_REQUIRES_REVIEW')
            base=SWSession.attach_existing(args.native_pid,visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with pending.open('x',encoding='utf-8') as f:json.dump(dict(token=uuid4().hex,run=str(out),pid=args.native_pid),f)
            state['stage']='gasket';w.atomic(out/'state.json',state)
            gasket=builder.build(core.gasket_instruction(),session=base,out_dir=out/'gasket',visible=True)
            if not gasket.get('save_ok') or not gasket['validation'].get('ok') or not gasket['validation'].get('verified'):raise RuntimeError('GASKET_BUILD_REJECTED')
            parts[10]=gasket['saved'];base.close_current();assert not base.app.GetDocuments()
            directory=out/'components';directory.mkdir();paths={};originals={}
            for n,raw in parts.items():
                source=Path(raw);originals[str(source)]=w.sha(source);dest=directory/f'part_{n:02d}.sldprt';shutil.copyfile(source,dest);paths[n]=dest
            state['source_parts_sha256']=originals;state['components']={str(n):str(p) for n,p in paths.items()};w.atomic(out/'layout.json',dict(spec=spec,poses=core.poses(),mates=core.mates()))
            s=AssemblySession(visible=True,base_session=base);s.new_assembly();state.update(stage='assembling',owned_assembly_title=str(s.model.GetTitle()));w.atomic(out/'state.json',state);components={}
            import pythoncom
            from win32com.client import VARIANT
            utility=cast(s.app.GetMathUtility(),'IMathUtility')
            for n,p in paths.items():
                c=cast(s.add_component(str(p)),'IComponent2');s.clear_selection()
                if c.IsFixed():
                    if not c.Select4(False,None,False):raise RuntimeError('COMPONENT_SELECTION_FAILED')
                    s.assembly.UnfixComponent();s.clear_selection()
                pose=core.poses()[n];array=pose['rotation']+[v/1000 for v in pose['at']]+[1,0,0,0]
                c.Transform2=cast(utility.CreateTransform(VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,array)),'IMathTransform')
                components[n]=c
                if n==2 and not s.fix_component(c):raise RuntimeError('BODY_FIX_FAILED')
            # Only assembly mates/poses change below; component topology stays fixed.
            references={n:ComponentFaceIndex(c) for n,c in components.items()}
            for m in core.mates():
                state.update(stage='mating',current_mate=m['id']);w.atomic(out/'state.json',state)
                s.app.ActivateDoc2(s.model.GetTitle(),False,0)
                feature=s.add_mate(m['kind'],references[m['a']['part']].entity(m['a']),references[m['b']['part']].entity(m['b']),flip=m['flip'],distance_mm=m['distance'])
                from assembly.verification import _point
                for n in (m['a']['part'],m['b']['part']):
                    transform=cast(components[n].Transform2,'IMathTransform')
                    position=[v*1000 for v in _point(s.app,[0,0,0],transform)]
                    if math.dist(position,core.poses()[n]['at'])>.01:raise RuntimeError('MATE_CHANGED_DRAWING_POSITION: '+m['id']+' '+str(n)+' '+str(position))
                api.set_feature_name(feature,m['id']);state['mates_applied'].append(m['id']);print('Mate '+m['id']+': applied',flush=True)
            api.rebuild(s.model);before=snapshot(s,paths);w.atomic(out/'before_save.json',before)
            path=out/'齿轮泵-核心8组件-参考装配.sldasm'
            if not s.save(path)[0]:raise RuntimeError('ASSEMBLY_SAVE_FAILED')
            asm_sha=w.sha(path);state.update(saved=str(path),sha256=asm_sha);w.atomic(out/'state.json',state)
            from PIL import Image
            s.model.ShowNamedView2('*Isometric',7);s.model.ViewZoomtofit2();s.model.GraphicsRedraw2()
            for label,hidden in [('assembled',[]),('internal_core',[2,4,10])]:
                for n in hidden:components[n].Visible=0
                s.model.ViewZoomtofit2();s.model.GraphicsRedraw2();bmp=out/(label+'.bmp');assert s.model.SaveBMP(str(bmp),1200,900)
                with Image.open(bmp) as im:im.convert('RGB').save(bmp.with_suffix('.png'))
                bmp.unlink()
                for n in hidden:components[n].Visible=1
            close_owned(s.app,path,paths.values())
            raw=base.app.OpenDoc6(str(path),2,3,'',0,0);s.model=cast(raw,'IModelDoc2');s.assembly=cast(raw,'IAssemblyDoc')
            if s.model is None:raise RuntimeError('ASSEMBLY_REOPEN_FAILED')
            after=snapshot(s,paths);w.atomic(out/'after_reopen.json',after);close_owned(s.app,path,paths.values())
            if w.sha(path)!=asm_sha:raise RuntimeError('READ_ONLY_ASSEMBLY_CHANGED_FILE')
            if any(w.sha(p)!=h for p,h in originals.items()):raise RuntimeError('SOURCE_COMPONENT_CHANGED')
            if w.digest(w.sources())!=state['source_digest'] or w.sha(core.SPEC)!=state['spec_sha256']:raise RuntimeError('SOURCES_CHANGED_DURING_ASSEMBLY')
            state.update(stage='completed_with_open_requirements',finished_at=w.now(),component_count=8,native_mate_count=17,
                         static_interference=after['interference'],read_only_reopen_verified=True,open_documents=[],component_inventory=w.inventory(directory))
            w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json')
            print('8 components / 17 real mates saved and reopened. Static interference: '+str(after['interference']),flush=True)
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now());w.atomic(out/'state.json',state);print(state['error'],flush=True);return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
