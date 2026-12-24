"""P4 same-version delivery stages; design-review gates are never waived."""
import json
from pathlib import Path
from uuid import uuid4
from core import artifacts
from drawing.parameter_drawing import draw,DRAWING_REVISION,verify_relocation

def deliver_case(directory,record,trace,case):
    from package_artifacts_live import package
    report_path=Path(record['report']);report=json.loads(report_path.read_text(encoding='utf-8'))
    if report.get('artifact_roundtrip',{}).get('status')!='passed':
        if not package(report_path):raise RuntimeError('Same-batch native/STEP/STL roundtrip failed')
        report=json.loads(report_path.read_text(encoding='utf-8'))
    if not artifacts.verify_manifest(report['artifact_manifest'])['ok']:raise RuntimeError('Delivery source integrity failed')
    previous=record.get('delivery',{}).get('drawing',{})
    if previous.get('status')=='passed' and previous.get('drawing_revision')==DRAWING_REVISION:
        evidence=Path(previous['saved']).parent/'drawing_evidence.json'
        if not evidence.is_file():raise ValueError('Prior drawing evidence missing')
        drawing=json.loads(evidence.read_text(encoding='utf-8'))
        for key in ('saved','pdf','model'):
            if artifacts.sha256_file(drawing[key])!=previous['files_sha256'][key]:raise ValueError('Prior drawing file changed')
        if drawing['source_build_id']!=record['build_id'] or drawing['parameter_trace_sha256']!=record['trace_sha256']:raise ValueError('Drawing version mismatch')
    elif case.get('drawing'):
        drawing=draw(report,trace,directory/('engineering_'+uuid4().hex[:10]))
    else:drawing={'status':'not_requested'}
    if drawing['status']=='passed':
        drawing['files_sha256']={key:artifacts.sha256_file(drawing[key]) for key in ('saved','pdf','model')}
        previous_relocation=previous.get('relocation',{})
        if previous_relocation.get('source_drawing_sha256')==drawing['files_sha256']['saved']:
            if any(artifacts.sha256_file(previous_relocation[key])!=previous_relocation['files_sha256'][key] for key in ('drawing','model')):raise ValueError('Relocation evidence changed')
            drawing['relocation']=previous_relocation
        else:drawing['relocation']=verify_relocation(drawing,directory/('relocation_'+uuid4().hex[:10]))
    return {'roundtrip':'passed','drawing':drawing,'design_status':report['delivery_status'],
            'scope':'Workflow verification is separate from product design approval'}
