"""Declared drawing coverage across families; not a manufacturing release."""
import math
from pathlib import Path


def validate(contract):
    required={'version','id','family','unit','dimensions','section','unverified_items'}
    if not isinstance(contract,dict) or set(contract)!=required or contract['version']!=1 or contract['unit']!='mm':
        raise ValueError('EXPLICIT_MM_DRAWING_COVERAGE_CONTRACT_REQUIRED')
    dims=contract['dimensions']
    if not isinstance(dims,list) or not dims:raise ValueError('REQUIRED_DRAWING_DIMENSIONS_EMPTY')
    names=set();labels=set()
    for row in dims:
        if (set(row)!={'label','name','value_mm','min_attached'} or not isinstance(row['name'],str)
                or not row['name'] or not isinstance(row['label'],str) or not row['label']
                or row['name'] in names or row['label'] in labels
                or type(row['value_mm']) not in (int,float) or not math.isfinite(row['value_mm'])
                or row['value_mm']<=0 or type(row['min_attached']) is not int or row['min_attached']<1):
            raise ValueError('INVALID_OR_DUPLICATE_DRAWING_REQUIREMENT')
        names.add(row['name']);labels.add(row['label'])
    if (not isinstance(contract['section'],dict) or set(contract['section'])!={'name','parent'}
            or any(not isinstance(v,str) or not v for v in contract['section'].values())
            or not isinstance(contract['unverified_items'],list)):
        raise ValueError('EXPLICIT_SECTION_AND_SCOPE_REQUIRED')
    return contract


def evaluate(contract,observation,model,*,overrides=None):
    """Match explicit dimension identities, values, views and native attachment state."""
    validate(contract);overrides=overrides or {}
    if set(overrides)-{r['label'] for r in contract['dimensions']}:raise ValueError('UNKNOWN_DRAWING_OVERRIDE')
    issues=[];views=observation['views'];dims=observation['dimensions'];expected_model=Path(model).resolve()
    if len({row['name'] for row in views})!=len(views):issues.append('DUPLICATE_VIEW_IDENTITY')
    if sum(not row['is_section'] for row in views)!=3:issues.append('MODEL_VIEW_COUNT')
    if any(not row['model'] or Path(row['model']).resolve()!=expected_model for row in views):
        issues.append('MODEL_REFERENCE_MISMATCH')
    section=contract['section']
    if not any(row['name']==section['name'] and row['is_section'] and row['parent']==section['parent'] for row in views):
        issues.append('SECTION_OR_PARENT_MISSING')
    names=[row['name'] for row in dims]
    if len(set(names))!=len(names):issues.append('DUPLICATE_DIMENSION_IDENTITY')
    by_name={row['name']:row for row in dims};view_names={row['name'] for row in views};checks=[]
    for requirement in contract['dimensions']:
        row=by_name.get(requirement['name']);errors=[]
        expected=overrides.get(requirement['label'],requirement['value_mm'])
        if type(expected) not in (int,float) or not math.isfinite(expected):raise ValueError('FINITE_EXPECTED_DIMENSION_REQUIRED')
        if row is None:errors.append('DIMENSION_MISSING')
        else:
            value=row.get('value_mm')
            if type(value) not in (int,float) or not math.isfinite(value) or abs(value-expected)>.01:
                errors.append('DIMENSION_VALUE_MISMATCH')
            if row.get('view') not in view_names:errors.append('DIMENSION_VIEW_MISSING')
            elif row['view']!=requirement['name'].rsplit('@',1)[-1]:errors.append('DIMENSION_VIEW_MISMATCH')
            if row.get('dangling') is not False:errors.append('DIMENSION_DANGLING_OR_UNVERIFIED')
            if type(row.get('attached_entities')) is not int or row['attached_entities']<requirement['min_attached']:
                errors.append('DIMENSION_ATTACHMENT_MISSING')
        checks.append(dict(label=requirement['label'],name=requirement['name'],expected_mm=expected,issues=errors))
    return dict(ok=not issues and all(not row['issues'] for row in checks),issues=issues,checks=checks,
        scope='Declared linear/diameter dimensions, three nonsection model views and one section; projection convention/layout/complete-part coverage not verified',
        unverified_items=list(contract['unverified_items']),engineering_accepted=False,manufacturing_accepted=False)


def observe(session):
    """Native reads only; caller owns the shared lock and frozen session."""
    from bridge.sw_session import cast
    from .parameter_drawing import read_dimension
    views=[];dimensions=[]
    for view in session.views():
        if view.Type==1:continue
        name=str(view.GetName2());section=view.GetSection();parent=None
        if section is not None:
            base=cast(view.GetBaseView(),'IView');parent=str(base.GetName2()) if base is not None else None
        views.append(dict(name=name,is_section=section is not None,parent=parent,
                          model=str(view.GetReferencedModelName()),orientation=str(view.GetOrientationName())))
        display=cast(view.GetFirstDisplayDimension5(),'IDisplayDimension');seen=set()
        while display is not None:
            row=read_dimension(display)
            if row['name'] in seen:raise RuntimeError('DIMENSION_TRAVERSAL_REPEATED')
            seen.add(row['name'])
            annotation=cast(display.GetAnnotation(),'IAnnotation')
            dangling=annotation.IsDangling()
            if type(dangling) is not bool:raise RuntimeError('NATIVE_DANGLING_STATE_UNVERIFIED')
            dimensions.append(dict(row,view=name,dangling=dangling))
            display=cast(display.GetNext5(),'IDisplayDimension')
    return dict(views=views,dimensions=dimensions)
