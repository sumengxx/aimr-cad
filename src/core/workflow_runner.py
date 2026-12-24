"""Crash-safe, serial workflow receipts. CAD runs only in a token-bound worker.

Completed attempts are immutable. Recovery retries unfinished stages in fresh
directories; it never guesses how far a CAD mutation got before interruption.
"""
from contextlib import contextmanager
from datetime import datetime,timezone
import hashlib,json,os,subprocess,sys,time
from pathlib import Path
from uuid import uuid4

STAGES=('preflight','build_base','build_large','build_boundary','shafts',
        'drawing_base','drawing_large','assembly','review','offline','package')
ROOT=Path(__file__).resolve().parents[2]

class Busy(RuntimeError):pass
class IntegrityError(RuntimeError):pass
class NeedsReview(RuntimeError):pass

def now():return datetime.now(timezone.utc).isoformat()
def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()
def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def atomic(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.'+uuid4().hex+'.tmp')
    with tmp.open('x',encoding='utf-8') as f:
        json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n');f.flush();os.fsync(f.fileno())
    for delay in (.005, .015, .04, .1, .2, None):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as exc:
            # Windows readers can briefly deny deletion during an atomic replacement.
            if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)

@contextmanager
def lock(path):
    """Kernel releases this lock on process death; no stale-PID guessing."""
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    f=path.open('a+b')
    try:
        if f.seek(0,2)==0:f.write(b'0');f.flush()
        f.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:raise Busy('另一个流程或 CAD 工作进程仍在运行: '+str(path)) from exc
        try:yield
        finally:
            f.seek(0)
            if os.name=='nt':msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(f.fileno(),fcntl.LOCK_UN)
    finally:f.close()

def inside(root,path):
    root=Path(root).resolve();path=Path(path).resolve()
    if not path.is_relative_to(root):raise IntegrityError('路径越出任务目录: '+str(path))
    return path

def inventory(directory):
    directory=Path(directory).resolve();items=[]
    for p in sorted(directory.rglob('*')):
        if p.is_symlink():raise IntegrityError('阶段产物不允许符号链接')
        if p.is_file():
            inside(directory,p);items.append({'path':p.relative_to(directory).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)})
    if not items:raise IntegrityError('没有阶段产物')
    return items

def sources():
    paths=list((ROOT/'src').rglob('*.py'))+list((ROOT/'tests').glob('test_*.py'))
    paths += [ROOT/'run_workflow.py',ROOT/'tools/workflow_worker.py',ROOT/'tools/package_artifacts_live.py',ROOT/'tools/check_p5_offline.py']
    return {p.relative_to(ROOT).as_posix():sha(p) for p in sorted(paths)}

def init_run(directory,config,source=None):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=False)
    state={'schema_version':1,'run_id':uuid4().hex,'created_at':now(),'config':config,
           'config_sha256':digest(config),'sources':source if source is not None else sources(),
           'status':'ready','stages':{name:{'status':'pending','attempts':[]} for name in STAGES}}
    atomic(directory/'state.json',state);return state

def receipt(directory,state,name):
    row=state['stages'][name]
    if row['status']!='passed':raise IntegrityError('依赖未通过: '+name)
    path=inside(directory,row['receipt'])
    if sha(path)!=row['receipt_sha256']:raise IntegrityError('阶段凭证已变化: '+name)
    data=read(path);attempt=inside(directory,data['directory'])
    if data['stage']!=name or data['run_id']!=state['run_id']:raise IntegrityError('阶段身份不一致')
    if inventory(attempt)!=data['files']:raise IntegrityError('已完成阶段的文件缺失、增加或变化: '+name)
    if data['result_sha256']!=sha(attempt/'result.json'):raise IntegrityError('结果已变化')
    return data

def validate(directory,state,current_sources=None):
    if state['schema_version']!=1 or list(state['stages'])!=list(STAGES):raise IntegrityError('未知流程版本或阶段')
    if digest(state['config'])!=state['config_sha256']:raise IntegrityError('参数配置已变化')
    if current_sources is not None and state['sources']!=current_sources:raise IntegrityError('代码或测试已变化；请新建任务，禁止混用旧结果')
    prior={};gap=False
    for name,row in state['stages'].items():
        if row['status']=='passed':
            if gap:raise IntegrityError('已完成阶段之前有未完成的依赖')
            r=receipt(directory,state,name)
            expected=digest({'config':state['config_sha256'],'sources':digest(state['sources']),'dependencies':prior})
            if r['input_sha256']!=expected:raise IntegrityError('依赖凭证变化: '+name)
            prior[name]=row['receipt_sha256']
        else:gap=True
    return prior

