"""Independent offline report of immutable bolt diagnostic cohorts, never acceptance."""
import argparse,html,importlib.util,json,shutil,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from mechanics.bolted_probe import audit,convergence,POLICY

def collect(batch_paths,attempt_paths):
    rows=[];cohorts=[];integrity=[]
    for name in batch_paths:
        p=(ROOT/name).resolve();b=w.read(p/'batch.json');plan=w.read(p/'plan.json')
        if not b.get('finished_at'):raise ValueError('BATCH_STILL_RUNNING: '+str(p))
        if plan['policy']!=POLICY or w.sha(p/'plan.json')!=b['plan_sha256']:raise ValueError('PLAN_BINDING')
        group=[]
        for row in b['attempts']:
            ep=Path(row['path']);e=w.read(ep)
            if w.sha(ep)!=row['sha256']:raise ValueError('EVIDENCE_BINDING')
            if row['sources_digest']!=e['sources_digest']:raise ValueError('BATCH_SOURCE_BINDING')
            case=next(c for c in plan['cases'] if c['id']==row['case'])
            expected={k:case[k] for k in ('ux','mu','preload')}
            defaults={'contact_option':1,'coupling':0,'skip_pre_save':False,'boundary_variant':'original','global_contact_type':0,'compute_free_body':False}
            expected.update(mesh=row['mesh_mm'],**{k:case.get(k,plan.get(k,default)) for k,default in defaults.items()})
            if any(e['arguments'].get(k,defaults.get(k))!=v for k,v in expected.items()):raise ValueError('PLAN_ARGUMENT_BINDING')
            actual=audit(e,w.read(ep.parent/'raw_results.json'),plan['policy']) if (ep.parent/'raw_results.json').is_file() else row['audit']
            if actual!=row['audit']:raise ValueError('AUDIT_REPLAY_MISMATCH')
            group.append({**row,'audit':actual});attempt_paths.append(str(ep.parent.relative_to(ROOT)))
        cv={c['id']:convergence([r for r in group if r['case']==c['id']],plan['policy']) for c in plan['cases']}
        if cv!=b['convergence']:raise ValueError('CONVERGENCE_REPLAY_MISMATCH')
        if sorted((r['case'],r['mesh_mm']) for r in group)!=sorted((c['id'],s) for c in plan['cases'] for s in plan['mesh_sizes_mm']):raise ValueError('BATCH_COVERAGE_MISMATCH')
        status='passed' if all(r['audit']['numerical_status']=='passed' for r in group) and not any(cv.values()) else 'failed'
        if status!=b['numerical_status']:raise ValueError('BATCH_STATUS_REPLAY_MISMATCH')
        if (len(set(r['sources_digest'] for r in group))==1)!=b['source_versions_consistent']:raise ValueError('SOURCE_CONSISTENCY_MISMATCH')
        cohorts.append({'id':p.name,'path':str(p.relative_to(ROOT)),'convergence':cv,'numerical_status':b['numerical_status'],'source_versions_consistent':b['source_versions_consistent'],'hypothesis':plan.get('hypothesis',''),'reused_levels':[{'case':r['case'],'mesh_mm':r['mesh_mm'],'evidence':r['path'],'source_batch':r['reused_from']} for r in b['attempts'] if r.get('reused_from')]})
    for name in dict.fromkeys(attempt_paths):
        p=(ROOT/name).resolve();e=w.read(p/'evidence.json');sources=w.read(p/'sources.json')
        checks={'artifacts':all(w.sha(p/n)==s for n,s in e['artifacts'].items()),'sources_digest':w.digest(sources)==e['sources_digest'],'source_files':all(w.sha(p/'source'/n)==s for n,s in sources.items())}
        integrity.append({'attempt':p.name,**checks})
        if not all(checks.values()):raise ValueError('ATTEMPT_BINDING: '+p.name)
        a=audit(e,w.read(p/'raw_results.json')) if (p/'raw_results.json').is_file() else {'numerical_status':'unverified','errors':[],'pending':['NO_RAW_RESULTS'],'metrics':None}
        rows.append({'id':p.name,'path':str(p.relative_to(ROOT)),'arguments':e['arguments'],'audit':a,'evidence_sha256':w.sha(p/'evidence.json'),'sources_digest':e['sources_digest']})
    return rows,cohorts,integrity

