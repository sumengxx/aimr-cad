"""Isolate the fixed-R2 corner on fresh diagnostic parts, without editing products."""
import json, math, site, sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src')); site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from bridge.sw_session import SWSession,cast
from core import api_functions as api, artifacts, builder, fillet_checks, execution
from parts.pump_body import structural_features
import pythoncom

def main():
    out=ROOT/'output/p5_isolation'/uuid4().hex[:12];out.mkdir(parents=True)
    s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
    fs=structural_features();rows=[]
    try:
        for label,features,short in [('triangle_control',fs[:1],False),('base_rear',[fs[0],fs[4]],True),('all_structure',fs,True)]:
            instruction={'version':'2.0','unit':'mm','name':'P5_isolation_'+label,'review_reasons':['仅作短边求解隔离实验，不作为产品交付'],'features':features}
            report=builder.build(instruction,session=s,out_dir=out/label)
            m=s.model
            if m is None or not report.get('saved'):raise RuntimeError('Isolation build did not save')
            before=artifacts.sha256_file(report['saved']);candidates=[]
            for raw,kind,*_ in api.find_edges_at_z(m,0):
                if kind!='line':continue
                edge=cast(raw,'IEdge');points=[[v*1000 for v in cast(p,'IVertex').GetPoint()] for p in (edge.GetStartVertex(),edge.GetEndVertex())]
                if all(abs(p[1])<1e-5 for p in points) and ((math.dist(*points)<4) if short else math.dist(*points)>119):candidates.append(edge)
            if len(candidates)!=1:raise RuntimeError(f'{label}: ambiguous edge {len(candidates)}')
            frozen=fillet_checks.capture(candidates,2);volume0=execution.model_state(m)
            api.clear_selection(m);data=cast(cast(m.SelectionManager,'ISelectionMgr').CreateSelectData(),'ISelectData');data.Mark=1
            if not cast(candidates[0],'IEntity').Select4(False,data):raise RuntimeError('Selection failed')
            f=cast(cast(m.FeatureManager,'IFeatureManager').FeatureFillet(2,.002,0,0,pythoncom.Empty,pythoncom.Empty,pythoncom.Empty),'IFeature')
            api.rebuild(m)
            row={'id':label,'build_report':str(Path(report['artifact_dir'])/'build_report.json'),'source_sha256':before,'targets':frozen,'created':f is not None,'before':volume0,'after':execution.model_state(m),'coverage':fillet_checks.measure(m,frozen)}
            if f:
                row['radius_readback_mm']=api.verify_fillet_radius(f,2)
                destination=out/label/'result.sldprt'
                if not s.save_as(destination):raise RuntimeError('Diagnostic save failed')
                row['result']=str(destination);row['result_sha256']=artifacts.sha256_file(destination)
            row['source_unchanged']=artifacts.sha256_file(report['saved'])==before
            rows.append(row);(out/'evidence.json').write_text(json.dumps({'scope':'Same R2, fresh isolation controls; not client-product acceptance','cases':rows},ensure_ascii=False,indent=2),encoding='utf-8')
            print(label, 'created',row['created'],'coverage',row['coverage']['ok'],flush=True)
            s.close_current()
    finally:
        s.close_current()
        if title:s.app.ActivateDoc2(title,False,0)
    print(out,flush=True)
if __name__=='__main__':main()
