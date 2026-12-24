"""Sequential, isolated parameter builds with provenance, validation and resumable delivery."""
import argparse,json,re,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));sys.path.insert(0,str(ROOT/'tools'))
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from core import artifacts,builder,compiler,parameters,parameter_checks,schema,validator
from bridge.sw_session import SWSession,cast

def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')

def run(batch_path,output,phase):
    batch=json.loads(batch_path.read_text(encoding='utf-8'));output.mkdir(parents=True,exist_ok=True)
    if batch.get('schema_version')!=1:raise ValueError('Unsupported batch schema')
    cases=batch['cases'];ids=[c['id'] for c in cases]
    if len(set(ids))!=len(ids) or any(not re.fullmatch('[a-zA-Z0-9_-]{1,60}',n) for n in ids):raise ValueError('Invalid case IDs')
    source=output/'batch_input.json'
    if source.exists() and json.loads(source.read_text(encoding='utf-8'))!=batch:raise ValueError('Resume input changed; use a new output directory')
    if not source.exists():write(source,batch)
    s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None
    results=[];parents={}
    try:
        for case in cases:
            directory=output/case['id'];directory.mkdir(exist_ok=True);record_path=directory/'case_result.json'
            record={'id':case['id'],'template':case['template'],'expected_rejected':bool(case.get('expect_rejected'))}
            stage='parameters'
            try:
                template_path=ROOT/'requirements/parameters'/(case['template']+'.json')
                if template_path.parent!=ROOT/'requirements/parameters':raise ValueError('Unsafe template path')
                template=json.loads(template_path.read_text(encoding='utf-8'))
                parent=parents.get(case.get('parent'))
                if case.get('parent') and parent is None:raise ValueError('Parent case unavailable or out of order')
                trace=parameters.resolve(template,case.get('overrides'),parent)
                trace['instruction']['name']='P4_'+case['id'];trace['instruction_sha256']=parameters.digest(trace['instruction'])
                trace_path=directory/'parameter_trace.json'
                if trace_path.exists() and parameters.digest(json.loads(trace_path.read_text(encoding='utf-8')))!=parameters.digest(trace):
                    raise ValueError('Parameter provenance changed; use a new batch')
                if not trace_path.exists():write(trace_path,trace);write(directory/'template_snapshot.json',template)
                parents[case['id']]=trace
                record.update(trace=str(trace_path),trace_sha256=artifacts.sha256_file(trace_path))
                if case.get('expect_rejected'):raise RuntimeError('Expected rejection did not occur')
                stage='build'
                old=json.loads(record_path.read_text(encoding='utf-8')) if record_path.exists() else {}
                if old.get('status')=='failed':
                    attempts=directory/'attempts';attempts.mkdir(exist_ok=True);write(attempts/(uuid4().hex[:12]+'.json'),old)
                if old.get('report') and old.get('measurements') and json.loads(Path(old['measurements']).read_text(encoding='utf-8')).get('ok'):
                    report_path=Path(old['report']);report=json.loads(report_path.read_text(encoding='utf-8'))
                    if not artifacts.verify_manifest(report_path.parent/'artifact_manifest.json')['ok']:raise ValueError('Existing build integrity failed')
                    record.update(old);print('复用已核验构建:',case['id'])
                    measured=json.loads(Path(old['measurements']).read_text(encoding='utf-8'))
                    binding=parameter_checks.source_binding(report,record['trace_sha256'])
                    if measured.get('source')!=binding:
                        recheck=directory/('recheck_'+uuid4().hex[:8]);recheck.mkdir()
                        native=recheck/'observed.sldprt';shutil.copy2(report['saved'],native)
                        s.model=cast(s.app.OpenDoc6(str(native),1,3,'',0,0),'IModelDoc2')
                        if s.model is None or Path(s.model.GetPathName()).resolve()!=native.resolve():raise RuntimeError('Resume source reopen mismatch')
                        norm=schema.validate_instruction(trace['instruction'])
                        validation=validator.validate_model(s.model,norm,compiler.compile_plan(norm))
                        if not validation['ok']:raise RuntimeError('Resume full geometry revalidation failed')
                        measured=parameter_checks.measure(s.model,trace);measured['source']=binding
                        write(recheck/'parameter_measurements.json',measured);s.close_current()
                        record['measurements']=str(recheck/'parameter_measurements.json')
                    if not measured.get('ok'):raise RuntimeError('Resume independent measurements failed')
                else:
                    if case.get('native_seed_report'):
                        from core.parameter_native import build_branch
                        seed=artifacts._inside(ROOT/'output',ROOT/case['native_seed_report'])
                        report=build_branch(seed,case['native_seed_sha256'],trace,s,directory)
                    else:report=builder.build(trace['instruction'],session=s,out_dir=directory)
                    record.update(report=str(Path(report['artifact_dir'])/'build_report.json'),build_id=report['build_id'],design_status=report['delivery_status'])
                    if not report.get('save_ok') or not report['validation']['ok']:raise RuntimeError('Build gate failed')
                    measured=parameter_checks.measure(s.model,trace)
                    measured['source']=parameter_checks.source_binding(report,record['trace_sha256'])
                    write(directory/'parameter_measurements.json',measured)
                    report_path=Path(report['artifact_dir'])/'build_report.json'
                    record.update(report=str(report_path),build_id=report['build_id'],design_status=report['delivery_status'],measurements=str(directory/'parameter_measurements.json'))
                    if not measured['ok']:raise RuntimeError('Independent parameter measurement failed')
                    s.close_current()
                record['status']='built'
                if phase=='all':
                    stage='delivery'
                    from p4_delivery import deliver_case
                    record['delivery']=deliver_case(directory,record,trace,case);record['status']='completed'
            except Exception as exc:
                rejected=stage=='parameters' and isinstance(exc,ValueError) and bool(case.get('expect_rejected'))
                record.update(status='rejected_expected' if rejected else 'failed',stage=stage,error=type(exc).__name__+': '+str(exc))
                s.close_current()
            write(record_path,record);results.append(record);write(output/'batch_result.json',{'schema_version':1,'phase':phase,'cases':results})
            print('批次项目:',case['id'],record['status'],record.get('error',''),flush=True)
        okay=all(x['status'] in ('built','completed','rejected_expected') for x in results)
        result={'schema_version':1,'phase':phase,'ok':okay,'cases':results,'code_at_completion':artifacts.code_provenance()}
        write(output/'batch_result.json',result)
        if phase=='all':
            from core.parameter_delivery import create_pack
            print('P4交付:',json.dumps(create_pack(output),ensure_ascii=False))
        print('批次记录:',output/'batch_result.json');return okay
    finally:
        s.close_current()
        if original:
            try:s.app.ActivateDoc2(original,False,0)
            except Exception:pass

def main():
    p=argparse.ArgumentParser();p.add_argument('batch',type=Path);p.add_argument('--output',type=Path);p.add_argument('--phase',choices=['build','all'],default='all');a=p.parse_args()
    output=(a.output or ROOT/'output/p4_parameter_batch'/uuid4().hex[:12]).resolve()
    if not output.is_relative_to(ROOT/'output'):p.error('Output must stay in project output')
    return 0 if run(a.batch.resolve(),output,a.phase) else 1
if __name__=='__main__':raise SystemExit(main())
