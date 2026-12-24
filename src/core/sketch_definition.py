"""Native full-definition of existing 2D line/circular-arc sketches; no fixed entities."""
import math


class DefinitionRefused(ValueError):
    """A completed native read/selection refused the requested operation."""


def observe(feature):
    from bridge.sw_session import cast
    sketch = cast(feature.GetSpecificFeature2(), 'ISketch')
    segments = []
    for raw in sketch.GetSketchSegments() or ():
        segment = cast(raw, 'ISketchSegment')
        kind = int(segment.GetType())
        arc_details = {}
        if kind == 0:
            line = cast(segment, 'ISketchLine')
            values = [*line.GetStartPoint(), *line.GetEndPoint()]
        elif kind == 1:
            circle = cast(segment, 'ISketchArc')
            values = [*circle.GetCenterPoint(), circle.GetRadius()]
            if not circle.IsCircle():
                start = cast(circle.GetStartPoint2(), 'ISketchPoint')
                end = cast(circle.GetEndPoint2(), 'ISketchPoint')
                values += [start.X, start.Y, start.Z, end.X, end.Y, end.Z]
                direction = int(circle.GetRotationDir())
                normal = [float(v) for v in circle.GetNormalVector()]
                if direction not in (-1, 1) or len(normal) != 3 or not all(math.isfinite(v) for v in normal):
                    raise DefinitionRefused('VALID_CIRCULAR_ARC_ORIENTATION_REQUIRED')
                arc_details = dict(arc_rotation_dir=direction, arc_normal=normal)
        else:
            raise DefinitionRefused('ONLY_CIRCULAR_ARCS_AND_LINES_SUPPORTED')
        segments.append(dict(id=list(segment.GetID()), type=kind,
                             geometry_mm=[float(v)*1000 for v in values], **arc_details))
    relations = cast(sketch.RelationManager, 'ISketchRelationManager')
    relation_types = [int(cast(r, 'ISketchRelation').GetRelationType()) for r in relations.GetRelations(0) or ()]
    return dict(id=int(feature.GetID()), name=str(feature.Name), status=int(sketch.GetConstrainedStatus()),
                segments=sorted(segments, key=lambda row: row['id']),
                relation_types=sorted(relation_types), dimensions=observe_dimensions(feature))


def observe_dimensions(feature):
    """Read native display-dimension semantics; callers select the required owner."""
    from bridge.sw_session import cast
    dimensions = []
    display = cast(feature.GetFirstDisplayDimension(), 'IDisplayDimension')
    seen = set()
    while display is not None:
        dimension = cast(display.GetDimension2(0), 'IDimension')
        name = str(dimension.FullName)
        if name in seen:
            raise RuntimeError('NATIVE_DIMENSION_TRAVERSAL_REPEATED')
        seen.add(name)
        value = dimension.SystemValue
        while isinstance(value, (list, tuple)) and len(value) == 1:
            value = value[0]
        dimensions.append(dict(name=name, value_m=float(value), parameter_type=int(dimension.GetType()),
                               dimension_type=int(display.Type2), driven_state=int(dimension.DrivenState)))
        display = cast(feature.GetNextDisplayDimension(display), 'IDisplayDimension')
    return dimensions


