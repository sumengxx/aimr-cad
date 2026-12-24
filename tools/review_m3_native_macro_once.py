"""One source-bound in-process BASIC read; no retries, solves, saves or cleanup.

RunMacro2/.swb mechanism reviewed at soheil-mp/solidworks-mcp commit
49f545c586e2e1bd12f99ecddf1813369bd0f778. This is a purpose-written reader,
not an installation or execution of that server. Every dispatch reserves the
native guard first and leaves it for explicit review, including after success.
"""
import argparse
import math
import os
from pathlib import Path
import shutil
import site
import subprocess
import sys
import traceback
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from m3_native_guard import PENDING,require_clear,mark_pending


def literal(value):
    """Pure ASCII BASIC string expression, independent of the ANSI code page."""
    parts=[];chunk=''
    for char in str(value):
        if ord(char)<128:chunk+=char.replace('"','""')
        else:
            if chunk:parts.append('"'+chunk+'"');chunk=''
            for offset in range(0,len(char.encode('utf-16-le')),2):
                unit=int.from_bytes(char.encode('utf-16-le')[offset:offset+2],'little')
                parts.append('ChrW('+str(unit)+')')
    if chunk or not parts:parts.append('"'+chunk+'"')
    return ' & '.join(parts)


def macro_source(plan,outfile):
    # Each record is separately closed so the watchdog sees the last completed
    # stage even if the result getter never returns. No COM cleanup in handlers.
    return '\r\n'.join([
        'Dim m3File As String',
        'Sub RecordLine(ByVal text As String)',
        '    Dim handle As Integer',
        '    handle = FreeFile',
        '    Open m3File For Append As #handle',
        '    Print #handle, text',
        '    Close #handle',
        'End Sub',
        'Sub main()',
        '    Dim app As Object, model As Object, callback As Object, cosmos As Object',
        '    Dim cwDoc As Object, manager As Object, study As Object, results As Object',
        '    Dim values As Variant, nativeError As Long, item As Long',
        '    m3File = '+literal(outfile),
        '    On Error GoTo Failure',
        '    RecordLine "START|'+plan['token']+'"',
        '    Set app = Application.SldWorks',
        '    RecordLine "PID|" & Trim(Str(app.GetProcessID()))',
        '    If app.GetProcessID() <> '+str(plan['native_pid'])+' Then',
        '        RecordLine "FAIL|PID_MISMATCH"',
        '        Exit Sub',
        '    End If',
        '    Set model = app.ActiveDoc',
        '    If model Is Nothing Then',
        '        RecordLine "FAIL|NO_ACTIVE_DOCUMENT"',
        '        Exit Sub',
        '    End If',
        '    If LCase(model.GetPathName()) <> LCase('+literal(plan['model'])+') Then',
        '        RecordLine "FAIL|DOCUMENT_MISMATCH"',
        '        Exit Sub',
        '    End If',
        '    RecordLine "PATH_MATCH"',
        '    Set callback = app.GetAddInObject("SldWorks.Simulation")',
        '    If callback Is Nothing Then',
        '        RecordLine "FAIL|SIMULATION_NOT_LOADED"',
        '        Exit Sub',
        '    End If',
        '    Set cosmos = callback.CosmosWorks',
        '    Set cwDoc = cosmos.ActiveDoc',
        '    Set manager = cwDoc.StudyManager',
        '    If manager.StudyCount <> 1 Or manager.ActiveStudy <> 0 Then',
        '        RecordLine "FAIL|STUDY_BINDING"',
        '        Exit Sub',
        '    End If',
        '    Set study = manager.GetStudy(0)',
        '    If study.Name <> '+literal(plan['study'])+' Then',
        '        RecordLine "FAIL|STUDY_NAME"',
        '        Exit Sub',
        '    End If',
        '    RecordLine "STUDY_MATCH"',
        '    Set results = study.Results',
        '    nativeError = -999',
        '    RecordLine "NATIVE_ENTER"',
        '    values = results.GetConnectorForces2(1, '+literal(plan['bolt_name'])+', 0, nativeError)',
        '    RecordLine "NATIVE_RETURN|" & Trim(Str(nativeError)) & "|" & Trim(Str(VarType(values)))',
        '    If nativeError <> 0 Then',
        '        RecordLine "FAIL|NATIVE_ERROR"',
        '        Exit Sub',
        '    End If',
        '    If Not IsArray(values) Then',
        '        RecordLine "FAIL|EMPTY_OR_NON_ARRAY"',
        '        Exit Sub',
        '    End If',
        '    If UBound(values) - LBound(values) + 1 <> 16 Then',
        '        RecordLine "FAIL|VECTOR_LAYOUT"',
        '        Exit Sub',
        '    End If',
        '    For item = LBound(values) To UBound(values)',
        '        RecordLine "VALUE|" & Trim(Str(item - LBound(values))) & "|" & Trim(Str(CDbl(values(item))))',
        '    Next item',
        '    RecordLine "COMPLETE|'+plan['token']+'"',
        '    Exit Sub',
        'Failure:',
        '    RecordLine "ERROR|" & Trim(Str(Err.Number))',
        'End Sub',''])


