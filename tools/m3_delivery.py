"""M3 real-result fault controls, read-only study re-open and immutable evidence package."""
import copy,gc,html,json,math,re,shutil,site,sys,traceback
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile,ZIP_DEFLATED
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from mechanics import assembly_contract as c,assembly_workflow as flow
BASE=ROOT/'output/m3_assembly'

def fresh(kind):
    p=BASE/kind/uuid4().hex[:12];p.mkdir(parents=True);return p

def publish(folder,name,receipt):
    receipt.update(sources_digest=w.digest(c.source_files()),tool_sha256=w.sha(__file__));w.atomic(folder/name,receipt);w.atomic(folder.parent/'latest.json',{'path':str(folder/name),'sha256':w.sha(folder/name)});print(name,folder,receipt.get('ok'),receipt.get('error',''),flush=True)

def items():
    out={}
    for role,label in w.read(BASE/'batch.json').items():
        directory=BASE/label;inputs,state=flow.load(directory);geometry=w.read(state['geometry']['path']);evidence=w.read(state['evidence']['path']) if state.get('evidence') else None;verdict=flow.evaluate(directory)
        expected='passed' if role=='nominal' else 'failed' if role in ('disconnected','overload') else 'unverified'
        if verdict['mechanical_status']!=expected or verdict['engineering_accepted'] is not False:raise RuntimeError('批次未达到预期状态 '+role+' '+repr(verdict))
        if role=='wrong_position' and (geometry['geometry_status']!='failed' or state['attempts']):raise RuntimeError('错位必须在求解前拒绝')
        out[role]={'directory':directory,'label':label,'inputs':inputs,'state':state,'geometry':geometry,'evidence':evidence,'verdict':verdict}
    return out

def bindings(data):
    return {role:{'inputs':w.sha(v['directory']/'inputs.json'),'state':w.sha(v['directory']/'state.json'),'geometry':v['state']['geometry']['sha256'],'evidence':v['state'].get('evidence',{}).get('sha256'),'verdict':w.digest(v['verdict'])} for role,v in data.items()}

def codes(result):return set(result['findings'])|{v for row in result['cases'] for v in row['errors']+row['pending']}