def evaluate(before, after):
    issues = []
    if (before['id'], before['name']) != (after['id'], after['name']):
        issues.append('SKETCH_IDENTITY_CHANGED')
    if after['status'] != 3:
        issues.append('SKETCH_NOT_FULLY_DEFINED')
    if 17 in after['relation_types']:
        issues.append('FIXED_RELATION_FORBIDDEN')
    if not after['dimensions'] or any(d['driven_state'] != 2 or not math.isfinite(d['value_m'])
                                      for d in after['dimensions']):
        issues.append('EDITABLE_DRIVING_DIMENSIONS_REQUIRED')
    a, b = before['segments'], after['segments']
    if [(r['id'], r['type']) for r in a] != [(r['id'], r['type']) for r in b]:
        issues.append('SKETCH_SEGMENTS_REPLACED')
    elif any(len(x['geometry_mm']) != len(y['geometry_mm']) or
             any(not math.isfinite(v) or abs(u-v) > 1e-6 for u, v in zip(x['geometry_mm'], y['geometry_mm']))
             for x, y in zip(a, b)):
        issues.append('SKETCH_NOMINAL_GEOMETRY_CHANGED')
    if any(x.get('arc_rotation_dir') != y.get('arc_rotation_dir') or
           len(x.get('arc_normal', [])) != len(y.get('arc_normal', [])) or
           any(not math.isfinite(v) or abs(u-v) > 1e-12
               for u, v in zip(x.get('arc_normal', []), y.get('arc_normal', [])))
           for x, y in zip(a, b)):
        issues.append('SKETCH_ARC_ORIENTATION_CHANGED')
    return dict(ok=not issues, issues=issues, sketch_id=after['id'],
                driving_dimensions=len(after['dimensions']), engineering_accepted=False, manufacturing_accepted=False)


def driving_diameter(observation):
    """IDimension.GetType is a parameter data type; DisplayDimension.Type2 identifies diameters."""
    rows = [d for d in observation['dimensions'] if d.get('dimension_type') == 6 and d['driven_state'] == 2
            and math.isfinite(d['value_m']) and d['value_m'] > 0]
    if len(rows) != 1:
        raise ValueError('UNIQUE_EDITABLE_DIAMETER_REQUIRED')
    return rows[0]


def fully_define(model, feature):
    from bridge.sw_session import cast
    from .native_feature_state import features
    before = observe(feature)
    model.ClearSelection2(True)
    if model.GetActiveSketch2() is not None or not feature.Select2(False, 0):
        raise DefinitionRefused('IDLE_MODEL_AND_EXACT_SKETCH_SELECTION_REQUIRED')
    manager = cast(model.SketchManager, 'ISketchManager')
    manager.InsertSketch(False)
    active = cast(model.GetActiveSketch2(), 'ISketch')
    if active is None or len(active.GetSketchSegments() or ()) != len(before['segments']):
        raise DefinitionRefused('EXPECTED_SKETCH_NOT_ACTIVE')
    model.ClearSelection2(True)
    extension = cast(model.Extension, 'IModelDocExtension')
    origins = [f for f in features(model) if f.GetTypeName2() == 'OriginProfileFeature']
    if len(origins) != 1:
        raise DefinitionRefused('UNIQUE_MODEL_ORIGIN_REQUIRED')
    origin_name = 'Point1@' + str(origins[0].Name)
    if not extension.SelectByID2(origin_name, 'EXTSKETCHPOINT', 0., 0., 0., False, 6, None, 0):
        raise DefinitionRefused('ORIGIN_DATUM_SELECTION_FAILED')
    selection = cast(model.SelectionManager, 'ISelectionMgr')
    origin = cast(selection.GetSelectedObject6(1, -1), 'ISketchPoint')
    if origin is None or max(abs(float(v)) for v in (origin.X, origin.Y, origin.Z)) > 1e-12:
        raise DefinitionRefused('VERIFIED_ORIGIN_DATUM_REQUIRED')
    datum = dict(selection_name=origin_name, origin_feature_id=int(origins[0].GetID()),
                 native_point_type=int(origin.Type), xyz_m=[float(origin.X), float(origin.Y), float(origin.Z)])
    # Only horizontal, vertical and coincident relations; return code is undocumented.
    raw_result = manager.FullyDefineSketch(True, True, 2 | 4 | 512, True, 1, origin, 1, origin, 1, 1)
    manager.InsertSketch(True)
    model.ForceRebuild3(False)
    after = observe(feature)
    result = evaluate(before, after)
    return dict(before=before, after=after, datum=datum, native_return=raw_result, evaluation=result)
