"""Actual mates, native interference and local radial clearance for the P5 fixture."""
import json,math,shutil
from pathlib import Path
from bridge.sw_session import cast
from core import api_functions as api,artifacts
from .session import AssemblySession

def _faces(component):
    part=cast(component.GetModelDoc2(),'IPartDoc');result=[]
    for body in part.GetBodies2(0,False) or ():
        for raw in cast(body,'IBody2').GetFaces() or ():
            face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
            result.append((face,surface))
    return result

def _cylinder(component,radius):
    found=[]
    for face,surface in _faces(component):
        if not surface.IsCylinder():continue
        p=list(surface.CylinderParams)
        if abs(p[6]*1000-radius)<.001 and math.hypot(p[0],p[1])*1000<.001 and abs(abs(p[5])-1)<1e-8:found.append(face)
    if len(found)!=1:raise RuntimeError('Assembly cylinder identity ambiguous')
    return found[0]

def _bottom(component):
    found=[]
    for face,surface in _faces(component):
        if not surface.IsPlane():continue
        box=list(face.GetBox())
        if abs(box[2])<1e-8 and abs(box[5])<1e-8:found.append(face)
    if len(found)!=1:raise RuntimeError('Assembly bottom-plane identity ambiguous')
    return found[0]

def mate_fixture(session, housing, shaft, bore_radius, shaft_radius):
    if not session.fix_component(housing):
        raise RuntimeError('Housing fix failed')
    session.clear_selection()
    if not shaft.Select4(False, None, False):
        raise RuntimeError('Cannot float shaft')
    session.assembly.UnfixComponent()
    session.clear_selection()

    def corresponding(component, face):
        entity = cast(component.GetCorresponding(face), 'IEntity')
        if entity is None:
            raise RuntimeError('Missing component-context entity')
        return entity

    session.add_mate('concentric', corresponding(housing, _cylinder(housing, bore_radius)),
                     corresponding(shaft, _cylinder(shaft, shaft_radius)))
    session.add_mate('coincident', corresponding(housing, _bottom(housing)), corresponding(shaft, _bottom(shaft)))

def interference(assembly):
    manager=cast(assembly.InterferenceDetectionManager,'IInterferenceDetectionMgr')
    try:
        manager.TreatCoincidenceAsInterference=False;manager.IgnoreHiddenBodies=False;manager.IncludeMultibodyPartInterferences=True
        records=[]
        for raw in manager.GetInterferences() or ():
            item=cast(raw,'IInterference');records.append({'volume_mm3':float(item.Volume)*1e9,'possible_only':bool(item.IsPossibleInterference)})
        if manager.GetInterferenceCount()!=len(records):raise RuntimeError('Incomplete interference records')
        return {'count':len(records),'interferences':records,'volume_mm3':sum(r['volume_mm3'] for r in records)}
    finally:manager.Done()

def _point(app,point,transform):
    import pythoncom
    from win32com.client import VARIANT
    utility=cast(app.GetMathUtility(),'IMathUtility');p=cast(utility.CreatePoint(VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,point)),'IMathPoint')
    return list(cast(p.MultiplyTransform(transform),'IMathPoint').ArrayData)

def evaluate_alignment(housing_origin,shaft_origin,housing_tip,shaft_tip):
    def unit(a,b):
        delta=[y-x for x,y in zip(a,b)];length=math.sqrt(sum(v*v for v in delta))
        if length<1e-12 or not math.isfinite(length):raise ValueError('Invalid assembly axis')
        return [v/length for v in delta]
    displacement=math.dist(housing_origin,shaft_origin)*1000
    axis_error=math.dist(unit(housing_origin,housing_tip),unit(shaft_origin,shaft_tip))
    return {'ok':displacement<.001 and axis_error<1e-8,'origin_displacement_mm':displacement,'axis_vector_error':axis_error,
            'scope':'轴向与径向平移锁定；保留绕轴旋转自由度，不称完全固定'}

