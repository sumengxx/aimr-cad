"""One offline case-transfer entry for the verified geometry evidence index."""
import argparse
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from core import case_registry,workflow_runner as w


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request');parser.add_argument('--output',required=True)
    args=parser.parse_args();request=w.read(args.request)
    plan=case_registry.transfer(request)
    output=Path(args.output).resolve()
    if not output.is_relative_to(ROOT/'output/m4_case_design') or output.exists():raise ValueError('FRESH_CASE_PLAN_OUTPUT_REQUIRED')
    output.mkdir(parents=True)
    w.atomic(output/'plan.json',plan)
    w.atomic(output/'source_binding.json',dict(created_at=w.now(),request_sha256=w.sha(args.request),
        index_sha256=w.sha(case_registry.INDEX),source_digest=w.digest(w.sources())))
    print(plan.get('source_case',plan.get('status'))+'; no CAD access; engineering acceptance false.')
    return 2 if plan.get('status')=='no_feasible_transfer' else 0


if __name__=='__main__':raise SystemExit(main())