def render(data):
    esc=lambda x:html.escape(str(x));tr=[]
    for r in data['attempts']:
        a=r['arguments'];z=r['audit'];m=z.get('metrics');vals=[r['id'],a['mesh'],a['ux']*1e6,a.get('coupling',0),a.get('boundary_variant','original'),a.get('global_contact_type',0),z['numerical_status'],', '.join(z['errors'])]
        if m:vals.extend([f"{m['solid_stress_Pa']/1e6:.6f}",f"{m['bolt_force_N'][7]:.6f}",f"{sum(v*v for v in m['reaction_N'])**.5:.6g}"])
        else:vals.extend(['—']*3)
        link=(ROOT/r['path']/'evidence.json').as_uri()
        tr.append('<tr><td><a href="'+esc(link)+'">'+esc(vals[0])+'</a></td>'+''.join('<td>'+esc(v)+'</td>' for v in vals[1:])+'</tr>')
    groups=''.join('<li><b>'+esc(c['id'])+'</b>：'+esc(c['numerical_status'])+'；'+esc(c['convergence'])+('；明确复用旧批次有效网格 '+esc([x['mesh_mm'] for x in c['reused_levels']]) if c['reused_levels'] else '')+'</li>' for c in data['cohorts'])
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>M3 螺栓诊断续作</title><style>body{font:16px/1.6 system-ui,sans-serif;color:#162330;background:#f4f6f8;margin:0;padding:32px}main{max-width:1500px;margin:auto}h1{font-size:28px}.notice{background:#fff1da;border-left:5px solid #b67d22;padding:14px}table{border-collapse:collapse;width:100%;background:white;font-size:13px}td,th{border:1px solid #d3dae1;padding:8px;text-align:left;vertical-align:top}th{background:#e6edf2}.scroll{overflow:auto}pre{white-space:pre-wrap;overflow-wrap:anywhere}a{color:#165d9c}</style><main><h1>M3 螺栓预紧、边界和保存后读取诊断</h1><p class="notice"><b>工程验收未完成：engineering_accepted=false，mechanical_status=unverified。</b>表中 passed 仅表示该单档的数值检查通过。收敛、保存后定义/连接器力及正式工作流另有门禁。旧失败保持。</p><p>''' + esc(data['created_at'])+'''；全部报告指标从保存的原始结果重算，并核对来源快照/研究/结果文件SHA。限值保持：合力0.1 N、力矩0.001 N·m、传力差1 N、穿透20 nm、末两档2%。</p><h2>批次收敛</h2><ul>'''+groups+'''</ul><h2>实际尝试</h2><div class="scroll"><table><thead><tr>'''+''.join('<th>'+x+'</th>' for x in ['尝试','网格 mm','X位移 µm','耦合 0刚/1分布','边界','全局接触 0粘结/1自由','单档数值','失败项','峰值 MPa','螺栓轴力 N','整体残差 N'])+'''</tr></thead><tbody>'''+''.join(tr)+'''</tbody></table></div><h2>读取诊断与限制</h2><p>保存后名称一致、BeginEdit和官方.NET强类型均未使GetConnectorForces2在40秒内返回；只结束自有工作进程，未退出共享SolidWorks。反力/应力等其余读取可完成。此结论不证明软件根因，也不替代只读连接器结果验证。</p><p>完整技术记录见工作区 docs/M3-螺栓边界与读取诊断续作.md。所有工况为合成基准，不移用为客户材料、工况或强度合格证明。</p><details><summary>机器可读核验记录</summary><pre>'''+esc(json.dumps(data,ensure_ascii=False,indent=2))+'''</pre></details><p><a href="report.json">报告JSON</a> · <a href="manifest.json">文件清单</a></p></main></html>'''

def main():
    p=argparse.ArgumentParser();p.add_argument('--batch',action='append',default=[]);p.add_argument('--attempt',action='append',default=[]);p.add_argument('--review',action='append',default=[]);p.add_argument('--interruption',action='append',default=[]);p.add_argument('--grid-review',action='append',default=[]);p.add_argument('--status-note',action='append',default=[]);p.add_argument('--checks',required=True);a=p.parse_args()
    rows,cohorts,integrity=collect(a.batch,a.attempt)
    out=ROOT/'output/m3_bolt_probe/refinement_delivery'/uuid4().hex[:12];out.mkdir(parents=True)
    checks=w.read(ROOT/a.checks)
    if not checks['ok']:raise ValueError('REGRESSION_FAILED')
    if w.digest(w.sources())!=checks['sources_digest']:raise ValueError('REGRESSION_SOURCE_DRIFT')
    reviews=[]
    for n in a.review:
        record={'path':n,'sha256':w.sha(ROOT/n),'record':w.read(ROOT/n)};note=(ROOT/n).parent/'ui_observation.json'
        if note.is_file():record['ui_observation']={'path':str(note.relative_to(ROOT)),'sha256':w.sha(note),'record':w.read(note)}
        reviews.append(record)
    if any(not r['record'].get('hashes_unchanged') for r in reviews):raise ValueError('REVIEW_ARTIFACT_CHANGED')
    grids=[]
    for name in a.grid_review:
        path=ROOT/name;record=w.read(path);cp=path.parent/'contract.json'
        if record['scope']!='diagnostic_only' or record['engineering_accepted'] is not False:raise ValueError('DIAGNOSTIC_SCOPE')
        if w.sha(cp)!=record['contract_sha256']:raise ValueError('DIAGNOSTIC_CONTRACT_BINDING')
        source=path.parent/'tool_source.py'
        if record['tool_sha256']!=w.sha(source):raise ValueError('DIAGNOSTIC_SOURCE_BINDING')
        spec=importlib.util.spec_from_file_location('grid_replay_'+path.parent.name,source)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        if [module.assess(Path(row['evidence']),w.read(cp)) for row in record['assessments']]!=record['assessments']:raise ValueError('DIAGNOSTIC_REPLAY_MISMATCH')
        shutil.copy2(source,out/('grid_source_'+path.parent.name+'.py'));shutil.copy2(cp,out/('grid_contract_'+path.parent.name+'.json'))
        grids.append({'path':name,'sha256':w.sha(path),'replayed':True,'record':record})
    notes=[{'path':name,'sha256':w.sha(ROOT/name),'text':(ROOT/name).read_text(encoding='utf-8')} for name in a.status_note]
    interruptions=[]
    for name in a.interruption:
        record=w.read(ROOT/name);folder=Path(record['evidence']).parent
        if any(w.sha(folder/n)!=h for n,h in record['files_observed_sha256'].items()):raise ValueError('INTERRUPTED_ARTIFACT_CHANGED_AFTER_OBSERVATION')
        interruptions.append({'path':name,'sha256':w.sha(ROOT/name),'record':record,'status':'unverified'})
    data={'created_at':w.now(),'scope':'benchmark','engineering_accepted':False,'mechanical_status':'unverified','policy':POLICY,'attempts':rows,'cohorts':cohorts,'integrity':integrity,'regression':{'path':a.checks,'sha256':w.sha(ROOT/a.checks),'record':checks},'reviews':reviews,'interruptions':interruptions,'grid_reviews':grids,'status_notes':notes}
    esc=lambda value:html.escape(str(value));extra='<h2>本轮状态与联网排障依据</h2><p>本页汇总既有求解与读取记录，保存后完整连接器向量仍未验证。'+esc(checks['tests'])+'项回归及v2冒烟通过；当前诊断与来源见下列记录。</p>' if notes else ''
    for note in notes:
        extra+='<details><summary>'+esc(Path(note['path']).name)+'</summary><pre>'+esc(note['text'])+'</pre></details>'
    if grids:
        extra+='<h2>独立网格力诊断</h2><p>此处按冻结诊断契约重放。部分平衡限值为0.1N，与原切向路径1N门禁不同；诊断通过不替代原数值或工程验收。</p><table><tr><th>研究</th><th>原单档审核</th><th>独立诊断</th><th>诊断失败项</th></tr>'
        for item in grids:
            for row in item['record']['assessments']:
                extra+='<tr>'+''.join('<td>'+esc(value)+'</td>' for value in (Path(row['evidence']).parent.name,row['legacy_audit']['numerical_status'],row['diagnostic_status'],row['errors']))+'</tr>'
        extra+='</table>'
    w.atomic(out/'report.json',data);(out/'index.html').write_text(render(data).replace('<h2>批次收敛',extra+'<h2>批次收敛',1),encoding='utf-8');shutil.copy2(__file__,out/'report_source.py')
    manifest={p.relative_to(out).as_posix():w.sha(p) for p in sorted(out.iterdir()) if p.is_file()};w.atomic(out/'manifest.json',manifest)
    receipt={'path':str(out),'report_sha256':w.sha(out/'report.json'),'index_sha256':w.sha(out/'index.html'),'manifest_sha256':w.sha(out/'manifest.json'),'replayed_attempts':len(rows),'all_bindings_valid':True,'engineering_accepted':False}
    w.atomic(out.parent/'latest.json',receipt);print(json.dumps(receipt,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
