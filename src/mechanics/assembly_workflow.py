"""Bounded M3 assembly workflow with immutable attempts and dependency binding."""
import shutil
from pathlib import Path
from uuid import uuid4
from core import workflow_runner as w
from . import assembly_contract as contract

def create(config,directory):
    inputs=contract.prepare(config);directory=w.inside(w.ROOT/'output',directory);directory.mkdir(parents=True,exist_ok=False);w.atomic(directory/'inputs.json',inputs)
    for name,digest in inputs['sources'].items():
        target=directory/'source'/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(w.ROOT/name,target)
        if w.sha(target)!=digest:raise w.IntegrityError('准备时源文件变化')
    for f in inputs['files']:
        name=Path(f['path']).relative_to(w.ROOT);target=directory/'input_files'/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(f['path'],target)
        if w.sha(target)!=f['sha256']:raise w.IntegrityError('准备时输入变化')
    w.atomic(directory/'state.json',{'version':1,'inputs_sha256':w.sha(directory/'inputs.json'),'geometry':None,'attempts':[],'status':'prepared'});return directory

def load(directory):
    directory=w.inside(w.ROOT/'output',directory);state=w.read(directory/'state.json');inputs=w.read(directory/'inputs.json')
    if w.sha(directory/'inputs.json')!=state['inputs_sha256'] or contract.verify_inputs(inputs):raise w.IntegrityError('M3 输入或代码已变化，拒绝复用旧分析')
    for key,sub in [('geometry','build'),('evidence','analysis')]:
        if state.get(key):
            item=state[key];w.inside(directory/sub,item['path'])
            if w.sha(item['path'])!=item['sha256']:raise w.IntegrityError(key+' 凭据变化')
    return inputs,state

def evaluate(directory):
    directory=Path(directory).resolve();inputs,state=load(directory)
    if not state.get('geometry'):return {'geometry_status':'unverified','mechanical_status':'not_run','engineering_accepted':False,'findings':['GEOMETRY_NOT_RUN']}
    geometry=w.read(state['geometry']['path']);evidence=w.read(state['evidence']['path']) if state.get('evidence') else None
    for f in geometry['artifacts']:w.inside(directory/'build',f['path'])
    if evidence:
        for row in evidence.get('cases',[]):
            for level in row.get('meshes',[]):
                for f in level.get('artifacts',[]):w.inside(Path(state['evidence']['path']).parent,f['path'])
                for key in ('analysis_native','raw_results_path'):w.inside(Path(state['evidence']['path']).parent,level[key])
    return contract.assess(inputs,geometry,evidence)

def execute(directory,*,stop_after_geometry=False):
    from bridge.sw_session import SWSession,cast
    from simulation import assembly_static as backend
    directory=Path(directory).resolve();inputs,state=load(directory)
    if state.get('evidence') and w.read(state['evidence']['path']).get('mechanical_status') in ('passed','failed'):return evaluate(directory)
    if state.get('geometry') and (stop_after_geometry or w.read(state['geometry']['path'])['geometry_status']!='passed'):return evaluate(directory)
    with w.lock(w.ROOT/'output/.p6_cad.lock'):
        session=SWSession(visible=False);active=cast(session.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
        try:
            if session.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN: M3会话隔离要求不打开其他文档')
            if not state.get('geometry'):
                geometry=backend.build(session,inputs,directory/'build');state['geometry']={'path':str(directory/'build/geometry.json'),'sha256':w.sha(directory/'build/geometry.json')};state['status']='geometry_'+geometry['geometry_status'];w.atomic(directory/'state.json',state)
            else:geometry=w.read(state['geometry']['path'])
            first=contract.assess(inputs,geometry)
            if stop_after_geometry or geometry['geometry_status']!='passed' or first['findings']:w.atomic(directory/'assessment.json',first);return first
            attempt=directory/'analysis'/uuid4().hex[:12];state['attempts'].append(str(attempt));state['status']='analyzing';w.atomic(directory/'state.json',state)
            evidence=backend.solve(session,inputs,geometry,attempt);state['evidence']={'path':str(attempt/'evidence.json'),'sha256':w.sha(attempt/'evidence.json')};state['status']='analysis_'+evidence['mechanical_status'];w.atomic(directory/'state.json',state)
            result=evaluate(directory);w.atomic(directory/'assessment.json',result);return result
        finally:
            session.close_current()
            if title:session.app.ActivateDoc2(title,False,0)
