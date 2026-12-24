"""Read-only reopen of final M2 studies; no save and no repeated solve."""
import math,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from mechanics import part_workflow as flow
from bridge.sw_session import SWSession,cast
from simulation import runtime as sim

def main():
    out=ROOT/'output/m2_reopen'/uuid4().hex[:12];out.mkdir(parents=True);data={'ok':False,'read_only':True,'solver_run':False,'studies':[],'bindings':[]};session=None;original=None
    with w.lock(ROOT/'output/.p6_cad.lock'):
        try:
            session=SWSession(visible=True);active=cast(session.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None
            for label,expected in (('nominal_run2','passed'),('overload_run1','failed')):
                directory=ROOT/'output/m2_single_part'/label;inputs,state=flow.load(directory);assessment=flow.evaluate(directory)
                if assessment['mechanical_status']!=expected:raise RuntimeError('工作流当前验收状态不符')
                evidence=w.read(state['evidence']['path']);attempt=Path(state['evidence']['path']).parent;native=attempt/'analysis_model.sldprt'
                artifacts={item['path']:item['sha256'] for row in evidence['cases'] for item in row['artifacts']}
                for doc in session.documents():
                    if cast(doc,'IModelDoc2').GetTitle().lower()==native.name.lower():raise RuntimeError('同名用户文档已开，未接管')
                model=cast(session.app.OpenDoc6(str(native),1,3,'',0,0),'IModelDoc2')
                if model is None:raise RuntimeError('原生研究只读重开失败')
                session.model=model;session.app.ActivateDoc2(model.GetTitle(),False,0);_,cosmos,connection=sim.connect(session.app,allow_load=False)
                if cosmos is None:raise RuntimeError('已加载插件接口不可用')
                manager=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager');expected_studies=[(row['case_id'],i,level) for row in evidence['cases'] for i,level in enumerate(row['meshes'])]
                if manager.StudyCount!=len(expected_studies):raise RuntimeError('已保存研究数不符')
                for index,(case_id,mesh_index,level) in enumerate(expected_studies):
                    manager.ActiveStudy=index;study=sim.cast(manager.GetStudy(index),'ICWStudy');mesh=sim.cast(study.Mesh,'ICWMesh');results=sim.cast(study.Results,'ICWResults')
                    stress,_=sim.object_and_error(results.GetMinMaxStress(9,0,1,None,0,0));disp,_=sim.object_and_error(results.GetMinMaxDisplacement(3,1,None,2,0))
                    if study.Name!=f'M2_{case_id}_{mesh_index+1}' or mesh.NodeCount!=level['nodes'] or not math.isclose(stress[3],level['max_von_mises_Pa'],rel_tol=1e-10) or not math.isclose(disp[3],level['max_displacement_m'],rel_tol=1e-10):raise RuntimeError('保存的研究/节点/结果不一致')
                    data['studies'].append({'label':label,'study':study.Name,'nodes':mesh.NodeCount,'stress_Pa':stress[3],'displacement_m':disp[3]})
                session.close_current()
                if any(w.sha(path)!=digest for path,digest in artifacts.items()):raise RuntimeError('只读复核改动了原始产物')
                data['bindings'].append({'directory':str(directory),'native':str(native),'native_sha256':w.sha(native),'evidence_sha256':w.sha(state['evidence']['path']),'geometry_sha256':state['geometry']['sha256']})
            data['ok']=True
        except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc())
        finally:
            if session:
                session.close_current()
                if original:session.app.ActivateDoc2(original,False,0)
            w.atomic(out/'verification.json',data);w.atomic(out.parent/'latest.json',{'path':str(out/'verification.json')})
    print({'ok':data['ok'],'studies':len(data['studies']),'directory':str(out),'error':data.get('error')},flush=True);raise SystemExit(not data['ok'])

if __name__=='__main__':main()
