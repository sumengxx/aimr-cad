"""Four logical engineering record types over the existing Chroma storage.

Verification is a source-bound claim, never an execution or engineering
acceptance decision. Stale evidence is excluded at retrieval.
"""
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
KINDS = {'EngineeringRule', 'DesignCase', 'APIRecipe', 'ValidationRule'}
CLAIMS = {'unreviewed', 'source_bound', 'offline_checked', 'native_checked'}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _bindings(rows, root):
    if not isinstance(rows, list) or len(rows) > 32:
        raise ValueError('INVALID_KNOWLEDGE_BINDINGS')
    bindings = {}
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {'path', 'sha256'} or not _text(row['path'])
                or not isinstance(row['sha256'], str) or not re.fullmatch('[a-f0-9]{64}', row['sha256'])):
            raise ValueError('EXPLICIT_KNOWLEDGE_PATH_AND_HASH_REQUIRED')
        path = (root / row['path']).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file() or str(path) in bindings:
            raise ValueError('KNOWLEDGE_SOURCE_BOUNDARY_OR_DUPLICATE')
        if hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
            raise ValueError('KNOWLEDGE_EVIDENCE_CHANGED: ' + row['path'])
        bindings[str(path)] = row['sha256']
    return bindings


def prepare(record, *, root=ROOT):
    fields = {'version', 'id', 'kind', 'revision', 'text', 'conditions', 'units',
              'sources', 'evidence', 'verification_claim'}
    if (not isinstance(record, dict) or set(record) != fields or type(record['version']) is not int
            or record['version'] != 1 or record['kind'] not in KINDS
            or not isinstance(record['id'], str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,79}', record['id'])
            or not _text(record['revision']) or len(record['revision']) > 80
            or not _text(record['text']) or len(record['text']) > 400
            or record['verification_claim'] not in CLAIMS):
        raise ValueError('INVALID_ENGINEERING_KNOWLEDGE_RECORD')
    conditions, units = record['conditions'], record['units']
    if (not isinstance(conditions, list) or not 1 <= len(conditions) <= 16
            or any(not _text(item) for item in conditions) or not isinstance(units, dict)
            or any(not _text(key) or not _text(value) for key, value in units.items())):
        raise ValueError('EXPLICIT_KNOWLEDGE_SCOPE_AND_UNITS_REQUIRED')
    source_bindings = _bindings(record['sources'], Path(root))
    evidence_bindings = _bindings(record['evidence'], Path(root))
    if not source_bindings or (record['verification_claim'] in ('offline_checked', 'native_checked')
                               and not evidence_bindings):
        raise ValueError('KNOWLEDGE_CLAIM_REQUIRES_BOUND_EVIDENCE')
    canonical = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False)
    digest = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
    identity = 'engineering:' + record['id'] + ':' + hashlib.sha256(record['revision'].encode()).hexdigest()[:12]
    metadata = dict(standard='PROJECT-KNOWLEDGE', name=record['id'], clause=record['revision'], page=0,
        knowledge_type=record['kind'], verification_claim=record['verification_claim'], record_sha256=digest,
        conditions=json.dumps(conditions, ensure_ascii=False), units=json.dumps(units, ensure_ascii=False),
        bindings=json.dumps({**source_bindings, **evidence_bindings}, ensure_ascii=False), engineering_accepted=False)
    text = (f"【{record['kind']}；验证声明:{record['verification_claim']}；仅限所列条件，非工程验收】\n"
            + record['text'])
    return dict(id=identity, text=text, metadata=metadata)


def bindings_current(metadata, *, root=ROOT):
    try:
        bindings = json.loads(metadata['bindings'])
        return bool(bindings) and all(Path(path).resolve().is_relative_to(Path(root).resolve())
            and Path(path).is_file() and hashlib.sha256(Path(path).read_bytes()).hexdigest() == sha
            for path, sha in bindings.items())
    except (KeyError, ValueError, TypeError, OSError, AttributeError):
        return False
