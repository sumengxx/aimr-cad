"""P6 recipe for the bounded stepped-flange family, using the verified CAD stages."""
import json,math,os,shutil,subprocess,sys
from pathlib import Path
from html import escape
from zipfile import ZipFile,ZIP_DEFLATED
from . import workflow_runner as w,parameters,artifacts
from parts.stepped_flange_fixture import template,expected_volume,SCOPE

def validate_config(config):
    if set(config)!={'schema_version','recipe','cases','poppler_bin'} or config['schema_version']!=1 or config['recipe']!='stepped_flange_v1':raise ValueError('只支持明确的 stepped_flange_v1 流程配置')
    if set(config['cases'])!={'base','large','boundary'}:raise ValueError('需指定 base、large、boundary 三组参数')
    parent=None
    for name in ('base','large','boundary'):
        trace=parameters.resolve(template(),config['cases'][name],parent if name=='large' else None)
        if expected_volume(trace['values'])<=0:raise ValueError('实体期望体积无效')
        if name=='base':parent=trace
    for name in ('pdfinfo.exe','pdftoppm.exe'):
        if not (Path(config['poppler_bin'])/name).is_file():raise ValueError('PDF 渲染工具不存在: '+name)
    return config

def parameter_matrix():
    # Known-positive boundaries and known-negative geometry controls, not just
    # snapshots of implementation output.
    accepted=[{}, {'bore_d':10}, {'bore_d':18}, {'drill_depth':4,'thread_depth':2},
              {'outer_d':80,'base_t':12,'neck_d':44,'neck_h':32,'tip_d':34,'tip_h':10,'bore_d':18,'bolt_pcd':62,'bolt_d':8,'drill_depth':6,'thread_depth':4}]
    rejected=[{'fillet_r':1},{'fillet_r':2.01},{'neck_d':44},{'tip_d':34},{'bolt_pcd':62},
              {'base_t':8,'drill_depth':6},{'drill_depth':4,'thread_depth':4},
              {'outer_d':55.99},{'outer_d':80.01},{'bore_d':9.99},{'bore_d':18.01},
              {'bore_d':float('nan')},{'bore_d':True},{'unknown':1}]
    rows=[]
    for expected,changes in [(True,c) for c in accepted]+[(False,c) for c in rejected]:
        try:
            t=parameters.resolve(template(),changes);actual=True;detail={'volume_mm3':expected_volume(t['values'])}
        except ValueError as exc:actual=False;detail={'rejection':str(exc)}
        safe={k:repr(v) if isinstance(v,float) and not math.isfinite(v) else v for k,v in changes.items()}
        rows.append({'overrides':safe,'expected_accept':expected,'actual_accept':actual,'ok':expected==actual,**detail})
    if not all(r['ok'] for r in rows):raise RuntimeError('参数边界回归失败')
    return {'ok':True,'cases':rows,'scope':'5 组有效输入、14 组无效输入；不代表所有参数组合或任意零件'}

def build_case(label,job,out):
    from bridge.sw_session import SWSession,cast
    from . import builder,complex_checks
    from package_artifacts_live import package
    parent=w.read(job['dependencies']['build_base']['case']['trace']) if label=='large' else None
    t=template();trace=parameters.resolve(t,job['config']['cases'][label],parent)
    trace['instruction']['name']='P6_Fixture_'+label;trace['instruction_sha256']=parameters.digest(trace['instruction'])
    w.atomic(out/'template.json',t);w.atomic(out/'parameter_trace.json',trace)
    s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
    try:
        report=builder.build(trace['instruction'],session=s,out_dir=out/'model')
        if not report.get('accepted'):raise RuntimeError('回归件构建未验收通过')
        report_path=Path(report['artifact_dir'])/'build_report.json'
        measurement=complex_checks.measure(s.model,trace)
        measurement['source']={'build_id':report['build_id'],'native_sha256':w.sha(report['saved']),'trace_sha256':w.sha(out/'parameter_trace.json')}
        w.atomic(out/'measurements.json',measurement)
        if not measurement['ok']:raise RuntimeError('独立几何测量失败')
    finally:
        s.close_current()
        if title:s.app.ActivateDoc2(title,False,0)
    if not package(report_path):raise RuntimeError('原生/STEP/STL 复验失败')
    return {'ok':True,'case':{'id':label,'report':str(report_path),'trace':str(out/'parameter_trace.json'),'measurements':str(out/'measurements.json'),'ok':True,'design_status':report['delivery_status']}}

