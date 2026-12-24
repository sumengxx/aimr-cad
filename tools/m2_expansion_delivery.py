"""Verify and package the M2-B controlled batch; never repair or rebind old evidence."""
import argparse,copy,html,json,math,shutil,site,sys,traceback
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile,ZIP_DEFLATED
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w,artifacts
from core.fixture_workflow import verify_release
from mechanics import part_workflow as flow,single_part as joint,requirements as r
BASE=ROOT/'output/m2_rect_beam'

def batch():
    definition=w.read(BASE/'batch.json');items={}
    for role,label in definition['runs'].items():
        directory=w.inside(BASE,BASE/label);inputs,state=flow.load(directory);verdict=flow.evaluate(directory)
        expected=('failed','unverified') if role=='wrong_geometry' else ('passed','failed' if role=='overload' else 'passed')
        if (verdict['geometry_status'],verdict['mechanical_status'])!=expected or verdict['engineering_accepted']:raise RuntimeError('批次验收状态不符: '+role+repr(verdict))
        if role=='overload' and ({error for c in verdict['cases'] for error in c['errors']}!={'STRESS_LIMIT'} or any(c['pending'] for c in verdict['cases'])):raise RuntimeError('超限反例必须只因固定应力限值失败')
        if role=='wrong_geometry' and (state['attempts'] or state.get('evidence')):raise RuntimeError('错误几何启动了分析')
        geometry=w.read(state['geometry']['path']);evidence=w.read(state['evidence']['path']) if state.get('evidence') else None
        items[role]=dict(label=label,directory=directory,inputs=inputs,state=state,verdict=verdict,geometry=geometry,evidence=evidence)
    if set(items)!={'nominal','overload','wrong_geometry'}:raise RuntimeError('批次角色集合不完整')
    return items

def fresh(kind):
    out=BASE/kind/uuid4().hex[:12];out.mkdir(parents=True);return out

def publish(out,name,data):
    data['tool_sha256']=w.sha(__file__)
    w.atomic(out/name,data);w.atomic(out.parent/'latest.json',{'path':str(out/name)});print(json.dumps({'path':str(out/name),'ok':data.get('ok'),'error':data.get('error')},ensure_ascii=False),flush=True)

def bound(items):
    return {role:{'directory':str(item['directory']),'input_sha256':item['state']['input_sha256'],'geometry_sha256':item['state']['geometry']['sha256'],'evidence_sha256':item['state'].get('evidence',{}).get('sha256')} for role,item in items.items()}

