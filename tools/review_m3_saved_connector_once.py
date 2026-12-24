"""One attach-only saved connector read. Never retries, reloads, solves or saves."""
import argparse
import gc
import math
import os
import shutil
import site
import subprocess
import sys
import traceback
from pathlib import Path
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from m3_native_guard import PENDING,require_clear,mark_pending


def validate_association(ep,association):
    """A GUI-loaded document is usable only with a matching successful export."""
    association=w.inside(ROOT/'output/m3_bolt_probe/association_review',association)
    plan=w.read(association/'plan.json');state=w.read(association/'session.json')
    proof=w.read(association/'csv_verification.json')
    if Path(plan['evidence']).resolve()!=ep.resolve() or w.sha(ep)!=plan['evidence_sha256']:
        raise ValueError('GUI_SOURCE_BINDING')
    if state.get('stage')!='gui_finished' or state.get('error') or state.get('source_hashes_unchanged') is not True:
        raise ValueError('GUI_NOT_SUCCESSFULLY_FINISHED')
    csvpath=association/'gui_connector_resultants.csv'
    if proof.get('ok') is not True or proof.get('evidence_sha256')!=w.sha(ep) or proof.get('csv_sha256')!=w.sha(csvpath):
        raise ValueError('GUI_EXPORT_BINDING')
    from verify_m3_gui_connector_csv import compare
    compare(csvpath.read_bytes().decode('gb18030'),w.read(ep))
    copy=association/'input_copy'
    if not all(w.sha(copy/name)==value for name,value in plan['copy_initial_hashes'].items()):
        raise ValueError('GUI_COPY_CHANGED')
    return {'association':str(association),'native_pid':state['native_pid'],
            'model':str(copy/'bolt.SLDASM'),'result_folder':str(copy),
            'csv_sha256':w.sha(csvpath),'proof_sha256':w.sha(association/'csv_verification.json'),
            'session_sha256':w.sha(association/'session.json'),'copy_hashes':plan['copy_initial_hashes']}


