"""Fresh full pump build with frozen design inputs and production P5 finishing."""
import json,site,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import builder,fillet_checks,artifacts
from parts.pump_body import diagnostic_instruction

def main():
    out=ROOT/'output/p5_pump_fresh';out.mkdir(exist_ok=True)
    instruction=diagnostic_instruction();instruction['name']='P5-泵体全新重建-R2逐边验证'
    session=SWSession(visible=True);original=cast(session.app.ActiveDoc,'IModelDoc2');title=original.GetTitle() if original else None
    try:
        report=builder.build(instruction,session=session,out_dir=out)
        report_path=Path(report['artifact_dir'])/'build_report.json'
        checks=report['validation'].get('fillet_edge_checks',[])
        summary={'report':str(report_path),'build_id':report['build_id'],'delivery_status':report['delivery_status'],
                 'bodies':report.get('bodies'),'groups':[{'id':c['feature'],'covered_edges':c['covered_edges'],'requested_edges':c['requested_edges']} for c in checks],
                 'manifest_verified':artifacts.verify_manifest(report_path.parent/'artifact_manifest.json')['ok']}
        (out/'latest_result.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(summary,ensure_ascii=False,indent=2));return 0 if summary['manifest_verified'] else 1
    finally:
        session.close_current()
        if title:session.app.ActivateDoc2(title,False,0)

if __name__=='__main__':raise SystemExit(main())
