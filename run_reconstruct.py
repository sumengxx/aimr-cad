"""Drawing-plan JSON -> one guarded native pipeline, with independent JSON acceptance."""
import argparse,json,shutil,site,sys,time,traceback,zipfile
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parent;sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core import reconstruction as r,workflow_runner as w


def preview(model,path):
    from PIL import Image
    model.ShowNamedView2('*Isometric',7);model.ViewZoomtofit2()
    model.ViewZoomout();model.ViewZoomout();model.GraphicsRedraw2()
    bmp=path.with_suffix('.bmp')
    if not model.SaveBMP(str(bmp),900,700):raise RuntimeError('PREVIEW_FAILED')
    with Image.open(bmp) as im:im.convert('RGB').save(path)
    bmp.unlink()


def _destination(raw, local_root, workspace, external_dir, error):
    if workspace is None:
        path = Path(raw).resolve()
        if not path.is_relative_to(local_root):
            raise ValueError(error)
        return path
    try:
        base = workspace / external_dir
        path = r.bounded_path(base, Path.cwd() / raw)
        if path == base:
            raise ValueError(error)
        return path
    except ValueError as exc:
        raise ValueError(error + ': ' + str(exc)) from exc


def _freeze_inputs(frozen, inputs, workspace):
    for name, expected_sha in inputs.items():
        path = r.workspace_path(name)
        if path.is_relative_to(ROOT):
            relative = path.relative_to(ROOT)
        elif workspace is not None:
            relative = Path('_workspace') / path.relative_to(workspace)
        else:
            raise ValueError('INPUT_PATH_BOUNDARY')
        dest = frozen / 'inputs' / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        if w.sha(dest) != expected_sha:
            raise RuntimeError('FROZEN_INPUT_CHANGED: ' + str(relative))