def assess(lines,plan):
    """No completion inferred from a successful RunMacro2 return code."""
    data={'macro_started':bool(lines and lines[0]=='START|'+plan['token']),
          'native_call_entered':lines.count('NATIVE_ENTER')==1,
          'native_call_returned':sum(s.startswith('NATIVE_RETURN|') for s in lines)==1,
          'completed':bool(lines and lines[-1]=='COMPLETE|'+plan['token']),
          'verified':False,'serialization_relative_tolerance':1e-14,
          'serialization_absolute_tolerance':1e-14}
    data['errors']=[s for s in lines if s.startswith(('FAIL|','ERROR|'))]
    try:
        returned=[s.split('|') for s in lines if s.startswith('NATIVE_RETURN|')]
        if data['native_call_returned']:
            data.update(native_error=int(returned[0][1]),native_variant_type=int(returned[0][2]))
        rows=[s.split('|') for s in lines if s.startswith('VALUE|')]
        if [int(row[1]) for row in rows]!=list(range(16)):return data
        values=[float(row[2]) for row in rows]
        if not all(math.isfinite(v) for v in values):return data
        data['forces']=values
        data['max_abs_difference']=max(abs(a-b) for a,b in zip(values,plan['expected']))
        trace_prefix=['START|'+plan['token'],'PID|'+str(plan['native_pid']),
                      'PATH_MATCH','STUDY_MATCH','NATIVE_ENTER']
        data['verified']=all((data['macro_started'],data['native_call_entered'],
            data['native_call_returned'],data['completed'],not data['errors'],
            len(lines)==23,lines[:5]==trace_prefix,
            lines[5].startswith('NATIVE_RETURN|'),
            data.get('native_error')==0,bool(data.get('native_variant_type',0)&8192),lines.count('PATH_MATCH')==1,
            lines.count('STUDY_MATCH')==1,lines.count('PID|'+str(plan['native_pid']))==1,
            all(math.isclose(a,b,rel_tol=1e-14,abs_tol=1e-14) for a,b in zip(values,plan['expected']))))
    except (ValueError,IndexError,TypeError):data['errors'].append('INVALID_OUTPUT')
    return data


def prepare(ep,pid):
    ep=w.inside(ROOT/'output/m3_bolt_probe',ep);e=w.read(ep)
    if e.get('stage')!='completed' or len(e.get('connector_forces',[]))!=16:
        raise ValueError('Completed 16-component source required')
    if not all(w.sha(ep.parent/name)==value for name,value in e['artifacts'].items()):
        raise ValueError('Source artifact changed')
    if pid<=0:raise ValueError('Native PID required')
    folder=ROOT/'output/m3_bolt_probe/native_macro_review'/uuid4().hex[:12]
    folder.mkdir(parents=True)
    plan={'token':uuid4().hex,'evidence':str(ep),'evidence_sha256':w.sha(ep),
          'model':str(ep.parent/'bolt.SLDASM'),'study':'M3_bolt_probe',
          'bolt_name':e['bolt_name'],'expected':e['connector_forces'],'native_pid':pid,
          'artifacts':e['artifacts'],'attempt_limit':1,'timeout_seconds':40,
          'scope':'benchmark','accepted':False,'mechanical_status':'unverified',
          'prepared_at':w.now(),'reference_commit':'49f545c586e2e1bd12f99ecddf1813369bd0f778'}
    macro=folder/'m3_connector.swb'
    macro.write_bytes(macro_source(plan,folder/'native.out').encode('ascii'))
    shutil.copy2(__file__,folder/'tool_source.py')
    shutil.copy2(ROOT/'tools/m3_native_guard.py',folder/'guard_source.py')
    plan['macro_sha256']=w.sha(macro);plan['tool_sha256']=w.sha(__file__)
    w.atomic(folder/'plan.json',plan)
    return folder/'plan.json'


