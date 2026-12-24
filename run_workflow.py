"""Unified P6 entry: start, resume, status, review, verify."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w

def main():
    p=argparse.ArgumentParser(description='统一建模工作流；当前支持明确尺寸的 stepped_flange_v1 参数族')
    p.add_argument('command',choices=['start','resume','status','review','verify']);p.add_argument('--output',required=True,type=Path)
    p.add_argument('--config',type=Path);p.add_argument('--stop-after',choices=w.STAGES);p.add_argument('--inject-crash-before',choices=w.STAGES,help='仅故障验证：启动该阶段工作进程前退出86')
    p.add_argument('--stage',choices=['drawing_base','drawing_large']);p.add_argument('--pdf-sha256');p.add_argument('--note')
    a=p.parse_args();directory=w.inside(ROOT/'output',a.output)
    if directory==ROOT/'output':raise ValueError('请使用 output 下的新任务目录')
    if a.command=='start':
        from core.fixture_workflow import validate_config
        if not a.config:raise ValueError('start 需要 --config')
        config=validate_config(w.read(a.config));w.init_run(directory,config)
    if a.command in ('start','resume'):
        state=w.execute(directory,stop_after=a.stop_after,crash_before=a.inject_crash_before,current_sources=w.sources())
    elif a.command=='review':
        print(json.dumps(w.review(directory,a.stage,a.pdf_sha256,a.note or ''),ensure_ascii=False,indent=2));return 0
    else:
        state=w.read(directory/'state.json')
        if a.command=='verify':
            w.validate(directory,state,w.sources())
            if state['status']=='complete':
                from core.fixture_workflow import verify_release
                result=w.receipt(directory,state,'package')['result']
                if w.sha(result['zip'])!=result['zip_sha256']:raise w.IntegrityError('ZIP 已变化')
                verify_release(result['zip'],result['manifest_sha256'])
    summary={'run_id':state['run_id'],'status':state['status'],'stages':{n:{'status':r['status'],'attempts':len(r['attempts'])} for n,r in state['stages'].items()}}
    if state['stages']['package']['status']=='passed':summary['delivery']=w.receipt(directory,state,'package')['result']
    print(json.dumps(summary,ensure_ascii=False,indent=2));return 3 if state['status']=='needs_review' else 0
if __name__=='__main__':
    try:raise SystemExit(main())
    except (ValueError,RuntimeError,OSError) as exc:print(type(exc).__name__+': '+str(exc),file=sys.stderr);raise SystemExit(1)
