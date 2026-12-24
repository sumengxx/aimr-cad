# -*- coding: utf-8 -*-
"""Summarize M4-S1 evidence folders into a convergence table.

Reads only output/m4_sim/*/evidence.json.  Separates solve success from
numerical convergence and from physical-model validity; does not promote a
bonded-with-gap control model to a contact result.
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def pct(a, b):
    if a == 0:
        return None
    return (b - a) / a * 100.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=str(ROOT / 'output/m4_sim/convergence_20261031.json'))
    args = ap.parse_args()
    rows = []
    failed = []
    for path in sorted((ROOT / 'output/m4_sim').glob('*/evidence.json')):
        try:
            e = json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            continue
        if not e.get('case') or not e.get('arguments'):
            continue
        args0 = e.get('arguments') or {}
        row = {
            'id': path.parent.name,
            'case': e.get('case'),
            'mesh_mm': args0.get('mesh'),
            'joint': args0.get('joint') or e.get('joint_model'),
            'friction': args0.get('friction') if args0.get('friction') is not None else e.get('friction'),
            'load_N': args0.get('load'),
            'stage': e.get('stage'),
            'solver_error': e.get('solver_error'),
            'nodes': (e.get('mesh') or {}).get('nodes'),
            'elements': (e.get('mesh') or {}).get('elements'),
            'stress_max_Pa': ((e.get('audit') or {}).get('stress_max_Pa')
                              if e.get('audit') else (e.get('stress') or [None, None, None, None])[3]),
            'disp_max_m': ((e.get('audit') or {}).get('displacement_max_m')
                           if e.get('audit') else (e.get('displacement') or [None, None, None, None])[3]),
            'reaction_error_N': (e.get('audit') or {}).get('force_error_N'),
            'audit_status': ((e.get('audit') or {}).get('status')
                             if e.get('audit') else 'raw_passed'),
        }
        if (row['stage'] == 'completed' and row['solver_error'] == 0
                and row['audit_status'] in ('passed', 'raw_passed')
                and row['case'] and row['joint'] and row['mesh_mm'] is not None
                and row['stress_max_Pa'] is not None and row['disp_max_m'] is not None):
            rows.append(row)
        else:
            failed.append(row)

    groups = {}
    for r in rows:
        key = (r['case'], r['joint'], r['friction'], r['load_N'])
        groups.setdefault(key, []).append(r)
    series = []
    for key, items in sorted(groups.items()):
        items = sorted(items, key=lambda r: -r['mesh_mm'])
        steps = []
        for a, b in zip(items, items[1:]):
            steps.append({
                'coarse_mm': a['mesh_mm'], 'fine_mm': b['mesh_mm'],
                'stress_delta_pct': pct(a['stress_max_Pa'], b['stress_max_Pa']),
                'displacement_delta_pct': pct(a['disp_max_m'], b['disp_max_m']),
            })
        last2 = steps[-2:] if len(steps) >= 2 else steps
        series.append({
            'case': key[0], 'joint': key[1], 'friction': key[2], 'load_N': key[3],
            'levels': items, 'steps': steps,
            'displacement_converged_2pct': bool(last2) and all(
                abs(s['displacement_delta_pct']) <= 2.0 for s in last2),
            'peak_stress_converged_2pct': bool(last2) and all(
                abs(s['stress_delta_pct']) <= 2.0 for s in last2),
            'validity': ('diagnostic_bonded_control' if key[1] == 'bonded'
                         else 'contact_candidate'),
        })
    report = {
        'scope': 'M4-S1 controlled simulation benchmark',
        'engineering_accepted': False,
        'contact_model_valid': False,
        'note': ('Bonded with a 0.1 mm radial gap is a stiffness/diagnostic control, '
                 'not a contact result. Peak-stress convergence is reported but is '
                 'not used as the primary acceptance metric.'),
        'series': series, 'failed_runs': failed,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'out': str(out), 'series': len(series), 'failed': len(failed)},
                     ensure_ascii=False))
    for s in series:
        print(s['case'], 'bonded' if s['joint'] == 'bonded' else s['joint'],
              'disp_conv', s['displacement_converged_2pct'],
              'stress_conv', s['peak_stress_converged_2pct'])
        for lv in s['levels']:
            print('  ', lv['mesh_mm'], lv['nodes'], round(lv['stress_max_Pa'] / 1e6, 3),
                  round(lv['disp_max_m'] * 1e6, 5))
        for st in s['steps']:
            print('   delta', st['coarse_mm'], '->', st['fine_mm'],
                  'stress', round(st['stress_delta_pct'], 2),
                  'disp', round(st['displacement_delta_pct'], 3))


if __name__ == '__main__':
    main()