def controls():
    items=batch();out=fresh('controls');nominal=items['nominal'];data={'ok':False,'scope':'fault_injection_on_copies_not_solver_evidence','bindings':bound(items),'sources_digest':w.digest(joint.source_files()),'controls':[]}
    def check(name,condition):
        data['controls'].append({'name':name,'passed':bool(condition)})
        if not condition:raise RuntimeError('控制未通过: '+name)
    try:
        baseline=w.read(nominal['directory']/'resume_baseline.json');build=w.read(nominal['directory']/'build_result.json')
        check('resume_preserves_geometry_native_and_build_id',baseline['geometry']==nominal['state']['geometry'] and baseline['native_sha256']==w.sha(baseline['native']) and baseline['build_id']==build['build_id'] and baseline['attempts']==[] and len(nominal['state']['attempts'])==1)
        for role,item in items.items():
            with patch('bridge.sw_session.SWSession',side_effect=RuntimeError('NO_CAD_EXPECTED')):resumed=flow.execute(item['directory'])
            check('completed_or_blocked_resume_without_CAD_'+role,resumed==item['verdict'])
        check('all_three_independent_references_pass',len(nominal['verdict']['cases'])==3 and all(c['reference_check']['passed'] for c in nominal['verdict']['cases']))
        evidence=nominal['evidence'];geometry=nominal['geometry'];inputs=nominal['inputs'];spec=copy.deepcopy(inputs['mechanical']);spec['cases'][0]['force_N'][0]*=2
        check('old_analysis_refused_after_load_revision',any(f['code']=='STALE_ANALYSIS' for f in r.assess(spec,geometry['model_binding'],evidence)['findings']))
        try:flow.load(ROOT/'output/m2_single_part/nominal_run2')
        except w.IntegrityError as exc:check('prior_batch_refused_by_current_code','SOURCE_CHANGED' in str(exc))
        else:check('prior_batch_refused_by_current_code',False)
        for index,item in enumerate(inputs['files']):
            dest=out/'input_faults'/str(index)/Path(item['path']).name;dest.parent.mkdir(parents=True);shutil.copy2(item['path'],dest)
            modified=copy.deepcopy(inputs);modified['files'][index]['path']=str(dest);modified['fingerprint']=w.digest({k:v for k,v in modified.items() if k!='fingerprint'})
            check('copied_input_baseline_'+str(index),not joint.verify_inputs(modified))
            with dest.open('ab') as stream:stream.write(b'\nFAULT_INJECTION_ONLY')
            check('modified_input_refused_'+Path(item['path']).name,'DRAWING_OR_REQUIREMENTS_CHANGED' in joint.verify_inputs(modified))
        def mutate_raw(ev,case_index,mesh_index,fn,tag):
            row=ev['cases'][case_index];level=row['meshes'][mesh_index];old=level['raw_results_path'];raw=w.read(old);fn(raw,level);p=out/'raw_faults'/tag/f'{case_index}_{mesh_index}.json';w.atomic(p,raw);level['raw_results_path']=str(p)
            for item in row['artifacts']:
                if item['path']==old:item.update(path=str(p),sha256=w.sha(p))
        ev=copy.deepcopy(evidence);ev['cases'][0]['meshes'][0]['reaction_moment_Nm'][0]+=.1
        check('moment_summary_cannot_be_forged','MOMENT_UNVERIFIED' in joint.assess(inputs,geometry,ev)['cases'][0]['pending'])
        ev=copy.deepcopy(evidence)
        mutate_raw(ev,0,0,lambda raw,level:raw['support_nodes_m'].__setitem__(1,.001),'wrong_fixed_plane')
        check('fixed_node_on_wrong_plane_refused','MOMENT_UNVERIFIED' in joint.assess(inputs,geometry,ev)['cases'][0]['pending'])
        ev=copy.deepcopy(evidence);ev['cases'][0]['setup_readback'][0]['force_N']=[0,1000,0]
        check('wrong_global_load_direction_refused','LOAD_MISMATCH' in joint.assess(inputs,geometry,ev)['cases'][0]['errors'])
        for key,name in (('max_von_mises_Pa','stress'),('max_displacement_m','displacement')):
            ev=copy.deepcopy(evidence)
            def half(raw,level):level[key]*=.5;raw[name][3]=level[key]
            for index in range(len(ev['cases'][0]['meshes'])):mutate_raw(ev,0,index,half,'half_'+name)
            check('balanced_but_wrong_'+name+'_refused','ANALYTICAL_CROSSCHECK_FAILED' in joint.assess(inputs,geometry,ev)['cases'][0]['errors'])
        ev=copy.deepcopy(evidence);ev['cases'][0]['artifacts']=[a for a in ev['cases'][0]['artifacts'] if Path(a['path']).suffix.lower()!='.cwr']
        check('missing_native_solver_data_refused','NATIVE_SOLVER_FILES_MISSING' in joint.assess(inputs,geometry,ev)['cases'][0]['pending'])
        for role,item in items.items():
            check('original_evidence_unchanged_'+role,flow.evaluate(item['directory'])==item['verdict'])
        historical=ROOT/'output/m2_delivery/2e35a8bd95cc/m2_evidence.zip'
        check('prior_M2_archive_unchanged',w.sha(historical)=='dbbc5708f483ec5aad46da17fc5c81c01155e2894ed943f8f0373ac2ee680d16')
        data['ok']=True
    except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc())
    publish(out,'controls.json',data);return data['ok']