def execute(directory,*,stop_after=None,crash_before=None,launcher=None,current_sources=None):
    directory=Path(directory).resolve()
    with lock(directory/'run.lock'):
        state=read(directory/'state.json');prior=validate(directory,state,current_sources)
        # Holding the worker lock while replacing the token prevents an old
        # orphan worker from starting after recovery has declared it interrupted.
        for name in STAGES:
            row=state['stages'][name]
            if row['status']=='passed':continue
            with lock(directory/'worker.lock'):
                if row['status']=='running':
                    row['attempts'][-1].update(status='interrupted',finished_at=now(),reason='前一进程未写入成功凭证；新副本重试')
                token=uuid4().hex;attempt=directory/'attempts'/name/token;attempt.mkdir(parents=True)
                job={'run_id':state['run_id'],'stage':name,'token':token,'config':state['config'],
                     'dependencies':{n:read(inside(directory,state['stages'][n]['receipt']))['result'] for n in prior}}
                atomic(attempt/'job.json',job)
                record={'token':token,'directory':str(attempt),'job_sha256':sha(attempt/'job.json'),'status':'running','started_at':now()}
                row['attempts'].append(record);row['status']='running';state['status']='running';atomic(directory/'state.json',state)
            print('开始阶段:',name,flush=True)
            if crash_before==name:os._exit(86)  # explicit fault injection BEFORE any worker/CAD mutation
            try:
                if launcher is None:
                    with (attempt/'worker.log').open('w',encoding='utf-8') as log:
                        proc=subprocess.Popen([sys.executable,'-X','utf8',str(ROOT/'tools/workflow_worker.py'),'--run',str(directory),'--attempt',str(attempt)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
                        code=proc.wait()
                else:code=launcher(directory,attempt)
                if code==3:raise NeedsReview('工程图已渲染，等待逐页检查后登记复核')
                if code!=0:raise RuntimeError(f'阶段进程退出 {code}；保留现场 {attempt}')
                result=read(attempt/'result.json')
                if result.get('ok') is not True:raise RuntimeError('阶段没有明确通过')
                # Recheck dependencies after CAD operations to catch accidental source writes.
                validate(directory,state,sources() if launcher is None else current_sources)
                data={'stage':name,'run_id':state['run_id'],'directory':str(attempt),'input_sha256':digest({'config':state['config_sha256'],'sources':digest(state['sources']),'dependencies':prior}),
                      'result':result,'result_sha256':sha(attempt/'result.json'),'files':inventory(attempt),'finished_at':now()}
                rp=directory/'receipts'/(name+'_'+token+'.json');atomic(rp,data)
                row.update(status='passed',receipt=str(rp),receipt_sha256=sha(rp));record.update(status='passed',finished_at=now());prior[name]=row['receipt_sha256']
                state['status']='paused' if stop_after==name else 'running';atomic(directory/'state.json',state)
                print('阶段通过:',name,flush=True)
                if stop_after==name:return state
            except BaseException as exc:
                status='needs_review' if isinstance(exc,NeedsReview) else 'failed'
                record.update(status=status,finished_at=now(),error=str(exc));row['status']=status;state['status']=status;atomic(directory/'state.json',state)
                if isinstance(exc,NeedsReview):return state
                raise
        state['status']='complete';state['finished_at']=now();atomic(directory/'state.json',state)
        return state

def review(directory,stage,pdf_hash,note):
    if stage not in ('drawing_base','drawing_large') or not note.strip():raise ValueError('需指定工程图和实际复核说明')
    directory=Path(directory).resolve()
    with lock(directory/'run.lock'):
        state=read(directory/'state.json');validate(directory,state,sources());r=receipt(directory,state,stage)['result']
        if sha(r['drawing']['pdf'])!=pdf_hash:raise IntegrityError('所复核 PDF 已变化')
        value={'id':stage.removeprefix('drawing_'),'pdf':r['drawing']['pdf'],'pdf_sha256':pdf_hash,
               'preview':r['preview'],'preview_sha256':sha(r['preview']),'pages':r['pages'],'review':'passed','note':note,'reviewed_at':now()}
        path=directory/'reviews'/(stage+'.json')
        if path.exists():raise ValueError('复核记录已存在；禁止覆盖')
        atomic(path,value);return value
