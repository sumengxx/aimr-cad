"""Verify and package numerical probe evidence without granting formal acceptance."""
import argparse,copy,gc,html,math,shutil,site,sys,traceback
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile,ZIP_DEFLATED
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w
from mechanics.bolted_probe import audit,convergence

def verify(folder,evidence,*,sources=True):
    errors=[]
    for name,digest in evidence.get('artifacts',{}).items():
        path=w.inside(folder,folder/name)
        if not path.is_file() or w.sha(path)!=digest:errors.append('ARTIFACT_MISMATCH:'+name)
    if evidence.get('stage')=='completed' and not any(p.suffix.lower()=='.cwr' and p.stat().st_size for p in folder.iterdir() if p.is_file()):errors.append('CWR_MISSING')
    if sources:
        expected_volume=(.02*.02-math.pi*.003**2)*.005
        for name,z in [('lower',0.),('upper',.005)]:
            geometry=evidence.get('geometry',{}).get(name,{})
            expected_transform=[1.,0,0,0,1.,0,0,0,1.,0,0,z,1.,0,0,0]
            actual_transform=geometry.get('transform',[])
            if len(actual_transform)!=16 or max(abs(a-b) for a,b in zip(actual_transform,expected_transform))>1e-12 or abs(geometry.get('volume_m3',0.)-expected_volume)>1e-12:errors.append('GEOMETRY_MISMATCH:'+name)
            bounds=geometry.get('bounds_m',[])
            if len(bounds)!=6 or max(abs(a-b) for a,b in zip(bounds,[-.01,-.01,0.,.01,.01,.005]))>1e-9:errors.append('LOCAL_BOUNDS_MISMATCH:'+name)
            props=evidence.get('materials',{}).get(name,{})
            if props!={'unit':0,'model':0,'properties':{'EX':2e11,'NUXY':.3,'DENS':7800.,'SIGYLD':2.5e8}}:errors.append('MATERIAL_MISMATCH:'+name)
        if evidence.get('options')!={'SolverType':7,'UseSoftSpring2':False,'UseInertialRelief2':False,'LargeDisplacement2':False,'NoPenetration2':True}:errors.append('OPTIONS_MISMATCH')
        args=evidence['arguments'];contact={'ContactSetType':0,'Options':1,'IncludeFriction2':args['mu']>0,'FrictionValue':args['mu'],'State':0}
        if evidence.get('contact')!=contact or evidence.get('contact_after_bolt')!=contact:errors.append('CONTACT_SETUP_MISMATCH')
        bolt=evidence.get('bolt',{})
        for key,value in {'BoltUnit':0,'BoltType':0,'HeadDiameterValue':10.,'NutDiameterUnit':0,'NutDiameterValue':10.,'BoltShankDiameterUnit':0,'BoltShankDiameterValue':5.,'PreLoadForceType':0,'PreLoadForceValue':args['preload'],'MaterialSource':1,'MaterialType':0,'MaterialUnit':0,'YoungModulus':2e11,'PoissonsRatio':.3,'IncludeTightFit':False}.items():
            if bolt.get(key)!=value:errors.append('BOLT_SETUP_MISMATCH:'+key)
    if sources:
        source_path=folder/'sources.json'
        if not source_path.is_file():errors.append('SOURCE_MANIFEST_MISSING')
        else:
            manifest=w.read(source_path)
            if w.digest(manifest)!=evidence.get('sources_digest'):errors.append('SOURCE_DIGEST_MISMATCH')
            for name,digest in manifest.items():
                path=w.inside(folder/'source',folder/'source'/name)
                if not path.is_file() or w.sha(path)!=digest:errors.append('SOURCE_SNAPSHOT_MISMATCH:'+name)
                current=w.inside(ROOT,ROOT/name)
                if not current.is_file() or w.sha(current)!=digest:errors.append('CURRENT_SOURCE_STALE:'+name)
            if not set(w.sources())<=set(manifest):errors.append('CURRENT_SOURCE_INVENTORY_CHANGED')
    return errors

