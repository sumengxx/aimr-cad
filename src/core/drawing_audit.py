"""Source-declared drawing inventory and exact linear dimension closure.

This checks a transcribed inventory, not pixels. It never derives expectations
from a recipe and cannot establish global uniqueness for nonlinear geometry.
"""
import ast
from fractions import Fraction
import math
import re
from .parameters import evaluate


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _rows(rows, label, limit):
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit:
        raise ValueError('INVALID_AUDIT_'+label)
    result = {}
    for row in rows:
        key = row.get('id') if isinstance(row, dict) else None
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,79}', key) or key in result:
            raise ValueError('INVALID_OR_DUPLICATE_AUDIT_ID: '+label)
        result[key] = row
    return result


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('FINITE_AUDIT_NUMBER_REQUIRED')
    return Fraction(str(value))


def validate(audit, requirements):
    fields = {'version','id','scope','sources','views','dimensions','equations','requirements','scope_requirement_ids'}
    if not isinstance(audit, dict) or set(audit)-fields or not _text(audit.get('id')):
        raise ValueError('INVALID_DRAWING_AUDIT_CONTRACT')
    if type(audit.get('version')) is not int or audit['version'] != 1 or audit.get('scope') not in ('complete_part', 'reference_subset'):
        raise ValueError('EXPLICIT_AUDIT_VERSION_AND_SCOPE_REQUIRED')
    sources = audit.get('sources')
    if sources != requirements['sources']:
        raise ValueError('AUDIT_DRAWING_SOURCE_MISMATCH')
    views = _rows(audit.get('views'), 'VIEWS', 32)
    dimensions = _rows(audit.get('dimensions'), 'DIMENSIONS', 128)
    inventory = _rows(audit.get('requirements'), 'REQUIREMENTS', 256)
    equations = audit.get('equations')
    if not isinstance(equations, list) or len(equations) > 256:
        raise ValueError('INVALID_AUDIT_EQUATIONS')
    equations_by_id = _rows(equations, 'EQUATIONS', 256) if equations else {}
    for view in views.values():
        if (set(view) != {'id','label','reviewed'} or type(view.get('reviewed')) is not bool
                or not _text(view.get('label'))):
            raise ValueError('EXPLICIT_VIEW_REVIEW_REQUIRED')
    for row in [*dimensions.values(), *inventory.values(), *equations_by_id.values()]:
        if row.get('view') not in views or not _text(row.get('evidence')):
            raise ValueError('AUDIT_SOURCE_VIEW_AND_EVIDENCE_REQUIRED')
    for row in dimensions.values():
        expected = {'id','kind','unit','view','evidence'} | ({'value_mm'} if row.get('kind')=='given' else set())
        if set(row)-expected:
            raise ValueError('UNSUPPORTED_DIMENSION_CONSTRAINT_OR_DEFAULT')
        if row.get('kind') not in ('given', 'unknown') or row.get('unit') != 'mm':
            raise ValueError('LINEAR_MM_DIMENSIONS_ONLY')
        if row['kind'] == 'given':
            _number(row.get('value_mm'))
        elif 'value_mm' in row:
            raise ValueError('UNKNOWN_DIMENSION_CANNOT_HAVE_DEFAULT')
    for row in equations_by_id.values():
        if set(row) != {'id','coefficients','constant_mm','view','evidence'}:
            raise ValueError('LINEAR_EQUALITY_CONSTRAINTS_ONLY')
        coeffs = row.get('coefficients')
        if (not isinstance(coeffs, dict) or not coeffs or set(coeffs)-set(dimensions)
                or not any(_number(value) for value in coeffs.values())):
            raise ValueError('INVALID_LINEAR_AUDIT_EQUATION')
        _number(row.get('constant_mm'))
    for row in inventory.values():
        if set(row) != {'id','view','evidence','dimensions','feature_ids','check_ids','check_bindings'}:
            raise ValueError('INVALID_AUDIT_REQUIREMENT')
        for field in ('dimensions', 'feature_ids', 'check_ids'):
            refs = row.get(field)
            if (not isinstance(refs, list) or any(not _text(ref) for ref in refs)
                    or len(refs) != len(set(refs))):
                raise ValueError('INVALID_AUDIT_LINKS: '+field)
        if not row['dimensions'] or set(row['dimensions'])-set(dimensions):
            raise ValueError('UNKNOWN_AUDIT_DIMENSION_LINK')
        bindings = row.get('check_bindings')
        if not isinstance(bindings, list):
            raise ValueError('AUDIT_CHECK_BINDINGS_REQUIRED')
        for binding in bindings:
            if (not isinstance(binding, dict) or binding.get('check_id') not in row['check_ids']
                    or set(binding) != {'check_id','field','expression'}
                    or not isinstance(binding.get('field'), list) or not binding['field']
                    or any(type(key) not in (str, int) or (type(key) is int and key < 0) for key in binding['field'])
                    or not any(isinstance(key,str) and key.endswith('_mm') for key in binding['field'])
                    or not _text(binding.get('expression'))):
                raise ValueError('INVALID_AUDIT_CHECK_BINDING')
            try:
                names = {node.id for node in ast.walk(ast.parse(binding['expression'],mode='eval')) if isinstance(node,ast.Name)}
            except (SyntaxError,RecursionError) as exc:
                raise ValueError('INVALID_AUDIT_BINDING_EXPRESSION') from exc
            if names-set(row['dimensions']):
                raise ValueError('UNDECLARED_BINDING_DIMENSION')
    selected = audit.get('scope_requirement_ids')
    if audit['scope'] == 'complete_part':
        if selected is not None:
            raise ValueError('COMPLETE_PART_CANNOT_EXCLUDE_REQUIREMENTS')
    elif (not isinstance(selected, list) or not selected or any(key not in inventory for key in selected)
            or len(selected) != len(set(selected))):
        raise ValueError('EXPLICIT_SUBSET_REQUIREMENTS_REQUIRED')
    return views, dimensions, equations_by_id, inventory


