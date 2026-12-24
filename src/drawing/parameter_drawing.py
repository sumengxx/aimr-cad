"""Strict associative drawing path for the fully specified P4 mounting-plate family."""
import json,math,shutil
from pathlib import Path
from bridge.sw_session import cast
from core import artifacts
from .session import DrawingSession
from .template import template_for
from .titleblock import build_fields,fill_title_block
DRAWING_REVISION=2

def value_mm(display):
    dimension=cast(display.GetDimension2(0),'IDimension')
    value=dimension.SystemValue
    while isinstance(value,(tuple,list)):value=value[0]
    return float(value)*1000

def read_dimension(display):
    annotation=cast(display.GetAnnotation(),'IAnnotation')
    count=int(annotation.GetAttachedEntityCount3())
    if count<1:raise RuntimeError('Dimension has no attached geometry')
    full_name=str(cast(display.GetDimension2(0),'IDimension').FullName)
    return {'name':'@'.join(full_name.split('@')[:2]),'full_name':full_name,'value_mm':value_mm(display),
            'attached_entities':count}

def enumerate_dimensions(view):
    result=[];display=cast(view.GetFirstDisplayDimension5(),'IDisplayDimension');seen=set()
    while display is not None:
        row=read_dimension(display)
        if row['name'] in seen:raise RuntimeError('Dimension traversal repeated')
        seen.add(row['name']);result.append(row);display=cast(display.GetNext5(),'IDisplayDimension')
    return result

def geometry(part):
    result=[]
    for raw in cast(cast(part,'IPartDoc').GetBodies2(0,False)[0],'IBody2').GetEdges() or ():
        edge=cast(raw,'IEdge');curve=cast(edge.GetCurve(),'ICurve')
        if curve.IsCircle():
            p=list(curve.CircleParams);result.append({'edge':edge,'circle':[v*1000 for v in p[:3]],'radius':p[6]*1000})
        elif curve.IsLine():
            a=cast(edge.GetStartVertex(),'IVertex');b=cast(edge.GetEndVertex(),'IVertex')
            if a is not None and b is not None:result.append({'edge':edge,'ends':[[v*1000 for v in vertex.GetPoint()] for vertex in (a,b)]})
    return result

def line_at(records,a,b):
    for row in records:
        if 'ends' in row and min(math.dist(row['ends'][0],a)+math.dist(row['ends'][1],b),
                               math.dist(row['ends'][1],a)+math.dist(row['ends'][0],b))<.001:return row['edge']
    raise RuntimeError('Required model edge not found')

def circle_at(records,x,y,z,r):
    return next(row['edge'] for row in records if 'circle' in row and math.dist(row['circle'],[x,y,z])<.001 and abs(row['radius']-r)<.001)

def add_dimension(session,view,edges,method,position,expected,label):
    session.activate_drawing();session.model.ClearSelection2(True)
    for i,edge in enumerate(edges):
        if not view.SelectEntity(cast(edge,'IEntity'),i>0):raise RuntimeError('Cannot select referenced geometry: '+label)
    display=cast(getattr(session.model,method)(*position,0.),'IDisplayDimension')
    if display is None:raise RuntimeError('No associative dimension created: '+label)
    row=read_dimension(display)
    if abs(row['value_mm']-expected)>.01:raise RuntimeError('Drawing dimension differs from independent input: '+str(row))
    print('关联尺寸:',label,row,flush=True)
    return display,{**row,'label':label,'expected_mm':expected}

