"""One source-bound numerical contact-formulation experiment. No automatic retry."""
import argparse
import contextlib
from pathlib import Path
import shutil
import site
import sys
from types import SimpleNamespace
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w
from m3_native_guard import require_clear
from mechanics.bolted_probe import POLICY,audit
from assess_m3_bolt_freebody import assess
from probe_m3_bolt_live import run as probe

BASE=ROOT/'output/m3_bolt_probe/2527384a0713/evidence.json'
TRIALS=ROOT/'output/m3_bolt_probe/numerical_trials'

def inputs(ep):
    e=w.read(ep)
    if e['stage']!='completed' or e['solver_error']!=0:raise ValueError('BASELINE_NOT_COMPLETED')
    if not all(w.sha(ep.parent/n)==h for n,h in e['artifacts'].items()):raise ValueError('BASELINE_CHANGED')
    if w.sha(ep.parent/'source/src/mechanics/bolted_probe.py')!=w.sha(ROOT/'src/mechanics/bolted_probe.py'):
        raise ValueError('AUDITOR_CHANGED')
    if e['options']['NoPenetration2'] is not True:raise ValueError('BASELINE_NOT_MORTAR')
    return e

def prepare():
    require_clear(ROOT);baseline=inputs(BASE)
    regression=ROOT/'output/m3_bolt_checks/15223d65daff/checks.json';checks=w.read(regression)
    if not checks['ok'] or checks['sources_digest']!=w.digest(w.sources()):raise ValueError('CURRENT_REGRESSION_REQUIRED')
    args=dict(baseline['arguments']);args['contact_accuracy']='standard'
    geometry=Path(args['parts_from'])
    for name,row in baseline['reused_parts'].items():
        if w.sha(geometry/(name+'.sldprt'))!=row['sha256']:raise ValueError('GEOMETRY_CHANGED')
    original=w.read(ROOT/'output/m3_bolt_probe/batches/8dbd3d99ed27/batch.json')
    plan={'created_at':w.now(),'scope':'one_numerical_diagnostic','engineering_accepted':False,
        'hypothesis':'The direct-friction/element-grid discrepancy may depend on the documented NoPenetration2 mortar accuracy option.',
        'changed_physical_solver_option':{'NoPenetration2':{'baseline':True,'trial':False}},
        'attempt_limit':1,'solver_wait':'synchronous_RunAnalysis_return','automatic_retry':False,
        'stop_on_any_failure':True,'policy':POLICY,'baseline':str(BASE),'baseline_sha256':w.sha(BASE),
        'baseline_raw_sha256':w.sha(BASE.parent/'raw_results.json'),'arguments':args,
        'geometry_proof_sha256':w.sha(geometry/'geometry.json'),
        'sources_digest':w.digest(w.sources()),'probe_sha256':w.sha(ROOT/'tools/probe_m3_bolt_live.py'),
        'runner_sha256':w.sha(__file__),'lifecycle_sha256':w.sha(ROOT/'tools/m3_probe_lifecycle.py'),
        'native_guard_sha256':w.sha(ROOT/'tools/m3_native_guard.py'),
        'regression':str(regression),'regression_sha256':w.sha(regression),
        'original_five_case_gaps':original['convergence'],
        'original_batch_sha256':w.sha(ROOT/'output/m3_bolt_probe/batches/8dbd3d99ed27/batch.json'),
        'sources':[
          'https://help.solidworks.com/2024/english/api/swsimulationapi/SolidWorks.Interop.cosworks~SolidWorks.Interop.cosworks.ICWStaticStudyOptions_members.html',
          'https://help.solidworks.com/2025/English/api/swsimulationapi/SolidWorks.Interop.cosworks~SolidWorks.Interop.cosworks.ICWStaticStudyOptions~NoPenetration2.html',
          'https://help.solidworks.com/2019/English/SolidWorks/Cworks/IDC_HELP_PRESTATIC_OPTIONS.htm'],
        'success_required':['unchanged original single-level audit passes','independent freebody grid audit passes',
            'verified input/readback equivalence except NoPenetration2','complete solver return and immutable raw results'],
        'limits':['One mesh cannot establish convergence or full M3.','Do not replace direct-friction gate with grid diagnostics.']}
    out=TRIALS/uuid4().hex[:12];out.mkdir(parents=True)
    w.atomic(out/'plan.json',plan);shutil.copy2(__file__,out/'runner_source.py')
    return out

