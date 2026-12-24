"""Test separately identified R2 regions on fresh copies; never shrink the radius."""
import json,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,builder,references
from parts import pump_body


def main():
    report=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    source=Path(report['saved']);digest=artifacts.sha256_file(source)
    output=ROOT/'output/p1_p2_closeout/pump_finishing'/uuid4().hex[:12];output.mkdir(parents=True)
    session=SWSession(visible=True);results=[]
    original=cast(session.app.ActiveDoc,'IModelDoc2');title=original.GetTitle() if original is not None else None
    features={f['id']:f for f in pump_body.structural_features()}
    try:
        for label,fid,z,lines_only in [('base_bottom','P_BASE',0,False),('rear_top','P_REAR',16,False),('front_top_lines','P_FRONT',41,True)]:
            target=output/(label+'.sldprt');shutil.copy2(source,target)
            model=cast(session.app.OpenDoc6(str(target),1,1,'',0,0),'IModelDoc2')
            if model is None or Path(model.GetPathName()).resolve()!=target:raise RuntimeError('Wrong copy')
            result={'region':label,'radius_mm':2}
            try:
                raw=api.find_edges_at_z(model,z)
                if lines_only:raw=[item for item in raw if item[1]=='line']
                edges=builder._edges_on_profile_at_z(raw,features[fid]['profile'])
                result['candidate_count']=len(edges)
                if not edges:raise RuntimeError('No region edges')
                feat,method=api.fillet_edges(model,edges,2)
                if feat is None:raise RuntimeError('No R2 feature')
                api.set_feature_name(feat,'R2_'+label);api.rebuild(model)
                result.update(ok=True,volume_m3=api.volume_m3(model),method=method)
                model.SaveAs4(str(output/(label+'_after.sldprt')),0,3,0,0)
            except Exception as exc:result.update(ok=False,error=str(exc))
            finally:session.app.CloseDoc(model.GetTitle())
            results.append(result);print(json.dumps(result,ensure_ascii=False),flush=True)
        if artifacts.sha256_file(source)!=digest:raise RuntimeError('Original part changed')
        (output/'diagnosis.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print('R2区域诊断:',output/'diagnosis.json')
    finally:
        if title:session.app.ActivateDoc3(title,False,0,0)


if __name__=='__main__':main()
