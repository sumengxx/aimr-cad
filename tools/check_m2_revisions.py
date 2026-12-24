"""Real-run invalidation controls; edit copies only, never rebind FEA as a new solve."""
import copy,json,shutil,subprocess,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from mechanics import part_workflow as flow,single_part as joint

def main():
    out=ROOT/'output/m2_revision_controls'/uuid4().hex[:12];out.mkdir(parents=True);rows=[]
    base=ROOT/'output/m2_single_part/nominal_run2';inputs,state=flow.load(base);geometry=w.read(state['geometry']['path']);evidence=w.read(state['evidence']['path'])
    if flow.evaluate(base)['mechanical_status']!='passed':raise RuntimeError('正例未通过')
    resume=w.read(base/'resume_baseline.json')
    reused=resume['native_sha256']==geometry['native_sha256'] and resume['geometry_receipt_sha256']==state['geometry']['sha256'] and resume['build_id']==geometry['model_binding']['build_id'] and resume['analysis_attempts_before']==0 and len(state['attempts'])==1
    rows.append({'label':'geometry_checkpoint_reused_without_rebuild','ok':reused})
    for label,expected in (('overload_run1','STALE_ANALYSIS'),('wrong_bore_run1','GEOMETRY_NOT_PASSED')):
        target=ROOT/'output/m2_single_part'/label;new_inputs,new_state=flow.load(target);new_geometry=w.read(new_state['geometry']['path']);verdict=joint.assess(new_inputs,new_geometry,evidence)
        codes=[item['code'] if isinstance(item,dict) else item for item in verdict['findings']]
        rows.append({'label':'old_evidence_on_'+label,'ok':verdict['mechanical_status']=='unverified' and expected in codes,'findings':codes})
    try:flow.load(ROOT/'output/m2_single_part/nominal_run1')
    except w.IntegrityError as exc:rows.append({'label':'old_code_revision_refused','ok':True,'reason':str(exc)})
    else:rows.append({'label':'old_code_revision_refused','ok':False})
    # Isolate the file guard from FEA. These copied inputs are never assessed as
    # engineering results; only verify_inputs is called before and after edits.
    original_files={Path(item['path']).name:item for item in inputs['files']}
    definitions=[('drawing','m2_sleeve.svg'),('catalog','m2_sleeve_a.json'),('instruction','m2_sleeve_instruction.json'),('material','m2_sleeve_mechanics.json'),('force','m2_sleeve_mechanics.json'),('limits','m2_sleeve_mechanics.json'),('boundary','m2_sleeve.json')]
    for label,name in definitions:
        packet=copy.deepcopy(inputs);item=original_files[name];target=out/label/name;target.parent.mkdir();shutil.copy2(item['path'],target)
        record=next(row for row in packet['files'] if row['path']==item['path']);record['path']=str(target);packet['fingerprint']=w.digest({k:v for k,v in packet.items() if k!='fingerprint'})
        before=joint.verify_inputs(packet)
        if label=='drawing':target.write_text(target.read_text(encoding='utf-8')+'\n<!-- changed revision control -->',encoding='utf-8')
        else:
            data=w.read(target)
            if label=='catalog':data['checks'][0]['value_mm']=22
            elif label=='instruction':data['features'][1]['diameter']=11
            elif label=='material':data['material']['E_Pa']=185e9
            elif label=='force':data['cases'][0]['force_N'][2]=-1200
            elif label=='limits':data['cases'][0]['limits']['max_von_mises_Pa']=25e6
            elif label=='boundary':data['targets']['end_b']['coordinate_m']=.061;data['targets']['end_b']['center_m'][2]=.061
            w.atomic(target,data)
        after=joint.verify_inputs(packet);rows.append({'label':label+'_disk_revision_invalidates','ok':not before and 'DRAWING_OR_REQUIREMENTS_CHANGED' in after,'before':before,'after':after,'file_guard_only':True})
    for label,expected in (('nominal_run2',0),('wrong_bore_run1',3)):
        directory=ROOT/'output/m2_single_part'/label;before=w.sha(directory/'state.json')
        run=subprocess.run([sys.executable,'-X','utf8','run_m2.py','resume','--directory',str(directory)],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
        (out/(label+'_resume.log')).write_text(run.stdout+run.stderr,encoding='utf-8')
        rows.append({'label':label+'_resume_no_new_CAD','ok':run.returncode==expected and '[SWSession]' not in run.stdout and w.sha(directory/'state.json')==before,'exit_code':run.returncode})
    if w.sha(geometry['native'])!=geometry['native_sha256']:raise RuntimeError('原始模型已变化')
    result={'kind':'invalidation_controls','solver_run':False,'ok':all(row['ok'] for row in rows),'controls':rows,'real_evidence_sha256':w.sha(state['evidence']['path']),'native_sha256':geometry['native_sha256']}
    w.atomic(out/'controls.json',result);w.atomic(out.parent/'latest.json',{'path':str(out/'controls.json')});print(json.dumps(result,ensure_ascii=False,indent=2));raise SystemExit(not result['ok'])

if __name__=='__main__':main()