def render_pdf(drawing,out,tools):
    pdf=Path(drawing['pdf']);poppler=Path(tools['directory'])
    for name in ('pdfinfo.exe','pdftoppm.exe'):
        if w.sha(poppler/name)!=tools['sha256'][name]:raise w.IntegrityError('PDF 渲染器已变化')
    info=subprocess.run([str(poppler/'pdfinfo.exe'),str(pdf)],capture_output=True,text=True,encoding='utf-8',errors='replace',check=True)
    pages=next(int(line.split(':')[1].strip()) for line in info.stdout.splitlines() if line.startswith('Pages:'))
    if pages!=1:raise RuntimeError('当前回归图应为单页；禁止漏检额外页面')
    preview=pdf.parent/'preview.png'
    proc=subprocess.run([str(poppler/'pdftoppm.exe'),'-png','-singlefile','-scale-to','1800',str(pdf),str(preview.with_suffix(''))],capture_output=True,text=True,encoding='utf-8',errors='replace',check=True)
    (out/'render.log').write_text(info.stdout+info.stderr+proc.stdout+proc.stderr,encoding='utf-8')
    if not preview.is_file() or preview.stat().st_size==0:raise RuntimeError('PDF 渲染未产生图像')
    return {'preview':str(preview),'pdf_sha256':w.sha(pdf),'preview_sha256':w.sha(preview),'pages':pages}