def controls():
    data=items();out=fresh('controls');base=data['nominal'];rows=[]
    def check(name,fn,expected):
        i,g,e=copy.deepcopy((base['inputs'],base['geometry'],base['evidence']));fn(i,g,e);result=c.assess(i,g,e);ok=expected in codes(result) and result['mechanical_status']!='passed';rows.append({'name':name,'expected':expected,'ok':ok,'assessment':result})
    level=lambda e:e['cases'][2]['meshes'][0]
    check('wrong contact type',lambda i,g,e:level(e)['setup']['contact'].__setitem__('type',1),'CONTACT_TYPE_MISMATCH')
    check('wrong global legacy readback',lambda i,g,e:level(e)['setup'].__setitem__('global_contact',[1,0]),'GLOBAL_CONTACT_MISMATCH')
    check('actual incompatible global object',lambda i,g,e:level(e)['setup']['component_contacts'][0].__setitem__('option',1),'GLOBAL_CONTACT_MISMATCH')
    check('friction accidentally enabled',lambda i,g,e:level(e)['setup']['contact'].__setitem__('friction',True),'CONTACT_TYPE_MISMATCH')
    check('wrong component reference',lambda i,g,e:level(e)['setup']['contact_entities']['target'].__setitem__('component','lower'),'CONTACT_ENTITIES_UNVERIFIED')
    check('wrong persistent face reference',lambda i,g,e:level(e)['setup']['contact_entities']['target'].__setitem__('actual_reference',[1]),'CONTACT_ENTITIES_UNVERIFIED')
    check('missing upper material',lambda i,g,e:level(e)['setup']['materials'].pop('upper'),'COMPONENT_MATERIAL_MISMATCH')
    check('millimeters confused with meters',lambda i,g,e:level(e)['setup'].__setitem__('top_unit',0),'BOUNDARY_SETUP_MISMATCH')
    check('soft spring masks rigid motion',lambda i,g,e:level(e)['setup']['options'].__setitem__('soft_spring',True),'SOLVER_OPTIONS_UNVERIFIED')
    check('analysis uses original part path',lambda i,g,e:level(e)['setup']['assembly']['components'][0].__setitem__('path',g['snapshot']['components'][0]['path']),'ANALYSIS_REFERENCE_MISMATCH')
    check('dependency omitted',lambda i,g,e:level(e)['dependencies'].pop(),'ASSEMBLY_DEPENDENCY_MISMATCH')
    check('result cwr missing',lambda i,g,e:level(e).__setitem__('artifacts',[f for f in level(e)['artifacts'] if Path(f['path']).suffix.lower()!='.cwr']),'RESULT_FILES_MISSING')
    check('saved assembly replaced by part label',lambda i,g,e:level(e).__setitem__('analysis_native','x.sldprt'),'ASSEMBLY_NATIVE_MISSING')
    check('omit a coarse grid',lambda i,g,e:e['cases'][2]['meshes'].pop(0),'MESH_LEVELS_MISSING')
    check('omit an opening case',lambda i,g,e:e['cases'].pop(),'CASE_SET_MISMATCH')
    check('altered drive makes receipt stale',lambda i,g,e:i['config']['cases'][2].__setitem__('drive_m',-4e-6),'INPUT_RECEIPT_CHANGED')
    check('altered model transform',lambda i,g,e:g['snapshot']['components'][1]['transform'].__setitem__(11,.021),'GEOMETRY_NOT_PASSED')
    check('stale analysis fingerprint',lambda i,g,e:e.__setitem__('input_fingerprint','0'*64),'STALE_OR_INVALID_ANALYSIS')
    fault_files=[]
    def raw_fault(name,case_index,fn,expected):
        def mutate(i,g,e):
            l=e['cases'][case_index]['meshes'][0];old=l['raw_results_path'];raw=w.read(old);fn(raw);p=out/'faults'/(name+'.json');w.atomic(p,raw);l['raw_results_path']=str(p)
            try:l['metrics']=c.raw_metrics(raw)
            except ValueError:pass
            for f in l['artifacts']:
                if f['path']==old:f.update(path=str(p),sha256=w.sha(p))
            fault_files.append({'path':p.relative_to(out).as_posix(),'sha256':w.sha(p)})
        check(name,mutate,expected)
    raw_fault('reverse_real_displacement',2,lambda raw:raw['boundaries']['top']['u_z'].__setitem__(1,2e-6),'INTERFACE_DISPLACEMENT_MISMATCH')
    raw_fault('zero_transfer_under_compression',2,lambda raw:raw['boundaries']['interface_upper'].__setitem__('contact_force_N',[0,0,0,0]),'CONTACT_FORCE_MISMATCH')
    raw_fault('tensile_traction_after_opening',3,lambda raw:raw['boundaries']['interface_upper'].__setitem__('contact_force_N',[0,0,-1,1]),'CONTACT_FORCE_MISMATCH')
    raw_fault('wrong_raw_unit',2,lambda raw:raw['units'].__setitem__('displacement','mm'),'RAW_OR_SETUP_UNVERIFIED')
    def unpair(raw):
        values=raw['boundaries']['interface_upper']['nodes'];node=values[0];x=values[1];changed=x-math.copysign(1e-5,x) if x else 1e-5
        # The same physical node can also belong to a guide face. Keep all its
        # coordinate copies consistent so this fault reaches the pairing guard.
        for boundary in raw['boundaries'].values():
            points=boundary['nodes']
            for index in range(0,len(points),4):
                if points[index]==node:points[index+1]=changed
    raw_fault('unpaired_contact_node',2,unpair,'CONTACT_NODE_PAIRING_MISMATCH')
    raw_fault('nonzero_force_residual',2,lambda raw:raw['reaction_by_node'].__setitem__(3,raw['reaction_by_node'][3]+.2),'FORCE_IMBALANCE')
    before=bindings(data)
    with __import__('unittest.mock',fromlist=['patch']).patch('bridge.sw_session.SWSession',side_effect=RuntimeError('NO_CAD_ALLOWED')):
        reused=flow.execute(base['directory'])
    rows.append({'name':'completed resume is read only','ok':reused==base['verdict'] and bindings(data)==before})
    prior=ROOT/'output/m2_surface_loads/delivery/525401dc1b9b/m2_surface_loads_evidence.zip';old_hash=w.sha(prior);rows.append({'name':'prior M2 archive unchanged','ok':old_hash=='fe40ac62731556c7c18a03b5dcaffd112eb59f14df5cc66419a03de8f9f7adad','sha256':old_hash})
    try:__import__('mechanics.part_workflow',fromlist=['load']).load(ROOT/'output/m2_surface_loads/nominal_run3');stale=False
    except w.IntegrityError:stale=True
    rows.append({'name':'old current-code M2 resume refuses source drift','ok':stale})
    receipt={'ok':all(x['ok'] for x in rows),'bindings':bindings(data),'controls':rows,'fault_files':fault_files};publish(out,'controls.json',receipt);return receipt['ok']

