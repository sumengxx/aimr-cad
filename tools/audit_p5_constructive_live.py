"""Independent drawing constraints before/after the bounded candidate cut."""
import site,sys,shutil
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from bridge.sw_session import SWSession,cast
from core import workflow_runner as w,api_functions as api,drawing_requirements,execution,section_checks,thread_checks,validator

def main():
    parent=ROOT/'output/p5_constructive_r2/d80e9fa357de';bundle=w.read(parent/'latest_verification.json');out=Path(bundle['directory'])
    original=w.read(parent/'evidence.json')['source_report'];report=w.read(original)
    results={};digests={};copies=out/('audit_copies_'+uuid4().hex[:8]);copies.mkdir()
    with w.lock(ROOT/'output/.p6_cad.lock'):
        s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
        try:
            for label,path in [('source',Path(report['saved'])),('candidate',out/'candidate.sldprt')]:
                digest=w.sha(path);digests[label]=digest;copy=copies/(label+'.sldprt');shutil.copy2(path,copy)
                m=cast(s.app.OpenDoc6(str(copy),1,3,'',0,0),'IModelDoc2');s.app.ActivateDoc2(m.GetTitle(),False,0)
                try:
                    api.rebuild(m);scan=validator.scan_surfaces(m)
                    result=drawing_requirements.evaluate('pump_body_drawing2',dims_mm=execution.model_state(m)['dims_mm'],cylinders=scan['cylinders'],surfaces_verified=scan['complete'],section_observer=lambda a,b:section_checks.trace(m,a,b),thread_observer=lambda:thread_checks.scan(m))
                    results[label]=result
                    if w.sha(path)!=digest:raise RuntimeError('Native source changed')
                    print(label,{status:sum(r['status']==status for r in result['checks']) for status in ('passed','failed','unverified')},flush=True)
                finally:s.app.CloseDoc(m.GetTitle())
        finally:
            if title:s.app.ActivateDoc2(title,False,0)
    a={r['id']:r['status'] for r in results['source']['checks']};b={r['id']:r['status'] for r in results['candidate']['checks']}
    no_regression=all(b[k]=='passed' for k,v in a.items() if v=='passed')
    evidence={'source_native_sha256':digests,'results':results,'known_constraints_preserved':no_regression,'accepted':False,'note':'Independent drawing catalog only; new end-cap transitions remain pending and are not covered by these checks'}
    w.atomic(out/'drawing_audit.json',evidence)
    if not no_regression:raise RuntimeError('A previously passed drawing constraint regressed')
if __name__=='__main__':main()
