"""Reassess real M1 studies and publish an immutable diagnostic evidence bundle."""
import html,json,math,os,shutil,subprocess,sys
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile,ZIP_DEFLATED
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from core.fixture_workflow import verify_release
from mechanics import requirements as r,benchmarks as b

def cli(args,expected,log):
    result=subprocess.run([sys.executable,'-X','utf8',str(ROOT/'run_mechanical.py'),*args],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    log.write_text(result.stdout+result.stderr,encoding='utf-8')
    if result.returncode!=expected:raise RuntimeError(f'CLI exit {result.returncode}, expected {expected}')
    return {'args':args,'expected_exit':expected,'actual_exit':result.returncode,'ok':True}

def main():
    out=ROOT/'output/m0_m1_delivery'/uuid4().hex[:12];out.mkdir(parents=True)
    reopen_path=Path(w.read(ROOT/'output/m1_reopen/latest.json')['path']);w.inside(ROOT/'output/m1_reopen',reopen_path);reopened=w.read(reopen_path)
    if reopened.get('ok') is not True or reopened.get('read_only') is not True or reopened.get('solver_run') is not False or len(reopened.get('studies',[]))!=9:raise RuntimeError('原生重开检查未通过')
    runs=[];cli_checks=[];source_set=None
    for label in ('axial_bar_nominal','cantilever_nominal','axial_bar_overload'):
        source=Path(w.read(ROOT/'output/m1_static'/label/'latest.json')['directory'])
        w.inside(ROOT/'output/m1_static',source)
        spec=w.read(source/'requirements.json');model=w.read(source/'model_binding.json');data=w.read(source/'evidence.json')
        saved=next(item for item in reopened['bindings'] if item['label']==label)
        if w.sha(saved['native'])!=saved['native_sha256'] or w.sha(source/'evidence.json')!=saved['evidence_sha256']:raise RuntimeError('原生重开凭据已经失效: '+label)
        assessment=r.assess(spec,model,data);expected='failed' if label.endswith('overload') else 'passed'
        if not data.get('validation_passed') or assessment['mechanical_status']!=expected or assessment['engineering_accepted']:raise RuntimeError('算例不能交付: '+label)
        if any(c['pending'] for c in assessment['cases']):raise RuntimeError('存在未验证证据: '+label)
        if expected=='failed' and {e for c in assessment['cases'] for e in c['errors']}!={'STRESS_LIMIT'}:raise RuntimeError('反例必须因真实应力超限被拒绝')
        reference=b.reference(data['benchmark'],spec);last=data['cases'][0]['meshes'][-1]
        analytic_errors={'displacement_relative':abs(last['max_displacement_m']/reference['displacement_m']-1)}
        if data['benchmark']=='axial_bar':analytic_errors['stress_relative']=abs(last['max_von_mises_Pa']/reference['stress_Pa']-1)
        if any(value>.03 for value in analytic_errors.values()):raise RuntimeError('解析核对失败: '+label)
        if source_set is None:source_set=data['sources']
        elif source_set!=data['sources']:raise RuntimeError('最终算例必须使用同一来源版本')
        for path,digest in data['sources'].items():
            snapshot=source/'source'/path;w.inside(source/'source',snapshot)
            if w.sha(snapshot)!=digest or w.sha(ROOT/path)!=digest:raise RuntimeError('分析来源快照不匹配: '+path)
        target=out/'studies'/label;shutil.copytree(source,target)
        native_names={p.stem.lower():p.name for p in target.iterdir() if p.suffix.lower()=='.sldprt'}
        w.atomic(target/'reassessment.json',assessment)
        args=['assess','--requirements',str(source/'requirements.json'),'--model',str(source/'model_binding.json'),'--evidence',str(source/'evidence.json')]
        cli_checks.append(cli(args,1 if expected=='failed' else 0,target/'cli_check.log'))
        levels=data['cases'][0]['meshes'];previous=levels[-2]
        runs.append({'label':label,'status':expected,'assessment':assessment,'levels':levels,'analytical_reference':reference,'analytical_relative_errors':analytic_errors,'native_names':native_names,
                     'last_two_mesh_relative_change':{key:abs(last[key]-previous[key])/abs(last[key]) for key in ('max_von_mises_Pa','max_displacement_m')},
                     'max_force_balance_relative':max(math.dist([a+v for a,v in zip(spec['cases'][0]['force_N'],level['reaction_force_N'])],[0,0,0])/math.hypot(*spec['cases'][0]['force_N']) for level in levels)})
    checks=out/'checks';checks.mkdir()
    shutil.copy2(reopen_path,checks/'saved_reopen.json')
    for source,name in ((ROOT/'output/m0_m1_checks/checks.json','m0_p6.json'),(ROOT/'output/m0_m1_checks/checks.log','m0_p6.log'),(ROOT/'output/m0_m1_checks/p5_regression/checks.json','p5.json'),(ROOT/'output/m0_m1_checks/p5_regression/checks.log','p5.log')):shutil.copy2(source,checks/name)
    for name in ('m0_p6.json','p5.json'):
        if not w.read(checks/name)['ok']:raise RuntimeError('离线回归未通过')
    env=os.environ.copy();env['TEMP']=env['TMP']=str(ROOT/'output/m0_m1_checks/tmp')
    smoke=subprocess.run([sys.executable,'-X','utf8','tests/test_build_v2_smoke.py'],cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf-8')
    (checks/'v2_smoke.log').write_text(smoke.stdout+smoke.stderr,encoding='utf-8')
    if smoke.returncode!=0:raise RuntimeError('v2 smoke failed')
    for name in ('m1_axial_bar.json','m1_cantilever.json','mechanical_pending.json'):
        (out/'examples').mkdir(exist_ok=True);shutil.copy2(ROOT/'examples'/name,out/'examples'/name)
    cli_checks.append(cli(['validate','--requirements',str(ROOT/'examples/mechanical_pending.json')],3,checks/'pending.log'))
    cli_checks.append(cli(['validate','--requirements',str(ROOT/'examples/m1_axial_bar.json')],0,checks/'complete.log'))
    cli_checks.append(cli(['validate','--requirements',str(out/'does_not_exist.json')],2,checks/'missing_file.log'))
    w.atomic(checks/'cli_checks.json',cli_checks)
    for path in ('run_mechanical.py','tools/package_m1.py','tools/check_m0_m1_offline.py','tools/verify_m1_saved_live.py','tests/test_mechanics.py'):
        target=out/'tools'/path;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/path,target)
    summary={'created_at':w.now(),'scope':'synthetic_benchmark_only','m0_contract':'implemented','m1_validation':'passed','engineering_accepted':False,
             'runs':runs,'unit_tests':w.read(checks/'m0_p6.json')['tests']+w.read(checks/'p5.json')['tests'],'v2_smoke':'passed','cli_checks':len(cli_checks),'native_reopen':'9 saved studies verified, original hashes unchanged',
             'limits':['仅单实体、线弹性、静力；未验证装配接触、疲劳、屈曲或非线性','本批验证整体合力平衡；未实现任意工程载荷的力矩平衡审查','当前三档网格指标通过，不代表对所有更细网格或应力奇异点的全域证明','实际泵体材料、载荷及缺失设计尺寸仍待确认；原整件状态不提升']}
    w.atomic(out/'summary.json',summary)
    esc=lambda value:html.escape(str(value),quote=True)
    sections=[]
    for run in runs:
        label=run['label'];rows=[]
        for level in run['levels']:
            rows.append('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in (f"{level['size_m']*1000:g}",level['nodes'],level['elements'],f"{level['max_von_mises_Pa']/1e6:.6f}",f"{level['max_displacement_m']*1000:.8f}",f"{level['worst_jacobian']:.6f}"))+'</tr>')
        sections.append(f'''<section><h2>{esc(label)} · <span class="{run['status']}">{esc(run['status'])}</span></h2>
<p>最大合力相对误差 {run['max_force_balance_relative']:.3e}；末两档应力变化 {run['last_two_mesh_relative_change']['max_von_mises_Pa']:.3%}、位移变化 {run['last_two_mesh_relative_change']['max_displacement_m']:.3%}。</p>
<table><thead><tr><th>网格 mm</th><th>节点</th><th>单元</th><th>最大 von Mises MPa</th><th>最大位移 mm</th><th>最差 Jacobian</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<p>解析位移相对误差 {run['analytical_relative_errors']['displacement_relative']:.4%}。梁的根部局部峰值不直接等同于梁理论应力。</p>
<p><a href="studies/{label}/requirements.json">需求与限值</a> · <a href="studies/{label}/{run['native_names']['input_model']}">不可变输入模型</a> · <a href="studies/{label}/{run['native_names']['analysis_model']}">含研究的原生件</a> · <a href="studies/{label}/evidence.json">原始证据</a> · <a href="studies/{label}/reassessment.json">独立再验收</a></p></section>''')
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>M0/M1 力学验证</title>
<style>body{font:16px/1.7 "Microsoft YaHei",sans-serif;max-width:1100px;margin:32px auto;padding:0 22px;background:#f4f6f8;color:#20313f}section,.note{background:white;padding:22px;margin:22px 0;border-radius:10px}h1,h2{line-height:1.4}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{text-align:right;padding:8px;border-bottom:1px solid #dde4e9}a{color:#125c9d}.passed{color:#16734a}.failed{color:#b33432}.note{border-left:5px solid #ba7c22}@media(max-width:720px){section{overflow:auto;padding:12px}table{font-size:12px}}</style>
<h1>M0/M1：工程需求契约与真实静力基准</h1><p>轴向压杆、悬臂梁的正向算例通过；3000 N 超限反例正确拒绝。三组均为真实 SolidWorks Simulation 求解，各保留三档网格、CWR、材料和边界回读。</p>
<div class="note"><strong>这是求解链验证，客户工程件尚未通过力学验收。</strong><p>10×10×100 mm 合成试件；合成各向同性线弹性材料 E=200 GPa、ν=0、屈服250 MPa、密度7800 kg/m³。ν=0用于避开轴向基准端部泊松约束影响，并非实际钢材牌号。固定 z_min，z_max 均布合力。正常压杆1000 N、梁10 N；压杆反例3000 N。应力限值始终20 MPa，位移0.1 mm，屈服比下限2。反例没有改宽限值。</p></div>
<p>几何、需求、力学分别记录；单位固定SI。三档网格5/3.5/2.5 mm，高质量实体、Intel求解器、无软弹簧/惯性释放/大位移。反力误差≤1%，末两档应力和位移变化≤2%，Jacobian≤10。这些是本项目基准策略，不是制造标准。</p>
''' + ''.join(sections)+f'''<section><h2>自动检查与边界</h2><p>{summary['unit_tests']} 项离线单元/回归测试、v2冒烟以及 {len(cli_checks)} 项CLI退出状态检查通过。三个原生件只读重开，9个研究的节点/应力回读一致，原始产物哈希未变。</p><ul>'''+''.join('<li>'+esc(v)+'</li>' for v in summary['limits'])+'''</ul><p><a href="summary.json">汇总数据</a> · <a href="checks/m0_p6.log">M0/P6日志</a> · <a href="checks/p5.log">P5日志</a> · <a href="checks/cli_checks.json">CLI检查</a> · <a href="checks/v2_smoke.log">冒烟日志</a> · <a href="checks/saved_reopen.json">原生重开证据</a> · <a href="examples/mechanical_pending.json">实际工程待填模板</a></p><p>原证据保留当时的绝对路径和版本摘要；压缩包通过独立清单校验全部字节，不改写历史分析绑定。重定位或模型/工况变更后的新验收需重新绑定。</p></section></html>'''
    (out/'index.html').write_text(page,encoding='utf-8')
    w.atomic(out/'release_manifest.json',{'files':w.inventory(out),'engineering_accepted':False,'scope':'M0_M1_synthetic_validation'})
    archive=out/'m0_m1_evidence.zip'
    with ZipFile(archive,'w',ZIP_DEFLATED) as z:
        for item in w.read(out/'release_manifest.json')['files']:z.write(out/item['path'],item['path'])
        z.write(out/'release_manifest.json','release_manifest.json')
    verified=verify_release(archive,w.sha(out/'release_manifest.json'))
    receipt={'report':str(out/'index.html'),'zip':str(archive),'zip_sha256':w.sha(archive),'manifest_sha256':w.sha(out/'release_manifest.json'),'verification':verified,'engineering_accepted':False}
    w.atomic(out/'receipt.json',receipt);w.atomic(out.parent/'latest.json',receipt);print(json.dumps(receipt,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