def load(batch_path):
    path=Path(batch_path).resolve();batch=w.read(path);plan=w.read(path.parent/'plan.json')
    if w.sha(path.parent/'plan.json')!=batch['plan_sha256']:raise ValueError('PLAN_CHANGED')
    if w.sha(path.parent/'batch_source.py')!=batch['runner_sha256']:raise ValueError('RUNNER_CHANGED')
    data=[]
    for row in batch['attempts']:
        p=Path(row['path']);e=w.read(p)
        if w.sha(p)!=row['sha256']:raise ValueError('EVIDENCE_CHANGED')
        failures=verify(p.parent,e)
        raw_path=p.parent/'raw_results.json';raw=w.read(raw_path) if raw_path.is_file() else None
        if raw is None:
            if e.get('solver_error') in (None,0):failures.append('RAW_RESULTS_MISSING_WITHOUT_SOLVER_FAILURE')
            a={'numerical_status':'unverified','errors':[],'pending':['NO_RAW_RESULTS']}
        else:a=audit(e,raw,plan['policy'])
        if a!=row['audit']:failures.append('AUDIT_CHANGED')
        data.append((row,p,e,raw,a,failures))
    return path,batch,plan,data

def fresh(batch_path,kind):
    out=Path(batch_path).resolve().parent/kind/uuid4().hex[:12];out.mkdir(parents=True);return out

def controls(batch_path):
    path,batch,plan,data=load(batch_path);out=fresh(path,'controls');result={'accepted':False,'tool_sha256':w.sha(__file__),'batch_sha256':w.sha(path),'items':[]}
    row,p,e,raw,original,failures=next(x for x in data if x[0]['case']=='positive_displacement')
    if failures or original['numerical_status']!='passed':raise ValueError('CONTROL_BASE_INVALID')
    def reaction(x,y):y['reaction'][1]+=10
    def moment(x,y):y['reaction'][6]+=.01
    def axial(x,y):x['connector_forces'][6]+=100;x['connector_forces'][7]+=100
    def friction_missing(x,y):y['boundaries']['upper']['forces'].pop('friction')
    def coefficient(x,y):x['arguments']['mu']=0.
    def reversed_drive(x,y):x['arguments']['ux']*=-1
    def friction_excess(x,y):y['boundaries']['upper']['forces']['friction']=[-1000.,0.,0.,1000.]
    def bad_mesh(x,y):x['mesh']['worst_jacobian']=11.
    def stress(x,y):x['stress'][3]=2e8
    def fake_bolt(x,y):x['connector_forces'][3]*=2
    def missing_node(x,y):y['boundaries']['upper']['displacements']['x']=[]
    for name,fn,expected in [
        ('reaction',reaction,'GLOBAL_FORCE_IMBALANCE'),('moment',moment,'GLOBAL_MOMENT_IMBALANCE'),
        ('axial',axial,'AXIAL_BOLT_CONTACT_PATH'),('friction_missing',friction_missing,'FRICTION_RESULT_MISSING'),
        ('coefficient',coefficient,'ZERO_FRICTION_PATH'),('direction',reversed_drive,'RELATIVE_SLIP_NOT_DEMONSTRATED'),
        ('coulomb',friction_excess,'COULOMB_BOUND'),('mesh',bad_mesh,'MESH_JACOBIAN'),
        ('stress',stress,'STRESS_LIMIT'),('bolt_resultant',fake_bolt,'RESULTS_UNREADABLE'),('node',missing_node,'RESULTS_UNREADABLE')]:
        ee,rr=copy.deepcopy(e),copy.deepcopy(raw);fn(ee,rr);a=audit(ee,rr,plan['policy']);codes=a['errors']+a['pending'];passed=expected in codes and not a['engineering_accepted']
        fault=out/(name+'.json');w.atomic(fault,{'evidence':ee,'raw':rr,'audit':a})
        result['items'].append({'id':name,'expected':expected,'observed':codes,'ok':passed,'fault_path':str(fault),'sha256':w.sha(fault)})
    ee=copy.deepcopy(e);key=next(k for k in ee['artifacts'] if k.lower().endswith('.cwr'));ee['artifacts'][key]='0'*64
    errors=verify(p.parent,ee,sources=False);result['items'].append({'id':'cwr_hash','ok':'ARTIFACT_MISMATCH:'+key in errors,'observed':errors})
    ee=copy.deepcopy(e);ee['artifacts']['nonexistent_control.cwr']='0'*64;errors=verify(p.parent,ee,sources=False)
    result['items'].append({'id':'cwr_missing','ok':'ARTIFACT_MISMATCH:nonexistent_control.cwr' in errors,'observed':errors})
    ee=copy.deepcopy(e);ee['sources_digest']='0'*64;errors=verify(p.parent,ee)
    result['items'].append({'id':'source_binding','ok':'SOURCE_DIGEST_MISMATCH' in errors,'observed':errors})
    result['ok']=all(x['ok'] for x in result['items']);w.atomic(out/'controls.json',result);print(out,result['ok'],len(result['items']),flush=True);return result['ok']

