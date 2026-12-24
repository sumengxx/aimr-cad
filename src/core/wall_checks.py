"""Directional material-chord sampling; never a global or surface-normal wall proof."""
from __future__ import annotations

import csv
import json
import math
from collections import Counter
from pathlib import Path

from . import artifacts

KIND = 'directional_material_chord_scan'
SCOPE = ('Full material chords on explicit axis-aligned rays, checked in both directions. '
         'Not normal wall thickness, not a global minimum, and not manufacturing acceptance.')


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def validate_plan(plan):
    if plan.get('schema_version') != 1 or not plan.get('requirements_id') or not plan.get('revision'):
        raise ValueError('Sampling plan identity missing')
    groups = plan.get('groups')
    if not isinstance(groups, list) or not groups:
        raise ValueError('Sampling groups missing')
    seen = set(); total = 0
    for group in groups:
        if not group.get('id') or group['id'] in seen or group.get('axis') not in ('x', 'y', 'z'):
            raise ValueError('Invalid or duplicate sampling group')
        seen.add(group['id'])
        for key in ('u_mm', 'v_mm'):
            values = group.get(key)
            if not isinstance(values, list) or not values or not all(_number(v) for v in values):
                raise ValueError('Invalid grid coordinates')
            if len(set(values)) != len(values):
                raise ValueError('Duplicate grid coordinate')
        minimum = group.get('minimum_mm')
        if minimum is not None and (not _number(minimum) or minimum <= 0 or not group.get('limit_source')):
            raise ValueError('A positive thickness limit needs an explicit source')
        total += len(group['u_mm'])*len(group['v_mm'])
    if total > 5000:
        raise ValueError('Sampling plan exceeds 5000 rays')
    return total


def _world_intervals(observation, origin, direction, axis):
    if not isinstance(observation, dict) or 'material_intervals_mm' not in observation:
        raise ValueError('Ray measurement unavailable')
    intervals = observation['material_intervals_mm']
    if not isinstance(intervals, (tuple, list)):
        raise ValueError('Invalid material intervals')
    result = []; previous = -math.inf
    for pair in intervals:
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or not all(_number(v) for v in pair) or not 0 <= pair[0] < pair[1]
                or pair[0] <= previous):
            raise ValueError('Invalid, overlapping or unsorted material intervals')
        previous = pair[1]
        result.append(sorted(origin[axis]+direction[axis]*t for t in pair))
    return sorted(result)


def sample(plan, observer, bounds_mm):
    """Bounds place origins outside CAD, and never supply expected thickness values."""
    validate_plan(plan)
    if (len(bounds_mm) != 6 or not all(_number(v) for v in bounds_mm)
            or any(bounds_mm[i] >= bounds_mm[i+3] for i in range(3))):
        raise ValueError('Measured CAD envelope unavailable')
    rows = []; groups = []
    for group in plan['groups']:
        axis = 'xyz'.index(group['axis']); transverse = [i for i in range(3) if i != axis]
        current = []
        for u in group['u_mm']:
            for v in group['v_mm']:
                origin = [0., 0., 0.]
                origin[axis] = bounds_mm[axis]-10
                origin[transverse[0]], origin[transverse[1]] = u, v
                end = list(origin); end[axis] = bounds_mm[axis+3]+10
                direction = [0., 0., 0.]; direction[axis] = 1.
                reverse = [-n for n in direction]
                row = {'group': group['id'], 'axis': group['axis'], 'u_mm': u, 'v_mm': v,
                       'origin_mm': origin, 'reverse_origin_mm': end, 'chords': []}
                try:
                    forward = _world_intervals(observer(origin, direction), origin, direction, axis)
                    backward = _world_intervals(observer(end, reverse), end, reverse, axis)
                    if (len(forward) != len(backward)
                            or any(abs(a-b) > .001 for x, y in zip(forward, backward) for a, b in zip(x, y))):
                        raise ValueError('Forward/reverse material intervals disagree')
                    row['material_intervals_axis_mm'] = forward
                    for low, high in forward:
                        midpoint = list(origin); midpoint[axis] = (low+high)/2
                        row['chords'].append({'length_mm': high-low, 'axis_range_mm': [low, high],
                                              'midpoint_mm': midpoint})
                    row['measurement_status'] = 'measured' if forward else 'empty'
                    minimum = group.get('minimum_mm')
                    row['status'] = ('unverified' if minimum is None or not forward else
                                     'failed' if any(x['length_mm'] < minimum for x in row['chords']) else 'passed')
                except Exception as exc:
                    row.update(status='unverified', measurement_status='unavailable', error=str(exc))
                current.append(row); rows.append(row)
        chords = [chord for row in current for chord in row['chords']]
        statuses = {row['status'] for row in current}
        groups.append({'id': group['id'], 'axis': group['axis'], 'rays': len(current),
                       'transverse_axes': ['xyz'[i] for i in transverse],
                       'u_mm': group['u_mm'], 'v_mm': group['v_mm'],
                       'measurements': dict(Counter(row['measurement_status'] for row in current)),
                       'chord_count': len(chords),
                       'minimum_observed_chord': min(chords, key=lambda x: x['length_mm']) if chords else None,
                       'minimum_required_mm': group.get('minimum_mm'), 'limit_source': group.get('limit_source'),
                       'status': 'failed' if 'failed' in statuses else 'unverified' if 'unverified' in statuses else 'passed'})
    statuses = {group['status'] for group in groups}
    return {'kind': KIND, 'requirements_id': plan['requirements_id'], 'plan_revision': plan['revision'],
            'status': 'failed' if 'failed' in statuses else 'unverified' if 'unverified' in statuses else 'passed',
            'measurement_status': 'partial' if any(row['measurement_status'] == 'unavailable' for row in rows) else 'complete',
            'ray_count': len(rows), 'groups': groups, 'samples': rows,
            'reverse_consistency_tolerance_mm': .001, 'scope': SCOPE}