def clearance(app,housing,shaft,values):
    surface=_cylinder(housing,values['bore_d']/2)
    shaft_face=_cylinder(shaft,values['shaft_d']/2);shaft_surface=cast(shaft_face.GetSurface(),'ISurface');r=float(shaft_surface.CylinderParams[6])
    h_transform=cast(housing.Transform2,'IMathTransform');s_transform=cast(shaft.Transform2,'IMathTransform');inverse=cast(h_transform.Inverse(),'IMathTransform')
    distances=[]
    for z in (.25,.5,.75):
        for angle in range(0,360,45):
            p=[r*math.cos(math.radians(angle)),r*math.sin(math.radians(angle)),values['total_h']/1000*z]
            world=_point(app,p,s_transform);local=_point(app,world,inverse);q=surface.GetClosestPointOn(*local)
            if q is None:raise RuntimeError('Clearance closest-point unavailable')
            distances.append(math.dist(local,q[:3])*1000)
    expected=(values['bore_d']-values['shaft_d'])/2
    return {'ok':all(abs(d-expected)<.001 for d in distances),'expected_radial_mm':expected,'measured_mm':distances,
            'scope':'轴孔重叠长度内部3截面×8周向点；显式组件坐标变换，不代表任意装配全局最小间隙'}

def _snapshot(s,values,shaft_radius):
    components=[cast(c,'IComponent2') for c in s.assembly.GetComponents(True) or ()]
    if len(components)!=2:raise RuntimeError('Expected two physical components')
    housing=next(c for c in components if 'housing' in str(c.GetPathName()).lower());shaft=next(c for c in components if c is not housing)
    bodies=[cast(c.GetModelDoc2(),'IPartDoc').GetBodies2(0,False) for c in components]
    if any(len(b)!=1 for b in bodies):raise RuntimeError('Fixture component solid missing')
    result={'component_count':2,'fixed_housing':bool(housing.IsFixed()),'shaft_constraint_status':shaft.GetConstrainedStatus(),
            'transforms':{str(c.Name2):list(cast(c.Transform2,'IMathTransform').ArrayData) for c in components},'interference':interference(s.assembly)}
    transforms=[cast(c.Transform2,'IMathTransform') for c in (housing,shaft)]
    origins=[_point(s.app,[0,0,0],t) for t in transforms];tips=[_point(s.app,[0,0,.001],t) for t in transforms]
    result['alignment']=evaluate_alignment(*origins,*tips)
    # Native mate feature readback after solve/save, not just API call counts.
    mates=[];feat=cast(s.model.FirstFeature(),'IFeature')
    while feat is not None:
        if feat.GetTypeName2()=='MateGroup':
            child=cast(feat.GetFirstSubFeature(),'IFeature')
            while child is not None:
                specific=child.GetSpecificFeature2()
                if specific is not None:
                    mate=cast(specific,'IMate2')
                    try:mates.append({'name':str(child.Name),'type':int(mate.Type),'entities':int(mate.GetMateEntityCount())})
                    except Exception:pass
                child=cast(child.GetNextSubFeature(),'IFeature')
        feat=cast(feat.GetNextFeature(),'IFeature')
    result['mates']=mates
    if len(mates)!=2 or sorted(m['type'] for m in mates)!=[0,1] or any(m['entities']!=2 for m in mates):raise RuntimeError('Native mate feature readback mismatch')
    if shaft_radius<values['bore_d']/2:result['clearance']=clearance(s.app,housing,shaft,values)
    return result

