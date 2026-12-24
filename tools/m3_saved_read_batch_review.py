"""Finite saved-read ledger and reviewed GUI/API transitions. Never runs a solver."""
import argparse
import csv
import io
from pathlib import Path
import shutil
import site
import subprocess
import sys
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from m3_native_guard import PENDING,require_clear
from review_m3_cwr_association import prepare
from review_m3_saved_connector_once import validate_association
from verify_m3_gui_connector_csv import compare


def create(batch):
    batch=w.inside(ROOT/'output/m3_bolt_probe/batches',batch);source=w.read(batch)
    included=[];excluded=[]
    for row in source['attempts']:
        ep=Path(row['path']);e=w.read(ep)
        if row['exit_code']!=0 or e.get('stage')!='completed' or len(e.get('connector_forces',[]))!=16:
            excluded.append({'source':ep.parent.name,'case':row['case'],'reason':'ORIGINAL_NO_COMPLETE_VECTOR'});continue
        if w.sha(ep)!=row['sha256']:raise ValueError('BATCH_EVIDENCE_CHANGED')
        if not all(w.sha(ep.parent/n)==v for n,v in e['artifacts'].items()):raise ValueError('SOURCE_CHANGED')
        included.append({'source':ep.parent.name,'case':row['case'],'mesh_mm':row['mesh_mm'],
                         'evidence':str(ep),'evidence_sha256':w.sha(ep)})
    if len({r['source'] for r in included})!=len(included):raise ValueError('DUPLICATE_SOURCE')
    priority={name:i for i,name in enumerate(('negative_displacement','zero_friction','small_displacement','preload','positive_displacement'))}
    included.sort(key=lambda r:(priority[r['case']],-r['mesh_mm']))
    out=ROOT/'output/m3_bolt_probe/saved_read_batches'/uuid4().hex[:12];out.mkdir(parents=True)
    plan={'source_batch':str(batch),'source_batch_sha256':w.sha(batch),'rows':included,'excluded':excluded,
          'accepted':False,'solver_allowed':False,'source_numerical_status':source['numerical_status'],
          'created_at':w.now(),'attempts_per_source':1}
    w.atomic(out/'plan.json',plan)
    w.atomic(out/'state.json',{'plan_sha256':w.sha(out/'plan.json'),'completed':[],'stage':'ready'})
    shutil.copy2(__file__,out/'ledger_tool_source.py')
    return out


def ledger(folder):
    folder=w.inside(ROOT/'output/m3_bolt_probe/saved_read_batches',folder)
    plan=w.read(folder/'plan.json');state=w.read(folder/'state.json')
    if state['plan_sha256']!=w.sha(folder/'plan.json') or w.sha(plan['source_batch'])!=plan['source_batch_sha256']:
        raise ValueError('LEDGER_SOURCE_CHANGED')
    return folder,plan,state


def next_copy(folder):
    folder,plan,state=ledger(folder);require_clear(ROOT)
    if state.get('current'):return Path(state['current']['plan'])
    done={r['source'] for r in state['completed']}
    pending=[r for r in plan['rows'] if r['source'] not in done]
    if not pending:return None
    row=pending[0];ep=Path(row['evidence'])
    if w.sha(ep)!=row['evidence_sha256']:raise ValueError('EVIDENCE_CHANGED')
    prepared=prepare(ep)
    state.update(stage='prepared',current=dict(row,plan=str(prepared)))
    w.atomic(folder/'state.json',state)
    return prepared


def verify_gui(case,list_closed):
    if not list_closed:raise ValueError('NORMAL_GUI_COMPLETION_REQUIRED')
    case=w.inside(ROOT/'output/m3_bolt_probe/association_review',case)
    plan=w.read(case/'plan.json');ep=Path(plan['evidence']);e=w.read(ep)
    p=case/'gui_connector_resultants.csv';text=p.read_bytes().decode('gb18030')
    values=compare(text,e)
    rows=list(csv.reader(io.StringIO(text)));changed=False
    for row in rows:
        if row and row[0].strip()=='抗剪力 (N)':
            row[1]=str(float(row[1])+max(1.,abs(float(row[1]))));changed=True;break
    if not changed:raise ValueError('FORCE_ROW_MISSING')
    buf=io.StringIO();csv.writer(buf).writerows(rows)
    controls={}
    for name,bad in [('altered_force',buf.getvalue()),('wrong_connector',text.replace(e['bolt_name'],'wrong_connector'))]:
        try:compare(bad,e);controls[name]=False
        except ValueError:controls[name]=True
    if not all(controls.values()):raise ValueError('FAULT_CONTROL_NOT_REJECTED')
    if w.sha(ep)!=plan['evidence_sha256'] or not all(w.sha(ep.parent/n)==v for n,v in e['artifacts'].items()):
        raise ValueError('ORIGINAL_CHANGED')
    if not all(w.sha(case/'input_copy'/n)==v for n,v in plan['copy_initial_hashes'].items()):
        raise ValueError('COPY_CHANGED')
    proof={'ok':True,'verified_at':w.now(),'evidence':str(ep),'evidence_sha256':w.sha(ep),
           'csv_sha256':w.sha(p),'values':values,'controls':controls,'original_hashes_unchanged':True,
           'gui_list_normally_closed':True,'full_connector_vector_verified':False,'engineering_accepted':False}
    w.atomic(case/'csv_verification.json',proof)
    shutil.copy2(ROOT/'tools/verify_m3_gui_connector_csv.py',case/'csv_compare_source.py')
    w.atomic(case/'gui_association_observation.json',{'recorded_at':w.now(),'gui_list_normally_closed':True,
        'gui_connector_result_read_succeeded':True,'after_result_folder':str(case/'input_copy'),
        'solver_run':False,'saved':False,'official_validation_not_claimed':True})
    (case/'finish.request').write_text('Verified GUI export; normal list completion observed.\n',encoding='utf-8')
    return proof