def write_evidence(directory, report_path, plan, observed):
    directory, report_path = Path(directory), Path(report_path).resolve()
    report = json.loads(report_path.read_text(encoding='utf-8'))
    directory.mkdir(exist_ok=False)
    plan_path = directory/'sampling_plan.json'
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    csv_path = directory/'wall_samples.csv'
    with csv_path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['group', 'axis', 'u_mm', 'v_mm', 'measurement_status', 'status',
                         'chord_length_mm', 'axis_start_mm', 'axis_end_mm', 'error'])
        for row in observed['samples']:
            for chord in row['chords'] or [None]:
                writer.writerow([row['group'], row['axis'], row['u_mm'], row['v_mm'],
                                 row['measurement_status'], row['status'],
                                 chord['length_mm'] if chord else '',
                                 *(chord['axis_range_mm'] if chord else ['', '']), row.get('error', '')])
    value = {'schema_version': 1, 'kind': KIND,
             'source': {'build_id': report['build_id'], 'report_sha256': artifacts.sha256_file(report_path),
                        'native_sha256': artifacts.sha256_file(report['saved']),
                        'manifest_sha256': artifacts.sha256_file(report_path.parent/'artifact_manifest.json')},
             'attachments': [{'role': role, 'path': path.name, 'sha256': artifacts.sha256_file(path)}
                             for role, path in [('sampling_plan', plan_path), ('wall_samples_csv', csv_path)]],
             'observation': observed, 'code_at_measurement': artifacts.code_provenance()}
    path = directory/'wall_report.json'
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    return path


def load_evidence(path, report_path):
    path, report_path = Path(path).resolve(), Path(report_path).resolve()
    artifacts._inside(report_path.parent, path)
    report = json.loads(report_path.read_text(encoding='utf-8'))
    value = json.loads(path.read_text(encoding='utf-8'))
    binding = {'build_id': report['build_id'], 'report_sha256': artifacts.sha256_file(report_path),
               'native_sha256': artifacts.sha256_file(report['saved']),
               'manifest_sha256': artifacts.sha256_file(report_path.parent/'artifact_manifest.json')}
    if value.get('schema_version') != 1 or value.get('kind') != KIND or value.get('source') != binding:
        raise ValueError('Wall measurement batch binding mismatch')
    files_by_role = {}; roles = set()
    for item in value['attachments']:
        linked = artifacts._inside(path.parent, path.parent/item['path'])
        if artifacts.sha256_file(linked) != item['sha256'] or item['role'] in roles:
            raise ValueError('Wall attachment changed or duplicate role')
        roles.add(item['role']); files_by_role[item['role']] = linked
    required_roles={'sampling_plan','wall_samples_csv'}
    if value.get('followup'):
        required_roles|={'normal_samples_csv','neighborhood_samples_csv','followup_settings'}
        follow=value['followup']
        if (follow.get('summary',{}).get('acceptance_status')!='unverified'
                or follow.get('summary',{}).get('minimum_required_mm') is not None):
            raise ValueError('Unconfirmed normal thickness cannot be promoted')
        if not value.get('parent_wall_report_sha256'):raise ValueError('Followup parent missing')
    if roles != required_roles:
        raise ValueError('Wall plan or CSV missing')
    plan_item = next(x for x in value['attachments'] if x['role'] == 'sampling_plan')
    plan = json.loads((path.parent/plan_item['path']).read_text(encoding='utf-8'))
    expected_rays = validate_plan(plan)
    observed = value['observation']
    drawing_id = (report.get('validation', {}).get('drawing_requirements') or {}).get('id')
    if (plan['requirements_id'] != drawing_id or observed.get('requirements_id') != drawing_id
            or observed.get('ray_count') != expected_rays or len(observed.get('samples', [])) != expected_rays
            or observed.get('plan_revision') != plan['revision']):
        raise ValueError('Wall sampling plan or coverage binding mismatch')
    groups = {group['id']: group for group in observed.get('groups', [])}
    if len(groups) != len(plan['groups']) or set(groups) != {group['id'] for group in plan['groups']}:
        raise ValueError('Wall sampling group identity mismatch')
    for spec in plan['groups']:
        group = groups[spec['id']]
        if group.get('minimum_required_mm') != spec.get('minimum_mm') or group.get('limit_source') != spec.get('limit_source'):
            raise ValueError('Wall threshold binding mismatch')
        if spec.get('minimum_mm') is None and group.get('status') != 'unverified':
            raise ValueError('Unknown wall limit cannot be promoted')
    if observed.get('status') == 'passed' and any(group.get('status') != 'passed' for group in groups.values()):
        raise ValueError('Partial or unknown wall scan cannot pass')
    return value, [path, files_by_role['sampling_plan'], files_by_role['wall_samples_csv']]+[
        files_by_role[role] for role in sorted(required_roles-{'sampling_plan','wall_samples_csv'})]
