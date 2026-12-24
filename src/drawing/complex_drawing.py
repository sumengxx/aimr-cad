"""Associative drawings of the fully specified P5 stepped flange fixture only."""
import json,math,shutil
from pathlib import Path
from bridge.sw_session import cast
from core import artifacts
from .session import DrawingSession
from .template import template_for
from .titleblock import build_fields,fill_title_block
from .parameter_drawing import geometry,circle_at,add_dimension,enumerate_dimensions,value_mm,verify_relocation

def draw(report,trace,directory):
    import pythoncom
    from win32com.client import VARIANT
    if not report.get('accepted') or trace.get('template_id')!='stepped_flange_fixture_v1':raise ValueError('Explicit accepted P5 fixture required')
    directory=Path(directory);directory.mkdir(exist_ok=False);v=trace['values']
    source=Path(report['saved']);source_hash=artifacts.sha256_file(source);native=directory/'drawing_model.sldprt';shutil.copy2(source,native);native_hash=artifacts.sha256_file(native)
    s=DrawingSession(visible=True);dimensions=[];displays={}
    try:
        s.new_drawing(template_for('A3')[0]);s.open_part(native);s.activate_drawing()
        if not s.create_1st_angle_views(native):raise RuntimeError('Orthographic views not created')
        views=s.solid_views();front=next((view for view in views if 'ront' in str(view.GetOrientationName()) or '前' in str(view.GetOrientationName())),views[0])
        others=[view for view in views if view.GetName2()!=front.GetName2()];below=min(others,key=lambda view:view.Position[1]);side=next(view for view in others if view.GetName2()!=below.GetName2())
        side_y=.222
        for view,position in [(front,[.10,.21]),(below,[.10,.10]),(side,[.26,side_y])]:view.Position=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,position)
        s.model.ForceRebuild3(False);records=geometry(s.part);r=v['fillet_r'];total=v['total_h'];t=v['base_t'];shoulder=v['shoulder_z'];p=v['bolt_pcd']/2
        circle=lambda x,y,z,rad:circle_at(records,x,y,z,rad)
        outer=circle(0,0,t,v['outer_d']/2);neck=circle(0,0,shoulder,v['neck_d']/2)
        tip=circle(0,0,total-r,v['tip_d']/2);bore=circle(0,0,total,v['bore_d']/2)
        bottom=circle(0,0,0,v['outer_d']/2-r);top=circle(0,0,total,v['tip_d']/2-r)
        neck_bottom=circle(0,0,t,v['neck_d']/2);tip_bottom=circle(0,0,shoulder,v['tip_d']/2)
        bolt_left=circle(-p,0,t,v['bolt_d']/2);bolt_right=circle(p,0,t,v['bolt_d']/2)
        specs=[('outer_d',front,[outer],'AddDiameterDimension2',(.10-v['outer_d']/2000-.018,.225),v['outer_d']),
               ('neck_d',front,[neck],'AddDiameterDimension2',(.12,.252),v['neck_d']),
               ('tip_d',front,[tip],'AddDiameterDimension2',(.153,.233),v['tip_d']),
               ('bore_d',front,[bore],'AddDiameterDimension2',(.148,.195),v['bore_d']),
               ('bolt_d',front,[bolt_right],'AddDiameterDimension2',(.15,.17),v['bolt_d']),
               ('bolt_pcd',front,[bolt_left,bolt_right],'AddHorizontalDimension2',(.10,.21-v['outer_d']/2000-.012),v['bolt_pcd']),
               ('total_h',side,[bottom,top],'AddHorizontalDimension2',(.26,side_y+v['outer_d']/2000+.018),total),
               ('base_t',side,[bottom,outer],'AddHorizontalDimension2',(.26+total/2000-.005,side_y-v['outer_d']/2000-.012),t),
               ('neck_h',side,[neck_bottom,neck],'AddHorizontalDimension2',(.26,side_y-v['outer_d']/2000-.021),v['neck_h']),
               ('tip_h',side,[tip_bottom,top],'AddHorizontalDimension2',(.26-total/2000+.004,side_y-v['outer_d']/2000-.030),v['tip_h'])]
        for label,view,edges,method,position,expected in specs:
            display,row=add_dimension(s,view,edges,method,position,expected,label);dimensions.append(row);displays[label]=display
        # A true CAD section through the axis, not a drawn projection.
        s.model.ClearSelection2(True);s.drawing.ActivateView(front.GetName2());sketch=cast(s.model.SketchManager,'ISketchManager')
        extent=v['outer_d']/2000+.01;line=cast(sketch.CreateLine(0,-extent,0,0,extent,0),'ISketchSegment')
        s.model.ClearSelection2(True)
        if line is None or not line.Select4(False,None):raise RuntimeError('Axis section sketch not selected')
        section_view=cast(s.drawing.CreateSectionViewAt5(.26,.10,0.,'A',0,pythoncom.Empty,0.),'IView')
        if section_view is None:raise RuntimeError('Native section not created')
        section_view.RemoveAlignment();section_view.Position=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,[.26,.10])
        section=cast(section_view.GetSection(),'IDrSection');section.SetAutoHatch(True)
        section_record={'name':section_view.GetName2(),'parent':cast(section_view.GetBaseView(),'IView').GetName2(),'label':section.GetLabel(),'type':section_view.Type}
        part=cast(s.part,'IModelDoc2');feature=cast(cast(part,'IPartDoc').FeatureByName('TIP'),'IFeature')
        data=cast(feature.GetDefinition(),'IExtrudeFeatureData2');depth=float(data.GetDepth(True));changed=False
        try:
            data.SetDepth(True,depth+.002)
            if not feature.ModifyDefinition(data,part,None):raise RuntimeError('Association control edit rejected')
            changed=True;part.ForceRebuild3(False);s.activate_drawing();s.model.ForceRebuild3(False);after=value_mm(displays['total_h'])
            if abs(after-(total+2))>.01:raise RuntimeError('Total-height dimension failed association control')
        finally:
            if changed:
                data=cast(feature.GetDefinition(),'IExtrudeFeatureData2');data.SetDepth(True,depth)
                if not feature.ModifyDefinition(data,part,None):raise RuntimeError('Cannot restore association control')
                part.ForceRebuild3(False);s.activate_drawing();s.model.ForceRebuild3(False)
        restored=value_mm(displays['total_h'])
        if abs(restored-total)>.01:raise RuntimeError('Restored dimension differs')
        s.drawing.ActivateView('');s.model.ClearSelection2(True)
        fill_title_block(s,build_fields({'part_name':report['name'],'drawing_no':'P5-FIXTURE','date':'2026-10-23','version':'1','designer':'Regression fixture'},'1:1'))
        s.add_text('P5 REGRESSION FIXTURE ONLY | mm | 4 EQ-SPACED BOLT HOLES',.025,.278,.003)
        s.add_text(f"2x M6 COSMETIC THREAD DEPTH {v['thread_depth']:g}; DRILL 5 DEPTH {v['drill_depth']:g} | 2x R2",.025,.065,.003)
        drw=directory/'engineering.slddrw';pdf=directory/'engineering.pdf'
        if not s.save(drw)[0] or not s.export_pdf(pdf)[0]:raise RuntimeError('Native drawing/PDF export failed')
        result={'status':'passed','scope':'尺寸明确的P5回归试件，不是客户零件正式图','saved':str(drw),'pdf':str(pdf),'model':str(native),'dimensions':dimensions,'section':section_record,
                'association_control':{'before_mm':total,'changed_mm':after,'restored_mm':restored,'ok':True},'source_build_id':report['build_id'],'model_sha256':native_hash}
    finally:s.close()
    s=DrawingSession(visible=True)
    try:
        raw=s.app.OpenDoc6(str(drw),3,1,'',0,0);s.model=cast(raw,'IModelDoc2');s.drawing=cast(raw,'IDrawingDoc');s._owned.append(s.model)
        observed=[];references=[];sections=[]
        for view in s.views():
            if view.Type==1:continue
            references.append(str(Path(view.GetReferencedModelName()).resolve()));observed.extend(enumerate_dimensions(view))
            if view.GetSection() is not None:sections.append(view.GetName2())
        values={row['name']:row['value_mm'] for row in observed}
        if not references or any(Path(p)!=native.resolve() for p in references) or section_record['name'] not in sections:raise RuntimeError('Saved drawing reference/section mismatch')
        if any(abs(values.get(row['name'],-999)-row['expected_mm'])>.01 for row in dimensions):raise RuntimeError('Saved dimensions mismatch')
        result['reopen']={'ok':True,'dimensions':observed,'references':references,'sections':sections}
    finally:s.close()
    if artifacts.sha256_file(source)!=source_hash or artifacts.sha256_file(native)!=native_hash:raise RuntimeError('Source/native copy changed on disk')
    result['relocation']=verify_relocation(result,directory/'relocated')
    (directory/'drawing_evidence.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return result
