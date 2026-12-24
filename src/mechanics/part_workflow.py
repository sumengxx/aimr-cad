"""M2 build once, resume analysis in fresh attempts, and reassess bound inputs."""
from pathlib import Path
from uuid import uuid4
import shutil
from core import workflow_runner as w
from . import single_part as joint,requirements as r

def create(config,directory):
    inputs=joint.prepare(config);directory=w.inside(w.ROOT/'output',directory)
    directory.mkdir(parents=True,exist_ok=False);w.atomic(directory/'inputs.json',inputs)
    for name,digest in inputs['sources'].items():
        dest=directory/'source'/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(w.ROOT/name,dest)
        if w.sha(dest)!=digest:raise RuntimeError('源文件在准备期间变化')
    w.atomic(directory/'state.json',{'version':1,'input_sha256':w.sha(directory/'inputs.json'),'geometry':None,'attempts':[],'status':'prepared'})
    return directory

def load(directory):
    directory=w.inside(w.ROOT/'output',directory);state=w.read(directory/'state.json');inputs=w.read(directory/'inputs.json')
    if w.sha(directory/'inputs.json')!=state['input_sha256']:raise w.IntegrityError('输入快照已变化')
    issues=joint.verify_inputs(inputs)
    if issues:raise w.IntegrityError('拒绝旧版本继续: '+repr(issues))
    if state['geometry']:
        item=state['geometry']
        w.inside(directory,item['path'])
        if w.sha(item['path'])!=item['sha256']:raise w.IntegrityError('几何凭据变化')
        geometry=w.read(item['path']);w.inside(directory/'build',geometry['native'])
        for receipt in geometry['receipts']:w.inside(directory,receipt['path'])
    if state.get('evidence'):
        item=state['evidence'];w.inside(directory/'analysis',item['path'])
        if w.sha(item['path'])!=item['sha256']:raise w.IntegrityError('分析凭据变化')
    return inputs,state

def geometry_build(session,inputs,directory):
    from core import builder,api_functions as api,validator,section_checks,brep_compare,drawing_requirements
    report=builder.build(inputs['instruction'],session=session,out_dir=directory/'build',preview=True)
    if not report.get('save_ok'):raise RuntimeError('原生建模未保存')
    if report.get('accepted'):
        import importlib.util
        helper=importlib.util.spec_from_file_location('m2_artifact_package',w.ROOT/'tools/package_artifacts_live.py');module=importlib.util.module_from_spec(helper);helper.loader.exec_module(module)
        path=Path(report['artifact_dir'])/'build_report.json'
        if not module.package(path):raise RuntimeError('原生/STEP/STL回读验收未通过')
        report=w.read(path)
    model=session.model;brep_compare._body(model);scan=validator.scan_surfaces(model);dims,_=api.read_part_box_m(model)
    drawing=drawing_requirements.evaluate(inputs['config']['requirements_id'],dims_mm=[v*1000 for v in dims],cylinders=scan['cylinders'],surfaces_verified=scan['complete'],section_observer=lambda o,d:section_checks.trace(model,o,d))
    expected=inputs['catalog']['solid_signature'];volume=api.volume_m3(model)*1e9
    topology=scan['complete'] and scan['faces']==expected['faces'] and scan['planar']==expected['planar_faces'] and scan['cylindrical']==expected['cylindrical_faces'] and abs(volume-expected['volume_mm3'])/expected['volume_mm3']<=1e-6
    status='passed' if report['accepted'] and drawing['ok'] and topology and report.get('artifact_roundtrip',{}).get('status')=='passed' else 'failed' if drawing['verified'] else 'unverified'
    audit={'geometry_status':status,'drawing':drawing,'solid_signature':{'expected':expected,'volume_mm3':volume,'scan':scan,'passed':topology}}
    w.atomic(directory/'geometry_audit.json',audit);w.atomic(directory/'build_result.json',report)
    binding=r.binding(report['saved'],status,build_id=report['build_id']);binding.update(m2_context_sha256=inputs['fingerprint'],geometry_audit_sha256=w.sha(directory/'geometry_audit.json'))
    result={'geometry_status':status,'native':report['saved'],'native_sha256':w.sha(report['saved']),'model_binding':binding,'input_fingerprint':inputs['fingerprint'],
            'receipts':[{'path':str(directory/p),'sha256':w.sha(directory/p)} for p in ('geometry_audit.json','build_result.json')]}
    session.close_current();w.atomic(directory/'geometry.json',result);return result

def evaluate(directory):
    inputs,state=load(directory)
    if not state['geometry']:return {'geometry_status':'unverified','mechanical_status':'not_run','engineering_accepted':False,'findings':['GEOMETRY_NOT_RUN']}
    geometry=w.read(state['geometry']['path']);evidence=None
    if state.get('evidence'):
        item=state['evidence']
        if w.sha(item['path'])!=item['sha256']:raise w.IntegrityError('求解凭据已变化')
        evidence=w.read(item['path'])
        for row in evidence.get('cases',[]):
            for artifact in row.get('artifacts',[]):w.inside(Path(item['path']).parent,artifact['path'])
            for level in row.get('meshes',[]):w.inside(Path(item['path']).parent,level['raw_results_path'])
    return joint.assess(inputs,geometry,evidence)

def execute(directory,*,stop_after_geometry=False):
    """No old analysis can survive a drawing, load, model, or code revision."""
    from bridge.sw_session import SWSession,cast
    from simulation.static_part import solve
    directory=Path(directory).resolve();inputs,state=load(directory)
    if state.get('evidence'):
        old=w.read(state['evidence']['path'])
        if old.get('mechanical_status') in ('passed','failed'):return evaluate(directory)
    if state['geometry']:
        geometry=w.read(state['geometry']['path'])
        if stop_after_geometry or geometry['geometry_status']!='passed' or r.validate(inputs['mechanical'])['requirements_status']!='complete':
            result=joint.assess(inputs,geometry);w.atomic(directory/'assessment.json',result);return result
    with w.lock(w.ROOT/'output/.p6_cad.lock'):
        session=SWSession(visible=True);active=cast(session.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None
        try:
            if not state['geometry']:
                state['status']='building';w.atomic(directory/'state.json',state)
                geometry=geometry_build(session,inputs,directory)
                state['geometry']={'path':str(directory/'geometry.json'),'sha256':w.sha(directory/'geometry.json')};state['status']='geometry_'+geometry['geometry_status'];w.atomic(directory/'state.json',state)
            else:geometry=w.read(state['geometry']['path'])
            first=joint.assess(inputs,geometry)
            if stop_after_geometry or geometry['geometry_status']!='passed' or r.validate(inputs['mechanical'])['requirements_status']!='complete':
                w.atomic(directory/'assessment.json',first);return first
            if first['findings']:raise w.IntegrityError('几何或输入凭据失效: '+repr(first['findings']))
            attempt=directory/'analysis'/uuid4().hex[:12];state['attempts'].append(str(attempt));state['status']='analyzing';w.atomic(directory/'state.json',state)
            data=solve(session,inputs,geometry,attempt)
            state['evidence']={'path':str(attempt/'evidence.json'),'sha256':w.sha(attempt/'evidence.json')};state['status']='analysis_'+data['mechanical_status'];w.atomic(directory/'state.json',state)
            assessment=evaluate(directory);w.atomic(directory/'assessment.json',assessment);return assessment
        except Exception as exc:
            state.update(status='interrupted_or_failed',error=str(exc));w.atomic(directory/'state.json',state);raise
        finally:
            session.close_current()
            if original:session.app.ActivateDoc2(original,False,0)