def after_gui(case):
    case=w.inside(ROOT/'output/m3_bolt_probe/association_review',case)
    plan=w.read(case/'plan.json');ep=Path(plan['evidence'])
    with w.lock(ROOT/'output/.p6_cad.lock'):
        bound=validate_association(ep,case)
        pending=ROOT/PENDING;record=w.read(pending)
        if Path(record['review']).resolve()!=case or record['reason']!='CWR_ASSOCIATION_GUI_REQUIRES_REVIEW':
            raise ValueError('NOT_THIS_COMPLETED_GUI_GUARD')
        w.atomic(case/'gui_guard_release_review.json',{'reviewed_at':w.now(),'gui_finished':True,
            'successful_csv_proof':bound['proof_sha256'],'prior_guard_sha256':w.sha(pending),
            'scope':'One API read on the same loaded model; no open/close/save/solve/reload'})
        pending.rename(case/'gui_native_call_pending.json')
    code=subprocess.call([sys.executable,'-X','utf8',str(ROOT/'tools/review_m3_saved_connector_once.py'),
                          str(ep),'--association',str(case),'--timeout','40'],cwd=ROOT,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    pending=w.read(ROOT/PENDING)
    data={'exit_code':code,'read':pending['review'],'recorded_at':w.now()}
    w.atomic(case/'api_dispatch.json',data)
    return data


def review_empty(read,ui_empty_observed):
    if not ui_empty_observed:raise ValueError('EMPTY_UI_REVIEW_REQUIRED')
    from win32com.client import GetActiveObject
    from bridge.sw_session import cast
    read=w.inside(ROOT/'output/m3_bolt_probe/safe_connector_review',read)
    r=w.read(read/'review.json')
    if not r['ok'] or not r['worker'].get('native_call_returned') or not r['worker'].get('exact_equal'):
        raise ValueError('NATIVE_READ_NOT_COMPLETED')
    with w.lock(ROOT/'output/.p6_cad.lock'):
        app=cast(GetActiveObject('SldWorks.Application'),'ISldWorks')
        if app.GetProcessID()!=r['worker']['native_pid']:raise ValueError('NATIVE_PID_CHANGED')
        paths=[cast(raw,'IModelDoc2').GetPathName() for raw in (app.GetDocuments() or ())]
        empty={'recorded_at':w.now(),'read_only':True,'native_pid':app.GetProcessID(),
               'open_document_count':len(paths),'open_document_paths':paths,'active_document_is_null':app.ActiveDoc is None}
        w.atomic(read/'empty_session_preflight.json',empty)
        if paths or not empty['active_document_is_null']:raise ValueError('NATIVE_SESSION_NOT_EMPTY')
        ep=Path(r['evidence']);e=w.read(ep);copy=Path(r['gui_binding']['result_folder'])
        if not all(w.sha(ep.parent/n)==v for n,v in e['artifacts'].items()):raise ValueError('SOURCE_CHANGED')
        if not all(w.sha(copy/n)==v for n,v in r['gui_binding']['copy_hashes'].items()):raise ValueError('COPY_CHANGED')
        pending=ROOT/PENDING;guard=w.read(pending)
        if Path(guard['review']).resolve()!=read:raise ValueError('NATIVE_GUARD_OWNER_MISMATCH')
        w.atomic(read/'guard_resolution_review.json',dict(empty,read_completed=True,exact_16_component_match=True,
            original_and_copy_hashes_unchanged=True,prior_guard_sha256=w.sha(pending),ui_empty_observed=True))
        pending.rename(read/'native_call_resolved.json')
    return empty


def record_read(folder,read):
    folder,plan,state=ledger(folder);read=w.inside(ROOT/'output/m3_bolt_probe/safe_connector_review',read)
    r=w.read(read/'review.json');ep=Path(r['evidence']);match=[row for row in plan['rows'] if Path(row['evidence'])==ep]
    if len(match)!=1 or not r['ok'] or not (read/'native_call_resolved.json').exists():raise ValueError('READ_NOT_VERIFIED_AND_RESOLVED')
    if any(row['source']==ep.parent.name for row in state['completed']):raise ValueError('DUPLICATE_COMPLETION')
    state['completed'].append(dict(match[0],read=str(read),read_sha256=w.sha(read/'review.json')))
    state.pop('current',None);state['stage']='completed' if len(state['completed'])==len(plan['rows']) else 'ready'
    w.atomic(folder/'state.json',state)
    return {'completed':len(state['completed']),'total':len(plan['rows']),'stage':state['stage']}


if __name__=='__main__':
    p=argparse.ArgumentParser();g=p.add_mutually_exclusive_group(required=True)
    for name in ('create','next','verify-gui','after-gui','review-empty','record'):g.add_argument('--'+name)
    p.add_argument('--list-closed',action='store_true');p.add_argument('--ui-empty-observed',action='store_true');p.add_argument('--read')
    a=p.parse_args()
    if a.create:result=create(ROOT/a.create)
    elif a.next:result=next_copy(ROOT/a.next)
    elif a.verify_gui:result=verify_gui(ROOT/a.verify_gui,a.list_closed)
    elif a.after_gui:result=after_gui(ROOT/a.after_gui)
    elif a.review_empty:result=review_empty(ROOT/a.review_empty,a.ui_empty_observed)
    else:result=record_read(ROOT/a.record,ROOT/a.read)
    print(result)
