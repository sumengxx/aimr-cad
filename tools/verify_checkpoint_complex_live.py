"""Real suffix recovery through multi-position side holes, threads, pattern and deferred fillet."""
import json
import site
import sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession
from core import api_functions as api,artifacts,artifact_geometry,builder,checkpoints,thread_checks
from core.errors import BuildError


def main():
    output=ROOT/'output/p2_checkpoint_complex_live'/uuid4().hex[:12]
    instruction={'version':'2.0','unit':'mm','name':'P2复杂恢复回归件',
        'review_reasons':['恢复回归件，不作为设计交付'],
        'features':[
            {'id':'F1','op':'extrude','plane':'front','profile':{'type':'rect','x':0,'y':0,'w':60,'h':40},'depth':12},
            {'id':'H1','op':'hole','on':'F1.top','diameter':6,'positions':[[15,20],[45,20]],'depth':8,'through':False},
            {'id':'TH1','op':'hole','on':'F1.top','type':'threaded','spec':'M6','positions':[[30,20]],'depth':8,'thread_depth':6,'through':False},
            {'id':'SIDE','op':'hole','plane':'right','start_offset':0,'diameter':3,'positions':[[10,6],[30,6]],'depth':5,'through':False},
            {'id':'P1','op':'pattern','type':'linear','source':['H1'],'direction':'x','count':2,'spacing':8},
            {'id':'FIL1','op':'fillet','target':'F1.top_edges','radius':2}]}
    session=SWSession(visible=True);original=builder._step;original_pattern=api.linear_pattern
    injected=[]
    def fail_pattern(*args,**kwargs):
        injected.append(True)
        raise RuntimeError('P2_COMPLEX_INJECTED_PATTERN_FAILURE')
    api.linear_pattern=fail_pattern
    try:
        failed=builder.build(instruction,session=session,out_dir=output)
        if not injected or failed['delivery_status']!='failed':
            raise RuntimeError('Injected pattern failure was not rejected by delivery gate')
    finally:
        api.linear_pattern=original_pattern;session.close_current()
    manifests=list((output/'_checkpoints').rglob('checkpoint.json'))
    candidates=[p for p in manifests if json.loads(p.read_text(encoding='utf-8'))['label']=='before_P1']
    if len(candidates)!=1:raise RuntimeError('Multi-position hole prefix was not persisted')
    manifest=candidates[0];source_hash=artifacts.sha256_file(manifest.parent/'model.sldprt')
    steps=[]
    def trace(model,name,fn):steps.append(name);return original(model,name,fn)
    builder._step=trace
    try:
        resumed=builder.build(instruction,session=session,out_dir=output,resume_from=manifest)
        for fid in ['F1','H1','TH1','SIDE']:
            if any('/'+fid+' ' in step for step in steps):raise RuntimeError('Upstream feature was recreated: '+fid)
        if not resumed['validation']['ok']:raise RuntimeError('Recovered geometry validation failed')
        recovered_state=checkpoints.snapshot(session.model);thread_observation=thread_checks.scan(session.model)
        session.close_current();builder._step=original
        fresh=builder.build(instruction,session=session,out_dir=output)
        comparison=artifact_geometry.compare_snapshots(recovered_state,checkpoints.snapshot(session.model))
        if not comparison['ok'] or not fresh['validation']['ok']:raise RuntimeError('Fresh and recovered results differ')
        if artifacts.sha256_file(manifest.parent/'model.sldprt')!=source_hash:raise RuntimeError('Source checkpoint changed')
        if not thread_observation['complete'] or len(thread_observation['threads'])!=1:
            raise RuntimeError('Recovered annotation unavailable')
        evidence={'ok':True,'checkpoint':str(manifest),'resumed_steps':steps,
            'protected_prefix':resumed['resumed_from']['completed_ids'],
            'comparison_with_fresh_build':comparison,'thread_observation':thread_observation,
            'resumed_report':str(Path(resumed['artifact_dir'])/'build_report.json'),
            'fresh_report':str(Path(fresh['artifact_dir'])/'build_report.json'),
            'source_checkpoint_unchanged':True,'scope':'tested combination of side holes, threaded hole, linear pattern and deferred top fillet'}
        output.mkdir(exist_ok=True)
        path=output/'recovery_evidence.json';path.write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(evidence,ensure_ascii=False,indent=2));print('复杂恢复证据:',path)
    finally:
        builder._step=original;session.close_current()


if __name__=='__main__':main()