def worker(ep,out,association=None):
    from win32com.client import GetActiveObject
    from bridge.sw_session import cast
    from simulation import runtime as sim
    from simulation.static_benchmark import array_result
    evidence=w.read(ep);folder=ep.parent
    d={'pid':os.getpid(),'accepted':False,'solver_run':False,'saved':False,
       'plugin_reloaded':False,'first_result_access':'GetConnectorForces2','stage':'attach',
       'started_at':w.now()}
    def stage(name):
        d['stage']=name;w.atomic(out/'worker.json',d);print(name,flush=True)
    try:
        bound=validate_association(ep,association) if association else None
        if bound and w.read(ROOT/PENDING).get('review')!=str(out):
            raise RuntimeError('GUI_WORKER_NOT_RESERVED')
        stage('attach')
        # GetActiveObject cannot launch a new SOLIDWORKS process.
        app=cast(GetActiveObject('SldWorks.Application'),'ISldWorks')
        d['native_pid']=app.GetProcessID()
        if bound:
            if d['native_pid']!=bound['native_pid']:raise RuntimeError('GUI_PID_MISMATCH')
            model=cast(app.ActiveDoc,'IModelDoc2')
            if model is None or Path(model.GetPathName()).resolve()!=Path(bound['model']).resolve():
                raise RuntimeError('GUI_ACTIVE_DOCUMENT_MISMATCH')
            allowed={Path(bound['result_folder'])/name for name in ('bolt.SLDASM','lower.sldprt','upper.sldprt')}
            if any(Path(cast(raw,'IModelDoc2').GetPathName()).resolve() not in allowed for raw in (app.GetDocuments() or ())):
                raise RuntimeError('OTHER_DOCUMENTS_OPEN')
            d.update(preopened_gui_copy=True,com_cleanup=False,gui_binding=bound)
        elif list(app.GetDocuments() or ()):
            raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        callback,cosmos,d['connection']=sim.connect(app,allow_load=False)
        if cosmos is None:raise RuntimeError('EXISTING_SIMULATION_NOT_AVAILABLE')
        if not bound:
            stage('open_requested')
            model=cast(app.OpenDoc6(str(folder/'bolt.sldasm'),2,3,'',0,0),'IModelDoc2')
            if model is None:raise RuntimeError('OPEN_FAILED')
            d['opened_by_us']=True;stage('activate')
            app.ActivateDoc2(model.GetTitle(),False,0)
        cw_doc=sim.cast(cosmos.ActiveDoc,'ICWModelDoc')
        mgr=sim.cast(cw_doc.StudyManager,'ICWStudyManager')
        if mgr.StudyCount!=1:raise RuntimeError('EXPECTED_ONE_STUDY')
        if bound:
            if mgr.ActiveStudy!=0:raise RuntimeError('GUI_ACTIVE_STUDY_MISMATCH')
        else:mgr.ActiveStudy=0
        study=sim.cast(mgr.GetStudy(0),'ICWStudy')
        if bound:
            if study.Name!='M3_bolt_probe':raise RuntimeError('GUI_STUDY_NAME_MISMATCH')
            options=sim.cast(study.StaticStudyOptions,'ICWStaticStudyOptions')
            d['result_folder']=options.ResultFolder
            if Path(d['result_folder']).resolve()!=Path(bound['result_folder']).resolve():
                raise RuntimeError('GUI_RESULT_FOLDER_MISMATCH')
        results=sim.cast(study.Results,'ICWResults')
        stage('connector_forces')
        raw=results.GetConnectorForces2(1,evidence['bolt_name'],0,0)
        d['native_call_returned']=True
        if isinstance(raw,(tuple,list)) and len(raw)==2:
            d.update(returned_object_is_null=raw[0] is None,returned_error_code=raw[1])
        stage('connector_returned')
        values=array_result(raw,'connector')
        if len(values)!=16 or not all(math.isfinite(v) for v in values):
            raise RuntimeError('CONNECTOR_VECTOR_LAYOUT')
        d['forces']=values;d['exact_equal']=values==evidence['connector_forces']
        d['max_abs_difference']=max(abs(a-b) for a,b in zip(values,evidence['connector_forces']))
        if bound:
            stage('completed')
            d['finished_at']=w.now();w.atomic(out/'worker.json',d)
            return 0 if d['exact_equal'] else 1
        stage('release_simulation_references')
        results=study=mgr=cw_doc=cosmos=callback=None;gc.collect()
        owned={(folder/name).resolve() for name in ('bolt.sldasm','lower.sldprt','upper.sldprt')}
        stage('close_owned')
        titles=[]
        for raw in list(app.GetDocuments() or ()):
            doc=cast(raw,'IModelDoc2')
            if Path(doc.GetPathName()).resolve() in owned:titles.append(doc.GetTitle())
        for title in titles:app.CloseDoc(title)
        stage('completed')
    except Exception as exc:
        # No COM recovery/CloseDoc from an uncertain error path.
        d.update(error=str(exc),traceback=traceback.format_exc(),failed_stage=d['stage'])
        stage('error')
    d['finished_at']=w.now();w.atomic(out/'worker.json',d)
    return 0 if d.get('exact_equal') and d['stage']=='completed' else 1