def reopen(batch_path,*,read_connector=True):
    from bridge.sw_session import SWSession,cast
    from simulation import runtime as sim
    from simulation.static_benchmark import array_result
    from simulation.assembly_static import array,node_data
    from probe_m3_bolt_live import faces
    path,batch,plan,data=load(batch_path);out=fresh(path,'reopen');shutil.copy2(__file__,out/'tool_source.py');receipt={'accepted':False,'read_only':True,'solver_run':False,'batch_sha256':w.sha(path),'studies':[],'failed_attempts':[],'tool_sha256':w.sha(__file__),'ok':False,'scope_completed':False,'pending':[] if read_connector else ['SAVED_CONNECTOR_FORCE_API_NOT_RETURNED']};s=None;owned=set()
    def progress(row,stage):
        w.atomic(out/'progress.json',{'case':row['case'],'mesh_mm':row['mesh_mm'],'path':row['path'],'stage':stage,'time':w.now(),'completed_studies':len(receipt['studies'])});print('READ',row['case'],row['mesh_mm'],stage,flush=True)
    with w.lock(ROOT/'output/.p6_cad.lock'):
      try:
        s=SWSession(visible=True)
        if s.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        for row,p,e,raw,a,failures in data:
            if failures:raise ValueError(str(failures))
            progress(row,'open')
            folder=p.parent;native=folder/'bolt.sldasm';expected={name:w.sha(folder/name) for name in e['artifacts']};owned={native.resolve(),(folder/'lower.sldprt').resolve(),(folder/'upper.sldprt').resolve()}
            m=cast(s.app.OpenDoc6(str(native),2,3,'',0,0),'IModelDoc2');s.model=m
            if m is None:raise ValueError('REOPEN_FAILED')
            s.app.ActivateDoc2(m.GetTitle(),False,0)
            progress(row,'dependencies')
            comps={Path(cast(c,'IComponent2').GetPathName()).stem:cast(c,'IComponent2') for c in cast(m,'IAssemblyDoc').GetComponents(True)}
            if set(comps)!={'lower','upper'}:raise ValueError('DEPENDENCY_SET')
            for name,c in comps.items():
                if Path(c.GetPathName()).resolve()!=folder/(name+'.sldprt') or w.sha(c.GetPathName())!=e['artifacts'][name+'.sldprt']:raise ValueError('DEPENDENCY_VERSION')
                transform=list(cast(c.Transform2,'IMathTransform').ArrayData)
                if max(abs(a-b) for a,b in zip(transform,e['geometry'][name]['transform']))>1e-12:raise ValueError('COMPONENT_POSITION')
            if raw is None:
                receipt['failed_attempts'].append({'case':row['case'],'mesh_mm':row['mesh_mm'],'native':str(native),'solver_error':e.get('solver_error'),'results_verified':False,'geometry_dependencies_equal':True})
                s.close_current()
                for doc in s.documents():
                    doc=cast(doc,'IModelDoc2')
                    if Path(doc.GetPathName()).resolve() in owned:s.app.CloseDoc(doc.GetTitle())
                if any(w.sha(folder/name)!=digest for name,digest in expected.items()):raise ValueError('FAILED_ATTEMPT_HASH_CHANGED')
                continue
            cb,cosmos,connection=sim.connect(s.app,allow_load=False)
            progress(row,'study')
            if cosmos is None:raise ValueError('SIMULATION_UNAVAILABLE')
            manager=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager')
            if manager.StudyCount!=1:raise ValueError('STUDY_COUNT')
            manager.ActiveStudy=0;study=sim.cast(manager.GetStudy(0),'ICWStudy');mesh=sim.cast(study.Mesh,'ICWMesh');res=sim.cast(study.Results,'ICWResults');checks={}
            progress(row,'stress');checks['stress']=array_result(res.GetMinMaxStress(9,0,1,None,0,0),'stress')
            progress(row,'displacement');checks['displacement']=array_result(res.GetMinMaxDisplacement(3,1,None,2,0),'displacement')
            if read_connector:
                progress(row,'connector_forces');checks['connector_forces']=array_result(res.GetConnectorForces2(1,e['bolt_name'],0,0),'connector')
            if any(checks[k]!=e[k] for k in checks) or mesh.NodeCount!=e['mesh']['nodes']:raise ValueError('SAVED_RESULTS_CHANGED')
            lower,_,_=faces(comps['lower']);upper,_,_=faces(comps['upper']);targets={'bottom':lower['z-'],'top':upper['z+'],'lower':lower['z+'],'upper':upper['z-']}
            progress(row,'reaction')
            rr={'reaction':array_result(res.GetReactionForcesAndMoments(1,None,0,0),'reaction'),'boundaries':{}}
            for name,face in targets.items():
                progress(row,'boundary_'+name)
                b={'nodes':node_data(mesh,face),'displacements':{axis:array_result(res.GetDisplacementForEntities(i,1,None,array([face]),2,0),'u') for i,axis in enumerate('xyz')}}
                if name in ('lower','upper'):
                    b['forces']={}
                    for i,label in enumerate(('normal','friction','total')):
                        result=res.GetContactForcesAndFriction(1,None,array([face]),i,0,0)
                        if e['arguments']['mu']==0 and label!='normal' and isinstance(result,tuple) and result==(None,9):b.setdefault('force_api_errors',{})[label]=9
                        else:b['forces'][label]=array_result(result,label)
                rr['boundaries'][name]=b
            if rr!=raw:raise ValueError('SAVED_RAW_RESULTS_CHANGED')
            progress(row,'contact_definition')
            cm=sim.cast(study.ContactManager,'ICWContactManager')
            if cm.ContactSetCount!=1:raise ValueError('CONTACT_COUNT')
            cs=sim.cast(cm.GetContactSetAt(0),'ICWContactSet');saved={k:getattr(cs,k) for k in e['contact']}
            if saved!=e['contact']:raise ValueError('SAVED_CONTACT_CHANGED')
            extension=cast(m.Extension,'IModelDocExtension')
            for getter,expected_face in [(cs.GetSourceEntityAt,lower['z+']),(cs.GetTargetEntityAt,upper['z-'])]:
                actual,_=getter(0,0)
                if extension.GetPersistReference3(actual)!=extension.GetPersistReference3(expected_face):raise ValueError('SAVED_CONTACT_ENTITY_CHANGED')
            receipt['studies'].append({'case':row['case'],'mesh_mm':row['mesh_mm'],'native':str(native),'nodes':mesh.NodeCount,'solid_and_contact_results_equal':True,'connector_forces_verified':read_connector,'contact_equal':True,'dependencies_equal':True})
            s.close_current()
            for doc in s.documents():
                doc=cast(doc,'IModelDoc2')
                if Path(doc.GetPathName()).resolve() in owned:s.app.CloseDoc(doc.GetTitle())
            if any(w.sha(folder/name)!=digest for name,digest in expected.items()):raise ValueError('READ_ONLY_HASH_CHANGED')
            cb=cosmos=manager=study=mesh=res=cm=cs=m=comps=lower=upper=targets=None;gc.collect();print('reopened',row['case'],row['mesh_mm'],flush=True)
        receipt['scope_completed']=len(receipt['studies'])+len(receipt['failed_attempts'])==len(data)
        receipt['ok']=receipt['scope_completed'] and not receipt['pending']
      except Exception as exc:receipt.update(error=str(exc),traceback=traceback.format_exc());print(receipt['traceback'],flush=True)
      finally:
        if s:
            s.close_current()
            for doc in s.documents():
                doc=cast(doc,'IModelDoc2')
                if Path(doc.GetPathName()).resolve() in owned:s.app.CloseDoc(doc.GetTitle())
        w.atomic(out/'verification.json',receipt);print(out,receipt['ok'],flush=True)
    return receipt['ok'] if read_connector else receipt['scope_completed']

