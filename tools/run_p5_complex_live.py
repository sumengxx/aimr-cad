"""P5 complex fixture stages: fresh builds, controlled drawings and assembly checks."""
import argparse,json,site,sys
from uuid import uuid4
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));sys.path.insert(0,str(ROOT/'tools'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import artifacts,builder,parameters,complex_checks
from parts.stepped_flange_fixture import template,shaft_instruction,SCOPE

def write(path,data):path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')

def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--phase',choices=['build','export','drawing','assembly','relocation','package'],default='build');a=p.parse_args()
    out=a.output.resolve()
    if not out.is_relative_to(ROOT/'output'):raise ValueError('Output must stay in workspace output')
    out.mkdir(exist_ok=True,parents=True)
    if a.phase=='build':
        if (out/'workflow.json').exists():raise ValueError('Fresh build requires new output')
        s=SWSession(visible=True);original=cast(s.app.ActiveDoc,'IModelDoc2');title=original.GetTitle() if original else None;results=[];parent=None
        overrides=[('base',{}),('large',{'outer_d':72,'base_t':10,'neck_d':40,'neck_h':28,'tip_d':32,'tip_h':8,'bore_d':14,'bolt_pcd':52,'bolt_d':8,'drill_depth':6,'thread_depth':4})]
        try:
            for label,changes in overrides:
                directory=out/label;directory.mkdir();t=template();trace=parameters.resolve(t,changes,parent);parent=trace
                trace['instruction']['name']='P5_Fixture_'+label;trace['instruction_sha256']=parameters.digest(trace['instruction'])
                write(directory/'template.json',t);write(directory/'parameter_trace.json',trace)
                report=builder.build(trace['instruction'],session=s,out_dir=directory)
                report_path=Path(report['artifact_dir'])/'build_report.json';record={'id':label,'report':str(report_path),'trace':str(directory/'parameter_trace.json'),'design_status':report['delivery_status']}
                if not report.get('accepted'):raise RuntimeError('Explicit regression fixture did not pass: '+str(report_path))
                measurement=complex_checks.measure(s.model,trace);measurement['source']={'build_id':report['build_id'],'native_sha256':artifacts.sha256_file(report['saved']),'trace_sha256':artifacts.sha256_file(directory/'parameter_trace.json')}
                write(directory/'measurements.json',measurement);record.update(measurements=str(directory/'measurements.json'),ok=measurement['ok']);results.append(record)
                write(out/'workflow.json',{'scope':SCOPE,'cases':results})
                print('P5复杂参数件:',label,'measurements',measurement['ok'],flush=True)
                if not measurement['ok']:raise RuntimeError('Independent complex measurements failed')
                s.close_current()
            for label,diameter in [('shaft',parent['values']['shaft_d']),('interference_shaft',parent['values']['bore_d']+.4)]:
                instruction=shaft_instruction(parent['values'],diameter);instruction['name']='P5_'+label
                report=builder.build(instruction,session=s,out_dir=out/label)
                if not report.get('accepted'):raise RuntimeError('Shaft build failed')
                write(out/(label+'.json'),{'report':str(Path(report['artifact_dir'])/'build_report.json'),'diameter_mm':diameter})
                s.close_current()
        finally:
            s.close_current()
            if title:s.app.ActivateDoc2(title,False,0)
    elif a.phase=='export':
        from package_artifacts_live import package
        data=json.loads((out/'workflow.json').read_text(encoding='utf-8'))
        for case in data['cases']:
            if not case.get('ok'):raise ValueError('Cannot export failed fixture')
            if not package(Path(case['report'])):raise RuntimeError('Export roundtrip failed')
    elif a.phase=='drawing':
        from drawing.complex_drawing import draw
        data=json.loads((out/'workflow.json').read_text(encoding='utf-8'))
        for case in data['cases']:
            report=json.loads(Path(case['report']).read_text(encoding='utf-8'));trace=json.loads(Path(case['trace']).read_text(encoding='utf-8'))
            target=out/case['id']/'engineering'
            if target.exists():target=out/case['id']/('engineering_'+uuid4().hex[:8])
            result=draw(report,trace,target)
            case['drawing']=result;write(out/'workflow.json',data)
    elif a.phase=='assembly':
        from assembly.verification import verify_fixture
        data=json.loads((out/'workflow.json').read_text(encoding='utf-8'));case=data['cases'][-1]
        report=json.loads(Path(case['report']).read_text(encoding='utf-8'));trace=json.loads(Path(case['trace']).read_text(encoding='utf-8'))
        shaft=json.loads((out/'shaft.json').read_text(encoding='utf-8'));bad=json.loads((out/'interference_shaft.json').read_text(encoding='utf-8'))
        target=out/'assembly'
        if target.exists():target=out/('assembly_'+uuid4().hex[:8])
        data['assembly']=verify_fixture(report,json.loads(Path(shaft['report']).read_text(encoding='utf-8')),json.loads(Path(bad['report']).read_text(encoding='utf-8')),trace,target)
        write(out/'workflow.json',data)
    elif a.phase=='relocation':
        from assembly.verification import verify_relocation
        data=json.loads((out/'workflow.json').read_text(encoding='utf-8'));trace=json.loads(Path(data['cases'][-1]['trace']).read_text(encoding='utf-8'))
        data['assembly']=verify_relocation(data['assembly'],trace['values']);write(out/'workflow.json',data)
    else:
        from core.complex_delivery import create_pack
        print(json.dumps(create_pack(out),ensure_ascii=False,indent=2))
    return 0

if __name__=='__main__':raise SystemExit(main())
