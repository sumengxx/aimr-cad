"""Exact local quarter-cylinder cut candidate; inspect end caps, never auto-promote."""
import math,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from bridge.sw_session import SWSession,cast
from core import api_functions as api,fillet_checks,execution,workflow_runner as w,profile_geometry

def main():
    out=ROOT/'output/p5_constructive_r2'/uuid4().hex[:12];out.mkdir(parents=True)
    path=ROOT/'output/p5_pump_fresh/_diagnostics/20261023T083416_506124Z_39af69d0/build_report.json';report=w.read(path);source=Path(report['saved']);digest=w.sha(source)
    previous=w.read(ROOT/'output/p5_fillet_recovery/67041b52f4f6/evidence.json');groups=previous['groups'];rows=[]
    # right-plane coordinates are (-Z,Y). All inputs derive from the original
    # edge endpoints, its two outward planes and the specified radius 2.
    profile=profile_geometry.normalize_path({'type':'path','start':[0,0],'segments':[
        {'type':'line','to':[0,2]},{'type':'arc','center':[-2,2],'to':[-2,0],'clockwise':True},{'type':'line','to':[0,0]}]})
    with w.lock(ROOT/'output/.p6_cad.lock'):
        s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
        try:
            for reverse in (True,False):
                label='positive_x' if reverse else 'opposite_direction_control';target=out/(label+'.sldprt');shutil.copy2(source,target)
                m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2');s.app.ActivateDoc2(m.GetTitle(),False,0)
                row={'id':label,'reverse':reverse,'radius_mm':2,'source_status':report['delivery_status'],'scope':'Diagnostic candidate only; internal radius samples do not certify new end transitions'}
                try:
                    found=[e for e,kind,p in api.find_edges_at_z(m,0) if kind=='line' and math.dist(*p)<4 and all(abs(q[1])<1e-5 for q in p)]
                    if len(found)!=1:raise RuntimeError('Short-edge identity mismatch')
                    frozen=fillet_checks.capture(found,2);ends=frozen[0]['ends_mm'];low=min(p[0] for p in ends);high=max(p[0] for p in ends)
                    row['targets']=frozen;row['before']=execution.model_state(m)
                    api.sketch_profile_only(m,'right',profile);fm=cast(m.FeatureManager,'IFeatureManager')
                    raw=fm.FeatureCut3(True,False,reverse,0,0,(high-low)/1000,0.,False,False,False,False,0.,0.,False,False,False,False,False,False,False,False,True,False,3,low/1000,False)
                    feature=cast(raw,'IFeature');row['created']=feature is not None
                    if feature is None:raise RuntimeError('Constructive cut returned null')
                    api.rebuild(m);row['after']=execution.model_state(m);row['short_coverage']=fillet_checks.measure(m,frozen)
                    row['all_original_groups']=[{'id':g['id'],**fillet_checks.measure(m,g['targets'])} for g in groups]
                    faces=[]
                    for raw in feature.GetFaces() or ():
                        f=cast(raw,'IFace2');surface=cast(f.GetSurface(),'ISurface');item={'box_mm':[v*1000 for v in f.GetBox()],'area_mm2':f.GetArea()*1e6}
                        if surface.IsPlane():item.update(kind='plane',normal=list(f.Normal))
                        elif surface.IsCylinder():item.update(kind='cylinder',parameters=list(surface.CylinderParams))
                        else:item.update(kind='other')
                        faces.append(item)
                    row['feature_faces']=faces
                    row['new_end_caps']=[f for f in faces if f['kind']=='plane' and abs(abs(f['normal'][0])-1)<1e-7 and f['area_mm2']>1e-6]
                    row['expected_cut_volume_mm3']=(4-math.pi)*(high-low)
                    row['removed_mm3']=(row['before']['volume_m3']-row['after']['volume_m3'])*1e9
                    result=out/(label+'_result.sldprt');rawsave=m.SaveAs4(str(result),0,3,0,0)
                    if (rawsave[0] if isinstance(rawsave,tuple) else rawsave) is not True or not result.is_file():raise RuntimeError('Candidate save failed')
                    row['result']=str(result);row['result_sha256']=w.sha(result);row['promotable']=False
                    m.ShowNamedView2('*Isometric',7);m.ViewZoomtofit2();m.SaveAs4(str(out/(label+'.png')),0,1,0,0)
                except Exception as exc:row['error']=str(exc)
                finally:s.app.CloseDoc(m.GetTitle())
                rows.append(row);w.atomic(out/'evidence.json',{'source_report':str(path),'source_sha256':digest,'cases':rows})
                print(label,'created',row.get('created'),'short',row.get('short_coverage',{}).get('ok'),'caps',len(row.get('new_end_caps',[])),'error',row.get('error'),flush=True)
        finally:
            if title:s.app.ActivateDoc2(title,False,0)
    if w.sha(source)!=digest:raise RuntimeError('Original pump changed')
    print(out,flush=True)
if __name__=='__main__':main()
