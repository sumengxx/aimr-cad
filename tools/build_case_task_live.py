"""Serial static-task validation: reuse the 72 mm part/shaft, build only 74 mm."""
import argparse
import json
from pathlib import Path
import site
import subprocess
import sys
import time
import traceback
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import case_task,workflow_runner as w


def host_check(pid):
    script="[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(SLDWORKS|sldworks_fs|star|mesh|runstudy|python|pythonw).*\\.exe$' } | Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine | ConvertTo-Json -Compress"
    text=subprocess.run(['powershell','-NoProfile','-Command',script],check=True,capture_output=True,text=True,encoding='utf-8',timeout=30).stdout.strip()
    rows=json.loads(text) if text else [];rows=rows if isinstance(rows,list) else [rows]
    if [r['ProcessId'] for r in rows if r['Name'].lower()=='sldworks.exe']!=[pid]:
        raise RuntimeError('EXACT_SINGLE_NATIVE_PID_REQUIRED')
    for row in rows:
        name=row['Name'].lower()
        if name in ('star.exe','mesh.exe','runstudy.exe','sldworks_fs.exe'):
            raise RuntimeError('SOLVER_PROCESS_ACTIVE')
        if name in ('python.exe','pythonw.exe') and row['ProcessId']!=__import__('os').getpid():
            raise RuntimeError('OTHER_PYTHON_WORKER_REQUIRES_REVIEW')
    return rows


