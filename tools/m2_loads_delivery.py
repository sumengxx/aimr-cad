"""M2-C final and failed diagnostic evidence: integrity, saved studies, archive."""
import argparse,copy,html,json,math,shutil,site,sys,traceback
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile,ZIP_DEFLATED
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w,artifacts
from core.fixture_workflow import verify_release
from mechanics import part_workflow as flow,single_part as joint,requirements as r,load_cases
BASE=ROOT/'output/m2_surface_loads'

def items():
    result={}
    for role,label in w.read(BASE/'batch.json')['runs'].items():
        directory=w.inside(BASE,BASE/label);inputs,state=flow.load(directory);verdict=flow.evaluate(directory);geometry=w.read(state['geometry']['path']);evidence=w.read(state['evidence']['path']) if state.get('evidence') else None
        expected=('failed','unverified') if role=='wrong_geometry' else ('passed','failed' if role=='overload' else 'passed')
        if (verdict['geometry_status'],verdict['mechanical_status'])!=expected or verdict['engineering_accepted']:raise RuntimeError('批次状态不符: '+role+repr(verdict))
        if role=='overload' and ({v for c in verdict['cases'] for v in c['errors']}!={'STRESS_LIMIT'} or any(c['pending'] for c in verdict['cases'])):raise RuntimeError('超限反例应仅因应力限值失败')
        if role=='wrong_geometry' and (state['attempts'] or evidence):raise RuntimeError('错误几何启动分析')
        result[role]=dict(directory=directory,label=label,inputs=inputs,state=state,verdict=verdict,geometry=geometry,evidence=evidence)
    if set(result)!={'nominal','overload','wrong_geometry'}:raise RuntimeError('角色不完整')
    return result

def diagnostic():
    directory=BASE/'nominal_run1';state=w.read(directory/'state.json');inputs=w.read(directory/'inputs.json');geometry=w.read(state['geometry']['path']);evidence=w.read(state['evidence']['path'])
    if w.sha(directory/'inputs.json')!=state['input_sha256'] or w.sha(state['geometry']['path'])!=state['geometry']['sha256'] or w.sha(state['evidence']['path'])!=state['evidence']['sha256'] or evidence['mechanical_status']!='failed':raise RuntimeError('首轮失败凭据不符')
    if w.digest({k:v for k,v in inputs.items() if k!='fingerprint'})!=inputs['fingerprint'] or w.sha(geometry['native'])!=geometry['native_sha256'] or any(w.sha(a['path'])!=a['sha256'] for a in geometry['receipts']):raise RuntimeError('首轮图纸/几何历史凭据不符')
    for row in evidence['cases']:
        for a in row['artifacts']:
            if w.sha(a['path'])!=a['sha256']:raise RuntimeError('首轮失败产物已变化')
    return dict(directory=directory,label='nominal_run1',state=state,inputs=inputs,geometry=geometry,evidence=evidence,verdict=evidence['assessment'])

def bindings(data):return {role:{'directory':str(v['directory']),'input_sha256':v['state']['input_sha256'],'geometry_sha256':v['state']['geometry']['sha256'],'evidence_sha256':v['state'].get('evidence',{}).get('sha256')} for role,v in data.items()}
def fresh(kind):
    out=BASE/kind/uuid4().hex[:12];out.mkdir(parents=True);return out
def publish(out,name,data):
    data.update(tool_sha256=w.sha(__file__),sources_digest=w.digest(joint.source_files()));w.atomic(out/name,data);w.atomic(out.parent/'latest.json',{'path':str(out/name)});print({'path':str(out/name),'ok':data.get('ok'),'error':data.get('error')},flush=True)