def reopen():
    from bridge.sw_session import SWSession,cast
    from simulation import runtime as sim,assembly_static as backend
    from simulation.static_benchmark import array_result
    data=items();out=fresh('reopen');receipt={'ok':False,'bindings':bindings(data),'read_only':True,'solver_run':False,'studies':[]};session=None;opened=[]
    with w.lock(ROOT/'output/.p6_cad.lock'):
      try:
        session=SWSession(visible=False)
        if session.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN: 不接管用户研究')
        for role,item in data.items():
          if not item['evidence']:continue
          for row in item['evidence']['cases']:
            case=next(v for v in item['inputs']['config']['cases'] if v['id']==row['case_id'])
            for index,level in enumerate(row['meshes']):
                expected={x['path']:x['sha256'] for x in level['artifacts']};native=Path(level['analysis_native']);model=cast(session.app.OpenDoc6(str(native),2,3,'',0,0),'IModelDoc2');session.model=model
                if model is None:raise RuntimeError('研究装配重开失败')
                opened=[cast(d,'IModelDoc2') for d in session.documents()];session.app.ActivateDoc2(model.GetTitle(),False,0)
                snap=backend.snapshot(model)
                if c.geometry_errors(snap,item['inputs']) or {x['path']:x['sha256'] for x in snap['components']}!={x['path']:x['sha256'] for x in level['dependencies']}:raise RuntimeError('重开组件版本/定位变化')
                cb,cosmos,_=sim.connect(session.app,allow_load=False);manager=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager')
                if manager.StudyCount!=1:raise RuntimeError('研究数量不为1')
                manager.ActiveStudy=0;study=sim.cast(manager.GetStudy(0),'ICWStudy');mesh=sim.cast(study.Mesh,'ICWMesh');res=sim.cast(study.Results,'ICWResults');stress=array_result(res.GetMinMaxStress(9,0,1,None,0,0),'重开应力');disp=array_result(res.GetMinMaxDisplacement(3,1,None,2,0),'重开位移')
                if study.Name!=f'M3_{case["id"]}_{index+1}' or mesh.NodeCount!=level['nodes'] or stress[3]!=level['metrics']['stress_Pa'] or disp[3]!=level['metrics']['displacement_m']:raise RuntimeError('研究数值与首次求解不一致')
                comps={Path(cast(x,'IComponent2').GetPathName()).stem:cast(x,'IComponent2') for x in cast(model,'IAssemblyDoc').GetComponents(True)};lower,_=backend.face_map(comps['lower']);upper,_=backend.face_map(comps['upper']);faces={'bottom':lower['z-'],'top':upper['z+'],'interface_lower':lower['z+'],'interface_upper':upper['z-']};guides=[f[k] for f in [lower,upper] for k in ('x+','x-','y+','y-')];raw=backend.extract(study,mesh,faces,guides,case)
                if c.raw_metrics(raw)!=level['metrics']:raise RuntimeError('重开反力/界面位移与原始记录不一致')
                cm=sim.cast(study.ContactManager,'ICWContactManager');expected_type={'bonded':1,'no_penetration':0,'free':3}[case['connection']]
                if list(cm.GetGlobalContact(0,0))!=[0,0] or cm.ContactSetCount!=1 or cm.ContactComponentCount!=1:raise RuntimeError('重开接触配置变化')
                global_contact=sim.cast(cm.GetContactComponentAt(0),'ICWContactComponent')
                if global_contact.ContactComponentType!=0 or global_contact.Option!=0 or global_contact.GlobalContact2 is not True or global_contact.State!=0:raise RuntimeError('实际全局交互变化')
                if case['connection'] in ('bonded','no_penetration','free'):
                    contact=sim.cast(cm.GetContactSetAt(0),'ICWContactSet')
                    if contact.ContactSetType!=expected_type or contact.IncludeFriction2 is not False or contact.State!=0:raise RuntimeError('重开接触类型变化')
                    ext=cast(model.Extension,'IModelDocExtension')
                    for getter,face in [(contact.GetSourceEntityAt,faces['interface_lower']),(contact.GetTargetEntityAt,faces['interface_upper'])]:
                        actual,_=getter(0,0)
                        if list(ext.GetPersistReference3(actual))!=list(ext.GetPersistReference3(face)):raise RuntimeError('重开接触面错配')
                mats=sim.cast(study.SolidManager,'ICWSolidManager')
                if mats.ComponentCount!=2:raise RuntimeError('重开材料组件数变化')
                for j in range(2):
                    comp=sim.cast(sim.object_and_error(mats.GetComponentAt(j,0))[0],'ICWSolidComponent');body=sim.cast(sim.object_and_error(comp.GetSolidBodyAt(0,0))[0],'ICWSolidBody');material=sim.cast(body.GetSolidBodyMaterial(),'ICWMaterial');name=comp.ComponentName.rsplit('-',1)[0];props=level['setup']['materials'][name]
                    if material.MaterialUnits!=props['unit'] or material.ModelType!=props['model']:raise RuntimeError('重开材料模型/单位变化')
                    for key,value in props['properties'].items():
                        actual=material.GetPropertyByName2(0,key,False)
                        if actual!=(value,False):raise RuntimeError('重开材料属性变化')
                receipt['studies'].append({'role':role,'name':study.Name,'native':str(native),'nodes':mesh.NodeCount,'stress_Pa':stress[3],'displacement_m':disp[3],'contact_verified':True,'materials_verified':True,'dependencies_verified':True,'reaction_and_gap_verified':True})
                session.close_current()
                for doc in reversed(opened):
                    try:session.app.CloseDoc(doc.GetTitle())
                    except Exception:pass
                opened=[]
                if any(w.sha(p)!=digest for p,digest in expected.items()):raise RuntimeError('只读重开改变了研究或结果文件')
                cb=cosmos=manager=study=mesh=res=cm=contact=material=body=comp=comps=lower=upper=faces=guides=model=None;gc.collect()
                print('reopened',role,row['case_id'],index+1,flush=True)
        if len(receipt['studies'])!=18:raise RuntimeError('应有12正例+3断连+3超限研究')
        receipt['ok']=True
      except Exception as exc:receipt.update(error=str(exc),traceback=traceback.format_exc());print(receipt['traceback'],flush=True)
      finally:
        if session:
            session.close_current()
            for doc in reversed(opened):
                try:session.app.CloseDoc(doc.GetTitle())
                except Exception:pass
        publish(out,'verification.json',receipt)
    return receipt['ok']

