"""M0 requirements/evidence check. No CAD side effects and no implicit loads."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT/'src'))
from core.workflow_runner import read,atomic
from mechanics.requirements import validate,assess

def main():
    parser=argparse.ArgumentParser(description='SI线性静力需求与证据验收；实际求解使用 tools/run_m1_static_live.py')
    parser.add_argument('action',choices=['validate','assess'])
    parser.add_argument('--requirements',required=True);parser.add_argument('--model');parser.add_argument('--evidence');parser.add_argument('--out')
    args=parser.parse_args()
    try:
        spec=read(args.requirements)
        if args.action=='validate':
            result=validate(spec);code=0 if result['requirements_status']=='complete' else 3
        else:
            if not args.model:parser.error('assess requires --model')
            result=assess(spec,read(args.model),read(args.evidence) if args.evidence else None)
            code={'passed':0,'failed':1,'unverified':3,'not_run':3}[result['mechanical_status']]
        if args.out:atomic(args.out,result)
        print(json.dumps(result,ensure_ascii=False,indent=2));return code
    except (ValueError,OSError,TypeError,KeyError) as exc:
        print(json.dumps({'error':str(exc),'mechanical_status':'unverified'},ensure_ascii=False));return 2

if __name__=='__main__':raise SystemExit(main())