def controls():
    data=items();old=diagnostic();out=fresh('controls');receipt={'ok':False,'scope':'fault injection on isolated copies, not solver evidence','bindings':bindings(data),'diagnostic_binding':bindings({'diagnostic':old}),'controls':[]}
    def check(name,value):
        receipt['controls'].append({'name':name,'passed':bool(value)})
        if not value:raise RuntimeError('控制未通过: '+name)
    try:
        nominal=data['nominal'];inputs=nominal['inputs'];geometry=nominal['geometry'];evidence=nominal['evidence'];baseline=w.read(nominal['directory']/'resume_baseline.json')
        check('resume_preserved_geometry_native_build',baseline['geometry']==nominal['state']['geometry'] and w.sha(baseline['native'])==baseline['native_sha256'] and w.read(nominal['directory']/'build_result.json')['build_id']==baseline['build_id'] and baseline['attempts']==[] and len(nominal['state']['attempts'])==1)
        for role,item in data.items():
            with patch('bridge.sw_session.SWSession',side_effect=RuntimeError('NO_CAD_EXPECTED')):outcome=flow.execute(item['directory'])
            check('resume_without_CAD_'+role,outcome==item['verdict'])
        check('all_references_pass',all(c['reference_check']['passed'] for c in nominal['verdict']['cases']))
        for index,item in enumerate(inputs['files']):
            p=out/'input_faults'/str(index)/Path(item['path']).name;p.parent.mkdir(parents=True);shutil.copy2(item['path'],p);modified=copy.deepcopy(inputs);modified['files'][index]['path']=str(p);modified['fingerprint']=w.digest({k:v for k,v in modified.items() if k!='fingerprint'});check('copy_baseline_'+str(index),not joint.verify_inputs(modified))
            with p.open('ab') as f:f.write(b'\nFAULT_INJECTION_ONLY')
            check('changed_input_'+p.name,'DRAWING_OR_REQUIREMENTS_CHANGED' in joint.verify_inputs(modified))
        spec=copy.deepcopy(inputs['mechanical']);spec['cases'][0]['load']['pressure_Pa']*=2;wr={c['id']:load_cases.wrench(c,inputs['config']['targets'][c['load_target']]) for c in spec['cases']}
        check('old_evidence_stale_after_pressure_change',any(f['code']=='STALE_ANALYSIS' for f in r.assess(spec,geometry['model_binding'],evidence,wrenches=wr)['findings']))
        for name,edit,expected in (('pressure_wrong_units',lambda ev:ev['cases'][0]['setup_readback'][0]['load_readback'].__setitem__('pressure_Pa',2),'SURFACE_LOAD_MISMATCH'),('torque_wrong_sign',lambda ev:ev['cases'][1]['setup_readback'][0]['remote_moment_components'].__setitem__(6,-5),'SURFACE_LOAD_MISMATCH'),('rigid_not_distributed',lambda ev:ev['cases'][1]['setup_readback'][0].__setitem__('distributed_coupling',False),'SURFACE_LOAD_MISMATCH')):
            ev=copy.deepcopy(evidence);edit(ev);check(name,expected in [e for c in joint.assess(inputs,geometry,ev)['cases'] for e in c['errors']])
        ev=copy.deepcopy(evidence);row=ev['cases'][1];level=row['meshes'][0];old_path=level['raw_results_path'];raw=w.read(old_path);support_id=raw['support_nodes_m'][0];offset=next(i for i in range(0,len(raw['reaction_by_node']),9) if raw['reaction_by_node'][i]==support_id);raw['reaction_by_node'][offset+1]+=.01;new_path=out/'force_fault.json';w.atomic(new_path,raw);level['raw_results_path']=str(new_path);level['reaction_force_N'][0]+=.01;moment,_=joint.reaction_moment(raw,[0,0,0],zero_force_abs_N=.001);level['reaction_moment_Nm']=moment
        for a in row['artifacts']:
            if a['path']==old_path:a.update(path=str(new_path),sha256=w.sha(new_path))
        check('pure_torque_absolute_force_gate','FORCE_IMBALANCE' in joint.assess(inputs,geometry,ev)['cases'][1]['errors'])
        check('failed_first_attempt_preserved',{'FORCE_IMBALANCE','MOMENT_IMBALANCE'}<=set(old['verdict']['cases'][1]['errors']))
        for label,path,sha in (('sleeve','output/m2_delivery/2e35a8bd95cc/m2_evidence.zip','dbbc5708f483ec5aad46da17fc5c81c01155e2894ed943f8f0373ac2ee680d16'),('rect_beam','output/m2_rect_beam/delivery/981e1dbec7ad/m2_rect_beam_evidence.zip','688ea39189c76a058c601091db906c57d63b0de345f3210fc4b447a06b6ff1a1')):
            check('historical_zip_unchanged_'+label,w.sha(ROOT/path)==sha)
            try:flow.load(ROOT/('output/m2_single_part/nominal_run2' if label=='sleeve' else 'output/m2_rect_beam/nominal_run1'))
            except w.IntegrityError:check('old_code_resume_refused_'+label,True)
            else:check('old_code_resume_refused_'+label,False)
        check('current_batch_unchanged',bindings(items())==bindings(data));receipt['fault_files']=w.inventory(out);receipt['ok']=True
    except Exception as exc:receipt.update(error=str(exc),traceback=traceback.format_exc())
    publish(out,'controls.json',receipt);return receipt['ok']

