"""Receipt-driven progress projection. Reads bounded registered evidence, no CAD."""
import hashlib
import json
from pathlib import Path
from .workflow_runner import atomic, now, lock

BEGIN = '<!-- PROGRESS-AUDIT:BEGIN -->'
END = '<!-- PROGRESS-AUDIT:END -->'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inside(root, relative):
    path = (root/relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError('EVIDENCE_OUTSIDE_PROJECT')
    return path


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def audit_case(root, case):
    issues = []
    receipt_path = inside(root, case['receipt'])
    row = dict(id=case['id'], title=case['title'], receipt=case['receipt'],
               accepted_scope=case['accepted_scope'], engineering_accepted=False)
    try:
        digest = sha(receipt_path)
        receipt = load(receipt_path)
        row['receipt_sha256'] = digest
        row['recorded_status'] = receipt['status']
        if digest != case['receipt_sha256']:
            issues.append('RECEIPT_VERSION_CHANGED')
        if receipt['status'] != case['completed_status']:
            issues.append('RECEIPT_SCOPE_NOT_COMPLETED')
        native_dir = inside(root, case['native_dir'])
        expected = dict(receipt[case['manifest_field']])
        if case.get('append_part_extension'):
            expected = {name+'.sldprt': value for name, value in expected.items()}
        if not any(Path(name).suffix.lower() == '.sldasm' for name in expected):
            assemblies = [p for p in native_dir.iterdir() if p.suffix.lower() == '.sldasm']
            if len(assemblies) != 1:
                raise ValueError('ONE_NATIVE_ASSEMBLY_REQUIRED')
            expected[assemblies[0].name] = receipt[case['assembly_hash_field']]
        actual = {p.name.lower(): p for p in native_dir.iterdir()
                  if p.suffix.lower() in ('.sldprt', '.sldasm')}
        if set(actual) != {n.lower() for n in expected}:
            issues.append('NATIVE_DEPENDENCY_SET_CHANGED')
        for name, digest in expected.items():
            if Path(name).name != name or '/' in name or '\\' in name:
                raise ValueError('LOCAL_NATIVE_FILENAME_REQUIRED')
            path = actual.get(name.lower())
            if path is None or sha(path) != digest:
                issues.append('NATIVE_HASH_MISMATCH:'+name)
        row['native_files'] = expected
        recovery = load(inside(root, case['recovery']))
        if recovery.get('stage') != receipt['status']:
            issues.append('RECOVERY_SUMMARY_STALE')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        issues.append(type(exc).__name__+':'+str(exc))
    row.update(status='verified_recorded_scope' if not issues else 'needs_review', issues=issues)
    return row


def projection(rows):
    return {r['id']: {k: r[k] for k in ('status', 'accepted_scope', 'engineering_accepted',
               'receipt', 'receipt_sha256', 'recorded_status', 'issues') if k in r} for r in rows}


def block(rows):
    lines = [BEGIN, '## 自动核对的完成证据', '',
             '以下仅核对登记回执及当前文件哈希，不是实时CAD复测；工程侧状态独立。', '',
             '| 案例 | 证据状态 | 已验范围 |', '|---|---|---|']
    lines += [f"| {r['title']} | {r['status']} | {r['accepted_scope']} |" for r in rows]
    return '\n'.join(lines+['', END])


def audit(root, catalog):
    root = Path(root).resolve()
    rows = [audit_case(root, case) for case in catalog['cases']]
    milestone = load(root/'requirements/milestone_status.json')
    text = (root/'context-state.md').read_text(encoding='utf-8')
    start, end = text.find(BEGIN), text.find(END)
    current = text[start:end+len(END)] if start >= 0 and end >= start else None
    return dict(checked_at_utc=now(), cases=rows, cad_calls=0,
        evidence_kind='recorded_receipts_and_current_file_hashes',
        needs_sync=milestone['M4'].get('motion_design_cases') != projection(rows) or current != block(rows),
        verified_cases=sum(r['status']=='verified_recorded_scope' for r in rows),
        issues=sum(len(r['issues']) for r in rows), m4_status=milestone['M4']['status'])


def sync(root, result):
    root = Path(root).resolve()
    with lock(root/'output/project_progress/progress.lock'):
        milestone_path = root/'requirements/milestone_status.json'
        milestone = load(milestone_path)
        milestone['M4']['motion_design_cases'] = projection(result['cases'])
        milestone['updated_at'] = now()
        text_path = root/'context-state.md'
        text = text_path.read_text(encoding='utf-8')
        start, end = text.find(BEGIN), text.find(END)
        if (start >= 0) != (end >= 0) or end < start:
            raise ValueError('BROKEN_MANAGED_PROGRESS_BLOCK')
        if start >= 0:
            text = text[:start]+block(result['cases'])+text[end+len(END):]
        else:
            marker = '\n## '
            position = text.find(marker)
            if position < 0:
                position = len(text)
            text = text[:position]+'\n\n'+block(result['cases'])+'\n'+text[position:]
        atomic(milestone_path, milestone)
        text_path.write_text(text, encoding='utf-8')
        atomic(root/'output/project_progress/latest.json', result)
