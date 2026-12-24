"""Generate a bounded, source-bound M4 geometry candidate plan without opening CAD."""
import argparse
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT/'src'))
from core import case_design,workflow_runner as w


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--request',required=True);ap.add_argument('--output',required=True)
    args=ap.parse_args();request=w.read(args.request);plan=case_design.generate(request)
    out=Path(args.output).resolve()
    if not out.is_relative_to(ROOT/'output/m4_case_design'):raise ValueError('OUTPUT_BOUNDARY')
    out.mkdir(parents=True,exist_ok=False);w.atomic(out/'design_plan.json',plan)
    w.atomic(out/'source_binding.json',dict(created_at=w.now(),source_digest=w.digest(w.sources()),
        files={p:w.sha(ROOT/p) for p in ('src/core/case_design.py','run_case_design.py','requirements/cases/stepped_flange_v1.json',
            'src/core/parameters.py','src/parts/stepped_flange_fixture.py')},request_path=str(Path(args.request).resolve()),request_sha256=w.sha(args.request)))
    print(f"Selected {plan['source_case']}; {len(plan['candidates'])} feasible / {len(plan['rejected'])} rejected; geometry only: {out}")
    return 0 if plan['candidates'] else 2


if __name__=='__main__':raise SystemExit(main())