def create_section(session,front,values,position):
    import pythoncom
    from win32com.client import VARIANT
    session.model.ClearSelection2(True)
    if not session.drawing.ActivateView(front.GetName2()):raise RuntimeError('Cannot activate section parent')
    sketch=cast(session.model.SketchManager,'ISketchManager')
    # Drawing sketch coordinates are local to the active model view (unscaled SI).
    x=(values['margin']-values['width']/2)/1000
    half=values['height']/2000+.01
    line=cast(sketch.CreateLine(x,-half,0,x,half,0),'ISketchSegment')
    if line is None:raise RuntimeError('Section cutting line not created')
    session.model.ClearSelection2(True)
    if not line.Select4(False,None):raise RuntimeError('Section cutting line not selected')
    view=cast(session.drawing.CreateSectionViewAt5(*position,0.,'A',0,pythoncom.Empty,0.),'IView')
    if view is None:raise RuntimeError('CAD section view not created')
    view.RemoveAlignment()
    view.Position=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,list(position))
    section=cast(view.GetSection(),'IDrSection')
    if section is None:raise RuntimeError('CAD section definition unavailable')
    section.SetAutoHatch(True)
    parent=cast(view.GetBaseView(),'IView')
    if parent is None or parent.GetName2()!=front.GetName2():raise RuntimeError('Section parent reference mismatch')
    return view,{'name':view.GetName2(),'type':view.Type,'label':section.GetLabel(),'parent':parent.GetName2(),
                 'cut_x_mm':values['margin'],'scope':'Native CAD section through the left pair of holes'}

