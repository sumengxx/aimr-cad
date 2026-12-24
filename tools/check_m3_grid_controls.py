"""Counterfactual copies of actual grid evidence; never edit real studies."""
import copy,math,shutil,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w
from assess_m3_bolt_freebody import assess

def main():
    base=ROOT/'output/m3_bolt_probe/ba9694b8df15';e=w.read(base/'evidence.json');r=w.read(base/'raw_results.json');contract=w.read(ROOT/'examples/m3_bolt_freebody_evidence_contract.json');out=ROOT/'output/m3_bolt_probe/grid_controls'/uuid4().hex[:12];out.mkdir(parents=True);shutil.copy2(__file__,out/'tool_source.py')
    if assess(base/'evidence.json',contract)['diagnostic_status']!='passed':raise ValueError('BASELINE_NOT_VALID_FOR_GRID_CONTROLS')
    cases=['transverse','fixture','normal','missing_grid','overlap','unprepared','raw_binding','wrong_plane'];rows=[]
    for name in cases:
        d=out/name;d.mkdir();a=copy.deepcopy(e);b=copy.deepcopy(r);shutil.copy2(base/'geometry_partition.json',d/'geometry_partition.json')
        if name in ('transverse','fixture','normal'):
            key='top' if name=='fixture' else 'upper';g=b['boundaries'][key]['freebody'];g[2 if name=='normal' else 0]+=3.;g[3]=math.hypot(*g[:3])
        elif name=='missing_grid':del b['boundaries']['upper']['freebody']
        elif name=='overlap':b['boundaries']['top']['nodes'].extend(b['boundaries']['upper']['nodes'][:4])
        elif name=='unprepared':a['compute_free_body']=False
        elif name=='wrong_plane':a['face_proofs']['upper']['z-']['normal']=[1.,0.,0.]
        w.atomic(d/'raw_results.json',b)
        if name!='raw_binding':a['artifacts']['raw_results.json']=w.sha(d/'raw_results.json')
        else:
            b['boundaries']['upper']['freebody'][0]+=3.;w.atomic(d/'raw_results.json',b)
        w.atomic(d/'evidence.json',a);result=assess(d/'evidence.json',contract);rejected=result['diagnostic_status']!='passed';rows.append({'control':name,'rejected':rejected,'result':result})
    receipt={'scope':'counterfactual_fault_controls','engineering_accepted':False,'created_at':w.now(),'baseline_evidence_sha256':w.sha(base/'evidence.json'),'tool_sha256':w.sha(__file__),'count':len(rows),'ok':all(r['rejected'] for r in rows),'controls':rows};w.atomic(out/'controls.json',receipt);print(out,receipt['ok'],len(rows));return not receipt['ok']
if __name__=='__main__':raise SystemExit(main())
