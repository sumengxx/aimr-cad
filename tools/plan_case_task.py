"""Freeze the bounded static locator requirements before native comparison."""
import argparse
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from core import case_task,case_registry,workflow_runner as w


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task');parser.add_argument('--output',required=True)
    args=parser.parse_args();task=w.read(args.task);plan=case_task.prepare(task)
    folder=Path(args.output).resolve()
    if not folder.is_relative_to(ROOT/'output/m4_case_design') or folder.exists():
        raise ValueError('FRESH_TASK_OUTPUT_REQUIRED')
    folder.mkdir(parents=True)
    w.atomic(folder/'task.json',task);w.atomic(folder/'plan.json',plan)
    w.atomic(folder/'source_binding.json',dict(created_at=w.now(),task_path=str(Path(args.task).resolve()),
        task_sha256=w.sha(args.task),index_sha256=w.sha(case_registry.INDEX),sources=w.sources(),
        cli_sha256=w.sha(__file__),plan_sha256=w.sha(folder/'plan.json')))
    print(f"{plan['status']}: {len(plan['candidates'])} eligible, {len(plan['rejected'])} rejected; no CAD called")
    return 0 if plan['candidates'] else 2


if __name__=='__main__':raise SystemExit(main())