def solve(dimensions, equations):
    """RREF over rational input: unique per variable, even with other free DOFs."""
    names = list(dimensions)
    matrix = []
    proofs = []
    for key, row in dimensions.items():
        if row['kind'] == 'given':
            matrix.append([Fraction(int(name == key)) for name in names]+[_number(row['value_mm'])])
            proofs.append({'given:'+key: Fraction(1)})
    for key, row in equations.items():
        matrix.append([_number(row['coefficients'].get(name, 0)) for name in names]+[_number(row['constant_mm'])])
        proofs.append({'equation:'+key: Fraction(1)})
    pivot_rows = {}
    cursor = 0
    for col in range(len(names)):
        pivot = next((i for i in range(cursor, len(matrix)) if matrix[i][col]), None)
        if pivot is None:
            continue
        matrix[cursor], matrix[pivot] = matrix[pivot], matrix[cursor]
        proofs[cursor], proofs[pivot] = proofs[pivot], proofs[cursor]
        scale = matrix[cursor][col]
        matrix[cursor] = [value/scale for value in matrix[cursor]]
        proofs[cursor] = {key: value/scale for key, value in proofs[cursor].items()}
        for i in range(len(matrix)):
            if i == cursor or not matrix[i][col]:
                continue
            scale = matrix[i][col]
            matrix[i] = [a-scale*b for a, b in zip(matrix[i], matrix[cursor])]
            for key, value in proofs[cursor].items():
                proofs[i][key] = proofs[i].get(key, Fraction(0))-scale*value
        pivot_rows[col] = cursor
        cursor += 1
    contradictions = [i for i, row in enumerate(matrix) if not any(row[:-1]) and row[-1]]
    free = set(range(len(names)))-set(pivot_rows)
    result = {}
    for col, name in enumerate(names):
        row = pivot_rows.get(col)
        unique = not contradictions and row is not None and not any(matrix[row][f] for f in free)
        entry = dict(status='SOLVED_UNIQUE' if unique else 'UNDERCONSTRAINED')
        if contradictions:
            entry['status'] = 'INCONSISTENT'
        if unique:
            entry.update(value_mm=float(matrix[row][-1]), exact_mm=str(matrix[row][-1]),
                         proof={key: str(value) for key, value in proofs[row].items() if value})
        result[name] = entry
    return dict(status='INCONSISTENT' if contradictions else ('UNDERCONSTRAINED' if free else 'SOLVED_UNIQUE'),
                dimensions=result, free_dimensions=[names[i] for i in sorted(free)],
                contradictions=[dict(residual_mm=str(matrix[i][-1]),
                    proof={key: str(value) for key, value in proofs[i].items() if value}) for i in contradictions],
                scope='Exact linear equalities in mm; nonlinear branches and inequalities are not solved.')