def execute(folder,pid):
    from win32com.client import GetActiveObject
    from bridge.sw_session import cast
    folder=w.inside(TRIALS,folder);plan=w.read(folder/'plan.json');require_clear(ROOT)
    baseline=inputs(Path(plan['baseline']))
    if plan['attempt_limit']!=1 or plan['policy']!=POLICY:raise ValueError('TRIAL_POLICY_CHANGED')
    expected={'runner_sha256':Path(__file__),'probe_sha256':ROOT/'tools/probe_m3_bolt_live.py',
        'lifecycle_sha256':ROOT/'tools/m3_probe_lifecycle.py','native_guard_sha256':ROOT/'tools/m3_native_guard.py',
        'baseline_sha256':Path(plan['baseline']),'regression_sha256':Path(plan['regression'])}
    if any(w.sha(path)!=plan[key] for key,path in expected.items()) or w.digest(w.sources())!=plan['sources_digest']:
        raise ValueError('PINNED_SOURCE_CHANGED')
    if w.sha(Path(plan['arguments']['parts_from'])/'geometry.json')!=plan['geometry_proof_sha256']:
        raise ValueError('GEOMETRY_PROOF_CHANGED')
    with w.lock(ROOT/'output/.p6_cad.lock'):
        require_clear(ROOT);app=cast(GetActiveObject('SldWorks.Application'),'ISldWorks')
        if app.GetProcessID()!=pid:raise ValueError('PREFLIGHT_PID_MISMATCH')
        paths=[cast(raw,'IModelDoc2').GetPathName() for raw in (app.GetDocuments() or ())]
        if paths or app.ActiveDoc is not None:raise ValueError('PREFLIGHT_REQUIRES_EMPTY_SESSION')
        w.atomic(folder/'preflight.json',{'checked_at':w.now(),'native_pid':pid,'open_documents':paths,
            'active_document_is_null':True,'read_only':True,'pending_guard_absent':True})
        with (folder/'execution.claim').open('x',encoding='ascii') as f:f.write(w.sha(folder/'plan.json'))
    app=None
    data={'started_at':w.now(),'stage':'dispatching_one_probe','plan_sha256':w.sha(folder/'plan.json'),
        'native_pid_expected':pid,'engineering_accepted':False,'automatic_retry':False}
    w.atomic(folder/'result.json',data)
    before=set((ROOT/'output/m3_bolt_probe').glob('*/evidence.json'))
    with (folder/'probe.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        try:code=probe(SimpleNamespace(**plan['arguments'],expected_native_pid=pid))
        except BaseException:
            data.update(stage='client_exception',native_state_unknown=True,finished_at=w.now())
            w.atomic(folder/'result.json',data);raise
    created=set((ROOT/'output/m3_bolt_probe').glob('*/evidence.json'))-before
    if len(created)!=1:raise RuntimeError('AMBIGUOUS_PROBE_EVIDENCE')
    ep=created.pop();e=w.read(ep)
    data.update(probe=str(ep),probe_sha256=w.sha(ep),probe_exit_code=code)
    if code!=0 or e.get('error') or e.get('stage')!='completed' or e.get('solver_call_returned') is not True:
        data.update(stage='stopped_runtime_failure',error=e.get('error'),last_stage=e.get('stage'),finished_at=w.now())
        w.atomic(folder/'result.json',data);return 1
    checks={}
    for key,value in baseline['arguments'].items():checks['argument_'+key]=e['arguments'][key]==value
    for key in ('geometry','materials','contact','global_contacts','bolt','contact_penalty_scale','drive','face_proofs','geometry_partition_sha256'):
        checks[key]=e[key]==baseline[key]
    checks['mesh_counts']=all(e['mesh'][k]==baseline['mesh'][k] for k in ('nodes','elements'))
    checks['part_hashes']=all(e['reused_parts'][k]['sha256']==v['sha256'] for k,v in baseline['reused_parts'].items())
    checks['simulation_version']=e['connection']['simulation_version']==baseline['connection']['simulation_version']
    checks['other_static_options']={k:v for k,v in e['options'].items() if k!='NoPenetration2'}=={k:v for k,v in baseline['options'].items() if k!='NoPenetration2'}
    checks['target_option']=e['options']['NoPenetration2'] is False and e['contact_accuracy']['NoPenetration2'] is False
    raw=w.read(ep.parent/'raw_results.json');current=audit(e,raw,POLICY)
    grid=assess(ep,w.read(ROOT/'examples/m3_bolt_freebody_evidence_contract.json'))
    old=audit(baseline,w.read(Path(plan['baseline']).parent/'raw_results.json'),POLICY)
    good=all(checks.values()) and current['numerical_status']=='passed' and grid['diagnostic_status']=='passed'
    data.update(stage='single_level_candidate_passed' if good else 'hypothesis_not_confirmed',
        comparison_checks=checks,original_audit=current,baseline_audit=old,independent_grid=grid,
        solver_started_at=e['solver_started_at'],solver_returned_at=e['solver_returned_at'],
        cleanup_completed=not e.get('cleanup_deferred',True),finished_at=w.now())
    w.atomic(folder/'result.json',data)
    print(folder,data['stage'],current['errors'],grid['errors'],flush=True)
    return 0 if good else 1

if __name__=='__main__':
    p=argparse.ArgumentParser();group=p.add_mutually_exclusive_group(required=True)
    group.add_argument('--prepare',action='store_true');group.add_argument('--run');p.add_argument('--native-pid',type=int)
    args=p.parse_args()
    if args.prepare:print(prepare())
    else:
        if args.native_pid is None:p.error('--native-pid required for run')
        raise SystemExit(execute(ROOT/args.run,args.native_pid))
