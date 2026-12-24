"""Immutable, source-bound M3 bolt probe batch. Never grants formal acceptance."""
import argparse,contextlib,math,re,shutil,site,sys,traceback
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w
from mechanics.bolted_probe import audit,convergence,POLICY
from probe_m3_bolt_live import (run,source_manifest,verify_global_contact_readback,
    verify_component_contacts,validated_solver_type)
from m3_native_guard import require_clear
from m3_global_contact_gui import gui_binding,validate_gui_confirmation

def validate_plan(plan):
    if plan['policy']!=POLICY:raise ValueError('Pinned policy differs from auditor')
    cases=plan['cases'];sizes=plan['mesh_sizes_mm']
    if not cases or not sizes:raise ValueError('EMPTY_PROBE_PLAN')
    ids=[c['id'] for c in cases]
    if len(set(ids))!=len(ids) or any(not isinstance(n,str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}',n) for n in ids):
        raise ValueError('INVALID_CASE_IDS')
    if any(type(n) not in (int,float) or not math.isfinite(n) or n<=0 for n in sizes) or sizes!=sorted(set(sizes),reverse=True):
        raise ValueError('INVALID_MESH_SEQUENCE')
    for case in cases:
        if any(type(case[k]) not in (int,float) or not math.isfinite(case[k]) for k in ('ux','mu','preload')):
            raise ValueError('NONFINITE_CASE_INPUT')
        if not 0<=case['mu']<=1 or case['preload']<0:raise ValueError('INVALID_CASE_INPUT')
        if case.get('global_contact_mode',plan.get('global_contact_mode','api')) not in ('api','gui','component'):
            raise ValueError('GLOBAL_CONTACT_MODE')
        validated_solver_type(case.get('solver_type',plan.get('solver_type',7)))
    if type(plan.get('continue_after_numerical_failure',False)) is not bool:raise ValueError('INVALID_FAILURE_POLICY')

def receipt_errors(path,evidence,values,expected_digest):
    errors=[]
    if evidence.get('stage')!='completed' or evidence.get('error'):errors.append('PROBE_NOT_COMPLETED')
    if type(evidence.get('solver_error')) is not int or evidence['solver_error']!=0 or evidence.get('solver_call_returned') is not True:
        errors.append('SOLVER_NOT_CONFIRMED')
    if evidence.get('cleanup_deferred') is not False:errors.append('CLEANUP_NOT_COMPLETED')
    if type(evidence.get('native_pid')) is not int or evidence['native_pid']!=values.expected_native_pid:errors.append('NATIVE_PID_MISMATCH')
    if evidence.get('sources_digest')!=expected_digest:errors.append('SOURCE_VERSION_CHANGED')
    if evidence.get('arguments')!=vars(values):errors.append('PROBE_ARGUMENTS_CHANGED')
    expected_solver=getattr(values,'solver_type',7)
    if (evidence.get('solver_selection')!={'requested':expected_solver,'observed':expected_solver,'verified':True}
            or type(evidence.get('options',{}).get('SolverType')) is not int
            or evidence['options']['SolverType']!=expected_solver):errors.append('STATIC_SOLVER_NOT_VERIFIED')
    try:
        times=[datetime.fromisoformat(evidence[k]) for k in ('solver_started_at','solver_returned_at','native_operation_completed_at','finished_at')]
        if times!=sorted(times):raise ValueError('out of order')
    except (KeyError,TypeError,ValueError):errors.append('INVALID_COMPLETION_TIMING')
    try:
        artifacts=evidence['artifacts']
        if not isinstance(artifacts,dict) or 'raw_results.json' not in artifacts:raise ValueError('missing raw binding')
        for name,sha in artifacts.items():
            if w.sha(w.inside(path.parent,path.parent/name))!=sha:raise ValueError(name)
        guard=w.read(path.parent/'native_operation_completed.json')
        if guard.get('token')!=path.parent.name or Path(guard['review']).resolve()!=path.parent.resolve():raise ValueError('guard owner')
    except (KeyError,TypeError,ValueError,OSError):errors.append('RESULT_OR_GUARD_BINDING')
    try:
        mode=getattr(values,'global_contact_mode','api')
        for key in ('global_contacts','pre_mesh_global_contacts','pre_solve_global_contacts'):
            rows=evidence[key]
            if mode=='component':
                verify_component_contacts({'count':len(rows),'contacts':rows},values.global_contact_type)
            else:
                verify_global_contact_readback(rows,values.global_contact_type)
    except (KeyError,TypeError,ValueError,RuntimeError):errors.append('GLOBAL_CONTACT_NOT_VERIFIED')
    if getattr(values,'global_contact_mode','api')=='gui':
        try:
            binding=gui_binding(path.parent,values.expected_native_pid,path.parent/'bolt.sldasm','M3_bolt_probe',values.global_contact_type,expected_digest)
            proof=validate_gui_confirmation(path.parent,binding,evidence['gui_global_contact']['request_sha256'])
            if proof!=evidence['gui_global_contact']:raise ValueError('GUI proof changed')
        except (KeyError,TypeError,ValueError,OSError,RuntimeError):errors.append('GUI_GLOBAL_CONTACT_NOT_VERIFIED')
    return errors

def main():
    require_clear(ROOT)
    parser=argparse.ArgumentParser();parser.add_argument('--plan',default='examples/m3_bolt_probe_plan.json')
    parser.add_argument('--native-pid',type=int,required=True);args=parser.parse_args()
    if args.native_pid<=0:raise ValueError('NATIVE_PID_REQUIRED')
    plan=w.read(ROOT/args.plan);validate_plan(plan)
    sources=source_manifest();digest=w.digest(sources);runner_sha=w.sha(__file__)
    parts=ROOT/plan['parts_from'];part_hashes={n:w.sha(parts/n) for n in ('lower.sldprt','upper.sldprt')}
    if (parts/'geometry.json').is_file():part_hashes['geometry.json']=w.sha(parts/'geometry.json')
    out=ROOT/'output/m3_bolt_probe/batches'/uuid4().hex[:12];out.mkdir(parents=True)
    shutil.copy2(__file__,out/'batch_source.py');shutil.copy2(ROOT/'tools/m3_native_guard.py',out/'native_guard_source.py')
    w.atomic(out/'plan.json',plan);w.atomic(out/'sources.json',sources)
    data={'plan_sha256':w.sha(out/'plan.json'),'runner_sha256':runner_sha,'started_at':w.now(),'accepted':False,
          'expected_native_pid':args.native_pid,'expected_sources_digest':digest,'part_hashes':part_hashes,'attempts':[]}
    def pins_match():
        try:return source_manifest()==sources and w.sha(__file__)==runner_sha and all(w.sha(parts/n)==h for n,h in part_hashes.items())
        except (OSError,ValueError):return False
    def stop(reason,status='unverified'):
        data.pop('current_attempt',None)
        data.update(stopped_at=w.now(),numerical_status=status,stop_reason=reason,
                    source_versions_consistent=all(r.get('sources_digest')==digest for r in data['attempts']))
        w.atomic(out/'batch.json',data);print('STOPPED',out,reason,flush=True);return 1
    w.atomic(out/'batch.json',data);print('BATCH',out,flush=True)
    for case in plan['cases']:
      for size in plan['mesh_sizes_mm']:
        try:require_clear(ROOT)
        except RuntimeError:return stop('NATIVE_STATE_REQUIRES_REVIEW')
        if not pins_match():return stop('PINNED_INPUT_CHANGED')
        path=ROOT/'output/m3_bolt_probe'/uuid4().hex[:12]/'evidence.json'
        values=SimpleNamespace(ux=case['ux'],mu=case['mu'],preload=case['preload'],mesh=size,selection='edge',contact_option=case.get('contact_option',plan.get('contact_option',1)),coupling=case.get('coupling',plan.get('coupling',0)),skip_pre_save=case.get('skip_pre_save',plan.get('skip_pre_save',False)),boundary_variant=case.get('boundary_variant',plan.get('boundary_variant','original')),parts_from=str(parts),friction_enabled=False)
        values.global_contact_type=case.get('global_contact_type',plan.get('global_contact_type',0))
        values.global_contact_mode=case.get('global_contact_mode',plan.get('global_contact_mode','api'))
        values.solver_type=case.get('solver_type',plan.get('solver_type',7))
        values.compute_free_body=case.get('compute_free_body',plan.get('compute_free_body',False))
        values.expected_native_pid=args.native_pid;values.expected_sources_digest=digest;values.evidence_directory=str(path.parent)
        data['current_attempt']={'case':case['id'],'mesh_mm':size,'path':str(path)};w.atomic(out/'batch.json',data)
        run_error=None
        with (out/(case['id']+'_'+str(size)+'.log')).open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            try:code=run(values)
            except Exception:
                code=1;run_error=traceback.format_exc();print(run_error,flush=True)
        try:
            evidence=w.read(path)
            if not isinstance(evidence,dict):raise ValueError('non-object receipt')
        except (OSError,ValueError) as exc:
            evidence={};run_error=run_error or str(exc)
        row={'case':case['id'],'mesh_mm':size,'path':str(path),'sha256':w.sha(path) if path.is_file() else None,
             'exit_code':code,'sources_digest':evidence.get('sources_digest')}
        failures=receipt_errors(path,evidence,values,digest)
        if type(code) is not int or code!=0 or run_error:failures.append('PROBE_RUNTIME_FAILURE')
        if not pins_match():failures.append('PINNED_INPUT_CHANGED')
        try:require_clear(ROOT)
        except RuntimeError:failures.append('NATIVE_STATE_REQUIRES_REVIEW')
        if not failures:
            try:row['audit']=audit(evidence,w.read(path.parent/'raw_results.json'),plan['policy'])
            except (OSError,ValueError,TypeError,KeyError) as exc:
                failures.append('RESULT_AUDIT_UNREADABLE');run_error=str(exc)
        if failures:
            row.update(audit={'numerical_status':'unverified','errors':[],'pending':failures},
                       runtime_error=run_error or evidence.get('error'),last_stage=evidence.get('stage'))
        data['attempts'].append(row);data.pop('current_attempt',None);w.atomic(out/'batch.json',data)
        print(case['id'],size,row['audit']['numerical_status'],row['audit']['errors'],flush=True)
        if failures:return stop('PROBE_RUNTIME_FAILURE')
        if row['audit']['numerical_status']!='passed' and not plan.get('continue_after_numerical_failure',False):
            return stop('PROBE_NUMERICAL_REJECTION',row['audit']['numerical_status'])
    data['convergence']={c['id']:convergence([r for r in data['attempts'] if r['case']==c['id']],plan['policy']) for c in plan['cases']}
    data['source_versions_consistent']=all(r['sources_digest']==digest for r in data['attempts'])
    data['finished_at']=w.now();data['numerical_status']='passed' if data['source_versions_consistent'] and all(r['audit']['numerical_status']=='passed' for r in data['attempts']) and not any(data['convergence'].values()) else 'failed'
    w.atomic(out/'batch.json',data);print('FINISHED',out,data['numerical_status'],flush=True)
    return int(data['numerical_status']!='passed')
if __name__=='__main__':raise SystemExit(main())
