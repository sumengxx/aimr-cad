"""New solver paths on immutable pump copies; all requested radii remain R2."""
import json,math,shutil,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,fillet_checks,execution,workflow_runner as w
from win32com.client import VARIANT
import pythoncom

def main():
    out=ROOT/'output/p5_solver_alternatives'/uuid4().hex[:12];out.mkdir(parents=True)
    path=ROOT/'output/p4_parameter_batch/first_full/pump_variant/_diagnostics/20261023T060329_909945Z_fa68865c/build_report.json'
    report=w.read(path);source=Path(report['saved']);source_hash=w.sha(source)
    if not artifacts.verify_manifest(path.parent/'artifact_manifest.json')['ok']:raise ValueError('Source changed')
    cases=[('variable_control',True,'variable',36),('variable_short',False,'variable',36),('variable_short_keep',False,'variable',164),
           ('attach_short',False,'legacy',66),('attach_corner_short',False,'legacy',98),
           ('omit_attached_control',True,'omit',0),('omit_attached_short',False,'omit',0)]
    with w.lock(ROOT/'output/.p6_cad.lock'):
        s=SWSession(visible=True);original=cast(s.app.ActiveDoc,'IModelDoc2');title=original.GetTitle() if original else None;rows=[]
        try:
            for label,control,method,options in cases:
                target=out/(label+'.sldprt');shutil.copy2(source,target);m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2');s.app.ActivateDoc2(m.GetTitle(),False,0)
                row={'id':label,'control':control,'method':method,'options':options,'all_radii_mm':2}
                try:
                    candidates=[]
                    for e,kind,params in api.find_edges_at_z(m,41 if control else 0):
                        if kind!='line':continue
                        length=math.dist(*params)
                        if (length>60 and all(abs(p[1]+30)<1e-5 for p in params)) if control else (length<4 and all(abs(p[1])<1e-5 for p in params)):candidates.append(e)
                    if len(candidates)!=1:raise RuntimeError('Edge identity changed')
                    edge=cast(candidates[0],'IEdge');frozen=fillet_checks.capture([edge],2);row['targets']=frozen
                    row['before']=execution.model_state(m);api.clear_selection(m)
                    selection=cast(cast(m.SelectionManager,'ISelectionMgr').CreateSelectData(),'ISelectData');selection.Mark=1
                    if not cast(edge,'IEntity').Select4(False,selection):raise RuntimeError('Edge selection failed')
                    fm=cast(m.FeatureManager,'IFeatureManager')
                    if method=='variable':
                        values=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,[.002,.002])
                        raw=fm.FeatureFillet3(options,0.,0.,0.,1,0,0,values,pythoncom.Empty,pythoncom.Empty,pythoncom.Empty,pythoncom.Empty,pythoncom.Empty,pythoncom.Empty)
                    elif method=='legacy':raw=fm.FeatureFillet(options,.002,0,0,pythoncom.Empty,pythoncom.Empty,pythoncom.Empty)
                    else:
                        data=cast(fm.CreateDefinition(1),'ISimpleFilletFeatureData2');data.Initialize(0);data.DefaultRadius=.002;data.PropagateToTangentFaces=False
                        data.OmitAttachedEdges=True;data.IsMultipleRadius=False;data.ConicTypeForCrossSectionProfile=0
                        data.Edges=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_DISPATCH,[edge]);raw=fm.CreateFeature(data)
                    feature=cast(raw,'IFeature');row['created']=feature is not None;api.rebuild(m)
                    row['coverage']=fillet_checks.measure(m,frozen);row['after']=execution.model_state(m)
                    if feature:
                        row['feature_type']=feature.GetTypeName2();row['owned_faces']=len(feature.GetFaces() or ())
                        result=out/(label+'_result.sldprt');saved=m.SaveAs4(str(result),0,3,0,0)
                        row['save_return']=repr(saved);row['result']=str(result) if result.is_file() else None
                except Exception as exc:row.update(error=str(exc),traceback=traceback.format_exc())
                finally:s.app.CloseDoc(m.GetTitle())
                rows.append(row);w.atomic(out/'evidence.json',{'source_report':str(path),'source_native_sha256':source_hash,'cases':rows})
                print(label,'created',row.get('created'),'coverage',row.get('coverage',{}).get('ok'),'error',row.get('error'),flush=True)
        finally:
            if title:s.app.ActivateDoc2(title,False,0)
    if w.sha(source)!=source_hash:raise RuntimeError('Original source changed')
    print(out,flush=True)
if __name__=='__main__':main()
