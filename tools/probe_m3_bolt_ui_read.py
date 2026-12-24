"""Own a bounded read-only CAD session while the GUI is independently inspected."""
import argparse,os,shutil,site,sys,time
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from bridge.sw_session import SWSession,cast
from core import workflow_runner as w
from simulation import runtime as sim
from simulation.static_surface import reset_when_empty
from simulation.static_benchmark import array_result
from m3_native_guard import require_clear,mark_pending

def main():
    p=argparse.ArgumentParser();p.add_argument('evidence');p.add_argument('--timeout',type=int,default=600);p.add_argument('--read-force-after-ui',action='store_true');a=p.parse_args();ep=(ROOT/a.evidence).resolve()
    if a.read_force_after_ui:raise ValueError('POST_UI_COM_READ_DISABLED: use review_m3_saved_connector_once.py watchdog')
    require_clear(ROOT)
    if not ep.is_relative_to(ROOT/'output/m3_bolt_probe'):raise ValueError('Only own diagnostic studies')
    e=w.read(ep);folder=ep.parent;out=ROOT/'output/m3_bolt_probe/gui_force_review'/uuid4().hex[:12];out.mkdir(parents=True);shutil.copy2(__file__,out/'tool_source.py')
    d={'pid':os.getpid(),'evidence':str(ep),'evidence_sha256':w.sha(ep),'accepted':False,'solver_run':False,'saved':False,'started_at':w.now(),'stage':'created','tool_sha256':w.sha(__file__)};owned={(folder/n).resolve() for n in ('bolt.sldasm','lower.sldprt','upper.sldprt')};opened=False;s=None
    print('GUI_REVIEW',out,flush=True)
    with w.lock(ROOT/'output/.p6_cad.lock'):
      try:
        require_clear(ROOT)
        s=SWSession(visible=True)
        if s.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        d['isolation']=reset_when_empty(s)
        m=cast(s.app.OpenDoc6(str(folder/'bolt.sldasm'),2,3,'',0,0),'IModelDoc2')
        if m is None:raise RuntimeError('OPEN_FAILED')
        opened=True;s.model=m;s.app.ActivateDoc2(m.GetTitle(),False,0);cb,c,_=sim.connect(s.app);mgr=sim.cast(sim.cast(c.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager');mgr.ActiveStudy=0
        d['stage']='ready';w.atomic(out/'review.json',d);print('READY',flush=True)
        # The operator writes a local sentinel after finishing the visible UI.
        # This worker never reads connector force APIs and never solves/saves.
        end=time.monotonic()+a.timeout
        while not (out/'close.request').is_file() and time.monotonic()<end:time.sleep(1)
        if a.read_force_after_ui and (out/'close.request').is_file():
            d['stage']='after_gui_connector';w.atomic(out/'review.json',d);res=sim.cast(sim.cast(mgr.GetStudy(0),'ICWStudy').Results,'ICWResults');d['forces']=array_result(res.GetConnectorForces2(1,e['bolt_name'],0,0),'after GUI connector');d['forces_equal']=d['forces']==e['connector_forces']
        d['stage']='closed' if (out/'close.request').is_file() else 'timeout'
      except Exception as exc:d.update(stage='error',error=str(exc))
      finally:
        if s and opened and d['stage']=='closed':
            for raw in s.documents():
                doc=cast(raw,'IModelDoc2')
                if Path(doc.GetPathName()).resolve() in owned:s.app.CloseDoc(doc.GetTitle())
        elif opened:
            d['native_state_pending']=str(mark_pending(ROOT,{'review':str(out),'reason':'UI_SESSION_REQUIRES_REVIEW','last_stage':d['stage'],'server_call_cancelled':False,'recorded_at':w.now()}))
        d['hashes_unchanged']=all(w.sha(folder/n)==v for n,v in e['artifacts'].items());d['finished_at']=w.now();w.atomic(out/'review.json',d);print(d,flush=True)
if __name__=='__main__':main()
