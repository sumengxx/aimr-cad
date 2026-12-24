"""M3 guided two-component contact benchmark CLI."""
import argparse,json,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT/'src'))
from mechanics import assembly_workflow as flow

def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=['run','resume','assess']);p.add_argument('--config');p.add_argument('--directory');p.add_argument('--stop-after-geometry',action='store_true');a=p.parse_args()
    try:
        if a.action=='run':
            if not a.config:p.error('--config required')
            directory=Path(a.directory).resolve() if a.directory else ROOT/'output/m3_assembly'/uuid4().hex[:12];flow.create(a.config,directory)
        else:
            if not a.directory:p.error('--directory required')
            directory=Path(a.directory).resolve()
        result=flow.evaluate(directory) if a.action=='assess' else flow.execute(directory,stop_after_geometry=a.stop_after_geometry)
        print(json.dumps({'directory':str(directory),'assessment':result},ensure_ascii=False,indent=2),flush=True);return {'passed':0,'failed':1,'not_run':3,'unverified':3}[result['mechanical_status']]
    except (ValueError,OSError,KeyError,RuntimeError,TypeError) as exc:print(json.dumps({'error':str(exc),'mechanical_status':'unverified','engineering_accepted':False},ensure_ascii=False),flush=True);return 2

if __name__=='__main__':raise SystemExit(main())
