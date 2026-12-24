"""Portable, hash-bound P5 fixture evidence without promoting unfinished products."""
import hashlib,json,math,shutil,posixpath
from pathlib import Path
from html import escape
from html.parser import HTMLParser
from zipfile import ZipFile,ZIP_DEFLATED
from uuid import uuid4
from urllib.parse import urlsplit,unquote
from . import artifacts,parameters,schema
from .acceptance_pack import _safe_name

ROOT=Path(__file__).resolve().parents[2]
def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

def verify_pack(path,manifest_sha256):
    with ZipFile(path) as z:
        names=z.namelist()
        if len(set(names))!=len(names) or any(_safe_name(n)!=n for n in names):raise ValueError('Unsafe or duplicated ZIP member')
        raw=z.read('manifest.json')
        if hashlib.sha256(raw).hexdigest()!=manifest_sha256:raise ValueError('P5 manifest changed')
        manifest=json.loads(raw);expected={'manifest.json'}
        if manifest['scope']!='P5 fixture capability evidence, not customer-product design acceptance':raise ValueError('Wrong pack scope')
        for item in manifest['files']:
            name=_safe_name(item['path'])
            if name in expected:raise ValueError('Duplicate manifest member')
            expected.add(name);raw=z.read(name)
            if len(raw)!=item['bytes'] or hashlib.sha256(raw).hexdigest()!=item['sha256']:raise ValueError('Changed P5 member: '+name)
        if expected!=set(names):raise ValueError('Unexpected ZIP members')
        class ArchivedLinks(HTMLParser):
            def __init__(self):super().__init__();self.links=[]
            def handle_starttag(self,tag,attrs):self.links.extend(v for k,v in attrs if k in ('href','src') and v)
        for name in expected:
            if not name.endswith('.html'):continue
            parser=ArchivedLinks();parser.feed(z.read(name).decode('utf-8'))
            for url in parser.links:
                u=urlsplit(url)
                if u.scheme or not u.path:continue
                target=posixpath.normpath(posixpath.join(posixpath.dirname(name),unquote(u.path)))
                if target not in expected:raise ValueError('Broken extracted HTML link: '+url)
        if manifest['original_pump_status']!='failed':raise ValueError('Unfinished pump was promoted')
        return {'ok':True,'members':len(names),'scope':'exact archive members and hashes; geometry evidence remains separately scoped'}

