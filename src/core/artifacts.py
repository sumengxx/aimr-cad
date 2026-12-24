"""Batch provenance and on-disk integrity, separate from drawing acceptance."""
from __future__ import annotations
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()


def instruction_hash(instruction):
    encoded = json.dumps(instruction, ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def code_provenance(root=ROOT):
    root = Path(root)
    digest = hashlib.sha256()
    files = sorted(set((root/'src').rglob('*.py')) | set(root.glob('run_*.py'))
                   | set((root/'tools').glob('*.py')))
    for path in files:
        digest.update(path.relative_to(root).as_posix().encode('utf-8'))
        digest.update(bytes.fromhex(sha256_file(path)))
    try:
        commit = subprocess.run(['git','rev-parse','HEAD'], cwd=root, capture_output=True,
                                text=True, timeout=5, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = None
    return {'git_commit':commit, 'runtime_source_sha256':digest.hexdigest(),
            'runtime_source_files':len(files), 'scope':'src/**/*.py, tools/*.py and run_*.py, including uncommitted files'}


def _inside(directory, path):
    directory, path = Path(directory).resolve(), Path(path).resolve()
    if not path.is_relative_to(directory):
        raise ValueError('Artifact path is outside its batch directory')
    return path


def write_manifest(report, *, instruction=None):
    directory = Path(report['artifact_dir']).resolve()
    records = []
    requested = [('sldprt', report.get('saved')), ('report', directory/'build_report.json')]
    if instruction is not None:
        requested.append(('instruction', directory/'instruction.json'))
    for key in ('step','stl','preview','glb','artifact_observations'):
        if report.get(key): requested.append((key, report[key]))
    for view, path in (report.get('regression_views') or {}).items():
        requested.append(('view_'+view, path))
    available_roles={role for role,_ in requested}
    for role in report.get('requested_artifact_roles') or []:
        if role not in available_roles:
            requested.append((role,None))
    for role, raw in requested:
        if not raw:
            records.append({'role':role, 'status':'missing'})
            continue
        try:
            path = _inside(directory, raw)
            if not path.is_file() or path.stat().st_size == 0:
                raise ValueError('missing or empty')
            records.append({'role':role, 'path':path.relative_to(directory).as_posix(),
                            'bytes':path.stat().st_size, 'sha256':sha256_file(path), 'status':'present'})
        except (OSError, ValueError) as exc:
            records.append({'role':role, 'status':'invalid', 'reason':str(exc)})
    data = {'schema_version':1, 'build_id':report['build_id'],
            'instruction_sha256':instruction_hash(instruction) if instruction is not None else None,
            'instruction_binding_origin':report.get('instruction_binding_origin','not_recorded'),
            'code_at_build':report.get('code_provenance'),
            'code_at_manifest_write':code_provenance(), 'files':records,
            'drawing_delivery_status':report.get('delivery_status'),
            'roundtrip':report.get('artifact_roundtrip') or {'status':'not_run'},
            'note':'File hashes prove batch integrity; they do not prove drawing compliance or export geometry.'}
    path = directory/'artifact_manifest.json'
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    temp.replace(path)
    return path


def verify_manifest(path):
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding='utf-8'))
    errors = []
    if data.get('schema_version')!=1 or not data.get('build_id'):
        errors.append('invalid manifest version or build identity')
    roles = {}
    for item in data.get('files', []):
        role = item.get('role')
        if role in roles:
            errors.append(f'duplicate role: {role}')
        roles[role] = item
        try:
            if item.get('status') != 'present': raise ValueError('missing artifact')
            file = _inside(path.parent, path.parent/item['path'])
            if file.stat().st_size != item['bytes'] or sha256_file(file) != item['sha256']:
                raise ValueError('hash or size mismatch')
            if role == 'report':
                report = json.loads(file.read_text(encoding='utf-8'))
                if report.get('build_id') != data.get('build_id'):
                    raise ValueError('build identity mismatch')
        except (KeyError, OSError, ValueError) as exc:
            errors.append(f'{role}: {exc}')
    for role in ('sldprt','report','instruction'):
        if role not in roles: errors.append(f'unbound required role: {role}')
    try:
        record = roles['instruction']
        instruction = json.loads(_inside(path.parent, path.parent/record['path']).read_text(encoding='utf-8'))
        if instruction_hash(instruction) != data.get('instruction_sha256'):
            errors.append('instruction hash mismatch')
    except (KeyError, OSError, ValueError):
        errors.append('instruction cannot be verified')
    return {'ok':not errors, 'build_id':data.get('build_id'), 'errors':errors,
            'roundtrip':data.get('roundtrip'), 'scope':'batch_file_integrity_only'}
