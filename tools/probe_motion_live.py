"""Owned, serialized probe for the user-authorized slider-crank exercise."""
import json,site,sys,time,traceback,subprocess,importlib.util,inspect
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
OUT=ROOT/'output/motion_practice/slider_crank_20261029'
PENDING=ROOT/'output/assembly_reconstruction/native_call_pending.json'

def processes():
    script="[Console]::OutputEncoding=[Text.UTF8Encoding]::new();Get-CimInstance Win32_Process | Where-Object {$_.Name -match '^(SLDWORKS|sldworks_fs|star|mesh|runstudy|python|pythonw|standard|explicit|abaqus)\\.exe$'} | Select-Object ProcessId,ParentProcessId,Name,CommandLine | ConvertTo-Json -Compress"
    s=subprocess.run(['powershell','-NoProfile','-Command',script],capture_output=True,text=True,encoding='utf-8',timeout=30,check=True).stdout.strip()
    rows=json.loads(s) if s else []
    return rows if isinstance(rows,list) else [rows]

def typelib(name):
    from win32com.client import makepy
    path=OUT/(name+'_generated.py')
    with path.open('w',encoding='utf-8') as f:
        makepy.GenerateFromTypeLibSpec(str(Path(r'D:\solidworks\SOLIDWORKS (2)')/(name+'.tlb')),file=f,bForDemand=0)
    spec=importlib.util.spec_from_file_location('exercise_'+name,path);m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
    return m

def main():
    OUT.mkdir(parents=True,exist_ok=True);state={'stage':'preflight','started_at':w.now()};owned=False;base=None;model=None
    frozen=w.sources();worker_sha=w.sha(__file__)
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if PENDING.exists():raise RuntimeError('ASSEMBLY_GUARD_ACTIVE')
            before=processes();state['processes_before']=before
            if any(r['Name'].lower() not in ('python.exe','pythonw.exe') for r in before):raise RuntimeError('NATIVE_SESSION_ALREADY_PRESENT_REQUIRES_EXACT_BIND')
            others=[r for r in before if r['Name'].lower() in ('python.exe','pythonw.exe') and r['ProcessId']!=__import__('os').getpid()]
            if others:raise RuntimeError('OTHER_PYTHON_WORKER_REQUIRES_REVIEW')
            with PENDING.open('x',encoding='utf-8') as f:json.dump({'token':uuid4().hex,'run':str(OUT),'worker':str(Path(__file__)),'phase':'motion_interface_probe'},f)
            owned=True
            from bridge.sw_session import SWSession,cast
            base=SWSession(visible=True);pid=base.app.GetProcessID();state['native_pid']=pid;state['revision']=base.app.RevisionNumber()
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            mm=typelib('swmotionstudy');const=typelib('swconst')
            values={k:getattr(const.constants,k) for k in dir(const.constants) if ('MotionStudy' in k or 'FmAEM' in k or 'MotorDrive' in k)}
            state['constants']=values
            def motion_cast(obj,name):return getattr(mm,name)(obj._oleobj_)
            tpl=base.default_template('assembly');base.app.NewDocument(tpl,0,0,0);model=cast(base.app.ActiveDoc,'IModelDoc2')
            mgr=motion_cast(cast(model.Extension,'IModelDocExtension').GetMotionStudyManager(),'IMotionStudyManager')
            study=motion_cast(mgr.CreateMotionStudy(),'IMotionStudy')
            state['study_type_default']=study.StudyType
            state['study_name']=study.Name
            state['motion_interface_methods']={n:str(inspect.signature(getattr(mm.IMotionStudy,n))) for n in ['Calculate','SetTime','SetDuration','SaveToAVI','CreateFeature','CreateDefinition'] if hasattr(mm.IMotionStudy,n)}
            state['motion_interface_properties']=list(mm.IMotionStudy._prop_map_get_)
            state['motor_methods']={n:str(inspect.signature(getattr(__import__('bridge.sw_session',fromlist=['sw_module']).sw_module().ISimulationMotorFeatureData,n))) for n in ['ConstantSpeedMotor']}
            state['stage']='motion_interface_probe_completed';state['finished_at']=w.now()
            base.app.CloseDoc(model.GetTitle());model=None
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('PROBE_DOCUMENT_REMAINS')
            if w.sources()!=frozen or w.sha(__file__)!=worker_sha:raise RuntimeError('BOUND_SOURCE_CHANGED')
            PENDING.rename(OUT/'probe_native_operation_completed.json');owned=False
            state['guard_retained']=False;state['open_documents']=[];w.atomic(OUT/'probe.json',state)
            print(json.dumps(state,ensure_ascii=False),flush=True)
            return 0
    except Exception as exc:
        state.update(stage='needs_review',error=str(exc),traceback=traceback.format_exc(),guard_retained=owned);w.atomic(OUT/'probe.json',state)
        print(state['traceback'],flush=True);return 1

if __name__=='__main__':raise SystemExit(main())