def reopen():
    from bridge.sw_session import SWSession,cast
    from simulation import runtime as sim
    items=batch();out=fresh('reopen');data={'ok':False,'read_only':True,'solver_run':False,'bindings':bound(items),'sources_digest':w.digest(joint.source_files()),'studies':[]};session=None;original=None
    with w.lock(ROOT/'output/.p6_cad.lock'):
        try:
            session=SWSession(visible=True);active=cast(session.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None
            for role,item in items.items():
                if item['evidence'] is None:continue
                evidence=item['evidence'];native=Path(item['state']['evidence']['path']).parent/'analysis_model.sldprt';all_artifacts={a['path']:a['sha256'] for c in evidence['cases'] for a in c['artifacts']}
                for doc in session.documents():
                    if cast(doc,'IModelDoc2').GetTitle().lower()==native.name.lower():raise RuntimeError('同名用户文档已开，未接管')
                model=cast(session.app.OpenDoc6(str(native),1,3,'',0,0),'IModelDoc2')
                if model is None:raise RuntimeError('研究原生件只读重开失败')
                session.model=model;session.app.ActivateDoc2(model.GetTitle(),False,0);_,cosmos,_=sim.connect(session.app,allow_load=False)
                if cosmos is None:raise RuntimeError('现有插件接口不可用')
                manager=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager');expected=[(c['case_id'],i,v) for c in evidence['cases'] for i,v in enumerate(c['meshes'])]
                if manager.StudyCount!=len(expected):raise RuntimeError('研究数量不符')
                for index,(case_id,mesh_index,level) in enumerate(expected):
                    manager.ActiveStudy=index;study=sim.cast(manager.GetStudy(index),'ICWStudy');mesh=sim.cast(study.Mesh,'ICWMesh');results=sim.cast(study.Results,'ICWResults');stress,_=sim.object_and_error(results.GetMinMaxStress(9,0,1,None,0,0));disp,_=sim.object_and_error(results.GetMinMaxDisplacement(3,1,None,2,0))
                    if study.Name!=f'M2_{case_id}_{mesh_index+1}' or mesh.NodeCount!=level['nodes'] or not math.isclose(stress[3],level['max_von_mises_Pa'],rel_tol=1e-10) or not math.isclose(disp[3],level['max_displacement_m'],rel_tol=1e-10):raise RuntimeError('保存研究与数值证据不符')
                    data['studies'].append({'role':role,'name':study.Name,'nodes':mesh.NodeCount,'stress_Pa':stress[3],'displacement_m':disp[3]})
                session.close_current()
                if any(w.sha(p)!=digest for p,digest in all_artifacts.items()):raise RuntimeError('只读检查改变原产物')
            if len(data['studies'])!=12:raise RuntimeError('首批扩展预期12个研究')
            data['ok']=True
        except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc())
        finally:
            if session:
                session.close_current()
                if original:session.app.ActivateDoc2(original,False,0)
            publish(out,'verification.json',data)
    return data['ok']

