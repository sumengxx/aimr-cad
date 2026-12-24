"""Read-only, bounded summary of recorded reconstruction evidence; no CAD access."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def audit_summary(evidence):
    rows = evidence.get('requirements', [])
    selected = [row for row in rows if row['in_scope']]
    pending = [dict(id=row['id'], status=row['status'], issues=row['issues'])
               for row in selected if row['status'] not in ('PLANNED', 'VERIFIED')]
    return dict(scope=evidence['scope'], reported_ready=evidence['ready'],
                reported_geometry_verified=evidence['geometry_verified'],
                selected_total=len(selected), verified_total=sum(row['status']=='VERIFIED' for row in selected),
                solver_status=evidence['solver']['status'], issues=evidence['issues'],
                outside_scope_count=len(evidence['outside_scope']),
                nonpassing_count=len(pending), nonpassing=pending[:20], nonpassing_truncated=len(pending)>20)


def summarize(state):
    result = {key: state.get(key) for key in (
        'stage', 'assessment', 'scope', 'source_digest', 'current_item',
        'started_at', 'finished_at', 'elapsed_execution_s', 'error')}
    result['evidence_kind'] = 'recorded_state_only_not_live_or_revalidated'
    result['reported_engineering_accepted'] = state.get('engineering_accepted')
    result['recorded_native_pid'] = state.get('native_pid')
    result['items'] = []
    for item in state.get('items', []):
        row = {key: item.get(key) for key in (
            'id', 'status', 'recipe_build_status', 'elapsed_native_pipeline_s', 'phase_timings_s',
            'read_only_reopen_verified')}
        row['reported_engineering_accepted'] = item.get('engineering_accepted')
        if item.get('drawing_audit_preflight') is not None:
            row['drawing_audit_preflight'] = audit_summary(item['drawing_audit_preflight'])
        for phase in ('observed', 'reopened'):
            evidence = item.get(phase, {}).get('drawing_requirements')
            if evidence is None:
                row[phase] = {'available': False}
                continue
            checks = evidence['checks']
            pending = [dict(id=c['id'], status=c['status'], critical=c['critical'])
                       for c in checks if c['status'] != 'passed']
            row[phase] = dict(
                available=True, reported_ok=evidence.get('ok'),
                reported_verified=evidence.get('verified'),
                critical_total=sum(c['critical'] for c in checks),
                critical_passed=sum(c['critical'] and c['status'] == 'passed' for c in checks),
                nonpassing_count=len(pending), nonpassing=pending[:20],
                nonpassing_truncated=len(pending) > 20)
            if item.get(phase, {}).get('drawing_audit') is not None:
                row[phase]['drawing_audit'] = audit_summary(item[phase]['drawing_audit'])
        if 'unresolved' in item:
            row['unresolved'] = item['unresolved'][:20]
            row['unresolved_count'] = len(item['unresolved'])
        result['items'].append(row)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('state', help='Project state.json path or its run directory')
    args = parser.parse_args()
    path = Path(args.state).resolve()
    if path.is_dir():
        path = path / 'state.json'
    if not path.is_relative_to(ROOT):
        parser.error('State must be inside this project.')
    state = json.loads(path.read_text(encoding='utf-8'))
    print(json.dumps(summarize(state), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
