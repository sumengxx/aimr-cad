"""Compile bounded source dimensions into existing native driving-dimension updates."""
from .parameters import evaluate, number, digest
from . import native_extrusion


def _values(contract, overrides):
    defaults = contract['source_values_mm']
    limits = contract['editable_source_limits_mm']
    if set(overrides)-set(limits):raise ValueError('SOURCE_OVERRIDE_LOCKED_OR_UNKNOWN')
    values = dict(defaults)
    for name, value in overrides.items():
        low, high = limits[name]
        if not number(value) or not low <= value <= high:raise ValueError('SOURCE_OVERRIDE_OUT_OF_RANGE')
        values[name] = float(value)
    for rule in contract['positive_constraints']:
        if evaluate(rule['expression'], values) <= 0:raise ValueError('SOURCE_CONSTRAINT_FAILED: '+rule['label'])
    return values


def compile_update(contract, target_overrides, previous_overrides=None):
    if contract.get('version') != 1 or contract.get('unit') != 'mm':raise ValueError('MM_SOURCE_CONTRACT_REQUIRED')
    defaults = contract['source_values_mm']
    if not defaults or any(not number(v) or v <= 0 for v in defaults.values()):raise ValueError('FINITE_SOURCE_LENGTHS_REQUIRED')
    for name, bounds in contract['editable_source_limits_mm'].items():
        if (name not in defaults or len(bounds) != 2 or not all(number(v) for v in bounds)
                or not bounds[0] <= defaults[name] <= bounds[1]):raise ValueError('INVALID_SOURCE_LIMITS')
    before = _values(contract, previous_overrides or {})
    after = _values(contract, target_overrides)
    names = set()
    targets, updates = [], []
    bindings = [(b,'sketch_id') for b in contract['bindings']] + [(b,'feature_id') for b in contract.get('extrusion_bindings',[])]
    for binding, owner_key in bindings:
        name = binding['parameter_name']
        if (not name or name in names or type(binding[owner_key]) is not int or binding[owner_key]<=0
                or type(binding['observed_dimension_type']) is not int):raise ValueError('INVALID_OR_DUPLICATE_NATIVE_BINDING')
        names.add(name)
        nominal = evaluate(binding['source_formula'], defaults)
        if not number(binding['nominal_mm']) or abs(nominal-binding['nominal_mm']) > 1e-6:
            raise ValueError('OBSERVED_MAPPING_DISAGREES_WITH_SOURCE')
        old, new = [evaluate(binding['source_formula'], values) for values in (before, after)]
        if min(old, new) <= 0:raise ValueError('POSITIVE_DRIVING_LENGTH_REQUIRED')
        row = dict(parameter_name=name, **{owner_key:binding[owner_key]}, label=binding['label'],
                   formula=binding['source_formula'], dimension_type=binding['observed_dimension_type'],
                   expected_before_mm=old, target_mm=new, nominal_mm=nominal)
        targets.append(row)
        if abs(new-old) > 1e-9:updates.append(row)
    if not targets:raise ValueError('SOURCE_NATIVE_BINDINGS_REQUIRED')
    drawing = {label:evaluate(expr, after) for label,expr in contract['drawing_bindings'].items()}
    if not drawing or any(v <= 0 for v in drawing.values()):raise ValueError('POSITIVE_DRAWING_LENGTHS_REQUIRED')
    extrusion_targets = [r for r in targets if 'feature_id' in r]
    if extrusion_targets:
        baselines = contract.get('extrusion_baselines',[])
        nominal_targets = [dict(r,target_mm=r['nominal_mm']) for r in extrusion_targets]
        if not native_extrusion.evaluate(baselines,nominal_targets,baselines)['ok']:
            raise ValueError('OBSERVED_EXTRUSION_MAPPING_INVALID')
    result = dict(source_before_mm=before, source_after_mm=after, native_targets=[r for r in targets if 'sketch_id' in r], updates=updates,
                  expected_drawing_mm=drawing, affected_sketch_ids=sorted({r['sketch_id'] for r in updates if 'sketch_id' in r}),
                  affected_feature_ids=sorted({r['feature_id'] for r in updates if 'feature_id' in r}),
                  changed_source_names=sorted(n for n in after if after[n] != before[n]),
                  contract_sha256=digest(contract), scope='External source-formula compiler; not native Equation Manager equations')
    if extrusion_targets:result.update(extrusion_targets=extrusion_targets,extrusion_baselines=baselines)
    result['compiled_sha256'] = digest(result)
    return result


def evaluate_native(compiled, sketches, *, before=False, extrusions=None):
    issues, wrong = [], []
    expected = {r['parameter_name']:r for r in compiled['native_targets']}
    observed = {}
    if {s['id'] for s in sketches} != {r['sketch_id'] for r in expected.values()}:
        issues.append('NATIVE_SKETCH_SET_MISMATCH')
    for sketch in sketches:
        if sketch['status'] != 3 or 17 in sketch['relation_types']:issues.append('NATIVE_SKETCH_NOT_EDITABLY_DEFINED')
        for dimension in sketch['dimensions']:
            name = '@'.join(dimension['name'].split('@')[:2])
            if name in observed:issues.append('DUPLICATE_NATIVE_DIMENSION')
            observed[name] = (sketch['id'], dimension)
    if set(observed) != set(expected):issues.append('NATIVE_DIMENSION_SET_MISMATCH')
    for name, row in expected.items():
        found = observed.get(name)
        if found is None:wrong.append(name);continue
        sketch_id, dimension = found
        target = row['expected_before_mm'] if before else row['target_mm']
        if (sketch_id != row['sketch_id'] or dimension['driven_state'] != 2
                or dimension['dimension_type'] != row['dimension_type'] or not number(dimension['value_m'])
                or abs(dimension['value_m']*1000-target) > 1e-6):wrong.append(name)
    if wrong:issues.append('SOURCE_FORMULA_NATIVE_VALUE_MISMATCH')
    extrusion_check = None
    if compiled.get('extrusion_targets'):
        extrusion_check = native_extrusion.evaluate(compiled['extrusion_baselines'],compiled['extrusion_targets'],extrusions or [],before=before)
        issues.extend(extrusion_check['issues']);wrong.extend(extrusion_check['mismatched_parameters'])
    return dict(ok=not issues, issues=sorted(set(issues)), mismatched_parameters=wrong,
                declared_native_dimensions=len(expected)+len(compiled.get('extrusion_targets',[])),
                extrusion_check=extrusion_check,engineering_accepted=False,manufacturing_accepted=False)
