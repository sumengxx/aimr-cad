"""Add one finer solve to two immutable identical-source preload levels."""
import argparse,contextlib,json,shutil,site,sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w
from mechanics.bolted_probe import audit,convergence,POLICY
from probe_m3_bolt_live import run,source_manifest
from m3_bolt_refinement_report import collect
from m3_native_guard import require_clear

def main():
    require_clear(ROOT)
    parser=argparse.ArgumentParser();parser.add_argument('--native-pid',type=int,required=True);options=parser.parse_args()
    if options.native_pid<=0:raise ValueError('NATIVE_PID_REQUIRED')
    plan_path=ROOT/'examples/m3_bolt_outer_edges_preload_finer_plan.json';plan=w.read(plan_path)
    if plan['policy']!=POLICY:raise ValueError('PINNED_POLICY_CHANGED')
    seed=ROOT/plan['reuse_batch'];collect([str(seed.relative_to(ROOT))],[]);old=w.read(seed/'batch.json');case=plan['cases'][0]
    binding=source_manifest();digest=w.digest(binding)
    rows=[];args=None
    for size in plan['mesh_sizes_mm'][:2]:
        candidates=[r for r in old['attempts'] if r['case']==case['id'] and r['mesh_mm']==size]
        if len(candidates)!=1:raise ValueError('REUSE_LEVEL_AMBIGUOUS')
        row=candidates[0];e=w.read(Path(row['path']))
        expected={'ux':case['ux'],'mu':case['mu'],'preload':case['preload'],'mesh':size,'contact_option':plan['contact_option'],'coupling':plan['coupling'],'boundary_variant':plan['boundary_variant'],'global_contact_type':plan['global_contact_type'],'skip_pre_save':plan['skip_pre_save']}
        if row['audit']['numerical_status']!='passed' or e['sources_digest']!=digest or any(e['arguments'].get(k)!=v for k,v in expected.items()):raise ValueError('REUSE_NOT_IDENTICAL_VALID_SOURCE_AND_INPUT')
        if Path(e['arguments']['parts_from']).resolve()!=(ROOT/plan['parts_from']).resolve():raise ValueError('REUSE_GEOMETRY_INPUT')
        if any(w.sha(ROOT/plan['parts_from']/(name+'.sldprt'))!=record['sha256'] for name,record in e['reused_parts'].items()):raise ValueError('REUSE_GEOMETRY_SOURCE_DRIFT')
        rows.append({**row,'reused_from':str(seed/'batch.json'),'reused_from_sha256':w.sha(seed/'batch.json')});args=e['arguments']
    out=ROOT/'output/m3_bolt_probe/batches'/uuid4().hex[:12];out.mkdir(parents=True);shutil.copy2(__file__,out/'batch_source.py');w.atomic(out/'plan.json',plan)
    data={'plan_sha256':w.sha(out/'plan.json'),'runner_sha256':w.sha(__file__),'started_at':w.now(),'accepted':False,'reuse_disclosed':True,'attempts':rows};w.atomic(out/'batch.json',data);print('BATCH',out,flush=True)
    ep=ROOT/'output/m3_bolt_probe'/uuid4().hex[:12]/'evidence.json'
    values=SimpleNamespace(**{**args,'mesh':plan['mesh_sizes_mm'][2],'expected_native_pid':options.native_pid,
                             'expected_sources_digest':digest,'evidence_directory':str(ep.parent)})
    with (out/'new_fine_level.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):code=run(values)
    e=w.read(ep);r=ep.parent/'raw_results.json'
    from run_m3_bolt_probe_batch import receipt_errors
    failures=receipt_errors(ep,e,values,digest)
    if type(code) is not int or code!=0:failures.append('PROBE_RUNTIME_FAILURE')
    if source_manifest()!=binding:failures.append('PINNED_SOURCE_CHANGED')
    a=audit(e,w.read(r)) if not failures else {'numerical_status':'unverified','errors':[],'pending':failures}
    rows.append({'case':case['id'],'mesh_mm':values.mesh,'path':str(ep),'sha256':w.sha(ep),'sources_digest':e['sources_digest'],'exit_code':code,'audit':a,'reused_from':None})
    data['source_versions_consistent']=all(r['sources_digest']==digest for r in rows);data['convergence']={case['id']:convergence(rows)};data['numerical_status']='passed' if data['source_versions_consistent'] and not data['convergence'][case['id']] else 'failed';data['finished_at']=w.now();w.atomic(out/'batch.json',data);print(data['numerical_status'],data['convergence'],ep,flush=True)
    return data['numerical_status']!='passed'
if __name__=='__main__':raise SystemExit(main())
