"""Explicit line/circle/vertex drawing plans using existing associative CAD operations."""
import math
from pathlib import Path
from .parameter_drawing import geometry,line_at,circle_at,add_dimension

METHODS={'AddHorizontalDimension2','AddVerticalDimension2','AddDiameterDimension2','AddRadialDimension2'}


def validate(plan):
    if plan.get('presentation_contract'):
        from . import presentation
        presentation.validate(plan['presentation_contract'])
        for note in plan.get('sheet_notes',[]):
            if (not isinstance(note.get('text'),str) or not note['text']
                    or not finite_position(note.get('position_m'))):
                raise ValueError('INVALID_REVIEW_SHEET_NOTE')
    if plan.get('version')!=1 or plan.get('unit')!='mm' or plan.get('paper')!='A3':
        raise ValueError('EXPLICIT_A3_MM_DRAWING_PLAN_REQUIRED')
    if set(plan['view_positions_m'])!={'front','top','side'} or not plan.get('dimensions'):
        raise ValueError('THREE_VIEWS_AND_REQUIRED_DIMENSIONS_REQUIRED')
    extras=plan.get('extra_views',[])
    if (not isinstance(extras,list) or len(extras)>1 or any(e.get('role')!='back' or e.get('orientation')!='*Back' or
            not finite_position(e.get('position_m')) for e in extras)):
        raise ValueError('EXPLICIT_OPTIONAL_BACK_VIEW_REQUIRED')
    if plan.get('presentation_contract') and plan['presentation_contract'].get('extra_view_roles',[])!=[e['role'] for e in extras]:
        raise ValueError('VIEW_PRESENTATION_SCOPE_MISMATCH')
    roles=set(plan['view_positions_m'])|{e['role'] for e in extras}
    labels=[]
    for d in plan['dimensions']:
        labels.append(d['label'])
        if (not d['label'] or not d.get('source') or d['view'] not in roles
                or d['method'] not in METHODS or type(d['value_mm']) not in (int,float)
                or not math.isfinite(d['value_mm']) or d['value_mm']<=0 or not d['entities']):
            raise ValueError('INVALID_ASSOCIATIVE_DIMENSION_SPEC')
        for entity in d['entities']:
            if set(entity) not in ({'vertex'},{'line'},{'circle'}):raise ValueError('EXPLICIT_ENTITY_KIND_REQUIRED')
            values=entity.get('vertex',entity.get('circle',sum(entity.get('line',[]),[])))
            expected=3 if 'vertex' in entity else 4 if 'circle' in entity else 6
            if len(values)!=expected or any(type(v) not in (int,float) or not math.isfinite(v) for v in values):
                raise ValueError('FINITE_MODEL_ENTITY_COORDINATES_REQUIRED')
    if len(labels)!=len(set(labels)):raise ValueError('UNIQUE_DIMENSION_LABELS_REQUIRED')
    for p in [*plan['view_positions_m'].values(),*[d['position_m'] for d in plan['dimensions']]]:
        if len(p)!=2 or not 0<p[0]<.42 or not 0<p[1]<.297:raise ValueError('DRAWING_POINT_OUTSIDE_A3')
    return plan


def finite_position(position):
    return (isinstance(position,list) and len(position)==2
            and all(type(v) in (int,float) and math.isfinite(v) for v in position)
            and 0<position[0]<.42 and 0<position[1]<.297)


def back_view_name(names):
    matches=[n for n in names if n in ('*Back','*后视')]
    if len(matches)!=1:raise ValueError('UNIQUE_LOCALIZED_BACK_VIEW_REQUIRED')
    return matches[0]


def entity_at(records,selector):
    from bridge.sw_session import cast
    if 'line' in selector:return line_at(records,*selector['line'])
    if 'circle' in selector:return circle_at(records,*selector['circle'])
    point=selector['vertex']
    for row in records:
        for i,p in enumerate(row.get('ends',[])):
            if math.dist(point,p)<.001:
                return cast(row['edge'].GetStartVertex() if i==0 else row['edge'].GetEndVertex(),'IVertex')
    raise ValueError('REQUIRED_MODEL_VERTEX_NOT_FOUND: '+str(point))


def create(session,plan):
    validate(plan)
    import pythoncom
    from win32com.client import VARIANT
    records=geometry(session.part)
    entities=[[entity_at(records,e) for e in d['entities']] for d in plan['dimensions']]
    if not session.create_1st_angle_views(session.part.GetPathName()):raise RuntimeError('DRAWING_VIEWS_FAILED')
    views=session.solid_views()
    front=next(v for v in views if '前' in str(v.GetOrientationName()) or 'ront' in str(v.GetOrientationName()))
    others=[v for v in views if v.GetName2()!=front.GetName2()]
    if len(others)!=2:raise RuntimeError('THREE_MODEL_VIEWS_REQUIRED')
    top=min(others,key=lambda v:v.Position[1]);side=next(v for v in others if v.GetName2()!=top.GetName2())
    by_role=dict(front=front,top=top,side=side)
    for role,view in by_role.items():view.Position=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,plan['view_positions_m'][role])
    for entry in plan.get('extra_views',[]):
        from bridge.sw_session import cast
        orientation=back_view_name(session.part.GetModelViewNames() or [])
        view=cast(session.drawing.CreateDrawViewFromModelView3(session.part.GetPathName(),orientation,*entry['position_m'],0.),'IView')
        if view is None:raise RuntimeError('DECLARED_BACK_VIEW_CREATION_FAILED')
        view.UseSheetScale=True;by_role[entry['role']]=view
    session.model.ForceRebuild3(False)
    rows=[]
    for d,selected in zip(plan['dimensions'],entities):
        display,row=add_dimension(session,by_role[d['view']],selected,d['method'],d['position_m'],d['value_mm'],d['label'])
        if plan.get('presentation_contract'):
            from bridge.sw_session import cast
            from . import presentation
            presentation.format_annotation(cast(display.GetAnnotation(),'IAnnotation'))
        rows.append(row)
    return rows


def evaluate(plan,created,observation,model):
    validate(plan);issues=[]
    names=[r['name'] for r in observation['dimensions']]
    if len(set(names))!=len(names):issues.append('DUPLICATE_DIMENSION_IDENTITY')
    expected={r['label']:r for r in plan['dimensions']}
    if {r['label'] for r in created}!=set(expected):issues.append('DIMENSION_PLAN_NOT_COMPLETED')
    by_name={r['name']:r for r in observation['dimensions']}
    if len(observation['views'])!=3+len(plan.get('extra_views',[])) or any(Path(v['model']).resolve()!=Path(model).resolve() for v in observation['views']):
        issues.append('MODEL_VIEW_REFERENCE_MISMATCH')
    for row in created:
        got=by_name.get(row['name']);spec=expected[row['label']]
        if (got is None or type(got.get('value_mm')) not in (int,float) or not math.isfinite(got['value_mm'])
                or abs(got['value_mm']-spec['value_mm'])>.01 or got['dangling'] is not False
                or got.get('view')!=row['name'].rsplit('@',1)[-1]
                or got['attached_entities']<len(spec['entities'])):issues.append('ASSOCIATIVE_DIMENSION_MISMATCH')
    return dict(ok=not issues,issues=sorted(set(issues)),declared_dimensions=len(expected),
                engineering_accepted=False,manufacturing_accepted=False)
