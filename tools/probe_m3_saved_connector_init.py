"""Bounded saved-connector initialization diagnostics, with an owned worker."""
import argparse,hashlib,os,re,shutil,site,subprocess,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from m3_native_guard import require_clear,mark_pending

def close_owned(folder):
    from bridge.sw_session import SWSession,cast
    s=SWSession(visible=True);owned={(folder/n).resolve() for n in ('bolt.sldasm','lower.sldprt','upper.sldprt')}
    for d in s.documents():
        d=cast(d,'IModelDoc2')
        if Path(d.GetPathName()).resolve() in owned:s.app.CloseDoc(d.GetTitle())

def unpack_result(cwr,folder):
    import pythoncom
    from win32com import storagecon as sc
    root=pythoncom.StgOpenStorage(str(cwr),None,sc.STGM_READ|sc.STGM_SHARE_DENY_WRITE,None,0);rows=[]
    for entry in root.EnumElements():
        name,kind,size=entry[:3]
        if kind!=2 or not re.fullmatch(r'[A-Za-z0-9_]{1,32}',name) or not 0<=size<=512*1024*1024:raise ValueError('UNEXPECTED_CWR_STREAM')
        data=root.OpenStream(name,None,sc.STGM_READ|sc.STGM_SHARE_EXCLUSIVE,0).Read(size);dest=(folder/(cwr.stem+'.'+name)).resolve()
        if not dest.is_relative_to(folder.resolve()) or len(data)!=size:raise ValueError('CWR_STREAM_LAYOUT')
        digest=hashlib.sha256(data).hexdigest()
        if dest.exists() and w.sha(dest)!=digest:raise ValueError('CWR_EXTRACT_WOULD_OVERWRITE')
        if not dest.exists():dest.write_bytes(data)
        rows.append({'stream':name,'size':size,'path':str(dest),'sha256':digest})
    return rows

def worker(ep,out,mode):
    from bridge.sw_session import SWSession,cast
    from simulation import runtime as sim
    from simulation.static_benchmark import array_result
    from simulation.static_surface import reset_when_empty
    e=w.read(ep);folder=ep.parent;open_folder=folder;s=None;data={'pid':os.getpid(),'mode':mode,'accepted':False,'solver_run':False,'saved':False,'stage':'created','started_at':w.now()}
    def stage(name):data['stage']=name;w.atomic(out/'worker.json',data);print(name,flush=True)
    with w.lock(ROOT/'output/.p6_cad.lock'):
      try:
        require_clear(ROOT)
        s=SWSession(visible=True)
        if s.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        if mode in ('unpack_base','unpack_native','unpack_empty_base'):data['isolation']=reset_when_empty(s)
        if mode in ('connect_directory','connect_cwr','connect_base','copy_readwrite','result_folder_copy','unpack_base','unpack_native','unpack_empty_base'):
            open_folder=out/'input_copy';open_folder.mkdir()
            for p in folder.iterdir():
                if p.is_file() and p.suffix.lower() in ('.sldasm','.sldprt','.cwr'):shutil.copy2(p,open_folder/p.name)
            data['opened_folder']=str(open_folder);data['connection_target_is_copy']=True
            if mode in ('unpack_base','unpack_native','unpack_empty_base'):data['unpacked_streams']=unpack_result(next(open_folder.glob('*.CWR')),open_folder)
            if mode=='unpack_empty_base':
                for row in data['unpacked_streams']:
                    target=open_folder/('.'+row['stream'])
                    if target.exists():raise ValueError('BARE_STREAM_TARGET_ALREADY_EXISTS')
                    shutil.copy2(row['path'],target)
                    if w.sha(target)!=row['sha256']:raise ValueError('BARE_STREAM_COPY_BINDING')
                data['working_directory_before']=s.app.GetCurrentWorkingDirectory();stage('set_working_directory');data['working_directory_set']=s.app.SetCurrentWorkingDirectory(str(open_folder));data['working_directory_after']=s.app.GetCurrentWorkingDirectory();data['empty_base_layout_from_persisted_streams']=True
        if mode=='reload':data['isolation']=reset_when_empty(s)
        stage('open');m=cast(s.app.OpenDoc6(str(open_folder/'bolt.sldasm'),2,1 if mode in ('copy_readwrite','result_folder_copy') else 3,'',0,0),'IModelDoc2');s.model=m
        if m is None:raise RuntimeError('OPEN_FAILED')
        data['opened_by_us']=True;stage('activate');s.app.ActivateDoc2(m.GetTitle(),False,0)
        cb,cosmos,_=sim.connect(s.app);mgr=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager');mgr.ActiveStudy=0;study=sim.cast(mgr.GetStudy(0),'ICWStudy')
        if mode in ('result_folder_copy','unpack_base','unpack_native','unpack_empty_base'):
            options=sim.cast(study.StaticStudyOptions,'ICWStaticStudyOptions');data['result_folder_before']=options.ResultFolder;options.ResultFolder=str(open_folder);data['result_folder_after']=options.ResultFolder;stage('copy_result_folder_set')
        if mode in ('connect_directory','connect_cwr','connect_base','unpack_base'):
            target=open_folder if mode=='connect_directory' else next(open_folder.glob('*.CWR'))
            if mode in ('connect_base','unpack_base'):target=target.with_suffix('')
            data['database_path']=str(target);stage('connect_database');data['database_error']=study.ConnectAnalysisDatabase(str(target));stage('database_connected')
        if mode=='activate_configuration':
            stage('activate_configuration');study.ActivateConfiguration();stage('configuration_activated')
        stage('enumerate');lm=sim.cast(study.LoadsAndRestraintsManager,'ICWLoadsAndRestraintsManager');data['loads']=[];bolt=None;name=None;held=[]
        for i in range(lm.Count):
            base=sim.cast(sim.object_and_error(lm.GetLoadsAndRestraints(i,0))[0],'ICWLoadsAndRestraints');held.append(base)
            data['loads'].append({'name':base.Name,'type':base.Type,'entity_count':base.EntityCount})
            if base.Type==36:name=base.Name;bolt=sim.cast(base,'ICWBoltConnector')
        data['persisted_name']=name;data['original_name']=e['bolt_name'];data['names_equal']=name==e['bolt_name']
        if not name or bolt is None:raise RuntimeError('BOLT_NOT_FOUND')
        if mode=='begin':
            stage('begin_edit_read');bolt.BoltConnectorBeginEdit();data['definition']={k:getattr(bolt,k) for k in ('HeadDiameterUnit','HeadDiameterValue','NutDiameterUnit','NutDiameterValue','BoltShankDiameterUnit','BoltShankDiameterValue','PreLoadForceType','PreLoadForceValue','MaterialUnit','YoungModulus','PoissonsRatio')}
            data['counts']=[bolt.GetSourceEntityCount(),bolt.GetTargetEntityCount()]
        res=sim.cast(study.Results,'ICWResults');data['stress']=array_result(res.GetMinMaxStress(9,0,1,None,0,0),'stress')
        stage('connector_forces');data['forces']=array_result(res.GetConnectorForces2(1,name,0,0),'connector');data['equal']=data['forces']==e['connector_forces'];stage('completed')
      except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc(),failed_stage=data['stage']);stage('error')
      finally:
        if s and data.get('working_directory_before') and data['stage']=='completed':
            try:data['working_directory_restored']=s.app.SetCurrentWorkingDirectory(data['working_directory_before'])
            except Exception as exc:data['working_directory_restore_error']=str(exc)
        if s and data.get('opened_by_us') and data['stage']=='completed':s.close_current();close_owned(open_folder);close_owned(folder)
        elif data.get('opened_by_us'):data['cleanup_deferred']=True
        data['finished_at']=w.now();w.atomic(out/'worker.json',data)