def preflight(audit, instruction, requirements):
    views, dimensions, equations, inventory = validate(audit, requirements)
    closure = solve(dimensions, equations)
    selected = set(inventory) if audit['scope'] == 'complete_part' else set(audit['scope_requirement_ids'])
    feature_ids = {feature['id'] for feature in instruction['features']}
    checks = {check['id']: check for check in requirements['checks']}
    values = {name: row['value_mm'] for name, row in closure['dimensions'].items() if row['status']=='SOLVED_UNIQUE'}
    rows = []
    for key, entry in inventory.items():
        issues = []
        if not views[entry['view']]['reviewed']:
            issues.append('VIEW_NOT_REVIEWED')
        if any(not views[dimensions[name]['view']]['reviewed'] for name in entry['dimensions']):
            issues.append('DIMENSION_VIEW_NOT_REVIEWED')
        if any(closure['dimensions'][name]['status'] != 'SOLVED_UNIQUE' for name in entry['dimensions']):
            issues.append('DIMENSIONS_NOT_UNIQUE')
        proof_refs = {ref for name in entry['dimensions'] for ref in closure['dimensions'][name].get('proof', {})}
        if any(not views[(dimensions if ref.startswith('given:') else equations)[ref.split(':',1)[1]]['view']]['reviewed']
               for ref in proof_refs):
            issues.append('DERIVATION_VIEW_NOT_REVIEWED')
        if not entry['feature_ids'] or set(entry['feature_ids'])-feature_ids:
            issues.append('MISSING_PLANNED_FEATURE')
        if (not entry['check_ids'] or any(ref not in checks or not checks[ref]['critical']
                or checks[ref]['metric'] == 'manual' for ref in entry['check_ids'])):
            issues.append('MISSING_INDEPENDENT_CRITICAL_CHECK')
        binding_results = []
        if not entry['check_bindings']:
            issues.append('MISSING_NUMERIC_CHECK_BINDING')
        for binding in entry['check_bindings']:
            try:
                expected = evaluate(binding['expression'], values)
                target = checks[binding['check_id']]
                for field in binding['field']:
                    target = target[field]
                actual = float(_number(target))
                matches = math.isclose(expected, actual, abs_tol=1e-9, rel_tol=0)
                binding_results.append(dict(**binding, expected_mm=expected, requirement_mm=actual, matches=matches))
                if not matches:
                    issues.append('REQUIREMENT_VALUE_CONFLICT')
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                binding_results.append(dict(**binding, matches=False, error=str(exc)))
                issues.append('UNRESOLVED_NUMERIC_CHECK_BINDING')
        rows.append(dict(id=key, in_scope=key in selected, issues=issues,
                         status='PLANNED' if not issues else 'UNRESOLVED', check_bindings=binding_results))
    mapped = {ref for key in selected for ref in inventory[key]['feature_ids']}
    issues = []
    if feature_ids-mapped:
        issues.append('UNMAPPED_PLAN_FEATURES')
    if closure['status'] == 'INCONSISTENT':
        issues.append('CONTRADICTORY_DIMENSIONS')
    if audit['scope'] == 'complete_part':
        if any(not view['reviewed'] for view in views.values()):
            issues.append('UNREVIEWED_DRAWING_VIEWS')
        if closure['status'] != 'SOLVED_UNIQUE':
            issues.append('INCOMPLETE_DIMENSION_CLOSURE')
    ready = not issues and all(not row['issues'] for row in rows if row['in_scope'])
    return dict(ready=ready, scope=audit['scope'], solver=closure, requirements=rows,
                issues=issues, unmapped_plan_features=sorted(feature_ids-mapped),
                outside_scope=sorted(set(inventory)-selected),
                inventory_fully_planned=ready and audit['scope']=='complete_part',
                geometry_verified=False, engineering_accepted=False,
                basis='Declared drawing inventory; not automatic image recognition or proof of no transcription omissions.')


def verify(audit, instruction, requirements, observed_checks, native_tree):
    result = preflight(audit, instruction, requirements)
    checks = {check['id']: check for check in observed_checks}
    native_names = {name.rsplit('[', 1)[0] for name in native_tree}
    inventory = {entry['id']: entry for entry in audit['requirements']}
    for row in result['requirements']:
        if not row['in_scope']:
            row['status'] = 'OUTSIDE_SCOPE'
            continue
        entry = inventory[row['id']]
        measured_thread_names = set()
        for ref in entry['check_ids']:
            check = checks.get(ref, {})
            if check.get('status') == 'passed' and check.get('expected', {}).get('metric') == 'cosmetic_thread_group':
                # A measured cosmetic thread can be a child of the body feature.
                measured_thread_names.update(match['actual']['name'] for match in check['actual']['matches'])
        if set(entry['feature_ids']) - native_names - measured_thread_names:
            row['issues'].append('MISSING_NATIVE_FEATURE')
        if any(checks.get(ref, {}).get('status') != 'passed' for ref in entry['check_ids']):
            row['issues'].append('INDEPENDENT_CHECK_NOT_PASSED')
        row['status'] = 'VERIFIED' if not row['issues'] else 'UNVERIFIED'
    result['geometry_verified'] = result['ready'] and all(
        row['status']=='VERIFIED' for row in result['requirements'] if row['in_scope'])
    return result