def package():
    data=items();out=fresh('delivery');digest=w.digest(c.source_files());checkdir=out/'checks';checkdir.mkdir();counts={}
    for kind,name in [('controls','controls.json'),('reopen','verification.json')]:
        ptr=w.read(BASE/kind/'latest.json');path=Path(ptr['path']);receipt=w.read(path)
        if w.sha(path)!=ptr['sha256'] or not receipt['ok'] or receipt['bindings']!=bindings(data) or receipt['sources_digest']!=digest or receipt['tool_sha256']!=w.sha(__file__):raise RuntimeError('复核未绑定当前批次/代码/工具 '+kind)
        if kind=='controls':
            for f in receipt['fault_files']:
                if w.sha(path.parent/f['path'])!=f['sha256']:raise RuntimeError('故障副本变化')
            counts['controls']=len(receipt['controls']);shutil.copytree(path.parent,checkdir/'fault_controls')
        else:counts['saved_studies']=len(receipt['studies'])
        shutil.copy2(path,checkdir/name)
    offline=w.read(ROOT/'output/m3_checks/checks.json')
    if not offline['ok'] or not offline['v2_smoke'] or offline['sources_digest']!=digest or offline['tool_sha256']!=w.sha(ROOT/'tools/check_m3.py'):raise RuntimeError('回归未绑定当前版本')
    counts['tests']=offline['tests']
    for name in ('checks.json','checks.log','v2_smoke.log'):shutil.copy2(ROOT/'output/m3_checks'/name,checkdir/name)
    sections=[];runs=[];esc=lambda value:html.escape(str(value),quote=True)
    for role,item in data.items():
        directory=item['directory'];target=out/'runs'/item['label'];shutil.copytree(directory,target);w.atomic(target/'recorded_verdict.json',item['verdict']);links={}
        def link(path):return (Path('runs')/item['label']/Path(path).relative_to(directory)).as_posix()
        for f in item['geometry']['artifacts']:
            if Path(f['path']).suffix.lower() in ('.sldasm','.sldprt','.step'):links[Path(f['path']).name]=link(f['path'])
        tables=[]
        for row in (item['evidence'] or {}).get('cases',[]):
            values=[]
            for index,level in enumerate(row['meshes']):
                m=level['metrics'];values.append('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in [level['size_mm'],level['nodes'],f"{m['stress_Pa']/1e6:.8g}",f"{m['boundary_reactions_N']['bottom'][2]:.8g}",f"{m['gap_bounds_m'][0]*1000:.8g} .. {m['gap_bounds_m'][1]*1000:.8g}"] )+'</tr>');links[f'{row["case_id"]}_{index+1}_study']=link(level['analysis_native']);links[f'{row["case_id"]}_{index+1}_raw']=link(level['raw_results_path'])
            verdict=next(v for v in item['verdict']['cases'] if v['id']==row['case_id']);tables.append(f'<h3>{esc(row["case_id"])} · {esc(verdict["status"])}</h3><table><tr><th>网格 mm</th><th>节点</th><th>应力 MPa</th><th>底端反力 N</th><th>间隙界限 mm</th></tr>{"".join(values)}</table><p>{esc(verdict["errors"])}</p>')
        if not tables:tables=['<p>上组件错移1 mm，独立几何拒绝，求解启动0次。</p>']
        sections.append(f'<section><h2>{esc(role)} / {esc(item["label"])}</h2><p>几何 {esc(item["verdict"]["geometry_status"])}；力学 {esc(item["verdict"]["mechanical_status"])}；工程合格 false。</p>{"".join(tables)}<details><summary>原生装配、两零件与原始结果</summary><p>'+ ' · '.join(f'<a href="{esc(p)}">{esc(n)}</a>' for n,p in links.items())+'</p></details></section>');runs.append({'role':role,'label':item['label'],'verdict':item['verdict'],'links':links})
    # Preserve the technical failure and all diagnostic probes without promoting them.
    selected={v['label'] for v in data.values()}
    for diagnostic in BASE.glob('nominal_run*'):
        if diagnostic.is_dir() and diagnostic.name not in selected:shutil.copytree(diagnostic,out/'diagnostics'/diagnostic.name)
    shutil.copytree(ROOT/'output/m3_probe',out/'diagnostics/probes')
    docs=out/'docs';docs.mkdir();shutil.copy2(ROOT/'docs/M3-装配连接与接触验证.md',docs/'M3.md');shutil.copy2(ROOT/'requirements/sources/m3_two_blocks.svg',out/'drawing.svg')
    for name in ['batch.json','negative_batch.json']:shutil.copy2(BASE/name,checkdir/name)
    for tool in ['m3_delivery.py','check_m3.py','probe_m3_contact_live.py','run_m3_negatives_live.py']:
        p=out/'tools'/tool;p.parent.mkdir(exist_ok=True);shutil.copy2(ROOT/'tools'/tool,p)
    summary={'scope':'benchmark','engineering_accepted':False,'bindings':bindings(data),'sources_digest':digest,'counts':counts,'runs':runs};w.atomic(out/'summary.json',summary)
    page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>M3 装配连接与接触验证</title><style>body{font:16px/1.6 system-ui,"Microsoft YaHei",sans-serif;color:#203047;background:#f3f6fa;margin:0 auto;max-width:1100px;padding:28px}section,header{background:white;padding:24px;margin:18px 0;border:1px solid #d4dce7;border-radius:8px}h1{font-size:30px}h2{font-size:22px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #d4dce7;padding:8px;text-align:right}a{color:#125ca0}img{width:100%;max-width:900px}summary{cursor:pointer}p{overflow-wrap:anywhere}</style><header><p>AI Modeling Robot · 受控力学验证</p><h1>M3 装配连接与接触验证</h1><p>双原生零件、显式粘结/无摩擦无穿透接触、真实 SolidWorks Simulation 求解。</p><p>范围限定：10×10×20 mm 双柱、ν=0、侧向导向、轴向小位移。客户泵阀尺寸及实际工况继续待确认；螺栓预紧、摩擦、复杂装配尚未验收。</p><p>12次正例求解、3次断连反例、3次超限反例；错位反例在求解前拒绝。'+esc(counts)+'。</p><p>应力10 MPa、端反力1000 N、闭合界面位移0.001 mm；拉开间隙0.002 mm且零传力。数值容差、首次失败和适用边界见<a href="docs/M3.md">技术记录</a>；<a href="diagnostics/nominal_run6/assessment.json">默认网格失败原记录</a>。</p><p><a href="summary.json">结构化结论</a> · <a href="checks/controls.json">故障控制</a> · <a href="checks/verification.json">18项只读重开</a></p><img alt="独立双柱基准图纸" src="drawing.svg"><p>装配STEP供交换查看，数值验收以原生装配和研究为准；完整ZIP解压后保留各研究与同目录零件，研究路径依赖记录在原始JSON中。</p></header>'+''.join(sections)+'</html>'
    (out/'index.html').write_text(page,encoding='utf-8');manifest={'schema_version':1,'files':w.inventory(out)};w.atomic(out/'manifest.json',manifest)
    archive=out/'m3_evidence.zip'
    with ZipFile(archive,'w',ZIP_DEFLATED,compresslevel=6) as z:
        for f in manifest['files']:z.write(out/f['path'],f['path'])
        z.write(out/'manifest.json','manifest.json')
    with ZipFile(archive) as z:
        if z.testzip() is not None or len(z.namelist())!=len(manifest['files'])+1:raise RuntimeError('ZIP检查失败')
        import hashlib
        for f in manifest['files']:
            if hashlib.sha256(z.read(f['path'])).hexdigest()!=f['sha256'] or w.sha(out/f['path'])!=f['sha256']:raise RuntimeError('ZIP成员摘要不符')
    for href in re.findall(r'(?:href|src)="([^"]+)"',page):
        if not (out/html.unescape(href)).is_file():raise RuntimeError('HTML链接不可用 '+href)
    receipt={'ok':True,'index':str(out/'index.html'),'archive':str(archive),'archive_sha256':w.sha(archive),'bytes':archive.stat().st_size,'manifest_sha256':w.sha(out/'manifest.json'),'members':len(manifest['files'])+1,'counts':counts,'bindings':bindings(data)};w.atomic(out/'release.json',receipt);w.atomic(BASE/'delivery/latest.json',{'path':str(out/'release.json'),'sha256':w.sha(out/'release.json')});print(json.dumps(receipt,ensure_ascii=False,indent=2));return True

if __name__=='__main__':
    action=sys.argv[1] if len(sys.argv)>1 else 'controls'
    if action not in ('controls','reopen','package'):raise SystemExit('expected controls/reopen/package')
    raise SystemExit(not globals()[action]())