def package():
    items=batch();out=fresh('delivery');checks=out/'checks';checks.mkdir();bindings=bound(items);sources_digest=w.digest(joint.source_files())
    for kind,filename in (('controls','controls.json'),('reopen','verification.json')):
        path=Path(w.read(BASE/kind/'latest.json')['path']);data=w.read(path)
        if data.get('ok') is not True or data['bindings']!=bindings or data['sources_digest']!=sources_digest or data.get('tool_sha256')!=w.sha(__file__):raise RuntimeError('验证未绑定当前批次: '+kind)
        if kind=='reopen' and (data.get('read_only') is not True or data.get('solver_run') is not False or len(data['studies'])!=12):raise RuntimeError('研究重开不完整')
        shutil.copy2(path,checks/filename)
    offline=w.read(ROOT/'output/m2_expansion_checks/checks.json')
    if not offline['ok'] or not offline['v2_smoke'] or offline.get('sources_digest')!=sources_digest or offline.get('tool_sha256')!=w.sha(ROOT/'tools/check_m2_expansion.py'):raise RuntimeError('当前版本回归未通过')
    for name in ('checks.json','checks.log','v2_smoke.log'):shutil.copy2(ROOT/'output/m2_expansion_checks'/name,checks/name)
    runs=[];sections=[];esc=lambda v:html.escape(str(v),quote=True)
    for role,item in items.items():
        source=item['directory'];target=out/'runs'/item['label'];shutil.copytree(source,target);w.atomic(target/'reassessment.json',item['verdict']);build=w.read(source/'build_result.json');audit=w.read(source/'geometry_audit.json')
        if role!='wrong_geometry' and (not artifacts.verify_manifest(build['artifact_manifest'])['ok'] or build['artifact_roundtrip']['status']!='passed'):raise RuntimeError('几何交换凭据无效')
        def relative(path):return (Path('runs')/item['label']/Path(path).resolve().relative_to(source)).as_posix()
        links={'native':relative(item['geometry']['native'])}
        for kind in ('step','stl','preview'):
            if build.get(kind):links[kind]=relative(build[kind])
        if item['evidence']:links['analysis_native']=relative(Path(item['state']['evidence']['path']).parent/'analysis_model.sldprt')
        cases=[];tables=[]
        for row in (item['evidence'] or {}).get('cases',[]):
            case=next(c for c in item['inputs']['mechanical']['cases'] if c['id']==row['case_id']);verdict=next(c for c in item['verdict']['cases'] if c['id']==row['case_id']);levels=row['meshes'];applied=joint.cross(item['inputs']['config']['targets'][case['load_target']]['center_m'],case['force_N'])
            result={'id':case['id'],'force_N':case['force_N'],'verdict':verdict,'meshes':levels,'max_force_relative_error':max(math.dist(v['reaction_force_N'],[-f for f in case['force_N']])/math.hypot(*case['force_N']) for v in levels),'max_moment_residual_Nm':max(math.hypot(*[a+b for a,b in zip(v['reaction_moment_Nm'],applied)]) for v in levels),'last_relative_change':{key:abs(levels[-1][key]-levels[-2][key])/levels[-1][key] for key in ('max_von_mises_Pa','max_displacement_m')}};cases.append(result)
            rows=''.join('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in (f"{level['size_m']*1000:g}",level['nodes'],level['elements'],f"{level['max_von_mises_Pa']/1e6:.6f}",f"{level['max_displacement_m']*1000:.8f}"))+'</tr>' for level in levels)
            reference=verdict['reference_check'];comparison='；'.join(f"{c['metric']}: 偏差{c['relative_error']:.3%} / 容差{c['tolerance']:.0%}" for c in reference['checks'])
            tables.append(f'<h3>{esc(case["id"])} · {esc(case["force_N"])} N · {esc(verdict["status"])}</h3><table><tr><th>网格mm</th><th>节点</th><th>单元</th><th>von Mises MPa</th><th>位移mm</th></tr>{rows}</table><p>{esc(comparison)}</p><p>合力相对残差 {result["max_force_relative_error"]:.3e}，力矩残差 {result["max_moment_residual_Nm"]:.3e} Nm；末两档应力变化 {result["last_relative_change"]["max_von_mises_Pa"]:.3%}、位移变化 {result["last_relative_change"]["max_displacement_m"]:.3%}。</p>')
        if not tables:tables=['<p>Y向尺寸从8错误建为10mm。独立图纸包络、截面区间和净体积检查拒绝；零次分析启动。</p>']
        run={'role':role,'label':item['label'],'geometry_status':item['verdict']['geometry_status'],'mechanical_status':item['verdict']['mechanical_status'],'engineering_accepted':False,'drawing_checks':len(audit['drawing']['checks']),'links':links,'cases':cases};runs.append(run)
        nav=' · '.join(f'<a href="{path}">{kind}</a>' for kind,path in links.items())+f' · <a href="runs/{item["label"]}/reassessment.json">联合验收</a>'
        sections.append(f'<section><h2>{esc(role)}</h2><p>几何 {run["geometry_status"]}；力学 <strong>{run["mechanical_status"]}</strong>；工程合格 false。</p>{"".join(tables)}<p>{nav}</p></section>')
    paths=['requirements/sources/m2_rect_beam.svg','requirements/m2_rect_beam_b.json','examples/mechanical_pending.json','run_m2.py','tools/run_m2_live.py','tools/m2_expansion_delivery.py','tools/check_m2_expansion.py']+[p.relative_to(ROOT).as_posix() for p in (ROOT/'examples').glob('m2_rect_beam*.json')]
    for name in paths:
        dest=out/'inputs_and_tools'/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/name,dest)
    limits=['人工绘制的受控图纸和结构化输入，不代表任意工程图自动识别','真实求解仅覆盖本矩形梁X向拉伸和Y/Z两向弯曲；X端面与原套筒Z端面有实机证据，其余轴排列仅离线验证','合成nu=0材料与受控载荷；不是用户泵体/阀体的材料或工况','独立梁公式仅作结果核对；有限长度、三维夹持和端面均布载荷效应保留在真实结果中','仍是单实体线性静力；接触、装配、扭矩/压力、非线性、疲劳和屈曲尚未在M2-B验收','原泵体未定尺寸、材料、工况继续待确认；工程合格始终false','包内原始研究保留生成时路径绑定，迁移需另行验证，不能改绑为新模型']
    summary={'created_at':w.now(),'pilot_validation':'passed','scope':'M2-B controlled rectangular prism','engineering_accepted':False,'bindings':bindings,'sources_digest':sources_digest,'runs':runs,'unit_tests':offline['tests'],'v2_smoke':True,'controls':len(w.read(checks/'controls.json')['controls']),'studies_reopened':12,'limitations':limits};w.atomic(out/'summary.json',summary)
    intro='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>M2 第二批：矩形梁与全局轴向</title><style>body{font:16px/1.65 "Microsoft YaHei",sans-serif;max-width:1120px;margin:32px auto;padding:0 20px;background:#f1f4f6;color:#243846}section,.notice{padding:22px;background:white;border-radius:10px;margin:22px 0}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{border-bottom:1px solid #ddd;padding:8px;text-align:right}img{max-width:100%;height:auto}a{color:#165f98}.notice{border-left:5px solid #ad7629}@media(max-width:700px){section{overflow:auto}table{font-size:12px}}</style><h1>M2 第二批：矩形截面、X轴端面与三方向载荷</h1><p>图纸 → 主执行器 → 独立几何与交换复核 → 三网格真实求解 → 解析核对 → 失效控制与原生研究重开。</p><div class="notice"><strong>受控验证，不是客户工程合格。</strong><p>80×8×12mm单实体，沿X；固定X=0端面，X=80端面均布合力。分开计算+X1000N拉伸、+Y10N弯曲、+Z10N弯曲。超限反例为+X3000N，始终使用20MPa、位移0.1mm、屈服比下限2。</p><p>E200GPa、nu0、屈服250MPa、密度7800kg/m³。解析容差预先设定应力8%、位移5%；末两档网格变化≤2%、反力残差≤1%、力矩残差≤0.001Nm、Jacobian≤10。没有排除最大应力热点。</p></div><img src="inputs_and_tools/requirements/sources/m2_rect_beam.svg" alt="独立受控验证梁图纸">'''
    tail=f'<section><h2>证据与范围</h2><p>{offline["tests"]}项测试与v2冒烟、{summary["controls"]}项控制、12个已保存研究只读重开通过。</p><ul>'+''.join('<li>'+esc(x)+'</li>' for x in limits)+'</ul><p><a href="summary.json">汇总数据</a> · <a href="checks/checks.log">测试日志</a> · <a href="checks/controls.json">恢复与失效控制</a> · <a href="checks/verification.json">研究重开</a></p><p>参考：<a href="https://ocw.mit.edu/courses/2-080j-structural-mechanics-fall-2013/c51fc7cab20fd38e5f41a3470e2d4da7_MIT2_080JF13_Recitation3.pdf">MIT 2.080J 梁方程</a>。公式仅作独立核对，有限元结果单独保留。</p></section></html>'
    (out/'index.html').write_text(intro+''.join(sections)+tail,encoding='utf-8');w.atomic(out/'release_manifest.json',{'files':w.inventory(out),'engineering_accepted':False,'scope':summary['scope']});archive=out/'m2_rect_beam_evidence.zip'
    with ZipFile(archive,'w',ZIP_DEFLATED) as z:
        for item in w.read(out/'release_manifest.json')['files']:z.write(out/item['path'],item['path'])
        z.write(out/'release_manifest.json','release_manifest.json')
    verified=verify_release(archive,w.sha(out/'release_manifest.json'));receipt={'report':str(out/'index.html'),'zip':str(archive),'zip_sha256':w.sha(archive),'manifest_sha256':w.sha(out/'release_manifest.json'),'verification':verified,'engineering_accepted':False};w.atomic(out/'receipt.json',receipt);w.atomic(out.parent/'latest.json',receipt);print(json.dumps(receipt,ensure_ascii=False,indent=2));return True

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['controls','reopen','package']);args=parser.parse_args();raise SystemExit(not globals()[args.action]())
