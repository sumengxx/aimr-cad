"""P3 neighboring rays and actual CAD face-normal thickness on isolated batch copies."""
import argparse,json,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,section_checks,wall_checks,wall_followup


def main():
    p=argparse.ArgumentParser(description='P3歧义邻域与法向壁厚测量')
    p.add_argument('report',type=Path);p.add_argument('--wall-report',required=True,type=Path)
    p.add_argument('--offset',type=float,default=.05);p.add_argument('--normals',type=int,default=80)
    args=p.parse_args();path=args.report.resolve();report=json.loads(path.read_text(encoding='utf-8'))
    parent,_=wall_checks.load_evidence(args.wall_report,path)
    if not artifacts.verify_manifest(path.parent/'artifact_manifest.json')['ok']:raise ValueError('Batch integrity failed')
    source_hash=artifacts.sha256_file(report['saved'])
    scratch=path.parent/('followup_copy_'+uuid4().hex[:12]);scratch.mkdir()
    target=scratch/'observed.sldprt';shutil.copy2(report['saved'],target)
    s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
    owned=None
    try:
        m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2')
        if m is None or Path(m.GetPathName()).resolve()!=target:raise RuntimeError('Wrong isolated native copy')
        owned=m.GetTitle();api.rebuild(m)
        bodies=[cast(b,'IBody2') for b in cast(m,'IPartDoc').GetBodies2(0,False) or ()]
        if len(bodies)!=1:raise ValueError('Expected one solid')
        bounds=[v*1000 for v in bodies[0].GetBodyBox()]
        result=wall_followup.followup(parent,lambda o,d:section_checks.trace(m,o,d,include_hits=True),bounds,
                                      offset_mm=args.offset,normal_limit=args.normals)
        if artifacts.sha256_file(report['saved'])!=source_hash:raise RuntimeError('Source native changed')
        evidence=wall_followup.write_evidence(path.parent/('wall_followup_'+uuid4().hex[:12]),args.wall_report,path,result)
        print(json.dumps(result['summary'],ensure_ascii=False,indent=2));print('P3完整测量证据:',evidence)
    finally:
        if owned:s.app.CloseDoc(owned)
        if title:s.app.ActivateDoc3(title,False,0,0)


if __name__=='__main__':main()