def supervise(ep,out,timeout,association=None):
    receipt={'evidence':str(ep),'evidence_sha256':w.sha(ep),'accepted':False,
             'started_at':w.now(),'timeout_seconds':timeout,'attempt_limit':1,
             'timeout_scope':'owned_python_client_only','parent_com_cleanup':False}
    command=[sys.executable,'-X','utf8',__file__,str(ep),'--worker-out',str(out)]
    if association:
        bound=validate_association(ep,association);w.atomic(out/'gui_binding.json',bound)
        receipt['gui_binding']=bound
        pending=mark_pending(ROOT,{'review':str(out),'association':str(association),
            'native_pid':bound['native_pid'],'reason':'AFTER_GUI_READ_REQUIRES_REVIEW',
            'server_call_cancelled':False,'recorded_at':w.now()})
        receipt['native_state_pending']=str(pending)
        command+=['--association',str(association)]
        w.atomic(out/'review.json',receipt)
    with (out/'worker.log').open('w',encoding='utf-8') as log:
        child=subprocess.Popen(command,
                               cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,
                               creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        receipt['worker_pid']=child.pid
        try:receipt['exit_code']=child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            child.terminate();child.wait(timeout=10);receipt['timed_out']=True
    receipt['worker']=w.read(out/'worker.json') if (out/'worker.json').is_file() else None
    state=receipt['worker'] or {}
    interacting=state.get('opened_by_us') or state.get('failed_stage',state.get('stage'))=='open_requested'
    uncertain=receipt.get('timed_out') or (interacting and state.get('stage')!='completed')
    if uncertain and not association:
        pending=mark_pending(ROOT,{'review':str(out),'worker_pid':child.pid,
                                  'native_pid':state.get('native_pid'),'last_stage':state.get('failed_stage',state.get('stage')),
                                  'evidence':str(ep),'reason':'NATIVE_STATE_REQUIRES_REVIEW',
                                  'server_call_cancelled':False,'recorded_at':w.now()})
        receipt['native_state_pending']=str(pending)
    e=w.read(ep)
    receipt['hashes_unchanged']=all(w.sha(ep.parent/name)==digest for name,digest in e['artifacts'].items())
    receipt['copy_hashes_unchanged']=not association or all(w.sha(Path(bound['result_folder'])/name)==value for name,value in bound['copy_hashes'].items())
    receipt['ok']=receipt.get('exit_code')==0 and state.get('stage')=='completed' and state.get('exact_equal') is True and receipt['hashes_unchanged'] and receipt['copy_hashes_unchanged']
    receipt['finished_at']=w.now();w.atomic(out/'review.json',receipt)
    return receipt


def main():
    parser=argparse.ArgumentParser();parser.add_argument('evidence')
    parser.add_argument('--timeout',type=int,default=40);parser.add_argument('--worker-out')
    parser.add_argument('--association')
    args=parser.parse_args();ep=(ROOT/args.evidence).resolve()
    if not ep.is_relative_to(ROOT/'output/m3_bolt_probe'):raise ValueError('Only own bolt probe')
    association=(ROOT/args.association).resolve() if args.association else None
    if args.worker_out:return worker(ep,Path(args.worker_out),association)
    if not 1<=args.timeout<=60:raise ValueError('Timeout must be 1..60 seconds')
    with w.lock(ROOT/'output/.p6_cad.lock'):
        require_clear(ROOT)
        e=w.read(ep)
        if e.get('stage')!='completed' or len(e.get('connector_forces',[]))!=16:raise ValueError('Completed source vector required')
        if not all(w.sha(ep.parent/name)==digest for name,digest in e['artifacts'].items()):raise ValueError('Source artifacts changed')
        if association:
            validate_association(ep,association)
            with (association/'api_after_gui.claim').open('x',encoding='utf-8') as f:f.write(w.now())
        out=ROOT/'output/m3_bolt_probe/safe_connector_review'/uuid4().hex[:12];out.mkdir(parents=True)
        shutil.copy2(__file__,out/'tool_source.py')
        shutil.copy2(ROOT/'tools/m3_native_guard.py',out/'native_guard_source.py')
        print('ONE_READ',out,flush=True)
        receipt=supervise(ep,out,args.timeout,association)
        print({key:receipt.get(key) for key in ('ok','timed_out','native_state_pending','hashes_unchanged')},flush=True)
        return 0 if receipt['ok'] else 1


if __name__=='__main__':raise SystemExit(main())