def main():
    p=argparse.ArgumentParser();p.add_argument('evidence');p.add_argument('--mode',choices=('names','begin','reload','connect_directory','connect_cwr','connect_base','copy_readwrite','result_folder_copy','activate_configuration','unpack_base','unpack_native','unpack_empty_base'),default='names');p.add_argument('--timeout',type=int,default=40);p.add_argument('--worker-out');a=p.parse_args();ep=Path(a.evidence).resolve()
    if not ep.is_relative_to(ROOT/'output/m3_bolt_probe'):raise ValueError('Only own probe')
    if a.worker_out:worker(ep,Path(a.worker_out),a.mode);return
    require_clear(ROOT)
    out=ROOT/'output/m3_bolt_probe/initialization_review'/uuid4().hex[:12];out.mkdir(parents=True);shutil.copy2(__file__,out/'tool_source.py');e=w.read(ep);folder=ep.parent
    receipt={'evidence':str(ep),'evidence_sha256':w.sha(ep),'mode':a.mode,'tool_sha256':w.sha(__file__),'accepted':False,'timeout_seconds':a.timeout,'started_at':w.now()};print('REVIEW',out,flush=True)
    with (out/'worker.log').open('w',encoding='utf-8') as log:
        child=subprocess.Popen([sys.executable,'-X','utf8',__file__,str(ep),'--mode',a.mode,'--worker-out',str(out)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0));receipt['worker_pid']=child.pid
        try:receipt['exit_code']=child.wait(timeout=a.timeout)
        except subprocess.TimeoutExpired:
            child.terminate();child.wait(timeout=10);receipt['timed_out']=True
    # Exiting the owned client does not prove its server-side call was cancelled.
    receipt['worker']=w.read(out/'worker.json') if (out/'worker.json').is_file() else None
    state=receipt['worker'] or {}
    uncertain=receipt.get('timed_out') or state.get('cleanup_deferred') or (state.get('opened_by_us') and state.get('stage')!='completed') or (state.get('error') and state.get('failed_stage')=='open')
    if uncertain:
        receipt['native_state_pending']=str(mark_pending(ROOT,{'review':str(out),'reason':'NATIVE_STATE_REQUIRES_REVIEW','last_stage':state.get('failed_stage',state.get('stage')),'server_call_cancelled':False,'recorded_at':w.now()}))
    elif receipt['worker'] and receipt['worker'].get('opened_by_us'):
        with w.lock(ROOT/'output/.p6_cad.lock'):
            require_clear(ROOT)
            if receipt['worker'].get('working_directory_before'):
                from bridge.sw_session import SWSession
                restore=SWSession(visible=True);receipt['parent_working_directory_restored']=restore.app.SetCurrentWorkingDirectory(receipt['worker']['working_directory_before'])
            close_owned(Path(receipt['worker'].get('opened_folder',folder)));close_owned(folder)
    receipt['hashes_unchanged']=all(w.sha(folder/n)==h for n,h in e['artifacts'].items());receipt['finished_at']=w.now();w.atomic(out/'review.json',receipt);print({'review':str(out),'mode':a.mode,'timed_out':receipt.get('timed_out',False),'stage':(receipt['worker'] or {}).get('stage'),'equal':(receipt['worker'] or {}).get('equal'),'error':(receipt['worker'] or {}).get('error'),'hashes_unchanged':receipt['hashes_unchanged']},flush=True)
if __name__=='__main__':main()