def worker(planpath):
    from win32com.client import GetActiveObject
    from bridge.sw_session import cast
    folder=planpath.parent;plan=w.read(planpath)
    pending=w.read(ROOT/PENDING)
    if pending.get('token')!=plan['token']:raise RuntimeError('WORKER_NOT_RESERVED')
    d={'pid':os.getpid(),'stage':'attach','solver_run':False,'saved':False,
       'plugin_reloaded':False,'com_cleanup':False,'accepted':False,'started_at':w.now()}
    def stage(value):
        d['stage']=value;w.atomic(folder/'worker.json',d);print(value,flush=True)
    try:
        stage('attach')
        app=cast(GetActiveObject('SldWorks.Application'),'ISldWorks')
        d['native_pid']=app.GetProcessID()
        if d['native_pid']!=plan['native_pid']:raise RuntimeError('PID_MISMATCH')
        if list(app.GetDocuments() or ()):raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        if app.GetAddInObject('SldWorks.Simulation') is None:raise RuntimeError('SIMULATION_NOT_LOADED')
        stage('open_requested')
        model=cast(app.OpenDoc6(plan['model'],2,3,'',0,0),'IModelDoc2')
        if model is None:raise RuntimeError('OPEN_FAILED')
        d['opened_by_us']=True
        if Path(model.GetPathName()).resolve()!=Path(plan['model']).resolve():
            raise RuntimeError('OPENED_DOCUMENT_MISMATCH')
        app.ActivateDoc2(model.GetTitle(),False,0)
        stage('run_macro')
        returned=app.RunMacro2(str(folder/'m3_connector.swb'),'m3_connector','main',0,0)
        d['run_macro_returned']=True;d['run_macro_result']=list(returned)
        stage('macro_returned')
        # No simulation getter or CloseDoc in this external client.
        stage('completed')
    except Exception as exc:
        d.update(error=str(exc),traceback=traceback.format_exc(),failed_stage=d['stage'])
        stage('error')
    d['finished_at']=w.now();w.atomic(folder/'worker.json',d)
    return 0 if d['stage']=='completed' else 1


def run(planpath):
    planpath=w.inside(ROOT/'output/m3_bolt_probe/native_macro_review',planpath)
    folder=planpath.parent;plan=w.read(planpath);ep=Path(plan['evidence'])
    with w.lock(ROOT/'output/.p6_cad.lock'):
        require_clear(ROOT)
        if w.sha(ep)!=plan['evidence_sha256'] or w.sha(__file__)!=plan['tool_sha256']:
            raise ValueError('Plan/source changed; prepare a new review')
        if w.sha(folder/'m3_connector.swb')!=plan['macro_sha256']:
            raise ValueError('Macro changed')
        if not all(w.sha(ep.parent/name)==value for name,value in plan['artifacts'].items()):
            raise ValueError('Source artifacts changed')
        with (folder/'execution.claim').open('x',encoding='ascii') as handle:handle.write(plan['token'])
        mark_pending(ROOT,{'review':str(folder),'token':plan['token'],'native_pid':plan['native_pid'],
            'reason':'ONE_MACRO_RESERVED_REQUIRES_REVIEW','recorded_at':w.now(),
            'server_call_cancelled':False})
        receipt={'plan_sha256':w.sha(planpath),'attempt_limit':1,'accepted':False,
            'mechanical_status':'unverified','started_at':w.now(),'parent_com_cleanup':False,
            'timeout_scope':'owned_python_client_only','native_guard_retained_for_review':True}
        w.atomic(folder/'review.json',receipt)
        with (folder/'worker.log').open('w',encoding='utf-8') as handle:
            child=subprocess.Popen([sys.executable,'-X','utf8',__file__,'--worker-plan',str(planpath)],
                cwd=ROOT,stdout=handle,stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            receipt['worker_pid']=child.pid;w.atomic(folder/'review.json',receipt)
            try:receipt['exit_code']=child.wait(timeout=plan['timeout_seconds'])
            except subprocess.TimeoutExpired:
                child.terminate();child.wait(timeout=10);receipt['timed_out']=True
        receipt['worker']=w.read(folder/'worker.json') if (folder/'worker.json').is_file() else None
        lines=(folder/'native.out').read_text(encoding='ascii',errors='replace').splitlines() if (folder/'native.out').exists() else []
        receipt['native_output']=lines;receipt['assessment']=assess(lines,plan)
        receipt['hashes_unchanged']=all(w.sha(ep.parent/name)==value for name,value in plan['artifacts'].items())
        state=receipt['worker'] or {}
        receipt['ok']=receipt.get('exit_code')==0 and state.get('stage')=='completed' and receipt['assessment']['verified'] and receipt['hashes_unchanged']
        receipt['finished_at']=w.now();w.atomic(folder/'review.json',receipt)
        w.atomic(folder/'manifest.json',{'files':w.inventory(folder)})
        return receipt


def main():
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--prepare');group.add_argument('--run');group.add_argument('--worker-plan')
    parser.add_argument('--native-pid',type=int)
    args=parser.parse_args()
    if args.worker_plan:return worker(Path(args.worker_plan))
    if args.prepare:
        if not args.native_pid:parser.error('--native-pid is required with --prepare')
        print(prepare(ROOT/args.prepare,args.native_pid));return 0
    result=run(ROOT/args.run)
    print({k:result.get(k) for k in ('ok','timed_out','assessment','hashes_unchanged')})
    return 0 if result['ok'] else 1


if __name__=='__main__':raise SystemExit(main())
