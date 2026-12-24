"""Declared nominal annotations and display integrity; never a manufacturing release."""
from collections import Counter
import math
import re

from . import coverage

PENDING_CATEGORIES = {'material', 'dimensional_tolerances', 'geometric_tolerances',
                      'surface_finish', 'process_review'}


def validate(contract):
    if (contract.get('version') != 1 or contract.get('family') != 'mounting_plate_v1'
            or not contract.get('basis') or not contract.get('source_bindings')):
        raise ValueError('BOUND_MOUNTING_PLATE_ANNOTATION_CONTRACT_REQUIRED')
    coverage.validate(contract['dimension_coverage'])
    hole = contract['hole_group']
    dims = {d['name']: d for d in contract['dimension_coverage']['dimensions']}
    points = hole['centers_xy_mm']; z = hole['z_limits_mm']
    if (type(hole['quantity']) is not int or hole['quantity'] < 1
            or len(points) != hole['quantity'] or len({tuple(p) for p in points}) != len(points)
            or any(len(p) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in p) for p in points)
            or len(z) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in z) or z[1] <= z[0]
            or type(hole['diameter_mm']) not in (int, float) or not math.isfinite(hole['diameter_mm'])
            or hole['diameter_mm'] <= 0 or hole['through'] is not True
            or hole['dimension'] not in dims or dims[hole['dimension']]['value_mm'] != hole['diameter_mm']):
        raise ValueError('EXPLICIT_UNIQUE_THROUGH_HOLE_GROUP_REQUIRED')
    pending = contract['pending_items']
    if (not isinstance(pending, list) or {p['id'] for p in pending} != PENDING_CATEGORIES
            or len(pending) != len(PENDING_CATEGORIES)
            or any(p.get('status') != 'needs_input' or not p.get('reason') for p in pending)):
        raise ValueError('EXPLICIT_MANUFACTURING_UNKNOWNS_REQUIRED')
    return contract


def evaluate(contract, observation, model, *, thickness_mm=None):
    validate(contract)
    overrides = {'thickness': thickness_mm} if thickness_mm is not None else None
    dimensions = coverage.evaluate(contract['dimension_coverage'], observation, model, overrides=overrides)
    issues = []; hole = contract['hole_group']
    displays = observation['display_integrity']
    names = [d['name'] for d in displays]
    if len(names) != len(set(names)):
        issues.append('DUPLICATE_DISPLAY_IDENTITY')
    by_name = {d['name']: d for d in displays}
    for required in contract['dimension_coverage']['dimensions']:
        row = by_name.get(required['name'])
        if row is None:
            issues.append('DISPLAY_INTEGRITY_MISSING'); continue
        if row['overridden'] is not False:
            issues.append('DIMENSION_VALUE_OVERRIDDEN_OR_UNVERIFIED')
        if row['show_value'] is not True:
            issues.append('DIMENSION_VALUE_HIDDEN_OR_UNVERIFIED')
        if row['above'].strip() or row['below'].strip():
            issues.append('UNDECLARED_DIMENSION_CALLOUT_TEXT')
        if row['name'] == hole['dimension']:
            # Preserve the native diameter symbol token when SW includes it in the prefix.
            if re.fullmatch(rf"\s*{hole['quantity']}\s*[Xx×]\s*(?:<MOD-DIAM>)?\s*", row['prefix']) is None:
                issues.append('HOLE_QUANTITY_PREFIX_MISMATCH')
            if row['suffix'].strip().upper() != 'THRU':
                issues.append('HOLE_THROUGH_SUFFIX_MISSING')
            if row['dimension_type'] != 6:
                issues.append('NATIVE_DIAMETER_DIMENSION_REQUIRED')
        elif row['prefix'].strip() or row['suffix'].strip():
            issues.append('UNDECLARED_DIMENSION_PREFIX_OR_SUFFIX')
    # Every circular edge in this plain plate must match a declared hole at both faces.
    edges = observation['circular_edges']
    z0, z1 = hole['z_limits_mm']
    if thickness_mm is not None:
        z1 = z0 + thickness_mm
    expected = [(x, y, z, hole['diameter_mm']/2)
                for x, y in hole['centers_xy_mm'] for z in (z0, z1)]
    actual = [(*e['center_mm'], e['radius_mm']) for e in edges]
    quantize = lambda r: tuple(round(v, 4) for v in r)
    if (any(len(r) != 4 or any(type(v) not in (int, float) or not math.isfinite(v) for v in r) for r in actual)
            or Counter(map(quantize, actual)) != Counter(map(quantize, expected))):
        issues.append('THROUGH_HOLE_GEOMETRY_MISMATCH')
    return dict(ok=dimensions['ok'] and not issues, dimension_coverage=dimensions,
                issues=sorted(set(issues)), pending_items=list(contract['pending_items']),
                release_blocked=True, engineering_accepted=False, manufacturing_accepted=False,
                scope='Known mounting-plate nominal dimensions, four through holes and unmodified visible dimension values')


