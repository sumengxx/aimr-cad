"""Publish the bounded M2 drawing-to-static pilot, preserving negative verdicts."""
import html,json,math,os,shutil,subprocess,sys
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile,ZIP_DEFLATED
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w,artifacts
from core.fixture_workflow import verify_release
from mechanics import part_workflow as flow,single_part as joint

def main():
    out=ROOT/'output/m2_delivery'/uuid4().hex[:12];out.mkdir(parents=True);runs=[]
    revision_path=Path(w.read(ROOT/'output/m2_revision_controls/latest.json')['path']);revision=w.read(revision_path)
    saved_path=Path(w.read(ROOT/'output/m2_reopen/latest.json')['path']);saved=w.read(saved_path)
    if revision.get('ok') is not True or saved.get('ok') is not True or saved.get('read_only') is not True or len(saved['studies'])!=12:raise RuntimeError('变更/原生重开控制未通过')
    for label,expected_geometry,expected_mechanics in (('nominal_run2','passed','passed'),('overload_run1','passed','failed'),('wrong_bore_run1','failed','unverified')):
        source=ROOT/'output/m2_single_part'/label;inputs,state=flow.load(source);verdict=flow.evaluate(source);geometry=w.read(state['geometry']['path']);audit=w.read(source/'geometry_audit.json');build=w.read(source/'build_result.json')
        if verdict['geometry_status']!=expected_geometry or verdict['mechanical_status']!=expected_mechanics or verdict['engineering_accepted']:raise RuntimeError('M2验收不符: '+label)
        if expected_geometry=='failed' and (state['attempts'] or state.get('evidence')):raise RuntimeError('错误孔径不应启动求解')
        if expected_geometry=='passed' and (not artifacts.verify_manifest(build['artifact_manifest'])['ok'] or build['artifact_roundtrip']['status']!='passed'):raise RuntimeError('几何交换产物不一致')
        evidence=w.read(state['evidence']['path']) if state.get('evidence') else None
        if evidence:
            guard=next(item for item in saved['bindings'] if item['directory']==str(source))
            if guard['evidence_sha256']!=w.sha(state['evidence']['path']) or guard['geometry_sha256']!=state['geometry']['sha256'] or w.sha(guard['native'])!=guard['native_sha256']:raise RuntimeError('重开凭据失效')
            if expected_mechanics=='failed' and ({e for case in verdict['cases'] for e in case['errors']}!={'STRESS_LIMIT'} or any(case['pending'] for case in verdict['cases'])):raise RuntimeError('反例必须只因应力限值被拒绝')
        target=out/'runs'/label;shutil.copytree(source,target);w.atomic(target/'reassessment.json',verdict)
        native=next(p for p in Path(geometry['native']).parent.iterdir() if p.name.lower()==Path(geometry['native']).name.lower())
        native_relative=(Path('runs')/label/native.relative_to(source)).as_posix()
        run={'label':label,'geometry_status':expected_geometry,'mechanical_status':expected_mechanics,'engineering_accepted':False,'verdict':verdict,'native':native_relative,'drawing_checks':len(audit['drawing']['checks']),'analysis_attempts':len(state['attempts']),'cases':[]}
        if evidence:
            for case in evidence['cases']:
                definition=next(c for c in inputs['mechanical']['cases'] if c['id']==case['case_id']);target_geometry=inputs['config']['targets'][definition['load_target']];applied=joint.cross(target_geometry['center_m'],definition['force_N']);levels=case['meshes']
                run['cases'].append({'id':case['case_id'],'force_N':definition['force_N'],'status':next(c['status'] for c in verdict['cases'] if c['id']==case['case_id']),'meshes':levels,
                                     'last_mesh_change':{key:abs(levels[-1][key]-levels[-2][key])/abs(levels[-1][key]) for key in ('max_von_mises_Pa','max_displacement_m')},
                                     'max_force_relative_error':max(math.hypot(*[a+b for a,b in zip(level['reaction_force_N'],definition['force_N'])])/math.hypot(*definition['force_N']) for level in levels),
                                     'max_moment_error_Nm':max(math.hypot(*[a+b for a,b in zip(level['reaction_moment_Nm'],applied)]) for level in levels)})
        for role in ('step','stl','preview'):
            if build.get(role):run[role]=(Path('runs')/label/Path(build[role]).resolve().relative_to(source)).as_posix()
        runs.append(run)
    if revision['real_evidence_sha256']!=w.sha(w.read(ROOT/'output/m2_single_part/nominal_run2/state.json')['evidence']['path']):raise RuntimeError('变更测试未绑定当前正例')
    checks=out/'checks';checks.mkdir();shutil.copy2(revision_path,checks/'revision_controls.json');shutil.copy2(saved_path,checks/'saved_reopen.json')
    for name in ('checks.json','checks.log'):shutil.copy2(ROOT/'output/m2_checks'/name,checks/name)
    offline=w.read(checks/'checks.json')
    if offline['ok'] is not True:raise RuntimeError('离线回归未通过')
    env=os.environ.copy();env['TEMP']=env['TMP']=str(ROOT/'output/m2_checks/tmp')
    smoke=subprocess.run([sys.executable,'-X','utf8','tests/test_build_v2_smoke.py'],cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf-8');(checks/'v2_smoke.log').write_text(smoke.stdout+smoke.stderr,encoding='utf-8')
    if smoke.returncode:raise RuntimeError('v2冒烟失败')
    # Preserve authoritative drawing/config inputs independently of build plans.
    for path in ('requirements/sources/m2_sleeve.svg','requirements/m2_sleeve_a.json','examples/m2_sleeve.json','examples/m2_sleeve_negative.json','examples/m2_sleeve_geometry_negative.json','examples/m2_sleeve_instruction.json','examples/m2_sleeve_mechanics.json','examples/m2_sleeve_overload.json','examples/m2_sleeve_wrong_bore.json','examples/mechanical_pending.json','run_m2.py','tools/run_m2_live.py','tools/check_m2_revisions.py','tools/verify_m2_saved_live.py','tools/package_m2.py'):
        target=out/'inputs_and_tools'/path;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/path,target)
    summary={'created_at':w.now(),'m2_scope':'controlled_sleeve_drawing_pilot','pilot_validation':'passed','engineering_accepted':False,'runs':runs,'unit_tests':offline['tests'],'revision_controls':len(revision['controls']),'native_studies_reopened':len(saved['studies']),'v2_smoke':'passed',
             'limitations':['人工明确的受控SVG图纸和结构化需求，不证明任意用户图纸识别能力','只支持当前同轴套筒和唯一环形Z端面；不是任意零件/任意支承/装配求解器','材料和载荷为合成输入，不能移作实际泵阀工程数据','线弹性静力；未验证疲劳、屈曲、接触、非线性或制造公差','现有泵体/阀体未定尺寸和实际工况继续待确认，原泵体failed状态不变']}
    w.atomic(out/'summary.json',summary);esc=lambda x:html.escape(str(x),quote=True);sections=[]
    for run in runs:
        label=run['label'];parts=[]
        for case in run['cases']:
            rows=[]
            for level in case['meshes']:
                values=(f"{level['size_m']*1000:g}",level['nodes'],level['elements'],f"{level['max_von_mises_Pa']/1e6:.6f}",f"{level['max_displacement_m']*1000:.8f}",f"{level['worst_jacobian']:.5f}")
                rows.append('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in values)+'</tr>')
            parts.append(f'''<h3>{esc(case['id'])} · {esc(case['force_N'])} N · <span class="{case['status']}">{case['status']}</span></h3><table><thead><tr><th>网格 mm</th><th>节点</th><th>单元</th><th>von Mises MPa</th><th>位移 mm</th><th>最差Jacobian</th></tr></thead><tbody>{''.join(rows)}</tbody></table><p>最大合力相对误差 {case['max_force_relative_error']:.3e}；最大力矩残差 {case['max_moment_error_Nm']:.3e} Nm。末两档应力变化 {case['last_mesh_change']['max_von_mises_Pa']:.3%}、位移变化 {case['last_mesh_change']['max_displacement_m']:.3%}。</p>''')
        if not parts:parts.append('<p>将图纸要求⌀10通孔错误建为⌀12。独立圆柱面、材料区间及净体积检查拒绝；求解启动次数为0。</p>')
        links=[f'<a href="runs/{label}/geometry_audit.json">图纸几何验收</a>',f'<a href="runs/{label}/reassessment.json">联合再验收</a>',f'<a href="{run["native"]}">原生几何件</a>']+[f'<a href="{run[k]}">{k}</a>' for k in ('step','stl','preview') if k in run]
        sections.append(f'''<section><h2>{esc(label)}</h2><p>几何：{run['geometry_status']}；力学：<strong class="{run['mechanical_status']}">{run['mechanical_status']}</strong>；工程合格：false。</p>{''.join(parts)}<p>{' · '.join(links)}</p></section>''')
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>M2 单件图纸与力学闭环</title><style>body{font:16px/1.65 "Microsoft YaHei",sans-serif;max-width:1120px;margin:30px auto;padding:0 20px;color:#243846;background:#f1f4f6}section,.notice{background:white;padding:22px;margin:22px 0;border-radius:10px}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{padding:8px;text-align:right;border-bottom:1px solid #dde3e9}.passed{color:#126d42}.failed{color:#b43030}.unverified{color:#8a5b12}a{color:#165f98}.notice{border-left:5px solid #ad7629}img{max-width:100%;height:auto}@media(max-width:700px){section{overflow:auto;padding:12px}table{font-size:12px}}</style><h1>M2 首批：单件图纸、几何版本与静力验收闭环</h1><p>空心套筒完成主执行器建模、独立图纸验收、原生/STEP/STL复核、两工况三档静力分析及版本失效检查。正例通过；超限和错误孔径反例保留失败。</p><div class="notice"><strong>受控验证件，不是客户工程件合格结论。</strong><p>图纸OD20、ID10、长60mm；合成材料E200GPa、ν0、屈服250MPa、密度7800。固定z=0环形端面，z=60mm端面均布合力。正常轴向-1000N、横向+Y10N；超限轴向-6000N，横向工况保持。所有载荷档位的应力限值均为20MPa、位移0.1mm、屈服比下限2。未改宽限值。</p></div><img src="inputs_and_tools/requirements/sources/m2_sleeve.svg" alt="独立受控套筒图纸"><p>三档网格3/2/1.5mm，高质量实体、Intel求解器。整体合力相对误差≤1%、整体力矩绝对残差≤0.001Nm、末两档应力和位移变化≤2%、Jacobian≤10。通过唯一端面位置、法向、面积和两条同心圆边解析目标，不依赖面序号。</p>'''+''.join(sections)+f'''<section><h2>完整性与范围</h2><p>{offline['tests']} 项单元/回归测试、v2冒烟、{len(revision['controls'])} 项恢复/失效控制以及12个已保存研究只读重开通过。正常批次从几何检查点继续，原生件、构建ID和几何凭据哈希保持不变。</p><ul>'''+''.join('<li>'+esc(v)+'</li>' for v in summary['limitations'])+'''</ul><p><a href="summary.json">汇总数据</a> · <a href="checks/checks.log">测试日志</a> · <a href="checks/revision_controls.json">变更与恢复控制</a> · <a href="checks/saved_reopen.json">研究重开</a> · <a href="inputs_and_tools/examples/mechanical_pending.json">客户工况待填模板</a></p><p>包中原证据保留原始绝对路径与版本绑定；清单验证全部打包字节。原生研究结果目录绑定当前批次，跨目录迁移需另行复核，不能把复制后的旧分析直接改绑为新模型。</p></section></html>'''
    (out/'index.html').write_text(page,encoding='utf-8');w.atomic(out/'release_manifest.json',{'files':w.inventory(out),'engineering_accepted':False,'scope':'M2 controlled sleeve pilot'})
    archive=out/'m2_evidence.zip'
    with ZipFile(archive,'w',ZIP_DEFLATED) as z:
        for item in w.read(out/'release_manifest.json')['files']:z.write(out/item['path'],item['path'])
        z.write(out/'release_manifest.json','release_manifest.json')
    verified=verify_release(archive,w.sha(out/'release_manifest.json'));receipt={'report':str(out/'index.html'),'zip':str(archive),'zip_sha256':w.sha(archive),'manifest_sha256':w.sha(out/'release_manifest.json'),'verification':verified,'engineering_accepted':False}
    w.atomic(out/'receipt.json',receipt);w.atomic(out.parent/'latest.json',receipt);print(json.dumps(receipt,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
