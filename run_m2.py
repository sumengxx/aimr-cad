"""M2 CLI: drawing/model/static analysis with separate engineering verdicts."""
import argparse,json,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT/'src'))
from mechanics import part_workflow as flow
from core import workflow_runner as w

def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=['run','resume','assess']);p.add_argument('--config');p.add_argument('--directory');p.add_argument('--stop-after-geometry',action='store_true');args=p.parse_args()
    try:
        if args.action=='run':
            if not args.config:p.error('run requires --config')
            directory=Path(args.directory).resolve() if args.directory else ROOT/'output/m2_single_part'/uuid4().hex[:12]
            flow.create(args.config,directory)
        else:
            if not args.directory:p.error('resume/assess requires --directory')
            directory=Path(args.directory).resolve()
        result=flow.evaluate(directory) if args.action=='assess' else flow.execute(directory,stop_after_geometry=args.stop_after_geometry)
        print(json.dumps({'directory':str(directory),'assessment':result},ensure_ascii=False,indent=2),flush=True)
        return {'passed':0,'failed':1,'unverified':3,'not_run':3}[result['mechanical_status']]
    except (ValueError,OSError,KeyError,RuntimeError,TypeError) as exc:
        print(json.dumps({'error':str(exc),'mechanical_status':'unverified','engineering_accepted':False},ensure_ascii=False),flush=True);return 2

if __name__=='__main__':raise SystemExit(main())
