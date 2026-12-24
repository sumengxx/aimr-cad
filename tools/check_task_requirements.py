"""Check upstream source/unit/linear closure without loading SolidWorks."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from core import task_requirements, workflow_runner as w


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('contract')
    parser.add_argument('--output', help='Optional evidence JSON under output/.')
    args = parser.parse_args()
    source = w.inside(ROOT, ROOT / args.contract)
    result = task_requirements.assess(w.read(source))
    result['contract_binding'] = dict(path=str(source), sha256=w.sha(source))
    if args.output:
        w.atomic(w.inside(ROOT / 'output', ROOT / args.output), result)
    print(f"{result['id']}: {'closed_declared_lengths' if result['ready'] else 'blocked'}; "
          f"issues={','.join(result['issues']) or 'none'}; no CAD access")
    return 0 if result['ready'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
