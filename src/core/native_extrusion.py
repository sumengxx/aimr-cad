"""Read existing native extrusion definitions without selection rollback or edits."""


def observe(feature):
    from bridge.sw_session import cast
    from .sketch_definition import observe_dimensions
    if feature.GetTypeName2() not in ('Extrusion', 'ICE'):
        raise ValueError('EXISTING_NATIVE_EXTRUSION_REQUIRED')
    data = cast(feature.GetDefinition(), 'IExtrudeFeatureData2')
    name = str(feature.Name)
    dimensions = [d for d in observe_dimensions(feature) if d['name'].split('@')[1] == name]
    return dict(id=int(feature.GetID()), name=name, type=str(feature.GetTypeName2()),
                is_boss=bool(data.IsBossFeature()), both_directions=bool(data.BothDirections),
                reverse_direction=bool(data.ReverseDirection), from_type=int(data.FromType),
                end_condition=int(data.GetEndCondition(True)), depth_mm=float(data.GetDepth(True))*1000,
                dimensions=dimensions)


def evaluate(baselines, targets, observed, *, before=False):
    """Pin definition semantics and zero offsets while checking bounded blind depths."""
    from .parameters import number
    issues, wrong = [], []
    by_id = {r['id']:r for r in observed}
    if len(by_id)!=len(observed) or set(by_id)!={r['id'] for r in baselines}:
        issues.append('EXTRUSION_FEATURE_SET_MISMATCH')
    mapped = {r['parameter_name']:r for r in targets}
    if len(mapped)!=len(targets):issues.append('EXTRUSION_TARGET_DUPLICATE')
    for original in baselines:
        row = by_id.get(original['id'])
        own_targets = [t for t in targets if t['feature_id']==original['id']]
        if len(own_targets)>1 or any(original['end_condition']!=0 or original['both_directions'] for t in own_targets):
            issues.append('ONLY_ONE_SINGLE_DIRECTION_BLIND_DEPTH_TARGET_PER_FEATURE')
        if row is None:
            wrong.extend(t['parameter_name'] for t in own_targets);continue
        keys = ['id','name','type','is_boss','both_directions','reverse_direction','from_type','end_condition']
        if any(row[k]!=original[k] for k in keys):issues.append('EXTRUSION_DEFINITION_CHANGED')
        depth = ((own_targets[0]['expected_before_mm'] if before else own_targets[0]['target_mm'])
                 if own_targets else original['depth_mm'])
        if not number(row['depth_mm']) or abs(row['depth_mm']-depth)>1e-6:
            issues.append('EXTRUSION_DEPTH_MISMATCH')
        dimensions = {'@'.join(d['name'].split('@')[:2]):d for d in row['dimensions']}
        originals = {'@'.join(d['name'].split('@')[:2]):d for d in original['dimensions']}
        if (len(dimensions)!=len(row['dimensions']) or len(originals)!=len(original['dimensions'])
                or set(dimensions)!=set(originals)):
            issues.append('EXTRUSION_DIMENSION_SET_MISMATCH')
        for name, old in originals.items():
            dimension = dimensions.get(name)
            target = mapped.get(name)
            value = ((target['expected_before_mm'] if before else target['target_mm']) if target else old['value_m']*1000)
            if (dimension is None or dimension['driven_state']!=2 or dimension['dimension_type']!=old['dimension_type']
                    or dimension['parameter_type']!=old['parameter_type'] or not number(dimension['value_m'])
                    or abs(dimension['value_m']*1000-value)>1e-6):wrong.append(name)
            if target and (target['feature_id']!=original['id'] or target['dimension_type']!=old['dimension_type']
                           or old['dimension_type']!=2 or abs(old['value_m']*1000-original['depth_mm'])>1e-6):
                issues.append('EXTRUSION_DEPTH_BINDING_MISMATCH')
    found = {'@'.join(d['name'].split('@')[:2]) for r in baselines for d in r['dimensions']}
    if any(t['feature_id'] not in {r['id'] for r in baselines} or name not in found for name,t in mapped.items()):
        issues.append('EXTRUSION_BINDING_NOT_OBSERVED')
    if wrong:issues.append('EXTRUSION_NATIVE_DIMENSION_MISMATCH')
    return dict(ok=not issues,issues=sorted(set(issues)),mismatched_parameters=wrong,extrusion_count=len(baselines))
