"""Reopen/export the bounded R2 candidate and preserve its unapproved end caps."""
import json,math,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));sys.path.insert(0,str(ROOT/'tools'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifact_geometry as ag,brep_compare,fillet_checks,workflow_runner as w
from package_artifacts_live import snapshot

def caps(model,ends):
    rows=[];low,high=sorted(p[0] for p in ends)
    for b in cast(model,'IPartDoc').GetBodies2(0,False) or ():
        for raw in cast(b,'IBody2').GetFaces() or ():
            f=cast(raw,'IFace2');surface=cast(f.GetSurface(),'ISurface');box=[v*1000 for v in f.GetBox()]
            if not surface.IsPlane() or abs(abs(f.Normal[0])-1)>1e-7:continue
            if min(abs(box[0]-low),abs(box[0]-high))>.001 or abs(box[3]-box[0])>.001:continue
            if abs(box[1])<.001 and abs(box[2])<.001 and abs(box[4]-2)<.001 and abs(box[5]-2)<.001:rows.append({'box_mm':box,'normal':list(f.Normal),'area_mm2':f.GetArea()*1e6})
    if len(rows)!=2 or any(abs(r['area_mm2']-(4-math.pi))>1e-6 for r in rows):raise RuntimeError('End-cap evidence changed')
    return rows

def main():
    parent=ROOT/'output/p5_constructive_r2/d80e9fa357de';candidate=w.read(parent/'evidence.json')['cases'][0]
    original=Path(candidate['result']);out=parent/('verification_'+uuid4().hex[:8]);out.mkdir()
    if w.sha(original)!=candidate['result_sha256']:raise ValueError('Candidate changed')
    native=out/'candidate.sldprt';shutil.copy2(original,native);original_hash=w.sha(original)
    groups=w.read(ROOT/'output/p5_fillet_recovery/67041b52f4f6/evidence.json')['groups'];ends=candidate['targets'][0]['ends_mm']
    data={'status':'diagnostic_candidate_end_transition_pending','accepted':False,'scope':'Nine original straight-edge interior R2 samples; two added end faces require review; no client-product approval','source_candidate_sha256':original_hash}
    with w.lock(ROOT/'output/.p6_cad.lock'):
        s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None;owned=[]
        try:
            model=cast(s.app.OpenDoc6(str(native),1,3,'',0,0),'IModelDoc2');owned.append(model.GetTitle());s.app.ActivateDoc2(model.GetTitle(),False,0);api.rebuild(model)
            state=snapshot(model);native_groups=[{'id':g['id'],**fillet_checks.measure(model,g['targets'])} for g in groups]
            fault=cast(brep_compare._body(model).Check3,'IFaultEntity')
            data['native']={'state':state,'groups':native_groups,'end_caps':caps(model,ends),'body_faults':fault.Count}
            if not all(g['ok'] for g in native_groups):raise RuntimeError('Reopened candidate lost radius coverage')
            step=out/'candidate.step';stl=out/'candidate.stl'
            if not api.export_step(model,step) or not api.export_stl(model,stl):raise RuntimeError('Candidate exchange export failed')
            data['stl']=ag.compare_stl(state,ag.binary_stl_stats(stl))
            for label,view,num,zoom in [('isometric','*Isometric',7,False),('bottom_detail','*Bottom',6,True)]:
                model.ShowNamedView2(view,num);model.ViewZoomtofit2()
                if zoom:model.ViewZoomTo2(.05,-.005,-.003,.07,.007,.005)
                result=model.SaveAs4(str(out/(label+'.png')),0,1,0,0)
                if not (result[0] if isinstance(result,tuple) else result):raise RuntimeError('View export failed')
            imported=cast(s.app.LoadFile4(str(step),'r',s.app.GetImportFileData(str(step)),0),'IModelDoc2');owned.append(imported.GetTitle());api.rebuild(imported)
            step_groups=[{'id':g['id'],**fillet_checks.measure(imported,g['targets'])} for g in groups]
            numeric=ag.compare_snapshots(state,snapshot(imported),volume_key='volume_max_accuracy_m3')
            if numeric.get('errors')==['volume changed']:numeric=brep_compare.resolve_step_check(numeric,brep_compare.certify(model,imported,s.app))
            data['step']={'geometry':numeric,'groups':step_groups,'end_caps':caps(imported,ends),'preservation':fillet_checks.compare_observations(native_groups,step_groups)}
            data['roundtrip_ok']=numeric['ok'] and data['stl']['ok'] and data['step']['preservation']['ok']
            if not data['roundtrip_ok']:raise RuntimeError('Candidate exchange consistency failed')
        except Exception as exc:
            data['error']=str(exc);data['roundtrip_ok']=False;raise
        finally:
            for doc in reversed(owned):s.app.CloseDoc(doc)
            if title:s.app.ActivateDoc2(title,False,0)
            w.atomic(out/'verification.json',data)
    if w.sha(original)!=original_hash:raise RuntimeError('Original candidate changed')
    w.atomic(parent/'latest_verification.json',{'directory':str(out),'verification':str(out/'verification.json')})
    print(json.dumps({'directory':str(out),'roundtrip_ok':data['roundtrip_ok'],'accepted':False,'end_caps':len(data['native']['end_caps']),'native_groups':[(g['id'],g['covered_edges'],g['requested_edges']) for g in data['native']['groups']]},ensure_ascii=False),flush=True)
if __name__=='__main__':main()