def run_stage(job,out,run):
    stage=job['stage'];dep=job['dependencies'];config=job['config']
    if stage=='preflight':
        validate_config(config)
        poppler=Path(config['poppler_bin'])
        result={'ok':True,'scope':SCOPE,'parameters':parameter_matrix(),'renderer':{'directory':str(poppler),'sha256':{n:w.sha(poppler/n) for n in ('pdfinfo.exe','pdftoppm.exe')}}}
        return result
    if stage.startswith('build_'):return build_case(stage.removeprefix('build_'),job,out)
    if stage=='shafts':
        from bridge.sw_session import SWSession,cast
        from . import builder
        from parts.stepped_flange_fixture import shaft_instruction
        trace=w.read(dep['build_large']['case']['trace']);values=trace['values'];s=SWSession(visible=True)
        active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None;records={}
        try:
            for label,diameter in [('shaft',values['shaft_d']),('interference_shaft',values['bore_d']+.4)]:
                instruction=shaft_instruction(values,diameter);instruction['name']='P6_'+label
                report=builder.build(instruction,session=s,out_dir=out/label)
                if not report.get('accepted'):raise RuntimeError('装配测试轴构建失败')
                records[label]={'report':str(Path(report['artifact_dir'])/'build_report.json'),'diameter_mm':diameter};s.close_current()
        finally:
            s.close_current()
            if title:s.app.ActivateDoc2(title,False,0)
        return {'ok':True,'shafts':records}
    if stage.startswith('drawing_'):
        from drawing.complex_drawing import draw
        label=stage.removeprefix('drawing_');case=dep['build_'+label]['case']
        drawing=draw(w.read(case['report']),w.read(case['trace']),out/'engineering')
        return {'ok':True,'drawing':drawing,**render_pdf(drawing,out,dep['preflight']['renderer'])}
    if stage=='assembly':
        from assembly.verification import verify_fixture,verify_relocation
        case=dep['build_large']['case'];trace=w.read(case['trace']);shafts=dep['shafts']['shafts']
        result=verify_fixture(w.read(case['report']),w.read(shafts['shaft']['report']),w.read(shafts['interference_shaft']['report']),trace,out/'assembly')
        result=verify_relocation(result,trace['values'])
        if not result['ok'] or not all(v['relocation']['ok'] for v in result['cases'].values()):raise RuntimeError('装配迁移未通过')
        return {'ok':True,'assembly':result}
    if stage=='review':
        rows=[]
        for label in ('base','large'):
            path=run/'reviews'/('drawing_'+label+'.json');drawing=dep['drawing_'+label]
            if not path.is_file():raise w.NeedsReview('请实际查看两张 preview.png，再登记其 PDF SHA256')
            row=w.read(path)
            if row['review']!='passed' or row['id']!=label or row['pages']!=1 or row['pdf_sha256']!=w.sha(drawing['drawing']['pdf']) or row['preview_sha256']!=w.sha(drawing['preview']):raise w.IntegrityError('视觉复核与当前图纸不一致')
            rows.append(row)
        return {'ok':True,'files':rows}
    if stage=='offline':
        for label,cmd in [('p5',[sys.executable,'-X','utf8',str(w.ROOT/'tools/check_p5_offline.py'),'--output',str(out/'p5')]),
                          ('p6',[sys.executable,'-X','utf8','-m','unittest','discover','-s','tests','-p','test_workflow_runner.py','-v']),
                          ('assembly_rules',[sys.executable,'-X','utf8','tests/test_assembly.py']),
                          ('smoke',[sys.executable,'-X','utf8','tests/test_build_v2_smoke.py'])]:
            with (out/(label+'.log')).open('w',encoding='utf-8') as log:
                subprocess.run(cmd,cwd=w.ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
        return {'ok':True,'checks':w.read(out/'p5/checks.json'),'directory':str(out)}
    if stage=='package':return release(job,out,run)
    raise ValueError('Unknown stage')

def release(job,out,run):
    from .complex_delivery import create_pack,verify_pack
    dep=job['dependencies'];workspace=out/'fixture_package';workspace.mkdir()
    data={'scope':SCOPE,'cases':[],'assembly':dep['assembly']['assembly']}
    for label in ('base','large'):
        case=dict(dep['build_'+label]['case']);case['drawing']=dep['drawing_'+label]['drawing'];data['cases'].append(case)
    w.atomic(workspace/'workflow.json',data);w.atomic(workspace/'visual_review.json',dep['review'])
    for label,item in dep['shafts']['shafts'].items():w.atomic(workspace/(label+'.json'),item)
    offline=Path(dep['offline']['directory']);target=workspace/'offline';target.mkdir()
    for source in list(offline.glob('*.log'))+list((offline/'p5').glob('checks.*')):shutil.copy2(source,target/source.name)
    pack=create_pack(workspace)
    verify_pack(pack['zip'],pack['manifest_sha256'])
    evidence=out/'evidence';evidence.mkdir()
    state=w.read(run/'state.json');audit={'run_id':state['run_id'],'config':state['config'],'sources':state['sources'],'prior_stage_attempts':{n:r['attempts'] for n,r in state['stages'].items() if n!='package'},'original_pump_status':'failed','p5_short_edge':'open_with_bounded_diagnostic_conclusion'}
    w.atomic(evidence/'run_audit.json',audit)
    w.atomic(evidence/'parameter_matrix.json',dep['preflight']['parameters'])
    # Boundary case is live CAD + exchange evidence; no engineering drawing or
    # assembly claim is made for this third parameter set.
    boundary=dep['build_boundary']['case'];br=w.read(boundary['report']);manifest_path=Path(boundary['report']).parent/'artifact_manifest.json'
    if not artifacts.verify_manifest(manifest_path)['ok'] or br['artifact_roundtrip']['status']!='passed':raise ValueError('边界件未通过')
    boundary_dir=out/'boundary';boundary_dir.mkdir()
    for item in w.read(manifest_path)['files']:
        source=Path(boundary['report']).parent/item['path'];dest=boundary_dir/item['path'];dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,dest)
    for source in (Path(boundary['trace']),Path(boundary['measurements']),manifest_path):shutil.copy2(source,boundary_dir/source.name)
    for relative in ('docs/P5-短边受限结论.md','output/p5_isolation/af604ca1d184/evidence.json'):
        shutil.copy2(w.ROOT/relative,evidence/('p5_short_edge.md' if relative.endswith('.md') else 'p5_isolation.json'))
    for source in (w.ROOT/'src/core/workflow_runner.py',w.ROOT/'src/core/fixture_workflow.py',w.ROOT/'run_workflow.py',w.ROOT/'tools/workflow_worker.py',w.ROOT/'tests/test_workflow_runner.py'):
        shutil.copy2(source,evidence/source.name)
    link=Path(pack['report']).relative_to(out).as_posix()
    passed=[n for n,r in state['stages'].items() if r['status']=='passed']
    attempts=sum(len(r['attempts']) for r in state['stages'].values())
    (out/'index.html').write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>P6 流程验收</title><style>body{font:17px/1.7 system-ui;max-width:1050px;margin:40px auto;padding:20px;color:#25313c}a{color:#165aa4}section{border:1px solid #ccd5df;padding:22px;margin:18px 0}table{border-collapse:collapse}td,th{padding:8px 18px;border-bottom:1px solid #ddd;text-align:left}</style><h1>P6：统一流程与恢复验收</h1><p>范围：尺寸明确的多台阶法兰参数族。客户泵体仍为 failed，短边 R2 保留开放缺陷。</p><section><h2>本次流程</h2><p>统一入口涵盖预检、三组参数件构建与导出、关联工程图、装配、迁移、视觉复核、回归测试和版本化打包。</p><p>已通过前置阶段 '+str(len(passed))+' 个；包含当前打包阶段共 '+str(attempts)+' 次尝试。已完成阶段按文件哈希和依赖凭证验证；未完成阶段使用新目录重试。</p><p><a href="'+escape(link)+'">查看原生模型、工程图及装配证据</a></p></section><section><h2>扩大回归范围</h2><p>基础、增大、参数上边界三组真实 CAD 件完成测量与原生/STEP/STL复验。边界件不包含工程图与装配验收。19 组参数正反例通过。</p><p><a href="boundary/measurements.json">边界件独立测量</a> · <a href="evidence/parameter_matrix.json">参数正反例</a></p></section><section><h2>限制与追溯</h2><p>断点恢复指阶段级恢复：不推断被中断的 CAD 操作已完成，也不自动终止 SolidWorks。图纸仍需逐页视觉复核；该检查绑定 PDF 与预览哈希。</p><p><a href="evidence/run_audit.json">参数、源码与尝试记录</a> · <a href="evidence/p5_short_edge.md">P5 受限结论</a> · <a href="evidence/p5_isolation.json">最小复现实验</a></p></section></html>',encoding='utf-8')
    files=[item for item in w.inventory(out) if item['path'] not in ('job.json','worker.log')];manifest={'schema_version':1,'scope':'P6 bounded fixture workflow; original customer pump remains failed','files':files};w.atomic(out/'release_manifest.json',manifest)
    archive=out/'p6_release.zip'
    with ZipFile(archive,'x',compression=ZIP_DEFLATED) as z:
        for item in files:z.write(out/item['path'],item['path'])
        z.write(out/'release_manifest.json','release_manifest.json')
    checked=verify_release(archive,w.sha(out/'release_manifest.json'))
    return {'ok':True,'report':str(out/'index.html'),'zip':str(archive),'zip_sha256':w.sha(archive),'manifest_sha256':w.sha(out/'release_manifest.json'),'verification':checked,'fixture_pack':pack,'original_pump_status':'failed'}

def verify_release(archive,manifest_hash):
    import hashlib,posixpath
    from html.parser import HTMLParser
    from urllib.parse import urlsplit,unquote
    with ZipFile(archive) as z:
        raw=z.read('release_manifest.json')
        if hashlib.sha256(raw).hexdigest()!=manifest_hash:raise w.IntegrityError('交付清单已变化')
        manifest=json.loads(raw);expected={'release_manifest.json'}
        for item in manifest['files']:
            name=item['path']
            if name in expected or name.startswith('/') or '\\' in name or '..' in name.split('/'):raise w.IntegrityError('非法交付路径')
            expected.add(name);raw=z.read(name)
            if len(raw)!=item['bytes'] or hashlib.sha256(raw).hexdigest()!=item['sha256']:raise w.IntegrityError('交付成员变化: '+name)
        if len(z.namelist())!=len(expected) or set(z.namelist())!=expected:raise w.IntegrityError('交付成员不一致')
        class Links(HTMLParser):
            def __init__(self):super().__init__();self.links=[]
            def handle_starttag(self,tag,attrs):self.links.extend(v for k,v in attrs if k in ('href','src') and v)
        for name in expected:
            if not name.endswith('.html'):continue
            parser=Links();parser.feed(z.read(name).decode('utf-8'))
            for url in parser.links:
                u=urlsplit(url)
                if u.scheme or not u.path:continue
                target=posixpath.normpath(posixpath.join(posixpath.dirname(name),unquote(u.path)))
                if target not in expected:raise w.IntegrityError('交付链接失效: '+url)
        return {'ok':True,'members':len(expected),'html_links':'all local targets inside archive'}