def verify_fixture(housing_report,shaft_report,bad_report,trace,directory):
    values=trace['values'];directory=Path(directory);directory.mkdir(exist_ok=False);results={}
    if not all(r.get('accepted') for r in (housing_report,shaft_report,bad_report)):raise ValueError('Only explicit accepted fixture inputs')
    originals={Path(r['saved']):artifacts.sha256_file(r['saved']) for r in (housing_report,shaft_report,bad_report)}
    for label,shaft_source,diameter in [('clearance',shaft_report,values['shaft_d']),('interference_control',bad_report,values['bore_d']+.4)]:
        out=directory/label;out.mkdir();housing_file=out/'housing.sldprt';shaft_file=out/'shaft.sldprt';shutil.copy2(housing_report['saved'],housing_file);shutil.copy2(shaft_source['saved'],shaft_file)
        s=AssemblySession(visible=True)
        try:
            s.new_assembly();housing=cast(s.add_component(str(housing_file)),'IComponent2');shaft=cast(s.add_component(str(shaft_file),[0,0,3]),'IComponent2')
            mate_fixture(s,housing,shaft,values['bore_d']/2,diameter/2)
            api.rebuild(s.model);before=_snapshot(s,values,diameter/2)
            path=out/'fixture.sldasm'
            if not s.save(path)[0]:raise RuntimeError('Assembly save failed')
            s.model.ShowNamedView2('*Isometric',7);s.model.ViewZoomtofit2();s.model.SaveAs4(str(out/'assembly.png'),0,1,0,0)
        finally:s.close()
        s=AssemblySession(visible=True)
        try:
            raw=s.app.OpenDoc6(str(path),2,1,'',0,0);s.model=cast(raw,'IModelDoc2');s.assembly=cast(raw,'IAssemblyDoc');s._owned.append(s.model)
            api.rebuild(s.model);after=_snapshot(s,values,diameter/2)
        finally:s.close()
        if not before['fixed_housing'] or not after['fixed_housing'] or not before['alignment']['ok'] or not after['alignment']['ok']:raise RuntimeError('Saved housing fix or mate alignment changed')
        if label=='clearance':
            okay=before['interference']['count']==after['interference']['count']==0 and before['clearance']['ok'] and after['clearance']['ok']
        else:
            expected=math.pi/4*(diameter**2-values['bore_d']**2)*values['total_h']
            okay=all(r['interference']['count']>0 and abs(r['interference']['volume_mm3']-expected)/expected<1e-5 for r in (before,after))
        results[label]={'ok':okay,'saved':str(path),'before':before,'reopened':after}
        print('P5装配:',label,okay,flush=True)
        if not okay:raise RuntimeError('Assembly positive/negative control failed')
    if any(artifacts.sha256_file(p)!=h for p,h in originals.items()):raise RuntimeError('Input component changed')
    result={'ok':all(r['ok'] for r in results.values()),'scope':'明确尺寸的回归装配能力验证，非泵体/阀体整机装配验收','cases':results}
    (directory/'assembly_evidence.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return result

def verify_relocation(evidence,values):
    """Explicitly rebind a copied assembly and both copied components, then reopen."""
    for label,record in evidence['cases'].items():
        source=Path(record['saved']);out=source.parent/'relocated';out.mkdir(exist_ok=False)
        originals=[source,source.parent/'housing.sldprt',source.parent/'shaft.sldprt'];digests={p:artifacts.sha256_file(p) for p in originals}
        for p in originals:shutil.copy2(p,out/p.name)
        s=AssemblySession(visible=True)
        try:
            for p in originals[1:]:
                if not s.app.ReplaceReferencedDocument(str(out/source.name),str(p),str(out/p.name)):raise RuntimeError('Assembly component rebind failed')
            raw=s.app.OpenDoc6(str(out/source.name),2,1,'',0,0);s.model=cast(raw,'IModelDoc2');s.assembly=cast(raw,'IAssemblyDoc');s._owned.append(s.model);api.rebuild(s.model)
            references=[Path(cast(c,'IComponent2').GetPathName()).resolve() for c in s.assembly.GetComponents(True) or ()]
            if set(references)!={out/'housing.sldprt',out/'shaft.sldprt'}:raise RuntimeError('Relocated assembly still references old files')
            radius=(values['shaft_d'] if label=='clearance' else values['bore_d']+.4)/2
            observed=_snapshot(s,values,radius)
            if not observed['alignment']['ok'] or observed['interference']['count']!=record['reopened']['interference']['count']:raise RuntimeError('Relocated mate/interference mismatch')
            if label=='clearance' and not observed['clearance']['ok']:raise RuntimeError('Relocated clearance changed')
            record['relocation']={'ok':True,'method':'Explicit ReplaceReferencedDocument for both copied components; no automatic path-resolution claim','saved':str(out/source.name),'references':[str(p) for p in references],'observed':observed}
        finally:s.close()
        if any(artifacts.sha256_file(p)!=h for p,h in digests.items()):raise RuntimeError('Original assembly pair changed during relocation')
        print('P5装配迁移:',label,True,flush=True)
    path=Path(evidence['cases']['clearance']['saved']).parent.parent/'assembly_evidence.json'
    path.write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return evidence