def reopen():
    from bridge.sw_session import SWSession,cast
    from simulation import runtime as sim
    data=items();old=diagnostic();out=fresh('reopen');receipt={'ok':False,'read_only':True,'solver_run':False,'bindings':bindings(data),'diagnostic_binding':bindings({'diagnostic':old}),'studies':[]};session=None;original=None
    with w.lock(ROOT/'output/.p6_cad.lock'):
        try:
            session=SWSession(visible=True);active=cast(session.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None
            for role,item in {**data,'diagnostic':old}.items():
                if item['evidence'] is None:continue
                art={a['path']:a['sha256'] for c in item['evidence']['cases'] for a in c['artifacts']};all_expected=[(c['case_id'],i,v) for c in item['evidence']['cases'] for i,v in enumerate(c['meshes'])]
                plans=[(Path(v['analysis_native']),[(case_id,i,v)]) for case_id,i,v in all_expected] if all('analysis_native' in v for _,_,v in all_expected) else [(Path(item['state']['evidence']['path']).parent/'analysis_model.sldprt',all_expected)]
                for native,expected in plans:
                    if any(cast(doc,'IModelDoc2').GetTitle().lower()==native.name.lower() for doc in session.documents()):raise RuntimeError('同名用户文档已开，未接管')
                    model=cast(session.app.OpenDoc6(str(native),1,3,'',0,0),'IModelDoc2');session.model=model
                    if model is None:raise RuntimeError('研究原件重开失败')
                    session.app.ActivateDoc2(model.GetTitle(),False,0);_,cosmos,_=sim.connect(session.app,allow_load=False);manager=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager')
                    if manager.StudyCount!=len(expected):raise RuntimeError('研究数量不符')
                    for index,(case_id,mesh_index,level) in enumerate(expected):
                        manager.ActiveStudy=index;study=sim.cast(manager.GetStudy(index),'ICWStudy');mesh=sim.cast(study.Mesh,'ICWMesh');results=sim.cast(study.Results,'ICWResults');stress,_=sim.object_and_error(results.GetMinMaxStress(9,0,1,None,0,0));disp,_=sim.object_and_error(results.GetMinMaxDisplacement(3,1,None,2,0))
                        if study.Name!=f'M2_{case_id}_{mesh_index+1}' or mesh.NodeCount!=level['nodes'] or not math.isclose(stress[3],level['max_von_mises_Pa'],rel_tol=1e-10) or not math.isclose(disp[3],level['max_displacement_m'],rel_tol=1e-10):raise RuntimeError('重开结果不符')
                        receipt['studies'].append({'role':role,'name':study.Name,'native':str(native),'nodes':mesh.NodeCount,'stress_Pa':stress[3],'displacement_m':disp[3]})
                    session.close_current()
                if any(w.sha(p)!=sha for p,sha in art.items()):raise RuntimeError('只读复核改变产物')
            if len(receipt['studies'])!=24 or sum(v['role']!='diagnostic' for v in receipt['studies'])!=15:raise RuntimeError('预期15最终与9失败诊断研究')
            receipt['ok']=True
        except Exception as exc:receipt.update(error=str(exc),traceback=traceback.format_exc())
        finally:
            if session:
                session.close_current()
                if original:session.app.ActivateDoc2(original,False,0)
            publish(out,'verification.json',receipt)
    return receipt['ok']

def package():
    data=items();old=diagnostic();out=fresh('delivery');checks=out/'checks';checks.mkdir();digest=w.digest(joint.source_files());counts={}
    for kind,name in (('controls','controls.json'),('reopen','verification.json')):
        path=Path(w.read(BASE/kind/'latest.json')['path']);receipt=w.read(path)
        if not receipt['ok'] or receipt['bindings']!=bindings(data) or receipt['diagnostic_binding']!=bindings({'diagnostic':old}) or receipt['sources_digest']!=digest or receipt['tool_sha256']!=w.sha(__file__):raise RuntimeError('复核未绑定当前批次与工具')
        if kind=='controls':
            for a in receipt['fault_files']:
                if w.sha(path.parent/a['path'])!=a['sha256']:raise RuntimeError('控制副本已变化')
            shutil.copytree(path.parent,checks/'fault_controls');counts['controls']=len(receipt['controls'])
        else:counts['saved_studies']=len(receipt['studies']);counts['final_saved_studies']=sum(c['role']!='diagnostic' for c in receipt['studies'])
        shutil.copy2(path,checks/name)
    offline=w.read(ROOT/'output/m2_loads_checks/checks.json')
    if not offline['ok'] or not offline['v2_smoke'] or offline['sources_digest']!=digest or offline['tool_sha256']!=w.sha(ROOT/'tools/check_m2_loads.py'):raise RuntimeError('当前回归未通过')
    for name in ('checks.json','checks.log','v2_smoke.log'):shutil.copy2(ROOT/'output/m2_loads_checks'/name,checks/name)
    runs=[];sections=[];esc=lambda x:html.escape(str(x),quote=True)
    for role,item in {**data,'diagnostic':old}.items():
        source=item['directory'];shutil.copytree(source,out/'runs'/item['label']);w.atomic(out/'runs'/item['label']/'recorded_verdict.json',item['verdict']);build=w.read(source/'build_result.json');cases=[];tables=[]
        if role not in ('wrong_geometry','diagnostic') and (not artifacts.verify_manifest(build['artifact_manifest'])['ok'] or build['artifact_roundtrip']['status']!='passed'):raise RuntimeError('交换凭据失效')
        def relative(p):return (Path('runs')/item['label']/Path(p).resolve().relative_to(source)).as_posix()
        links={'native':relative(item['geometry']['native'])}
        for name in ('step','stl','preview'):
            if build.get(name):links[name]=relative(build[name])
        if item['evidence']:
            if role=='diagnostic':links['analysis_native']=relative(Path(item['state']['evidence']['path']).parent/'analysis_model.sldprt')
            else:
                for row in item['evidence']['cases']:
                    for i,level in enumerate(row['meshes']):links[f'analysis_{row["case_id"]}_{i+1}']=relative(level['analysis_native'])
        for row in (item['evidence'] or {}).get('cases',[]):
            case=next(c for c in item['inputs']['mechanical']['cases'] if c['id']==row['case_id']);verdict=next(c for c in item['verdict']['cases'] if c['id']==case['id']);wr=load_cases.wrench(case,item['inputs']['config']['targets'][case['load_target']]);applied=[a+b for a,b in zip(joint.cross(item['inputs']['config']['targets'][case['load_target']]['center_m'],wr['force_N']),wr['torque_Nm'])];levels=row['meshes']
            result={'id':case['id'],'load':case['load'],'verdict':verdict,'meshes':levels,'max_force_residual_N':max(math.dist(v['reaction_force_N'],[-f for f in wr['force_N']]) for v in levels),'max_moment_residual_Nm':max(math.hypot(*[a+b for a,b in zip(v['reaction_moment_Nm'],applied)]) for v in levels),'last_relative_change':{k:abs(levels[-1][k]-levels[-2][k])/levels[-1][k] for k in ('max_von_mises_Pa','max_displacement_m')}};cases.append(result)
            rows=''.join('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in (f"{level['size_m']*1000:g}",level['nodes'],f"{level['max_von_mises_Pa']/1e6:.6f}",f"{level['max_displacement_m']*1000:.8f}"))+'</tr>' for level in levels)
            refs=verdict.get('reference_check',{}).get('checks',[]);text='；'.join(f'{c["metric"]}偏差{c["relative_error"]:.4%}' for c in refs)
            tables.append(f'<h3>{esc(case["id"])} · {esc(verdict["status"])}</h3><p>{esc(case["load"])}</p><table><tr><th>网格mm</th><th>节点</th><th>应力MPa</th><th>位移mm</th></tr>{rows}</table><p>{esc(text)}</p><p>最大合力残差{result["max_force_residual_N"]:.6e} N，最大力矩残差{result["max_moment_residual_Nm"]:.6e} Nm。错误：{esc(verdict["errors"])}。</p>')
        if not tables:tables=['<p>错误孔径12mm与图纸10mm不符，独立几何验收拒绝，分析启动0次。</p>']
        run={'role':role,'label':item['label'],'verdict':item['verdict'],'cases':cases,'links':links};runs.append(run);nav=' · '.join(f'<a href="{p}">{k}</a>' for k,p in links.items());sections.append(f'<section><h2>{esc(role)} / {esc(item["label"])}</h2><p>力学 {item["verdict"]["mechanical_status"]}；工程合格false。</p>{"".join(tables)}<p>{nav} · <a href="runs/{item["label"]}/recorded_verdict.json">完整结论</a></p></section>')
    paths={p['path'] for item in data.values() for p in item['inputs']['files']}
    paths|={str(p) for p in (ROOT/'examples').glob('m2_loads*.json')};paths|={str(ROOT/p) for p in ('tools/m2_loads_delivery.py','tools/check_m2_loads.py','tools/probe_m2_remote_live.py','tools/run_m2_live.py','run_m2.py','docs/M2-端面压力与纯扭矩验证.md')}
    for name in paths:
        p=w.inside(ROOT,name);dest=out/'inputs_and_tools'/p.relative_to(ROOT);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dest)
    shutil.copy2(BASE/'batch.json',out/'batch.json');probe=Path(w.read(ROOT/'output/m2_remote_probe/latest.json')['path']);shutil.copytree(probe.parent,out/'remote_probe');shutil.copytree(ROOT/'output/m2_remote_probe',out/'all_remote_probes');shutil.copytree(BASE/'nominal_run2',out/'technical_failures/nominal_run2')
    limitations=['仅端面均布压力，不是泵体内压、压力容器或环向应力验收','材料nu=0和载荷均为合成验证输入；原泵阀缺失尺寸、实际材料/工况继续待确认','纯扭矩采用明确分布远程力矩，不把加载面刚性化；类型与分量、位置、单位回读，反力独立核对','本环境重复远程耦合求解出现错误24，采用每研究独立文件、无其他文档时重新初始化插件；有其他文档就停止隔离','首轮圆柱Torque API的平衡失败、第二轮错误24及全部诊断保留，不能沿用为通过结果','仍是单实体线性静力，不外推疲劳、屈曲、接触或装配性能','原始路径和代码绑定保留，迁移需复核，不能改绑旧分析']
    summary={'created_at':w.now(),'scope':'controlled end pressure and distributed pure torque','pilot_validation':'passed','engineering_accepted':False,'bindings':bindings(data),'sources_digest':digest,'runs':runs,'tests':offline['tests'],**counts,'limitations':limitations};w.atomic(out/'summary.json',summary)
    head='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>M2-C 压力与纯扭矩</title><style>body{font:16px/1.65 "Microsoft YaHei",sans-serif;color:#243846;background:#f1f4f6;max-width:1120px;margin:30px auto;padding:0 20px}section,.notice{padding:22px;background:white;margin:22px 0;border-radius:10px}.notice{border-left:5px solid #ad7629}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}td,th{border-bottom:1px solid #ddd;padding:8px;text-align:right}a{color:#165f98}img{max-width:100%}@media(max-width:700px){section{overflow:auto}table{font-size:12px}}</style><h1>M2 第三批：端面压力与正反纯扭矩</h1><div class="notice"><strong>受控单件验证，客户工程合格false。</strong><p>独立图纸OD20/ID10/L60mm，固定z=0环面。单独计算端面压力2MPa、正反5Nm；反例压力30MPa和扭矩20Nm。限值始终20MPa、位移0.1mm、屈服比2。材料E200GPa、nu0、屈服250MPa、密度7800。</p><p>压力通过ICWPressure；纯扭矩通过全局坐标、无合力的ICWRemoteLoad分布耦合。预设零合力残差≤0.001N，整体力矩残差≤0.001Nm，压力合力相对残差≤1%，末两档网格应力/位移变化≤2%，Jacobian≤10；解析应力偏差≤5%、位移≤3%。失败首轮的限值没有放宽。</p></div><img src="inputs_and_tools/requirements/sources/m2_sleeve.svg" alt="受控套筒独立图纸">'''
    tail=f'<section><h2>检查与范围</h2><p>{offline["tests"]}项回归及v2冒烟、{counts["controls"]}项控制；15个最终研究与9个首轮失败诊断研究均只读重开，原始产物哈希不变。</p><ul>'+''.join('<li>'+esc(v)+'</li>' for v in limitations)+'</ul><p><a href="summary.json">数据汇总</a> · <a href="checks/controls.json">失效控制</a> · <a href="checks/verification.json">保存研究重开</a> · <a href="checks/checks.log">测试日志</a> · <a href="remote_probe/diagnostic.json">分布力矩诊断</a></p><p>独立参考：<a href="https://ocw.mit.edu/courses/1-050-solid-mechanics-fall-2004/8c30fdf15d9d50c02f4215903c847d7f_emech8_04.pdf">MIT圆截面扭转</a>。解析核对不替代实际FEA。</p></section></html>'
    (out/'index.html').write_text(head+''.join(sections)+tail,encoding='utf-8');w.atomic(out/'release_manifest.json',{'files':w.inventory(out),'engineering_accepted':False,'scope':summary['scope']});archive=out/'m2_surface_loads_evidence.zip'
    with ZipFile(archive,'w',ZIP_DEFLATED) as z:
        for a in w.read(out/'release_manifest.json')['files']:z.write(out/a['path'],a['path'])
        z.write(out/'release_manifest.json','release_manifest.json')
    verified=verify_release(archive,w.sha(out/'release_manifest.json'));receipt={'report':str(out/'index.html'),'zip':str(archive),'zip_sha256':w.sha(archive),'manifest_sha256':w.sha(out/'release_manifest.json'),'verification':verified,'engineering_accepted':False};w.atomic(out/'receipt.json',receipt);w.atomic(out.parent/'latest.json',receipt);print(json.dumps(receipt,ensure_ascii=False,indent=2));return True

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['controls','reopen','package']);args=parser.parse_args();raise SystemExit(not globals()[args.action]())
