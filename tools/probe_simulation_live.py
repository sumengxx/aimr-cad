"""Load Simulation only for an isolated test part; record study availability honestly."""
import site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from bridge.sw_session import SWSession,cast
from core import api_functions as api,workflow_runner as w
from simulation import runtime as sim

def main():
    out=ROOT/'output/m1_simulation_probe'/uuid4().hex[:12];out.mkdir(parents=True);data={'stage':'M1 availability probe','mechanical_status':'not_run','solver_run':False,'study_created':False}
    with w.lock(ROOT/'output/.p6_cad.lock'):
        s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None;connection={}
        try:
            m=s.new_part();api.extrude_profile_at(m,'front',{'type':'rect','x':0,'y':0,'w':10,'h':10},100)
            if not s.save_as(out/'probe.sldprt'):raise RuntimeError('测试零件保存失败')
            callback,cosmos,connection=sim.connect(s.app);data['connection']=connection
            if cosmos is None:raise RuntimeError('Simulation 插件接口不可用；不推断拥有求解许可')
            doc=sim.cast(cosmos.ActiveDoc,'ICWModelDoc')
            if doc is None:raise RuntimeError('Simulation ActiveDoc 不可用')
            manager=sim.cast(doc.StudyManager,'ICWStudyManager');raw=manager.CreateNewStudy3('M1_Availability_Static',0,0,0)
            data['study_raw']=repr(raw);obj,error=sim.object_and_error(raw);study=sim.cast(obj,'ICWStudy')
            data.update(study_created=True,study_name=study.Name,analysis_type=study.AnalysisType,mesh_type=study.MeshType,study_error=error)
            if not s.save_as(out/'probe.sldprt'):raise RuntimeError('含测试研究的文件保存失败')
        except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc())
        finally:
            s.close_current()
            if connection.get('loaded_by_us'):
                try:data['unload_status']=s.app.UnloadAddIn(connection['dll'])
                except Exception as exc:data['unload_error']=str(exc)
            if original:s.app.ActivateDoc2(original,False,0)
    data['member_bindings']=sim.BINDINGS
    w.atomic(out/'probe.json',data);w.atomic(ROOT/'output/m1_simulation_probe/latest.json',{'directory':str(out),'probe':str(out/'probe.json')})
    print(str(out),flush=True);print(data,flush=True)
if __name__=='__main__':main()