def display_dimensions(session):
    from bridge.sw_session import cast
    from .parameter_drawing import read_dimension
    for view in session.views():
        if view.Type == 1:
            continue
        display = cast(view.GetFirstDisplayDimension5(), 'IDisplayDimension'); seen = set()
        while display is not None:
            row = read_dimension(display)
            if row['name'] in seen:
                raise RuntimeError('DISPLAY_TRAVERSAL_REPEATED')
            seen.add(row['name'])
            yield display, row
            display = cast(display.GetNext5(), 'IDisplayDimension')


def observe(session):
    """Caller owns the shared native guard; this reads facts independently of the contract."""
    from .parameter_drawing import geometry
    result = coverage.observe(session)
    result['display_integrity'] = observe_display_values(session)
    result['circular_edges'] = [dict(center_mm=r['circle'], radius_mm=r['radius'])
                               for r in geometry(session.part) if 'circle' in r]
    return result


def observe_display_values(session):
    return [dict(name=row['name'], prefix=str(d.GetText(1)), suffix=str(d.GetText(2)),
        above=str(d.GetText(3)), below=str(d.GetText(4)), overridden=d.GetOverride(),
        show_value=d.ShowDimensionValue, dimension_type=d.Type2) for d, row in display_dimensions(session)]


def evaluate_display_values(contract, rows):
    """Common gate for any explicitly named associative dimensions; no family inference."""
    names = contract.get('required_dimensions')
    if (contract.get('version') != 1 or not isinstance(names, list) or not names
            or any(not isinstance(n, str) or not n for n in names) or len(set(names)) != len(names)):
        raise ValueError('EXPLICIT_UNIQUE_DISPLAY_DIMENSIONS_REQUIRED')
    actual = [row['name'] for row in rows]; issues = []
    if len(set(actual)) != len(actual):
        issues.append('DUPLICATE_DISPLAY_IDENTITY')
    if set(names) - set(actual):
        issues.append('REQUIRED_DISPLAY_MISSING')
    for row in rows:
        if row['overridden'] is not False:
            issues.append('DIMENSION_VALUE_OVERRIDDEN_OR_UNVERIFIED')
        if row['show_value'] is not True:
            issues.append('DIMENSION_VALUE_HIDDEN_OR_UNVERIFIED')
    return dict(ok=not issues, issues=sorted(set(issues)), dimensions=rows,
                scope='Required associative dimension identities and visible non-overridden numeric values',
                engineering_accepted=False, manufacturing_accepted=False)


def apply_hole_annotation(session, contract):
    """Augment the existing associative diameter; do not replace its numeric value."""
    validate(contract)
    matches = [d for d, row in display_dimensions(session) if row['name'] == contract['hole_group']['dimension']]
    if len(matches) != 1:
        raise RuntimeError('ONE_DECLARED_DIAMETER_REQUIRED')
    display = matches[0]
    prefix = str(display.GetText(1))
    if (display.GetOverride() is not False or display.ShowDimensionValue is not True or display.Type2 != 6
            or prefix.replace('<MOD-DIAM>', '').strip() or str(display.GetText(2)).strip()):
        raise RuntimeError('UNMODIFIED_ASSOCIATIVE_DIAMETER_REQUIRED')
    display.SetText(1, f"{contract['hole_group']['quantity']}X " + prefix)
    display.SetText(2, ' THRU')
    session.model.GraphicsRedraw2()
