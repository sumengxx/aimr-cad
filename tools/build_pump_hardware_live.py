"""Serial nominal hardware build and 14-instance reference assembly extension."""
import argparse,json,math,shutil,site,sys,traceback
from collections import Counter
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from parts import pump_hardware as h


def observe(model,number):
    from build_pump_assembly_parts_live import observe as geometry
    from core import section_checks,thread_checks
    actual=geometry(model)
    actual['sections']=section_checks.evaluate_group(h.sections(number),lambda o,d:section_checks.trace(model,o,d))
    if number==12:
        threads=thread_checks.scan(model);actual['threads']=threads
        if not threads['complete'] or not any(t['spec']=='M10' and t['apply_thread']==0 and abs(t['edge_radius_mm']-4.25)<.001 for t in threads['threads']):raise RuntimeError('NUT_THREAD_REFERENCE_NOT_VERIFIED')
    return actual


def interference(assembly,key_by_name):
    from bridge.sw_session import cast
    manager=cast(assembly.InterferenceDetectionManager,'IInterferenceDetectionMgr');rows=[]
    try:
        manager.TreatCoincidenceAsInterference=False;manager.IgnoreHiddenBodies=False;manager.IncludeMultibodyPartInterferences=True
        for raw in manager.GetInterferences() or ():
            item=cast(raw,'IInterference');names=[str(cast(c,'IComponent2').Name2) for c in item.Components or ()]
            keys=[key_by_name[n] for n in names];volume=float(item.Volume)*1e9
            expected=math.pi*(3**2-2.5**2)*(41-h.poses()['8_1']['at'][2])
            thread_pair=len(keys)==2 and '2' in keys and any(k.startswith('8_') for k in keys)
            matches=thread_pair and abs(volume-expected)<.02 and not item.IsPossibleInterference
            rows.append(dict(components=keys,names=names,volume_mm3=volume,possible_only=bool(item.IsPossibleInterference),
                             classification='nominal_thread_envelope' if matches else 'unresolved_interference',expected_envelope_volume_mm3=expected if thread_pair else None))
        if manager.GetInterferenceCount()!=len(rows):raise RuntimeError('INCOMPLETE_INTERFERENCE_RECORDS')
    finally:manager.Done()
    result=dict(count=len(rows),records=rows,thread_envelope_count=sum(r['classification']=='nominal_thread_envelope' for r in rows),
                unresolved_count=sum(r['classification']=='unresolved_interference' for r in rows),scope='All raw overlaps retained; nominal thread envelopes are not physical helical-thread acceptance.')
    if result['unresolved_count'] or result['thread_envelope_count']!=4:raise RuntimeError('UNEXPECTED_HARDWARE_INTERFERENCE: '+str(result))
    return result