def observe_saved(base,row,measurement):
    from bridge.sw_session import cast
    from core.native_feature_state import snapshot
    path=Path(row['native'])
    if w.sha(path)!=row['sha256']:raise RuntimeError('REUSED_NATIVE_HASH_CHANGED')
    if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('OWNED_IDLE_BOUNDARY_REQUIRED')
    raw=base.app.OpenDoc6(str(path),1,3,'',0,0)
    if raw is None:raise RuntimeError('READONLY_REUSED_PART_OPEN_FAILED')
    base.model=cast(raw,'IModelDoc2');actual=measurement(base.model);health=snapshot(base.model)
    base.close_current()
    if not actual['ok'] or not health['healthy'] or w.sha(path)!=row['sha256']:
        raise RuntimeError('REUSED_PART_REVALIDATION_FAILED')
    return dict(native=str(path),sha256=row['sha256'],actual=actual,reopened=actual,
                health=health,read_only_reopen_verified=True,mode='reused_readonly_reverified')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan-directory',required=True);parser.add_argument('--directory',required=True)
    parser.add_argument('--delivery',required=True);parser.add_argument('--native-pid',required=True,type=int)
    args=parser.parse_args();started=time.monotonic()
    plan_dir=Path(args.plan_directory).resolve();task=w.read(plan_dir/'task.json');plan=w.read(plan_dir/'plan.json')
    binding=w.read(plan_dir/'source_binding.json')
    if (w.sha(plan_dir/'plan.json')!=binding['plan_sha256'] or w.sources()!=binding['sources']
            or w.sha(binding['task_path'])!=binding['task_sha256']
            or w.sha(ROOT/'tools/plan_case_task.py')!=binding['cli_sha256']
            or plan!=case_task.prepare(task)):
        raise RuntimeError('TASK_PLAN_OR_SOURCE_BINDING_CHANGED')
    if plan['status']!='task_candidates_ready' or len(plan['candidates'])!=2:
        raise RuntimeError('BOUNDED_TWO_CANDIDATE_TASK_REQUIRED')
    if [c['trace']['values']['outer_d'] for c in plan['candidates']]!=[72,74]:
        raise RuntimeError('SUPPORTED_REUSE_PAIR_REQUIRED')
    old_state=ROOT/'output/m4_case_design/20261026/live_1/state.json'
    old_plan=ROOT/'output/m4_case_design/20261026/plan_2/design_plan.json'
    seed=w.read(old_state);previous=w.read(old_plan)
    if seed['stage']!='completed_geometry_benchmark' or seed['plan_sha256']!=w.sha(old_plan):
        raise RuntimeError('COMPLETED_SEED_SOURCE_REQUIRED')
    source=next(r for r in seed['candidates'] if r['id']=='C02')
    old_candidate=next(r for r in previous['candidates'] if r['id']=='C02')
    if old_candidate['trace']['values']!=plan['candidates'][0]['trace']['values']:
        raise RuntimeError('REUSED_PART_VALUES_DIFFER_FROM_TASK')
    out=Path(args.directory).resolve();delivery=Path(args.delivery).resolve()
    if (not out.is_relative_to(ROOT/'output/m4_case_design') or not delivery.is_relative_to(ROOT/'deliverables')
            or out.exists() or delivery.exists() or delivery.with_suffix('.zip').exists()):
        raise RuntimeError('FRESH_TASK_DIRECTORIES_REQUIRED')
    frozen=dict(sources=w.sources(),files={str(p):w.sha(p) for p in [Path(__file__),
        ROOT/'tools/build_m4_cases_live.py',ROOT/'tools/build_pump_core_live.py',ROOT/'tools/m3_native_guard.py',
        plan_dir/'plan.json',plan_dir/'task.json',plan_dir/'source_binding.json',old_state,old_plan,
        Path(source['housing']['native']),Path(source['shaft']['native'])]})
    def unchanged():
        if w.sources()!=frozen['sources'] or any(w.sha(p)!=sha for p,sha in frozen['files'].items()):
            raise RuntimeError('FROZEN_WORKER_INPUT_CHANGED')
    out.mkdir(parents=True);delivery.mkdir(parents=True)
    w.atomic(out/'source_manifest.json',frozen)
    state=dict(stage='preflight',started_at=w.now(),source_digest=w.digest(frozen['sources']),
               plan_sha256=w.sha(plan_dir/'plan.json'),task_sha256=plan['task_sha256'],
               reused_seed_state_sha256=w.sha(old_state),candidates=[],new_housings=0,new_shafts=0,
               new_assemblies=0,engineering_accepted=False,mechanical_status='not_run')
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json';owned=False
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            from bridge.sw_session import SWSession
            from core.complex_checks import measure
            from core.native_feature_state import snapshot
            from build_m4_cases_live import build_part,shaft_measure,assembly
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('ASSEMBLY_NATIVE_GUARD_ACTIVE')
            state['host_before']=host_check(args.native_pid)
            base=SWSession.attach_existing(args.native_pid,visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with pending.open('x',encoding='utf8') as stream:
                json.dump(dict(token=uuid4().hex,run=str(out),pid=args.native_pid,worker=str(Path(__file__))),stream)
            owned=True;w.atomic(out/'state.json',state)
            values=plan['candidates'][0]['trace']['values']
            shaft=observe_saved(base,source['shaft'],lambda m:shaft_measure(m,values))
            state['common_shaft']=shaft;w.atomic(out/'state.json',state)
            for candidate in plan['candidates']:
                unchanged();cid=candidate['id'];trace=candidate['trace'];v=trace['values']
                state.update(stage='validating_candidate',current_candidate=cid);w.atomic(out/'state.json',state)
                def measurement(model):
                    observed=measure(model,trace);observed['native_health']=snapshot(model)
                    if not observed['native_health']['healthy']:observed['ok']=False
                    return observed
                if v['outer_d']==72:housing=observe_saved(base,source['housing'],measurement)
                else:
                    housing=build_part(base,trace['instruction'],out/cid/'housing',measurement)
                    housing['mode']='new_parameter_candidate';state['new_housings']+=1
                observed=assembly(base,delivery/cid,housing,shaft,v);state['new_assemblies']+=1
                first=case_task.evaluate_native(task,v,housing['actual'],shaft['actual'],observed['before'])
                final=case_task.evaluate_native(task,v,housing['reopened'],shaft['reopened'],observed['reopened'])
                if not first['passed'] or not final['passed']:raise RuntimeError('FROZEN_TASK_NATIVE_GATE_FAILED')
                row=dict(id=cid,outer_d_mm=v['outer_d'],housing=housing,shaft=shaft,assembly=observed,
                         initial_task_evaluation=first,task_evaluation=final,read_only_reopen_verified=True,
                         engineering_accepted=False)
                state['candidates'].append(row);w.atomic(out/'state.json',state)
                print(f"{cid} D{v['outer_d']:g}: frozen task, two mates, 24 clearance samples and read-only reopen passed",flush=True)
            unchanged()
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
            ranked=case_task.rank_verified(state['candidates'])
            if len(ranked)!=2:raise RuntimeError('TWO_VERIFIED_CANDIDATES_REQUIRED')
            state.update(stage='completed_static_task_geometry',finished_at=w.now(),elapsed_native_s=time.monotonic()-started,
                         recommended_candidate=ranked[0]['id'],rank_order=[r['id'] for r in ranked],open_documents=[])
            w.atomic(out/'state.json',state)
            w.atomic(delivery/'task.json',task);w.atomic(delivery/'plan.json',plan)
            w.atomic(delivery/'native_validation.json',state)
            pending.rename(out/'native_operation_completed.json');owned=False
            w.atomic(out/'end_session_receipt.json',dict(checked_at=w.now(),native_pid=args.native_pid,
                open_documents=[],source_digest=w.digest(w.sources()),assembly_guard_present=pending.exists(),
                simulation_guard_present=(ROOT/'output/m3_bolt_probe/native_call_pending.json').exists()))
            print('Static task geometry completed; 1 new housing, 0 new shafts, 2 verified assemblies.',flush=True)
            return 0
    except Exception as exc:
        state.update(stage='needs_review',error=str(exc),traceback=traceback.format_exc(),
                     pending_guard_retained=owned,elapsed_native_s=time.monotonic()-started)
        w.atomic(out/'state.json',state);print(state['traceback'],file=sys.stderr,flush=True)
        return 1


if __name__=='__main__':raise SystemExit(main())
