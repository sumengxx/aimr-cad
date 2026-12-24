"""Prepare and hold an owned copy for GUI-only CWR association diagnosis.

No solver, result getter, Save, CloseDoc or add-in reload is dispatched here.
The guard and CAD lock cover the whole visible inspection; exit never cleans
up COM or clears the guard. Original evidence stays immutable.
"""
import argparse
import os
from pathlib import Path
import shutil
import site
import sys
import time
import traceback
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from m3_native_guard import require_clear,mark_pending


def prepare(ep):
    ep=w.inside(ROOT/'output/m3_bolt_probe',ep);e=w.read(ep)
    if e.get('stage')!='completed':raise ValueError('Completed source required')
    if not all(w.sha(ep.parent/n)==v for n,v in e['artifacts'].items()):
        raise ValueError('Source artifact changed')
    folder=ROOT/'output/m3_bolt_probe/association_review'/uuid4().hex[:12]
    copy=folder/'input_copy';copy.mkdir(parents=True)
    selected=['bolt.SLDASM','lower.sldprt','upper.sldprt','bolt-M3_bolt_probe.CWR']
    for name in selected:
        shutil.copy2(ep.parent/name,copy/name)
        if w.sha(copy/name)!=e['artifacts'][name]:raise ValueError('Copy differs')
    plan={'evidence':str(ep),'evidence_sha256':w.sha(ep),'source_artifacts':e['artifacts'],
          'copy_initial_hashes':{n:w.sha(copy/n) for n in selected},'token':uuid4().hex,
          'scope':'benchmark','accepted':False,'mechanical_status':'unverified',
          'prepared_at':w.now(),'purpose':'GUI official results validation/link on independent copy',
          'solver_allowed':False,'getter_allowed':False,'save_original_allowed':False,
          'tool_sha256':w.sha(__file__)}
    shutil.copy2(__file__,folder/'tool_source.py')
    shutil.copy2(ROOT/'tools/m3_native_guard.py',folder/'guard_source.py')
    w.atomic(folder/'plan.json',plan)
    return folder/'plan.json'


def hold(planpath,pid):
    from win32com.client import GetActiveObject
    from bridge.sw_session import cast
    planpath=w.inside(ROOT/'output/m3_bolt_probe/association_review',planpath)
    folder=planpath.parent;plan=w.read(planpath);ep=Path(plan['evidence'])
    d={'stage':'preflight','pid':os.getpid(),'native_pid_expected':pid,'accepted':False,
       'solver_run':False,'result_getter_called':False,'com_cleanup':False,'started_at':w.now()}
    def stage(value):
        d['stage']=value;w.atomic(folder/'session.json',d);print(value,flush=True)
    with w.lock(ROOT/'output/.p6_cad.lock'):
      try:
        require_clear(ROOT)
        if w.sha(__file__)!=plan['tool_sha256'] or w.sha(ep)!=plan['evidence_sha256']:
            raise ValueError('Plan source changed')
        if not all(w.sha(folder/'input_copy'/n)==v for n,v in plan['copy_initial_hashes'].items()):
            raise ValueError('Input copy changed')
        with (folder/'execution.claim').open('x',encoding='ascii') as f:f.write(plan['token'])
        mark_pending(ROOT,{'review':str(folder),'token':plan['token'],'native_pid':pid,
            'worker_pid':os.getpid(),'reason':'CWR_ASSOCIATION_GUI_REQUIRES_REVIEW',
            'server_call_cancelled':False,'recorded_at':w.now()})
        stage('attach')
        app=cast(GetActiveObject('SldWorks.Application'),'ISldWorks')
        d['native_pid']=app.GetProcessID()
        if d['native_pid']!=pid:raise RuntimeError('PID_MISMATCH')
        if list(app.GetDocuments() or ()):raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        if app.GetAddInObject('SldWorks.Simulation') is None:raise RuntimeError('SIMULATION_NOT_LOADED')
        stage('open_copy')
        model=cast(app.OpenDoc6(str(folder/'input_copy/bolt.SLDASM'),2,1,'',0,0),'IModelDoc2')
        if model is None:raise RuntimeError('OPEN_FAILED')
        if Path(model.GetPathName()).resolve()!=(folder/'input_copy/bolt.SLDASM').resolve():
            raise RuntimeError('COPY_BINDING_FAILED')
        app.ActivateDoc2(model.GetTitle(),False,0)
        d['open_documents']=[cast(raw,'IModelDoc2').GetPathName() for raw in (app.GetDocuments() or ())]
        stage('ready_for_gui')
        # One visible review, controlled by a local sentinel. No COM on exit.
        deadline=time.monotonic()+1200
        while not (folder/'finish.request').exists() and time.monotonic()<deadline:
            time.sleep(1)
        stage('gui_finished' if (folder/'finish.request').exists() else 'gui_deadline')
      except BaseException as exc:
        d.update(error=str(exc),traceback=traceback.format_exc(),failed_stage=d['stage'])
        stage('error')
      finally:
        d['source_hashes_unchanged']=w.sha(ep)==plan['evidence_sha256'] and all(w.sha(ep.parent/n)==v for n,v in plan['source_artifacts'].items())
        d['copy_final_hashes']={n:w.sha(folder/'input_copy'/n) for n in plan['copy_initial_hashes']}
        d['finished_at']=w.now();w.atomic(folder/'session.json',d)
    return 1 if d.get('error') or not d['source_hashes_unchanged'] else 0


def main():
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--prepare');group.add_argument('--hold');parser.add_argument('--native-pid',type=int)
    args=parser.parse_args()
    if args.prepare:print(prepare(ROOT/args.prepare));return 0
    if not args.native_pid:parser.error('--native-pid required for hold')
    return hold(ROOT/args.hold,args.native_pid)


if __name__=='__main__':raise SystemExit(main())