def draw(report,trace,directory):
    import pythoncom
    from win32com.client import VARIANT
    if not report.get('accepted'):return {'status':'blocked_design_review','reason':'产品仍有待确认设计项，正式出图门禁保留'}
    if trace['template_id']!='mounting_plate_v1':raise ValueError('Unsupported associative drawing family')
    directory=Path(directory);directory.mkdir(exist_ok=False)
    source=Path(report['saved']);native=directory/'drawing_model.sldprt';shutil.copy2(source,native)
    original_hash=artifacts.sha256_file(source);native_hash=artifacts.sha256_file(native)
    session=DrawingSession(visible=True);values=trace['values'];result={};dimensions=[];displays={}
    try:
        template,*_=template_for('A3');session.new_drawing(template);session.open_part(native);session.activate_drawing()
        if not session.create_1st_angle_views(native):raise RuntimeError('First-angle view creation failed')
        views=session.solid_views()
        inventory=[{'name':v.GetName2(),'type':v.Type,'orientation':v.GetOrientationName(),'position':list(v.Position)} for v in views]
        print('工程图视图:',inventory,flush=True)
        front=next((v for v in views if 'ront' in str(v.GetOrientationName()) or '前' in str(v.GetOrientationName())),views[0])
        others=[v for v in views if v.GetName2()!=front.GetName2()]
        if len(others)!=2:raise RuntimeError('Expected three orthographic views')
        fp=list(front.Position)
        below=min(others,key=lambda v:v.Position[1]);side=next(v for v in others if v.GetName2()!=below.GetName2())
        front.Position=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,[.11,.21])
        below.Position=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,[.11,.11])
        side.Position=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,[.25,.21])
        session.model.ForceRebuild3(False)
        print('视图定位后:',[(v.GetName2(),list(v.Position),list(v.GetOutline())) for v in views],flush=True)
        records=geometry(session.part);w,h,t,m,d=[values[k] for k in ('width','height','thickness','margin','hole_diameter')]
        width=line_at(records,[0,0,0],[w,0,0]);height=line_at(records,[0,0,0],[0,h,0]);thick=line_at(records,[0,0,0],[0,0,t])
        left=circle_at(records,m,m,0,d/2);right=circle_at(records,w-m,m,0,d/2);upper=circle_at(records,m,h-m,0,d/2)
        upper_right=circle_at(records,w-m,h-m,0,d/2)
        x0=.11-w/2000;y0=.21-h/2000
        specs=[('width',front,[width],'AddHorizontalDimension2',(.11,y0-.018),w),
               ('height',front,[height],'AddVerticalDimension2',(x0-.021,.21),h),
               ('diameter',front,[upper_right],'AddDiameterDimension2',(.11+w/2000+.014,.21+h/2000-.005),d),
               ('spacing_x',front,[left,right],'AddHorizontalDimension2',(.11,y0-.009),w-2*m),
               ('spacing_y',front,[left,upper],'AddVerticalDimension2',(x0-.012,.21),h-2*m),
               ('margin_x',front,[height,left],'AddHorizontalDimension2',(x0+m/2000,.21+h/2000+.012),m),
               ('margin_y',front,[width,left],'AddVerticalDimension2',(x0-.030,y0+m/2000),m),
               ('thickness',side,[thick],'AddHorizontalDimension2',(.25,.21+h/2000+.014),t)]
        for label,view,edges,method,position,expected in specs:
            display,row=add_dimension(session,view,edges,method,position,expected,label);displays[label]=display;dimensions.append(row)
        section,section_record=create_section(session,front,values,(.25,.11))
        session.model.ForceRebuild3(False)
        print('剖视创建后:',[(v.GetName2(),list(v.Position),list(v.GetOutline())) for v in session.views() if v.Type!=1],flush=True)
        # Prove an actual dimension follows a changed model, then restore the fixture before save.
        part=cast(session.part,'IModelDoc2');feature=cast(cast(part,'IPartDoc').FeatureByName('BASE'),'IFeature')
        definition=cast(feature.GetDefinition(),'IExtrudeFeatureData2')
        old_depth=float(definition.GetDepth(True));changed=False
        try:
            definition.SetDepth(True,(t+2)/1000)
            if not feature.ModifyDefinition(definition,part,None):raise RuntimeError('Association control model edit failed')
            changed=True;part.ForceRebuild3(False);session.activate_drawing();session.model.ForceRebuild3(False)
            after=value_mm(displays['thickness'])
            if abs(after-(t+2))>.01:raise RuntimeError('Associative dimension did not follow model change')
        finally:
            if changed:
                definition=cast(feature.GetDefinition(),'IExtrudeFeatureData2');definition.SetDepth(True,old_depth)
                if not feature.ModifyDefinition(definition,part,None):raise RuntimeError('Cannot restore temporary association control')
                part.ForceRebuild3(False);session.activate_drawing();session.model.ForceRebuild3(False)
        restored=value_mm(displays['thickness'])
        print('关联变更恢复后:',[(v.GetName2(),list(v.Position),list(v.GetOutline())) for v in session.views() if v.Type!=1],flush=True)
        if abs(restored-t)>.01:raise RuntimeError('Restored drawing thickness differs')
        layout=[]
        for view in session.views():
            if view.Type==1:continue
            box=list(view.GetOutline())
            if not (.025<box[0]<box[2]<.410 and .060<box[1]<box[3]<.275):raise RuntimeError('Drawing view outside usable sheet')
            for prior in layout:
                other=prior['outline_m']
                if min(box[2],other[2])>max(box[0],other[0]) and min(box[3],other[3])>max(box[1],other[1]):raise RuntimeError('Drawing views overlap')
            layout.append({'name':view.GetName2(),'outline_m':box,'position_m':list(view.Position)})
        session.drawing.ActivateView('');session.model.ClearSelection2(True)
        fields=build_fields({'part_name':report['name'],'drawing_no':'P4-'+report['name'],'date':'2026-10-23','version':'1','designer':'工程回归'},'1:1')
        title=fill_title_block(session,fields)
        session.add_text('P4 ENGINEERING REGRESSION | mm | 4 THROUGH HOLES',.025,.275,.0035)
        drw=directory/'engineering.slddrw';pdf=directory/'engineering.pdf'
        if not session.save(drw)[0] or not session.export_pdf(pdf)[0]:raise RuntimeError('Drawing or PDF save failed')
        expected_dims={row['name']:row['expected_mm'] for row in dimensions}
        result={'status':'passed','drawing_revision':DRAWING_REVISION,'saved':str(drw),'pdf':str(pdf),'model':str(native),'model_sha256':native_hash,
                'dimensions':dimensions,'section':section_record,'title_block':title,'layout':layout,
                'association_control':{'before_mm':t,'changed_mm':after,'restored_mm':restored,'ok':True},
                'source_build_id':report['build_id'],'parameter_trace_sha256':artifacts.sha256_file(directory.parent/'parameter_trace.json')}
    finally:session.close()
    # Reopen from disk and verify saved dimensions, section and model references.
    check=DrawingSession(visible=True)
    try:
        raw=check.app.OpenDoc6(str(drw),3,1,'',0,0);check.model=cast(raw,'IModelDoc2');check.drawing=cast(raw,'IDrawingDoc')
        if check.model is None:raise RuntimeError('Saved drawing reopen failed')
        check._owned.append(check.model)
        observed=[];references=[];sections=[]
        for view in check.views():
            if view.Type==1:continue
            referenced=str(view.GetReferencedModelName())
            if referenced:references.append(str(Path(referenced).resolve()))
            observed.extend(enumerate_dimensions(view))
            if view.GetSection() is not None:sections.append(view.GetName2())
        actual={row['name']:row['value_mm'] for row in observed}
        if any(name not in actual or abs(actual[name]-expected)>.01 for name,expected in expected_dims.items()):raise RuntimeError('Saved associative dimension readback mismatch')
        if section_record['name'] not in sections or not references or any(Path(p)!=native.resolve() for p in references):raise RuntimeError('Saved section or model reference mismatch')
        result['reopen']={'ok':True,'dimensions':observed,'sections':sections,'references':references}
    finally:check.close()
    if artifacts.sha256_file(source)!=original_hash or artifacts.sha256_file(native)!=native_hash:raise RuntimeError('Source native changed during drawing')
    (directory/'drawing_evidence.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return result


def verify_relocation(evidence,directory):
    """Rebind a copied drawing to its copied model, then verify the saved references."""
    directory=Path(directory);directory.mkdir(exist_ok=False)
    source_drawing=Path(evidence['saved']);source_model=Path(evidence['model'])
    before={str(p):artifacts.sha256_file(p) for p in (source_drawing,source_model)}
    copied_model=directory/source_model.name;copied_drawing=directory/source_drawing.name
    shutil.copy2(source_model,copied_model);shutil.copy2(source_drawing,copied_drawing)
    s=DrawingSession(visible=True)
    try:
        if not s.app.ReplaceReferencedDocument(str(copied_drawing),str(source_model),str(copied_model)):
            raise RuntimeError('Cannot rebind relocated drawing model')
        raw=s.app.OpenDoc6(str(copied_drawing),3,1,'',0,0);s.model=cast(raw,'IModelDoc2');s.drawing=cast(raw,'IDrawingDoc')
        if s.model is None or Path(s.model.GetPathName()).resolve()!=copied_drawing.resolve():raise RuntimeError('Wrong relocated drawing')
        s._owned.append(s.model)
        expected={row['name']:row['expected_mm'] for row in evidence['dimensions']};observed={};references=[];sections=[]
        for view in s.views():
            if view.Type==1:continue
            reference=Path(view.GetReferencedModelName()).resolve();references.append(str(reference))
            if reference!=copied_model.resolve():raise RuntimeError('Relocated drawing still uses old model')
            observed.update({r['name']:r['value_mm'] for r in enumerate_dimensions(view)})
            if view.GetSection() is not None:sections.append(view.GetName2())
        if not references or evidence['section']['name'] not in sections:raise RuntimeError('Relocated section/reference unavailable')
        if any(name not in observed or abs(observed[name]-value)>.01 for name,value in expected.items()):raise RuntimeError('Relocated dimension mismatch')
        result={'ok':True,'method':'Explicit ReplaceReferencedDocument on a copied pair; no automatic path-resolution claim',
                'drawing':str(copied_drawing),'model':str(copied_model),'references':references,'dimensions_mm':observed,
                'source_drawing_sha256':before[str(source_drawing)],'source_model_sha256':before[str(source_model)],
                'files_sha256':{'drawing':artifacts.sha256_file(copied_drawing),'model':artifacts.sha256_file(copied_model)}}
    finally:s.close()
    if any(artifacts.sha256_file(p)!=digest for p,digest in before.items()):raise RuntimeError('Original drawing pair changed during relocation')
    (directory/'relocation_evidence.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return result