def package(batch_path):
    path,batch,plan,data=load(batch_path);out=fresh(path,'delivery');checks=[]
    if batch.get('source_versions_consistent') is not True:raise ValueError('BATCH_SOURCE_VERSION_MISMATCH')
    for row,p,e,raw,a,failures in data:checks.append({'case':row['case'],'mesh_mm':row['mesh_mm'],'integrity_errors':failures})
    if any(r['integrity_errors'] for r in checks):raise ValueError('EVIDENCE_INTEGRITY_FAILED')
    files={path.relative_to(ROOT).as_posix():path}
    for p in path.parent.iterdir():
        if p.is_file() and p.name!='latest_delivery.json':files[p.relative_to(ROOT).as_posix()]=p
    for _,p,*_ in data:
        for member in p.parent.rglob('*'):
            if member.is_file() and not member.name.startswith('~$'):files[member.relative_to(ROOT).as_posix()]=member
    ancillary={}
    for kind,name in [('controls','controls.json'),('reopen','verification.json')]:
        candidates=list((path.parent/kind).glob('*/'+name));latest=max(candidates,key=lambda p:p.stat().st_mtime) if candidates else None
        if latest:
            ancillary[kind]=w.read(latest)
            completed=ancillary[kind].get('ok') is True or (kind=='reopen' and ancillary[kind].get('scope_completed') is True and ancillary[kind].get('pending'))
            if not completed or ancillary[kind].get('batch_sha256')!=w.sha(path):raise ValueError('INVALID_'+kind.upper()+'_RECEIPT')
            for member in (path.parent/kind).glob('*/*'):
                if member.is_file() and member.suffix in ('.json','.py'):files[member.relative_to(ROOT).as_posix()]=member
        else:raise ValueError('MISSING_'+kind.upper()+'_RECEIPT')
    checks_path=ROOT/'output/m3_bolt_checks/6ef14a15e133/checks.json';regression=w.read(checks_path)
    if not regression['ok'] or regression['sources_digest']!=w.digest(w.sources()):raise ValueError('REGRESSION_STALE')
    for member in checks_path.parent.iterdir():
        if member.is_file():files[member.relative_to(ROOT).as_posix()]=member
    for extra in [ROOT/'docs/M3-螺栓预紧摩擦与滑移.md',ROOT/'tools/m3_bolt_probe_delivery.py',ROOT/'tools/inspect_m3_bolt_definition_live.py',ROOT/'output/m3_bolt_probe/definition_review/ui_bolt_readback.txt']:
        if extra.is_file():files[extra.relative_to(ROOT).as_posix()]=extra
    for member in (ROOT/'output/m3_bolt_probe/definition_review').glob('*/review.json'):files[member.relative_to(ROOT).as_posix()]=member
    for member in (ROOT/'output/m3_bolt_probe/bb5e4bc31899').iterdir():
        if member.is_file() and not member.name.startswith('~$'):files[member.relative_to(ROOT).as_posix()]=member
    rows=[]
    for row,p,e,raw,a,failures in data:
        m=a.get('metrics');values=[round(m['bolt_force_N'][7],4),round(m['boundary_reactions_N']['top'][0],4),round(m['friction_inferred_upper_xy_N'][0],4)] if m else ['—','—','—']
        rows.append('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in [row['case'],row['mesh_mm'],a['numerical_status'],*values,a['errors']+a['pending'][:1]+([e['error']] if e.get('error') else [])])+'</tr>')
    text='<!doctype html><meta charset="utf-8"><title>M3螺栓数值探针</title><style>body{font:16px system-ui;max-width:1200px;margin:40px auto;line-height:1.6}td,th{padding:6px 10px;border:1px solid #ccc}table{border-collapse:collapse}.warn{background:#fff1d6;padding:16px}</style><h1>M3 螺栓预紧、摩擦与相对位移探针</h1><p class="warn">受控benchmark；engineering_accepted=false。数值检查与完整M3流程验收独立。保存后螺栓实体/单位API仍需完整自动核对；共同位置和四角位移监测不代表全界面粘着或全滑移。</p><p>批次数值状态：'+batch['numerical_status']+'</p><p>三档末两档收敛：'+html.escape(str(batch['convergence']))+'</p><table><tr><th>工况</th><th>网格mm</th><th>数值状态</th><th>螺栓轴力N</th><th>顶面X反力N</th><th>推导上界面Tx N</th><th>错误</th></tr>'+''.join(rows)+'</table><p><a href="m3_bolt_probe_evidence.zip">原始证据ZIP</a> · <a href="manifest.json">SHA256清单</a></p>'
    text+='<p>回归：'+str(regression['tests'])+'项，v2冒烟通过。离线故障控制：'+str(len(ancillary['controls']['items']))+'项全部符合预期。只读重开：'+str(len(ancillary['reopen']['studies']))+'个已求解研究的实体应力/位移/反力、接触结果与依赖一致；另'+str(len(ancillary['reopen']['failed_attempts']))+'个求解失败尝试仅核对几何依赖，未验证结果。保存后连接器力复核状态：'+html.escape(str(ancillary['reopen'].get('pending') or 'verified'))+'。完整重开ok='+str(ancillary['reopen']['ok'])+'，未提升为通过。</p>'
    (out/'index.html').write_text(text,encoding='utf-8')
    files['index.html']=out/'index.html'
    manifests={name:{'sha256':w.sha(p),'bytes':p.stat().st_size} for name,p in sorted(files.items())};w.atomic(out/'manifest.json',manifests)
    archive=out/'m3_bolt_probe_evidence.zip'
    with ZipFile(archive,'w',ZIP_DEFLATED) as z:
        for name,p in sorted(files.items()):z.write(p,name)
        z.write(out/'manifest.json','manifest.json')
    import hashlib
    with ZipFile(archive) as z:
        if z.testzip() is not None:raise ValueError('ZIP_CRC_FAILED')
        if any(hashlib.sha256(z.read(name)).hexdigest()!=item['sha256'] for name,item in manifests.items()):raise ValueError('ZIP_MEMBER_HASH_FAILED')
    release={'accepted':False,'batch':str(path),'batch_sha256':w.sha(path),'report':str(out/'index.html'),'archive':str(archive),'archive_sha256':w.sha(archive),'members':len(manifests),'member_hashes_verified':True,'integrity':checks};w.atomic(out/'release.json',release);w.atomic(path.parent/'latest_delivery.json',{'path':str(out/'release.json'),'sha256':w.sha(out/'release.json')});print(out,flush=True);return True

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['controls','reopen','reopen-remaining','package']);p.add_argument('batch');a=p.parse_args();raise SystemExit(not (reopen(a.batch,read_connector=False) if a.action=='reopen-remaining' else globals()[a.action](a.batch)))