def snapshot(session,paths,key_by_name,layout=h):
    from bridge.sw_session import cast
    from assembly.verification import _point
    rows=[];poses=layout.poses()
    for raw in session.assembly.GetComponents(True) or ():
        c=cast(raw,'IComponent2');key=key_by_name[str(c.Name2)];path=Path(c.GetPathName()).resolve()
        part=int(key.split('_')[0])
        if path!=paths[part]:raise RuntimeError('UNEXPECTED_COMPONENT_REFERENCE')
        t=cast(c.Transform2,'IMathTransform');values=list(t.ArrayData);position=[v*1000 for v in _point(session.app,[0,0,0],t)]
        if math.dist(position,poses[key]['at'])>.01 or max(abs(a-b) for a,b in zip(values[:9],poses[key]['rotation']))>1e-7:raise RuntimeError('COMPONENT_POSE_CHANGED: '+key)
        status=int(c.GetConstrainedStatus())
        if status not in (2,3):raise RuntimeError('INVALID_NATIVE_CONSTRAINT_STATUS: '+key+' '+str(status))
        rows.append(dict(instance=key,part_id=part,name=str(c.Name2),path=str(path),origin_mm=position,transform=values,constraint_status=status,fixed=bool(c.IsFixed())))
    if len(rows)!=len(poses) or set(r['instance'] for r in rows)!=set(poses):raise RuntimeError('INSTANCE_IDENTITY_MISMATCH')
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
    expected=Counter({'concentric':1,'coincident':0,'parallel':3,'distance':5}[m['kind']] for m in layout.mates())
    if len(mates)!=len(layout.mates()) or Counter(m['type'] for m in mates)!=expected or any(m['entities']!=2 for m in mates):raise RuntimeError('MATE_READBACK_MISMATCH')
    return dict(components=rows,mates=mates,interference=interference(session.assembly,key_by_name),scope=f'{len(poses)} reference instances / {len(paths)} BOM types; complete 17-item/23-instance pump not accepted.')


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',required=True,type=int);ap.add_argument('--directory',required=True);args=ap.parse_args()
    spec=h.load_spec();out=Path(args.directory).resolve()
    if not out.is_relative_to(ROOT/'output/assembly_reconstruction'):raise ValueError('OUTPUT_BOUNDARY')
    out.mkdir(parents=True,exist_ok=False);pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    package=ROOT/'deliverables/gear_pump_core_20261026';manifest=w.read(package/'manifest.json')
    if any(w.sha(package/r['path'])!=r['sha256'] for r in manifest['files']):raise ValueError('CORE_PACKAGE_CHANGED')
    old=w.read(package/'native_state.json');sources={int(c['id']):c['path'] for c in old['observed']['components']}
    first=w.read(ROOT/'output/assembly_reconstruction/pump_20261026/live_parts_1/state.json');washer=next(p for p in first['parts'] if p['id']==13)
    if w.sha(washer['native'])!=washer['native_sha256']:raise ValueError('WASHER_SOURCE_CHANGED')
    sources[13]=washer['native']
    state=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid,source_digest=w.digest(w.sources()),runner_sha256=w.sha(__file__),spec_sha256=w.sha(h.SPEC),parts=[],mates_applied=[],accepted=False,engineering_accepted=False,mechanical_status='not_run',unresolved=spec['unresolved'])
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            from bridge.sw_session import SWSession,cast
            from core import builder,api_functions as api,artifacts
            from assembly.session import AssemblySession
            from assembly.mate_references import ComponentFaceIndex
            from build_pump_core_live import close_owned
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            base=SWSession.attach_existing(args.native_pid,visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with pending.open('x',encoding='utf-8') as f:json.dump(dict(token=uuid4().hex,run=str(out),pid=args.native_pid),f)
            for number in (8,12):
                state.update(stage='building',current_part=number);w.atomic(out/'state.json',state)
                plan=h.instruction(number);w.atomic(out/f'part_{number}_instruction.json',plan)
                report=builder.build(plan,session=base,out_dir=out/f'part_{number}',visible=True)
                if not report.get('save_ok') or not report.get('validation',{}).get('ok') or not report['validation'].get('verified'):raise RuntimeError('PART_BUILD_REJECTED: '+str(number))
                actual=observe(base.model,number);review=h.review(number,actual);w.atomic(out/f'part_{number}_review.json',dict(actual=actual,review=review))
                if review['geometry_status']!='passed':raise RuntimeError('PART_GEOMETRY_REJECTED: '+str(review))
                path=Path(report['saved']);sha=w.sha(path)
                from PIL import Image
                base.model.ShowNamedView2('*Isometric',7);base.model.ViewZoomtofit2();bmp=out/f'part_{number}.bmp';assert base.model.SaveBMP(str(bmp),900,700)
                with Image.open(bmp) as im:im.convert('RGB').save(bmp.with_suffix('.png'))
                bmp.unlink();base.close_current()
                raw=base.app.OpenDoc6(str(path),1,3,'',0,0);base.model=cast(raw,'IModelDoc2')
                if base.model is None:raise RuntimeError('PART_REOPEN_FAILED')
                reopened=observe(base.model,number);saved_review=h.review(number,reopened)
                if saved_review['geometry_status']!='passed':raise RuntimeError('PART_REOPEN_GEOMETRY_CHANGED')
                base.close_current()
                if w.sha(path)!=sha:raise RuntimeError('READ_ONLY_PART_CHANGED')
                if not artifacts.verify_manifest(Path(report['artifact_dir'])/'artifact_manifest.json')['ok']:raise RuntimeError('PART_MANIFEST_CHANGED')
                row=dict(id=number,native=str(path),sha256=sha,review=review,actual=actual,reopened=reopened,report=str(Path(report['artifact_dir'])/'build_report.json'),read_only_reopen_verified=True)
                sources[number]=str(path);state['parts'].append(row);w.atomic(out/'state.json',state);print('Part '+str(number)+' nominal geometry and reopen passed',flush=True)
            original_hashes={p:w.sha(p) for p in sources.values()};folder=out/'components';folder.mkdir();paths={}
            for n,p in sources.items():dest=folder/f'part_{n:02d}.sldprt';shutil.copyfile(p,dest);paths[n]=dest
            s=AssemblySession(base_session=base,visible=True);s.new_assembly();state.update(stage='assembling',owned_assembly_title=s.model.GetTitle(),component_paths={str(n):str(p) for n,p in paths.items()},source_hashes=original_hashes);w.atomic(out/'state.json',state)
            import pythoncom
            from win32com.client import VARIANT
            utility=cast(s.app.GetMathUtility(),'IMathUtility');components={};keys={}
            for key,pose in h.poses().items():
                number=8 if key.startswith('8_') else int(key);c=cast(s.add_component(str(paths[number])),'IComponent2');s.clear_selection()
                if c.IsFixed():assert c.Select4(False,None,False);s.assembly.UnfixComponent();s.clear_selection()
                c.Transform2=cast(utility.CreateTransform(VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,pose['rotation']+[v/1000 for v in pose['at']]+[1,0,0,0])),'IMathTransform')
                components[key]=c;keys[str(c.Name2)]=key
                if key=='2' and not s.fix_component(c):raise RuntimeError('BODY_FIX_FAILED')
            indices={key:ComponentFaceIndex(c) for key,c in components.items()}
            for m in h.mates():
                state.update(stage='mating',current_mate=m['id']);w.atomic(out/'state.json',state);s.app.ActivateDoc2(s.model.GetTitle(),False,0)
                feat=s.add_mate(m['kind'],indices[m['a']['part']].entity(m['a']),indices[m['b']['part']].entity(m['b']),flip=m['flip'],distance_mm=m['distance'])
                api.set_feature_name(feat,m['id']);state['mates_applied'].append(m['id']);print('Mate '+m['id'],flush=True)
            api.rebuild(s.model);before=snapshot(s,paths,keys);w.atomic(out/'before_save.json',before)
            asm=out/'齿轮泵-14实例-紧固件与锁紧螺母参考装配.sldasm'
            if not s.save(asm)[0]:raise RuntimeError('ASSEMBLY_SAVE_FAILED')
            sha=w.sha(asm);state.update(saved=str(asm),sha256=sha);w.atomic(out/'state.json',state)
            s.model.ShowNamedView2('*Isometric',7);s.model.ViewZoomtofit2();s.model.GraphicsRedraw2();bmp=out/'assembled.bmp';assert s.model.SaveBMP(str(bmp),1200,900)
            with Image.open(bmp) as im:im.convert('RGB').save(out/'assembled.png')
            bmp.unlink();close_owned(s.app,asm,paths.values())
            raw=base.app.OpenDoc6(str(asm),2,3,'',0,0);s.model=cast(raw,'IModelDoc2');s.assembly=cast(raw,'IAssemblyDoc')
            if s.model is None:raise RuntimeError('ASSEMBLY_REOPEN_FAILED')
            after=snapshot(s,paths,keys);w.atomic(out/'after_reopen.json',after);close_owned(s.app,asm,paths.values())
            if w.sha(asm)!=sha or any(w.sha(p)!=v for p,v in original_hashes.items()):raise RuntimeError('SOURCE_FILES_CHANGED')
            if w.digest(w.sources())!=state['source_digest'] or w.sha(h.SPEC)!=state['spec_sha256']:raise RuntimeError('SOURCES_CHANGED_DURING_BUILD')
            state.update(stage='completed_with_open_requirements',finished_at=w.now(),instances=14,bom_types=11,native_mates=29,interference=after['interference'],read_only_reopen_verified=True,open_documents=[])
            w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json');print('14 instances / 29 mates; 4 nominal-thread overlaps retained; no other overlaps',flush=True)
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now());w.atomic(out/'state.json',state);print(state['error'],flush=True);return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
