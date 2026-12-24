"""Source-bound upstream length requirements, before executable mm instructions.

This reuses the exact linear solver. It does not infer units, recognize pixels,
select nonlinear branches, or authorize mechanical analysis.
"""
import math
import re
from fractions import Fraction
from pathlib import Path

from . import drawing_audit, workflow_runner as w

UNITS = {'mm': Fraction(1), 'cm': Fraction(10), 'm': Fraction(1000), 'in': Fraction('25.4')}
TASKS = {'drawing_reconstruction', 'case_design', 'motion', 'analysis_handoff'}
STATUSES = {'known', 'derived', 'design_choice', 'unknown', 'ambiguous'}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('FINITE_TASK_NUMBER_REQUIRED')
    return value


def _rows(rows, label, limit):
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit:
        raise ValueError('INVALID_TASK_' + label)
    result = {}
    for row in rows:
        key = row.get('id') if isinstance(row, dict) else None
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,79}', key) or key in result:
            raise ValueError('INVALID_OR_DUPLICATE_TASK_ID: ' + label)
        result[key] = row
    return result


def assess(contract):
    fields = {'version', 'id', 'task', 'scope', 'unit', 'unit_evidence', 'sources', 'dimensions', 'equations'}
    if (not isinstance(contract, dict) or set(contract) != fields or type(contract['version']) is not int
            or contract['version'] != 1 or not _text(contract['id']) or contract['task'] not in TASKS
            or contract['scope'] != 'linear_lengths'):
        raise ValueError('EXPLICIT_TASK_REQUIREMENTS_CONTRACT_REQUIRED')
    unit = contract['unit']
    if unit is not None and unit not in UNITS:
        raise ValueError('UNSUPPORTED_TASK_LENGTH_UNIT')
    sources = contract['sources']
    if not isinstance(sources, list) or not 1 <= len(sources) <= 16:
        raise ValueError('TASK_SOURCES_REQUIRED')
    bindings = {}
    declared = set()
    for source in sources:
        if (not isinstance(source, dict) or set(source) != {'path', 'sha256'} or not _text(source['path'])
                or not isinstance(source['sha256'], str) or not re.fullmatch('[a-f0-9]{64}', source['sha256'])):
            raise ValueError('INVALID_TASK_SOURCE')
        path = (w.ROOT / Path(source['path'])).resolve()
        if not path.is_relative_to(w.ROOT.resolve()) or not path.is_file() or str(path) in bindings:
            raise ValueError('TASK_SOURCE_BOUNDARY_OR_DUPLICATE')
        if w.sha(path) != source['sha256']:
            raise ValueError('TASK_SOURCE_CHANGED: ' + source['path'])
        bindings[str(path)] = source['sha256']
        declared.add(source['path'])

    def provenance(row):
        if row.get('source') not in declared or not _text(row.get('evidence')):
            raise ValueError('TASK_SOURCE_AND_EVIDENCE_REQUIRED')

    evidence = contract['unit_evidence']
    if unit is None:
        if evidence is not None:
            raise ValueError('UNKNOWN_UNIT_CANNOT_HAVE_CONFIRMATION')
    elif not isinstance(evidence, dict) or set(evidence) != {'source', 'evidence'}:
        raise ValueError('EXPLICIT_UNIT_EVIDENCE_REQUIRED')
    else:
        provenance(evidence)

    dimensions = _rows(contract['dimensions'], 'DIMENSIONS', 128)
    equations = contract['equations']
    if not isinstance(equations, list) or len(equations) > 256:
        raise ValueError('INVALID_TASK_EQUATIONS')
    equations = _rows(equations, 'EQUATIONS', 256) if equations else {}
    solver_dims = {}
    for key, row in dimensions.items():
        status = row.get('status')
        extra = {'value'} if status in ('known', 'design_choice') else ({'alternatives'} if status == 'ambiguous' else set())
        if status == 'design_choice':
            extra.add('rationale')
        if status not in STATUSES or set(row) != {'id', 'status', 'source', 'evidence'} | extra:
            raise ValueError('EXPLICIT_TASK_DIMENSION_STATUS_REQUIRED')
        provenance(row)
        if status == 'design_choice':
            if contract['task'] == 'drawing_reconstruction':
                raise ValueError('DRAWING_RECONSTRUCTION_CANNOT_USE_DESIGN_CHOICES')
            if not _text(row['rationale']):
                raise ValueError('DESIGN_CHOICE_RATIONALE_REQUIRED')
        if status in ('known', 'design_choice'):
            solver_dims[key] = dict(kind='given', value_mm=_number(row['value']))
        else:
            solver_dims[key] = dict(kind='unknown')
        if status == 'ambiguous':
            choices = row['alternatives']
            if not isinstance(choices, list) or not 2 <= len(choices) <= 16:
                raise ValueError('EXPLICIT_AMBIGUOUS_ALTERNATIVES_REQUIRED')
            if len(set(_number(v) for v in choices)) != len(choices):
                raise ValueError('DISTINCT_AMBIGUOUS_ALTERNATIVES_REQUIRED')
    solver_eqs = {}
    for key, row in equations.items():
        if set(row) != {'id', 'coefficients', 'constant', 'source', 'evidence'}:
            raise ValueError('TASK_LINEAR_EQUALITIES_ONLY')
        provenance(row)
        coefficients = row['coefficients']
        if (not isinstance(coefficients, dict) or not coefficients or set(coefficients) - set(dimensions)
                or not any(_number(v) for v in coefficients.values())):
            raise ValueError('INVALID_TASK_LINEAR_EQUATION')
        # Validate every coefficient, including those after a nonzero value.
        for value in coefficients.values():
            _number(value)
        solver_eqs[key] = dict(coefficients=coefficients, constant_mm=_number(row['constant']))

    issues = []
    if unit is None:
        issues.append('UNIT_UNCONFIRMED')
    ambiguous = [key for key, row in dimensions.items() if row['status'] == 'ambiguous']
    if ambiguous:
        issues.append('AMBIGUOUS_DIMENSIONS')
    closure = None
    if unit is not None:
        # Solve in the declared unit to retain exact decimal rational inputs;
        # scale exact results afterwards rather than rounding each equation.
        closure = drawing_audit.solve(solver_dims, solver_eqs)
        for row in closure['dimensions'].values():
            if row['status'] == 'SOLVED_UNIQUE':
                exact = Fraction(row['exact_mm']) * UNITS[unit]
                row.update(exact_mm=str(exact), value_mm=float(exact))
        for row in closure['contradictions']:
            row['residual_mm'] = str(Fraction(row['residual_mm']) * UNITS[unit])
        closure['scope'] = 'Exact linear length equalities converted from ' + unit + ' to mm; no nonlinear branch selection.'
        if closure['status'] != 'SOLVED_UNIQUE':
            issues.append(closure['status'])
    return dict(id=contract['id'], task=contract['task'], source_unit=unit, ready=not issues,
                issues=issues, declared_statuses={key: row['status'] for key, row in dimensions.items()},
                ambiguous_dimensions=ambiguous, solver=closure, input_bindings=bindings,
                scope='Declared linear lengths only; source transcription and unit evidence need independent review.',
                geometry_verified=False, engineering_accepted=False)


def bind_drawing(result, audit, audit_result):
    """Require the upstream lengths to match the independent drawing audit."""
    issues = list(result['issues'])
    if result['task'] != 'drawing_reconstruction':
        issues.append('DRAWING_TASK_REQUIRED')
    for source in audit['sources']:
        path = str((w.ROOT / source['path']).resolve())
        if result['input_bindings'].get(path) != source['sha256']:
            issues.append('TASK_AUDIT_SOURCE_MISMATCH')
    if result['ready']:
        lengths = result['solver']['dimensions']
        audited = audit_result['solver']['dimensions']
        if set(lengths) != set(audited):
            issues.append('TASK_AUDIT_DIMENSION_COVERAGE_MISMATCH')
        elif any(audited[key]['status'] != 'SOLVED_UNIQUE'
                 or abs(Fraction(lengths[key]['exact_mm']) - Fraction(audited[key]['exact_mm'])) > Fraction('0.000000001')
                 for key in lengths):
            issues.append('TASK_AUDIT_DIMENSION_CONFLICT')
    return dict(result, ready=not issues, issues=list(dict.fromkeys(issues)))