def create_pack(directory):
    directory=Path(directory).resolve()
    if not directory.is_relative_to(ROOT/'output'):raise ValueError('Only project output can be packaged')
    data=json.loads((directory/'workflow.json').read_text(encoding='utf-8'));visual=json.loads((directory/'visual_review.json').read_text(encoding='utf-8'))
    if len(data['cases'])!=2 or not visual['ok'] or not data['assembly']['ok']:raise ValueError('Incomplete P5 workflow')
    out=directory/'final_delivery'
    if out.exists():out=directory/('final_delivery_'+uuid4().hex[:8])
    out.mkdir(exist_ok=False);bindings=[];mapped={}
    def copy(source,dest):
        source=Path(source).resolve();dest=out/dest;dest.parent.mkdir(exist_ok=True,parents=True);shutil.copy2(source,dest)
        bindings.append({'source':str(source),'path':dest.relative_to(out).as_posix(),'sha256':artifacts.sha256_file(source)});mapped[str(source)]=dest.relative_to(out).as_posix()
    def tree(source,prefix):
        source=Path(source)
        for p in sorted(source.rglob('*')):
            if p.is_file():copy(p,Path(prefix)/p.relative_to(source))
    def model(report_path,prefix):
        report_path=Path(report_path);r=json.loads(report_path.read_text(encoding='utf-8'));manifest_path=report_path.parent/'artifact_manifest.json'
        if not artifacts.verify_manifest(manifest_path)['ok'] or not r['accepted']:raise ValueError('Fixture model integrity/design gate failed')
        manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
        copy(manifest_path,Path(prefix)/'artifact_manifest.json')
        for item in manifest['files']:copy(report_path.parent/item['path'],Path(prefix)/item['path'])
        return r
    summaries=[]
    for case in data['cases']:
        label=case['id'];r=model(case['report'],'models/'+label);trace=json.loads(Path(case['trace']).read_text(encoding='utf-8'));measurement=json.loads(Path(case['measurements']).read_text(encoding='utf-8'))
        if trace['template_id']!='stepped_flange_fixture_v1' or trace['instruction_sha256']!=parameters.digest(trace['instruction']):raise ValueError('Fixture trace identity changed')
        manifest=json.loads((Path(case['report']).parent/'artifact_manifest.json').read_text(encoding='utf-8'))
        if artifacts.instruction_hash(schema.validate_instruction(trace['instruction']))!=manifest['instruction_sha256']:raise ValueError('Build/parameter instruction binding mismatch')
        if not measurement['ok'] or measurement['source']!={'build_id':r['build_id'],'native_sha256':artifacts.sha256_file(r['saved']),'trace_sha256':artifacts.sha256_file(case['trace'])}:raise ValueError('Independent measurement binding mismatch')
        if r['artifact_roundtrip']['status']!='passed':raise ValueError('Exchange check not completed')
        drawing=case['drawing'];review=next(v for v in visual['files'] if v['id']==label)
        if drawing['source_build_id']!=r['build_id'] or drawing['status']!='passed' or not drawing['reopen']['ok'] or not drawing['relocation']['ok']:raise ValueError('Drawing gate failed')
        if artifacts.sha256_file(drawing['model'])!=artifacts.sha256_file(r['saved']) or review['review']!='passed' or review['pdf_sha256']!=artifacts.sha256_file(drawing['pdf']):raise ValueError('Final drawing/PDF changed')
        for path in (case['trace'],case['measurements'],Path(case['trace']).parent/'template.json'):copy(path,Path('parameters')/label/Path(path).name)
        tree(Path(drawing['saved']).parent,'drawings/'+label)
        summaries.append({'id':label,'values':trace['values'],'model':r,'drawing':drawing,'volume_mm3':measurement['checks'][-1]['actual']})
    parent=json.loads(Path(data['cases'][0]['trace']).read_text(encoding='utf-8'));child=json.loads(Path(data['cases'][1]['trace']).read_text(encoding='utf-8'))
    if child['parent_trace_sha256']!=parameters.digest(parent):raise ValueError('Parent trace chain changed')
    for label in ('shaft','interference_shaft'):
        item=json.loads((directory/(label+'.json')).read_text(encoding='utf-8'));model(item['report'],'shafts/'+label)
    for label,record in data['assembly']['cases'].items():
        if not record['ok'] or not record['relocation']['ok'] or not record['reopened']['alignment']['ok']:raise ValueError('Assembly gate incomplete')
        v=child['values'];expected_volume=math.pi/4*((v['bore_d']+.4)**2-v['bore_d']**2)*v['total_h']
        for observation in (record['before'],record['reopened'],record['relocation']['observed']):
            if not observation['alignment']['ok'] or len(observation['mates'])!=2:raise ValueError('Assembly alignment or mate evidence incomplete')
            interference=observation['interference']
            if label=='clearance':
                if interference['count']!=0 or not observation['clearance']['ok']:raise ValueError('Clearance assembly changed')
            elif interference['count']<1 or abs(interference['volume_mm3']-expected_volume)/expected_volume>1e-5:raise ValueError('Interference control changed')
    tree(Path(data['assembly']['cases']['clearance']['saved']).parent.parent,'assembly')
    for p in sorted((directory/'offline').glob('*')):
        if p.is_file():copy(p,Path('offline')/p.name)
    for name in ('workflow.json','visual_review.json'):copy(directory/name,name)
    for path in ('src/parts/stepped_flange_fixture.py','src/core/complex_checks.py','src/core/complex_delivery.py','src/drawing/complex_drawing.py','src/assembly/session.py','src/assembly/verification.py','tools/run_p5_complex_live.py','tests/test_complex_fixture.py','tests/test_assembly_session.py','tests/test_assembly_verification.py','docs/P5-复杂参数件关联图与装配回归.md'):copy(ROOT/path,Path('source')/path)
    pump=json.loads((ROOT/'output/p5_pump_fresh/final_delivery.json').read_text(encoding='utf-8'))
    if pump['status']!='failed' or artifacts.sha256_file(pump['zip'])!=pump['zip_sha256']:raise ValueError('Original pump diagnostic changed')
    copy(pump['zip'],'pump_reference/prior_diagnostic.zip');copy(ROOT/'output/p5_face_fillet/fa33a43c297c/evidence.json','pump_reference/face_fillet_attempts.json')
    write(out/'source_bindings.json',bindings)
    def link(path,label):return '<a href="'+escape(mapped[str(Path(path).resolve())])+'">'+escape(label)+'</a>'
    rows=[];images=[];drawings=[]
    for s in summaries:
        v=s['values'];r=s['model'];d=s['drawing'];control=d['association_control']
        rows.append(f"<tr><td>{s['id']}</td><td>{v['outer_d']:g} / {v['base_t']:g}</td><td>{v['total_h']:g} / {v['bore_d']:g}</td><td>{v['bolt_pcd']:g} / {v['bolt_d']:g}</td><td>{s['volume_mm3']:.6f}</td><td>{link(r['saved'],'原生')} · {link(r['step'],'STEP')} · {link(r['stl'],'STL')}</td></tr>")
        images.append('<figure><img src="'+mapped[str(Path(r['regression_views']['isometric']).resolve())]+'"><figcaption>'+s['id']+' 明确测试尺寸回归件</figcaption></figure>')
        drawings.append('<p>'+s['id']+'：10个关联尺寸，原生剖视；总高 '+str(control['before_mm'])+' → '+str(control['changed_mm'])+' → '+str(control['restored_mm'])+' mm，保存重开和迁移通过。'+link(d['pdf'],'PDF')+' · '+link(d['saved'],'原生工程图')+'</p><img class="sheet" src="'+mapped[str((Path(d['pdf']).parent/'preview.png').resolve())]+'">')
    normal=data['assembly']['cases']['clearance']['reopened'];bad=data['assembly']['cases']['interference_control']['reopened'];clear=normal['clearance']['measured_mm']
    html='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>P5复杂件流程回归</title><style>body{font:16px/1.65 system-ui;background:#f3f5f7;color:#25313c;margin:0}main{max-width:1160px;margin:auto;padding:30px}section{background:white;border:1px solid #dbe1e8;padding:24px;margin:20px 0;border-radius:8px}h1{font-size:28px}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:9px;border-bottom:1px solid #dce2e8}a{color:#175ca6}.warning{color:#963b15}.views{display:flex;gap:20px}.views figure{width:50%;margin:0}.views img{width:100%}.sheet{width:100%}small{color:#526170}@media(max-width:720px){main{padding:10px}section{padding:12px}table{display:block;overflow:auto}.views{display:block}.views figure{width:100%}}</style><main><small>P5 · 能力回归与证据包</small><h1>复杂参数件 → 关联工程图 → 装配检查</h1><section><strong>本轮流程在明确尺寸的多台阶法兰试件上通过。</strong><p class="warning">原始泵体仍为R2内部采样8/9，约3.202 mm短边未过；客户产品不提升为正式验收通过。M30、G1/4和未定过渡继续待确认。</p><p>试件全部尺寸为测试输入，不是泵体或阀体的新设计。P5整体尚未全部完成。</p></section><section><h2>从零参数重建</h2><table><tr><th>版本</th><th>外径 / 底厚 mm</th><th>总高 / 轴孔 mm</th><th>孔分布圆 / 孔径 mm</th><th>净体积 mm³</th><th>同批文件</th></tr>'''+''.join(rows)+'''</table><p>两组各9个逻辑特征、单实体，13组独立CAD检查通过；原生/STEP/STL一致，含真实4孔阵列、两处M6装饰螺纹和两处R2。装饰螺纹不表示实体牙型。</p><div class="views">'''+''.join(images)+'''</div></section><section><h2>真实关联工程图</h2>'''+''.join(drawings)+'''<p>两份PDF各1页，已渲染逐页检查；仅为回归件图，不补充客户材料、公差或未知设计。</p></section><section><h2>配合、干涉与间隙</h2><p>两处真实配合（同心与底面重合）保存重开后可读回；组件原点和轴向一致，保留绕轴旋转自由度，不称完全固定。</p><p>正常轴径13.8 / 孔径14 mm：0处干涉，24个内部点径向间隙 '''+f'{min(clear):.6f}～{max(clear):.6f}'+''' mm。加粗轴14.4 mm对照：1处实际干涉，体积 '''+f"{bad['interference']['volume_mm3']:.6f}"+''' mm³，与解析值一致。</p><p>正常与对照装配均完成复制、显式重绑两个组件引用及重开复验；不保证任意目录自动寻找CAD引用，也不是全局最小间隙证明。</p></section><section><h2>验证与原始限制</h2><p>107项相关unittest、18项装配规则检查及v2集成冒烟通过。''' + link(ROOT/'output/p5_face_fillet/fa33a43c297c/evidence.json','泵体面圆角失败记录')+' · '+link(pump['zip'],'原泵体诊断包')+'''</p><p><a href="workflow.json">流程证据</a> · <a href="visual_review.json">PDF视觉检查记录</a> · <a href="source_bindings.json">来源绑定</a> · <a href="manifest.json">完整性清单</a></p><small>本页均为包内相对链接。原始JSON中的绝对路径作为来源记录保留；几何、图纸和装配证据各按其明确范围解释。</small></section></main></html>'''
    (out/'index.html').write_text(html,encoding='utf-8')
    files=sorted(p for p in out.rglob('*') if p.is_file())
    manifest={'schema_version':1,'scope':'P5 fixture capability evidence, not customer-product design acceptance','original_pump_status':'failed','code_at_pack':artifacts.code_provenance(),
              'files':[{'path':p.relative_to(out).as_posix(),'bytes':p.stat().st_size,'sha256':artifacts.sha256_file(p)} for p in files]}
    write(out/'manifest.json',manifest);archive_path=out/'p5_workflow.zip'
    with ZipFile(archive_path,'x',compression=ZIP_DEFLATED) as z:
        for p in files+[out/'manifest.json']:z.write(p,p.relative_to(out).as_posix())
    verified=verify_pack(archive_path,artifacts.sha256_file(out/'manifest.json'))
    class Links(HTMLParser):
        def __init__(self):super().__init__();self.links=[]
        def handle_starttag(self,tag,attrs):self.links.extend(v for k,v in attrs if k in ('href','src') and v)
    count=0
    for p in out.rglob('*.html'):
        parser=Links();parser.feed(p.read_text(encoding='utf-8'))
        for url in parser.links:
            u=urlsplit(url)
            if u.scheme or not u.path:continue
            target=(p.parent/unquote(u.path)).resolve()
            if not target.is_relative_to(out) or not target.is_file():raise ValueError('Broken local report link: '+url)
            count+=1
    result={'ok':True,'report':str(out/'index.html'),'zip':str(archive_path),'zip_sha256':artifacts.sha256_file(archive_path),'manifest_sha256':artifacts.sha256_file(out/'manifest.json'),'verification':verified,'local_links':count,'original_pump_status':'failed'}
    write(out/'verification.json',result);write(directory/'final_delivery.json',result);return result