def main():
    ap=argparse.ArgumentParser();ap.add_argument('batch');ap.add_argument('--check-only',action='store_true')
    ap.add_argument('--output',required=True);ap.add_argument('--delivery');ap.add_argument('--native-pid',type=int)
    ap.add_argument('--item',action='append',help='Only run this item; repeat for multiple items.')
    ap.add_argument('--resume',action='append',default=[],metavar='ITEM=CHECKPOINT',
                    help='Resume a verified prefix. Without --item, select only these items; never fall back to a fresh build.')
    ap.add_argument('--agent-preflight-sha256', help='Require the exact ready plan returned by Agent preflight.')
    args=ap.parse_args();start=time.perf_counter();batch=r.load_batch(args.batch)
    batch=r.prepare_execution(batch,args.item,args.resume)
    if args.agent_preflight_sha256 is not None:
        ready_digest = r.agent_preflight_digest(batch)
        if ready_digest is None or ready_digest != args.agent_preflight_sha256:
            raise ValueError('AGENT_PREFLIGHT_CHANGED_OR_BLOCKED')
    workspace = r.user_workspace()
    out = _destination(args.output, ROOT/'output/reconstruction', workspace, '.aimr_plugin/runs', 'OUTPUT_BOUNDARY')
    delivery = None
    if args.delivery and (workspace is not None or not args.check_only):
        delivery = _destination(args.delivery, ROOT/'deliverables', workspace, 'cad_deliverables', 'FRESH_DELIVERY_REQUIRED')
    out.mkdir(parents=True,exist_ok=False);w.atomic(out/'preflight.json',batch)
    if args.check_only:
        blocked=sum(i['preflight_status']=='blocked_requirements' for i in batch['items'])
        warnings=sum(len(i['preflight_warnings']) for i in batch['items'])
        note=f'; {warnings} advisory warnings (see preflight.json)' if warnings else ''
        print(f"{len(batch['items'])-blocked} ready, {blocked} blocked; no CAD access{note}")
        for item in batch['items']:
            plan=item.get('resume_plan',{})
            print(f"{item['id']}: {item['execution_mode']}; reuse {plan.get('reused_feature_count',0)} features")
        return 2 if blocked else 0
    r.require_task_closure(batch)
    if not args.native_pid or not args.delivery:raise ValueError('EXPLICIT_NATIVE_PID_AND_DELIVERY_REQUIRED')
    if delivery.exists() or delivery.with_suffix('.zip').exists():
        raise ValueError('FRESH_DELIVERY_REQUIRED')
    delivery.mkdir(parents=True)
    site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
    frozen=out/'source';files=list(dict.fromkeys(['run_reconstruct.py','tools/m3_native_guard.py',*w.sources()]))
    for relative in files:
        dest=frozen/relative;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/relative,dest)
    _freeze_inputs(frozen, batch['input_bindings'], workspace)
    binding=dict(created_at=w.now(),sources=w.sources(),implementation_files={p:w.sha(ROOT/p) for p in files},
                 input_bindings=batch['input_bindings'])
    w.atomic(out/'source_manifest.json',binding)
    state=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid,source_digest=w.digest(binding['sources']),
               assessment=batch['assessment'],scope=batch['scope'],items=[],engineering_accepted=False,mechanical_status='not_run')
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            from bridge.sw_session import SWSession,cast
            from core import builder,artifacts
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            if any(w.sha(path)!=sha for path,sha in binding['input_bindings'].items()):
                raise RuntimeError('INPUTS_CHANGED_BEFORE_CAD')
            if args.agent_preflight_sha256 is not None:
                if r.agent_preflight_digest(batch) != args.agent_preflight_sha256:
                    raise RuntimeError('AGENT_PREFLIGHT_CHANGED_OR_BLOCKED')
                from core import native_session_guard
                native_session_guard.host_check(args.native_pid)
            base=SWSession.attach_existing(args.native_pid,visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            guard = dict(token=uuid4().hex,run=str(out),pid=args.native_pid)
            with pending.open('x',encoding='utf-8') as f:json.dump(guard,f)
            state['native_revision']=base.app.RevisionNumber();w.atomic(out/'state.json',state)
            for item in batch['items']:
                row=dict(id=item['id'],role=item['role'],execution_mode=item['execution_mode'],
                         engineering_accepted=False,mechanical_status='not_run')
                if item.get('drawing_audit_preflight') is not None:
                    row['drawing_audit_preflight']=item['drawing_audit_preflight']
                if item['preflight_status']=='blocked_requirements':
                    row.update(status='blocked_requirements',unresolved=item['unresolved_critical_checks'],native_calls=0)
                    state['items'].append(row);w.atomic(out/'state.json',state)
                    print(item['id']+': blocked before CAD for this item',flush=True);continue
                state.update(stage='building',current_item=item['id']);w.atomic(out/'state.json',state)
                item_start=time.perf_counter();folder=out/item['id'];folder.mkdir()
                report=builder.build(item['instruction'],session=base,out_dir=folder/'model',visible=True,
                                     resume_from=item.get('resume_from'))
                resumed=report.get('resumed_from')
                if item.get('resume_from') and not resumed:raise RuntimeError('REQUESTED_RESUME_NOT_APPLIED')
                phases=dict(build_validate_save_s=time.perf_counter()-item_start)
                validation=report.get('validation',{})
                external=validation.get('drawing_requirements') or {}
                drawing_rejection=any(c['critical'] and c['status']=='failed' for c in external.get('checks',[]))
                if not report.get('save_ok') or ((not validation.get('ok') or not validation.get('verified')) and not drawing_rejection):
                    raise RuntimeError('NATIVE_BUILD_INVALID: '+item['id'])
                phase_start=time.perf_counter()
                observation_options = dict(audit=item.get('drawing_audit'), instruction=item['instruction'])
                if workspace is not None:
                    observation_options['observation_directory'] = frozen / 'observation_sources'
                observed=r.observe(base.model,item['requirements'],**observation_options)
                status=r.verdict(report,observed)
                phases['independent_observe_s']=time.perf_counter()-phase_start
                phase_start=time.perf_counter()
                path=Path(report['saved']);sha=w.sha(path);base.close_current()
                state.update(stage='reopening');w.atomic(out/'state.json',state)
                raw=base.app.OpenDoc6(str(path),1,3,'',0,0)
                if raw is None:raise RuntimeError('NATIVE_REOPEN_FAILED')
                base.model=cast(raw,'IModelDoc2')
                phases['close_hash_readonly_open_s']=time.perf_counter()-phase_start
                phase_start=time.perf_counter()
                reopened=r.observe(base.model,item['requirements'],**observation_options)
                reopened_status=r.verdict(report,reopened)
                if reopened_status!=status:raise RuntimeError('REOPEN_VERDICT_CHANGED')
                phases['reopen_observe_s']=time.perf_counter()-phase_start
                phase_start=time.perf_counter()
                progress_preview = status=='nominal_geometry_passed' or item['role']=='reference'
                if progress_preview:
                    preview(base.model,folder/'preview.png')
                preview_elapsed=time.perf_counter()-phase_start if progress_preview else 0.0
                phases['accepted_preview_s']=preview_elapsed if status=='nominal_geometry_passed' else 0.0
                phases['progress_preview_s']=preview_elapsed
                phase_start=time.perf_counter()
                base.close_current()
                if w.sha(path)!=sha:raise RuntimeError('READ_ONLY_NATIVE_CHANGED')
                if not artifacts.verify_manifest(Path(report['artifact_dir'])/'artifact_manifest.json')['ok']:
                    raise RuntimeError('BUILD_ARTIFACT_MANIFEST_CHANGED')
                phases['close_and_verify_artifacts_s']=time.perf_counter()-phase_start
                row.update(status=status,native=str(path),sha256=sha,report=str(Path(report['artifact_dir'])/'build_report.json'),
                    observed=observed,reopened=reopened,read_only_reopen_verified=True,
                    phase_timings_s=phases,
                    elapsed_native_pipeline_s=time.perf_counter()-item_start,recipe_build_status=report['delivery_status'],
                     resumed_from=resumed,reused_feature_count=len((resumed or {}).get('completed_ids',[])),
                    history=report.get('history'),internal_drawing_requirements=external)
                if progress_preview:
                    row['preview']=dict(path=str(folder/'preview.png'),sha256=w.sha(folder/'preview.png'),view='isometric')
                w.atomic(folder/'result.json',row)
                if status=='nominal_geometry_passed':
                    dest=delivery/item['id'];dest.mkdir();shutil.copyfile(path,dest/'model.sldprt')
                    shutil.copyfile(folder/'preview.png',dest/'preview.png');shutil.copyfile(folder/'result.json',dest/'evidence.json')
                    w.atomic(dest/'instruction.json',item['instruction']);w.atomic(dest/'requirements.json',item['requirements'])
                    if item.get('drawing_audit') is not None:w.atomic(dest/'drawing_audit.json',item['drawing_audit'])
                state['items'].append(row);w.atomic(out/'state.json',state)
                print(item['id']+': '+status,flush=True)
            if any(w.sha(path)!=sha for path,sha in binding['input_bindings'].items()):raise RuntimeError('INPUTS_CHANGED_DURING_RUN')
            if w.sources()!=binding['sources'] or any(w.sha(ROOT/p)!=sha for p,sha in binding['implementation_files'].items()):
                raise RuntimeError('IMPLEMENTATION_CHANGED_DURING_RUN')
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
            passed=sum(i['status']=='nominal_geometry_passed' for i in state['items'])
            state.update(stage='completed' if passed==len(state['items']) else 'completed_with_rejections',finished_at=w.now(),
                passed=passed,total=len(state['items']),delivery=str(delivery),open_documents=[],
                elapsed_execution_s=time.perf_counter()-start,part_specific_python_modules_added=0,
                timing_scope='JSON execution, native build, independent measurements, preview and reopen; excludes drawing reading and plan authoring.')
            w.atomic(out/'state.json',state);w.atomic(delivery/'run_evidence.json',state)
            shutil.copyfile(out/'source_manifest.json',delivery/'source_manifest.json')
            (delivery/'README.md').write_text(f'''# 工程图重建结果

本批评估类型：{batch['assessment']}。名义几何通过 {passed}/{len(state['items'])} 项。

同一入口执行建模JSON和独立需求JSON；图纸理解、尺寸推导和计划编写由助手完成。
通过目录包含原生模型、预览、输入与独立检查/只读重开证据。完整结果及拒绝原因见run_evidence.json，未通过模型保留在原运行目录。

验收限于各需求表声明的名义几何与采样。非关键人工待定项仍待核对；不代表完整制造、公差、材料、运动或力学验收。未启动或修改仿真。
执行计时不包含图纸读取和计划编写；不得把执行器耗时当作整张新图交付时间。
''',encoding='utf-8')
            w.atomic(delivery/'manifest.json',dict(created_at=w.now(),files=w.inventory(delivery),scope='All files except this manifest'))
            archive=delivery.with_suffix('.zip')
            with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED) as z:
                for p in delivery.rglob('*'):
                    if p.is_file():z.write(p,p.relative_to(delivery.parent))
            with zipfile.ZipFile(archive) as z:
                if z.testzip() is not None:raise RuntimeError('ZIP_INTEGRITY_FAILED')
            if any(w.sha(delivery/v['path'])!=v['sha256'] for v in w.read(delivery/'manifest.json')['files']):
                raise RuntimeError('PACKAGE_MANIFEST_CHANGED')
            state.update(archive=str(archive),archive_sha256=w.sha(archive),archive_bytes=archive.stat().st_size)
            w.atomic(out/'state.json',state)
            if w.read(pending)!=guard:raise RuntimeError('NATIVE_GUARD_OWNERSHIP_CHANGED')
            w.atomic(out/'native_operation_completed.json',guard)
            pending.unlink()
            w.atomic(out/'end_session_receipt.json',dict(checked_at=w.now(),native_pid=args.native_pid,open_documents=[],
                assembly_pending=False,m3_guard='clear',source_digest=state['source_digest'],mechanical_status='not_run',
                solver_calls=0))
            print(f'{passed}/{len(state["items"])} nominal geometry passed; rejected/blocked items retained',flush=True)
            return 0 if passed==len(state['items']) else 2
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now())
        w.atomic(out/'state.json',state);print(state['error'],flush=True);return 1


if __name__=='__main__':raise SystemExit(main())
