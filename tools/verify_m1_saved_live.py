"""Read-only reopen of saved M1 studies; no re-solve and no model writes."""
import math,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from bridge.sw_session import SWSession,cast
from simulation import runtime as sim

def main():
    out=ROOT/'output/m1_reopen'/uuid4().hex[:12];out.mkdir(parents=True);data={'ok':False,'read_only':True,'solver_run':False,'studies':[],'bindings':[]};s=None;original=None;connection={}
    with w.lock(ROOT/'output/.p6_cad.lock'):
        try:
            s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None
            for label in ('axial_bar_nominal','cantilever_nominal','axial_bar_overload'):
                directory=Path(w.read(ROOT/'output/m1_static'/label/'latest.json')['directory']);evidence=w.read(directory/'evidence.json');row=evidence['cases'][0]
                native=next(directory.glob('analysis_model.*'));before={p['path']:p['sha256'] for p in row['artifacts']}
                for doc in s.documents():
                    if cast(doc,'IModelDoc2').GetTitle().lower()==native.name.lower():raise RuntimeError('同名文档已开，避免接管用户文档')
                model=cast(s.app.OpenDoc6(str(native),1,3,'',0,0),'IModelDoc2')
                if model is None:raise RuntimeError('只读重开失败')
                s.model=model;s.app.ActivateDoc2(model.GetTitle(),False,0)
                _,cosmos,connection=sim.connect(s.app,allow_load=False)
                if cosmos is None:raise RuntimeError('已加载插件接口不可用')
                doc=sim.cast(cosmos.ActiveDoc,'ICWModelDoc');manager=sim.cast(doc.StudyManager,'ICWStudyManager')
                if manager.StudyCount!=3:raise RuntimeError('已保存研究数不等于3')
                for i,expected in enumerate(row['meshes']):
                    manager.ActiveStudy=i;study=sim.cast(manager.GetStudy(i),'ICWStudy');mesh=sim.cast(study.Mesh,'ICWMesh');results=sim.cast(study.Results,'ICWResults')
                    raw,error=sim.object_and_error(results.GetMinMaxStress(9,0,1,None,0,0))
                    if study.AnalysisType!=0 or study.MeshType!=0 or mesh.NodeCount!=expected['nodes'] or not math.isclose(raw[3],expected['max_von_mises_Pa'],rel_tol=1e-10):raise RuntimeError('已保存研究/网格/应力不一致')
                    data['studies'].append({'label':label,'study':study.Name,'nodes':mesh.NodeCount,'stress_Pa':raw[3],'result_error':error})
                s.close_current()
                if any(w.sha(path)!=digest for path,digest in before.items()):raise RuntimeError('只读核对后原始产物摘要变化')
                data['bindings'].append({'label':label,'native':str(native),'native_sha256':w.sha(native),'evidence_sha256':w.sha(directory/'evidence.json')})
            data['ok']=True
        except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc())
        finally:
            if s:
                s.close_current()
                if original:s.app.ActivateDoc2(original,False,0)
            w.atomic(out/'verification.json',data);w.atomic(out.parent/'latest.json',{'path':str(out/'verification.json')})
    print(data,flush=True);raise SystemExit(not data['ok'])

if __name__=='__main__':main()
