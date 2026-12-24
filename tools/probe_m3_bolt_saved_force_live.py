"""Read-only legacy connector-result API discovery; no analysis or save."""
import argparse,os,shutil,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from bridge.sw_session import SWSession,cast
from core import workflow_runner as w
from simulation import runtime as sim
from simulation.static_benchmark import array_result

def main():
    p=argparse.ArgumentParser();p.add_argument('evidence');args=p.parse_args();ep=Path(args.evidence).resolve()
    if not ep.is_relative_to(ROOT/'output/m3_bolt_probe'):raise ValueError('Only own probe')
    e=w.read(ep);folder=ep.parent;out=ROOT/'output/m3_bolt_probe/saved_force_review'/uuid4().hex[:12];out.mkdir(parents=True);shutil.copy2(__file__,out/'tool_source.py')
    data={'pid':os.getpid(),'accepted':False,'solver_run':False,'saved':False,'stage':'created','evidence':str(ep),'evidence_sha256':w.sha(ep),'started_at':w.now()};w.atomic(out/'review.json',data);print('REVIEW',out,'PID',os.getpid(),flush=True);s=None
    with w.lock(ROOT/'output/.p6_cad.lock'):
      try:
        s=SWSession(visible=True)
        if s.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        m=cast(s.app.OpenDoc6(str(folder/'bolt.sldasm'),2,3,'',0,0),'IModelDoc2');s.model=m;s.app.ActivateDoc2(m.GetTitle(),False,0)
        cb,cosmos,_=sim.connect(s.app,allow_load=False);mgr=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager');mgr.ActiveStudy=0
        study=sim.cast(mgr.GetStudy(0),'ICWStudy');res=sim.cast(study.Results,'ICWResults')
        data['stage']='GetConnectorForces';w.atomic(out/'review.json',data);print('READ legacy GetConnectorForces',flush=True)
        data['values']=array_result(res.GetConnectorForces(1,e['bolt_name'],0,0),'legacy connector forces');data['stage']='completed'
        data['force_components_equal']=data['values'][:8]==e['connector_forces'][:8]
      except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc());print(data['traceback'],flush=True)
      finally:
        if s:
            s.close_current()
            for doc in s.documents():
                doc=cast(doc,'IModelDoc2')
                if Path(doc.GetPathName()).resolve().parent==folder:s.app.CloseDoc(doc.GetTitle())
        data['hashes_unchanged']=all(w.sha(folder/n)==h for n,h in e['artifacts'].items());data['finished_at']=w.now();w.atomic(out/'review.json',data);print(data,flush=True)
    return data.get('stage')!='completed'
if __name__=='__main__':raise SystemExit(main())
