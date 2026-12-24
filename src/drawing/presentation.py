"""Declared first-angle projection and review-sheet checks, independent of view names."""
import math


# Rows are the model X/Y/Z axes expressed in view coordinates (SOLIDWORKS ArrayData).
ROTATIONS = {
    'front': [1, 0, 0, 0, 1, 0, 0, 0, 1],
    'top': [1, 0, 0, 0, 0, 1, 0, -1, 0],
    'left': [0, 0, -1, 0, 1, 0, 1, 0, 0],
}
EXTRA_ROTATIONS={'back':[-1,0,0,0,1,0,0,0,-1]}


def finite(values, count):
    return (isinstance(values, (list, tuple)) and len(values) == count
            and all(type(v) in (int, float) and math.isfinite(v) for v in values))


def validate(contract):
    if (contract.get('version') != 1 or contract.get('projection') != 'first_angle'
            or contract.get('scale') not in ([1,1],[1,2]) or contract.get('bare_sheet') is not True
            or contract.get('extra_view_roles',[]) not in ([],['back'])
            or not isinstance(contract.get('required_notes'), list)
            or not contract['required_notes'] or not isinstance(contract.get('forbidden_notes'), list)
            or any(not isinstance(s, str) or not s for s in contract['required_notes'] + contract['forbidden_notes'])):
        raise ValueError('EXPLICIT_FIRST_ANGLE_REVIEW_SHEET_REQUIRED')
    return contract


def evaluate(contract, observation):
    validate(contract)
    issues = []
    props = observation.get('sheet_properties', [])
    if (not finite(props, 8) or props[0] != 8 or props[1] != 13 or props[2:5] != [*contract['scale'],1]
            or abs(props[5] - .420) > 1e-8 or abs(props[6] - .297) > 1e-8):
        issues.append('REVIEW_SHEET_PROPERTIES_MISMATCH')
    views = observation.get('views', [])
    roles = {}
    expected_rotations={**ROTATIONS,**{k:EXTRA_ROTATIONS[k] for k in contract.get('extra_view_roles',[])}}
    if len(views) != len(expected_rotations) or len({v['name'] for v in views}) != len(expected_rotations):
        issues.append('THREE_UNIQUE_MODEL_VIEWS_REQUIRED')
    for view in views:
        matrix = view.get('transform')
        if not finite(matrix, 16) or abs(matrix[12] - contract['scale'][0]/contract['scale'][1]) > 1e-8:
            issues.append('VIEW_TRANSFORM_OR_SCALE_UNVERIFIED')
            continue
        matches = [role for role, expected in expected_rotations.items()
                   if max(abs(a-b) for a, b in zip(matrix[:9], expected)) < 1e-8]
        if len(matches) != 1 or matches[0] in roles:
            issues.append('VIEW_PROJECTION_DIRECTION_MISMATCH')
            continue
        role = matches[0]
        roles[role] = view
        pos, box = view.get('position_m'), view.get('outline_m')
        if (not finite(pos, 2) or not finite(box, 4) or not (.010 <= box[0] < box[2] <= .410)
                or not (.035 <= box[1] < box[3] <= .260)):
            issues.append('MODEL_VIEW_OUTSIDE_REVIEW_AREA')
    if set(roles) == set(expected_rotations):
        f, t, left = [roles[k] for k in ('front', 'top', 'left')]
        if all(finite(v.get('position_m'), 2) and finite(v.get('outline_m'), 4) for v in (f, t, left)):
            if (abs(f['position_m'][0]-t['position_m'][0]) > 1e-5
                    or abs(f['position_m'][1]-left['position_m'][1]) > 1e-5
                    or t['outline_m'][3]+.005 >= f['outline_m'][1]
                    or f['outline_m'][2]+.005 >= left['outline_m'][0]):
                issues.append('FIRST_ANGLE_LAYOUT_MISMATCH')
    else:
        issues.append('FIRST_ANGLE_VIEW_SET_INCOMPLETE')
    for role in contract.get('extra_view_roles',[]):
        a=roles.get(role,{}).get('outline_m')
        if not finite(a,4):continue
        for other,view in roles.items():
            b=view.get('outline_m')
            if other==role or not finite(b,4):continue
            if not (a[2]+.005<=b[0] or b[2]+.005<=a[0] or a[3]+.005<=b[1] or b[3]+.005<=a[1]):
                issues.append('ADDITIONAL_VIEW_OVERLAPS_MODEL_VIEW')
    notes = observation.get('notes', [])
    if any(notes.count(s) != 1 for s in contract['required_notes']):
        issues.append('REQUIRED_REVIEW_NOTE_MISSING_OR_DUPLICATE')
    if any(s in notes for s in contract['forbidden_notes']):
        issues.append('STALE_OR_UNSUPPORTED_TITLE_FIELD')
    return dict(ok=not issues, issues=sorted(set(issues)), view_roles={k: v['name'] for k, v in roles.items()},
                scope='Native matrices, scale, first-angle placement, view bounds and declared sheet notes; PDF legibility checked separately',
                engineering_accepted=False, manufacturing_accepted=False)


def observe(session):
    from bridge.sw_session import cast
    return dict(sheet_properties=list(session.sheet().GetProperties2()),
                notes=[str(note.GetText()) for note in session.notes()],
                views=[dict(name=str(v.GetName2()), orientation=str(v.GetOrientationName()),
                            position_m=list(v.Position), outline_m=list(v.GetOutline()),
                            transform=list(cast(v.ModelToViewTransform, 'IMathTransform').ArrayData))
                       for v in session.solid_views()])


def format_annotation(annotation, height=.0035, bold=False):
    from bridge.sw_session import cast
    fmt = cast(annotation.GetTextFormat(0), 'ITextFormat')
    fmt.TypeFaceName = 'Arial'
    fmt.CharHeight = height
    fmt.WidthFactor = 1.
    fmt.Bold = bold
    if not annotation.SetTextFormat(0, False, fmt):
        raise RuntimeError('ANNOTATION_TEXT_FORMAT_FAILED')


def prepare_sheet(session, contract):
    validate(contract)
    sheet = session.sheet()
    if not session.drawing.SetupSheet5(sheet.GetName(), 8, 13, *[float(v) for v in contract['scale']], True, '', .420, .297, '', True):
        raise RuntimeError('BLANK_REVIEW_SHEET_SETUP_FAILED')
    session.model.ForceRebuild3(False)


def add_note(session, text, position, *, height=.0035, bold=False):
    from bridge.sw_session import cast
    if not session.drawing.ActivateView(''):
        raise RuntimeError('SHEET_NOTE_CONTEXT_FAILED')
    session.model.ClearSelection2(True)
    note = cast(session.model.InsertNote(text), 'INote')
    if note is None:
        raise RuntimeError('REVIEW_NOTE_NOT_CREATED')
    annotation = cast(note.GetAnnotation(), 'IAnnotation')
    if not annotation.SetPosition2(*position, 0.):
        raise RuntimeError('REVIEW_NOTE_POSITION_FAILED')
    format_annotation(annotation, height, bold)
