"""Check or synchronize only managed progress fields; never starts CAD."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from core.progress_audit import audit, sync, load


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--sync', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    catalog = load(ROOT/'requirements/progress_sources.json')
    result = audit(ROOT, catalog)
    before = result['needs_sync']
    if args.sync:
        sync(ROOT, result)
        result = audit(ROOT, catalog)
    summary = {k: result[k] for k in ('verified_cases', 'issues', 'needs_sync', 'm4_status', 'cad_calls')}
    summary['needed_sync_before'] = before
    summary['cases'] = [{k: r[k] for k in ('id', 'status', 'issues')} for r in result['cases']]
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 2 if result['issues'] or result['needs_sync'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
