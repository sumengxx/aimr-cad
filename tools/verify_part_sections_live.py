"""Reopen only isolated native copies and evaluate independent drawing section probes."""
import json
import shutil
import site
import sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,compiler,drawing_requirements,execution,section_checks,thread_checks,validator


def main():
    session=SWSession(visible=True);original=cast(session.app.ActiveDoc,'IModelDoc2')
    title=original.GetTitle() if original is not None else None
    try:
        for argument in sys.argv[1:]:
            report_path=Path(argument).resolve();report=json.loads(report_path.read_text(encoding='utf-8'))
            instruction=json.loads((report_path.parent/'instruction.json').read_text(encoding='utf-8'))
            output=ROOT/'output/p1_p2_closeout'/uuid4().hex[:12];output.mkdir(exist_ok=False)
            source=Path(report['saved']);digest=artifacts.sha256_file(source)
            target=output/'observed.sldprt';shutil.copy2(source,target)
            model=cast(session.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2')
            if model is None or Path(model.GetPathName()).resolve()!=target:raise RuntimeError('Wrong native copy')
            try:
                api.rebuild(model)
                observed_surfaces=validator.scan_surfaces(model)
                result=drawing_requirements.evaluate(instruction['requirements_id'],
                    dims_mm=execution.model_state(model)['dims_mm'],cylinders=observed_surfaces['cylinders'],
                    surfaces_verified=observed_surfaces['complete'],section_observer=lambda origin,direction:section_checks.trace(model,origin,direction),
                    thread_observer=lambda:thread_checks.scan(model))
                selected=[r for r in result['checks'] if r['expected']['metric'] in ('ray_group','cosmetic_thread_group')]
                for row in selected:
                    print(row['id'],row['status'],flush=True)
                    for p in row['actual'].get('probes',[]):
                        if p['status']!='passed':print(json.dumps(p,ensure_ascii=False),flush=True)
                if artifacts.sha256_file(source)!=digest:raise RuntimeError('Source modified')
                evidence={'source_report':str(report_path),'source_native_sha256':digest,
                          'requirements_revision':result['revision'],'checks':selected,'source_unchanged':True,
                          'threads':thread_checks.scan(model),'verifier_code':artifacts.code_provenance()}
                evidence['fillets']=[]
                for feature_spec in instruction['features']:
                    if feature_spec['op']!='fillet':continue
                    f=cast(cast(model,'IPartDoc').FeatureByName(feature_spec['id']),'IFeature')
                    if f is None:
                        evidence['fillets'].append({'id':feature_spec['id'],'error':'Feature missing'})
                        continue
                    try:
                        data=cast(f.GetDefinition(),'ISimpleFilletFeatureData2')
                        evidence['fillets'].append({'id':feature_spec['id'],
                            'radius_mm':data.DefaultRadius*1000,'selected_edge_count':data.GetEdgeCount()})
                    except Exception as exc:evidence['fillets'].append({'id':feature_spec['id'],'error':str(exc)})
                print('螺纹独立回读:',json.dumps(evidence['threads'],ensure_ascii=False))
                (output/'section_verification.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
                print('剖面实测:',output/'section_verification.json')
            finally:session.app.CloseDoc(model.GetTitle())
    finally:
        if title:session.app.ActivateDoc3(title,False,0,0)


if __name__=='__main__':main()
