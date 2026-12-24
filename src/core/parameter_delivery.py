"""Exact-member SHA256 archives for parameter/model/drawing evidence."""
import html,json
from pathlib import Path,PurePosixPath
from zipfile import ZipFile,ZIP_DEFLATED
from . import artifacts,parameter_checks

def verify_zip(path,expected_manifest_sha256=None):
    import hashlib
    with ZipFile(path) as archive:
        names=archive.namelist()
        if len(names)!=len(set(names)):raise ValueError('Duplicate archive member')
        raw=archive.read('p4_manifest.json')
        if expected_manifest_sha256 and hashlib.sha256(raw).hexdigest()!=expected_manifest_sha256:raise ValueError('Manifest changed')
        manifest=json.loads(raw)
        if manifest.get('schema_version')!=1 or manifest.get('kind')!='parameter_workflow' or not manifest.get('files'):raise ValueError('Invalid workflow manifest')
        declared=set()
        for item in manifest['files']:
            name=item['path'];p=PurePosixPath(name)
            if not name or p.is_absolute() or '..' in p.parts or '\\' in name or ':' in name or name in declared:raise ValueError('Unsafe archive path')
            declared.add(name);data=archive.read(name)
            if len(data)!=item['bytes'] or hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('Archive file changed: '+name)
        if set(names)!=declared|{'p4_manifest.json'}:raise ValueError('Unexpected archive members')
        return {'ok':True,'members':len(names),'scope':'Exact archive members and hashes; see per-case CAD evidence for geometry'}

def create_pack(directory):
    directory=Path(directory).resolve();result=json.loads((directory/'batch_result.json').read_text(encoding='utf-8'))
    paths=set();rows=[]
    def add(path):
        path=Path(path).resolve();artifacts._inside(directory,path)
        if not path.is_file() or path.stat().st_size==0:raise ValueError('Missing delivery file: '+str(path))
        paths.add(path);return path.relative_to(directory).as_posix()
    def link(path,label):return '<a href="'+html.escape(add(path),quote=True)+'">'+html.escape(label)+'</a>'
    add(directory/'batch_input.json');add(directory/'batch_result.json')
    for name in ('verification_summary.json','offline_checks.json','capability_notes.md'):
        if (directory/name).is_file():add(directory/name)
    for record in result['cases']:
        case=directory/record['id'];add(case/'case_result.json');links=[];pending=[]
        for attempt in (case/'attempts').glob('*.json'):add(attempt)
        if record.get('trace'):
            trace=json.loads(Path(record['trace']).read_text(encoding='utf-8'))
            if artifacts.sha256_file(record['trace'])!=record['trace_sha256']:raise ValueError('Trace changed')
            pending=trace['pending_dimensions'];links.append(link(record['trace'],'参数来源及依赖'));add(case/'template_snapshot.json')
            if record.get('measurements'):links.append(link(record['measurements'],'独立参数测量'))
        if record.get('report'):
            report_path=Path(record['report']);report=json.loads(report_path.read_text(encoding='utf-8'))
            if record.get('measurements'):
                measured=json.loads(Path(record['measurements']).read_text(encoding='utf-8'))
                if measured.get('source')!=parameter_checks.source_binding(report,record['trace_sha256']):raise ValueError('Independent measurement batch or verifier mismatch; rerun validation')
            manifest_path=Path(report['artifact_manifest']);verified=artifacts.verify_manifest(manifest_path)
            if not verified['ok']:raise ValueError('Build manifest integrity failed')
            manifest=json.loads(manifest_path.read_text(encoding='utf-8'));add(manifest_path)
            branch=report.get('parameter_branch',{})
            if branch:
                for key in ('source_native_snapshot','source_report_snapshot','source_instruction_snapshot','source_manifest_snapshot'):add(branch[key])
                if artifacts.sha256_file(branch['source_native_snapshot'])!=branch['source_native_sha256']:raise ValueError('Native seed snapshot changed')
            for item in manifest['files']:add(manifest_path.parent/item['path'])
            links.extend([link(report_path,'模型验收记录'),link(report['saved'],'原生模型')])
            for key in ('step','stl','preview'):
                if report.get(key):links.append(link(report[key],key.upper()))
        drawing=record.get('delivery',{}).get('drawing',{})
        if drawing.get('status')=='passed':
            if drawing['source_build_id']!=record['build_id'] or drawing['parameter_trace_sha256']!=record['trace_sha256']:raise ValueError('Drawing parameter/build mismatch')
            for key in ('saved','pdf','model'):
                if artifacts.sha256_file(drawing[key])!=drawing['files_sha256'][key]:raise ValueError('Drawing file changed')
                add(drawing[key])
            add(Path(drawing['saved']).parent/'drawing_evidence.json')
            preview=Path(drawing['pdf']).with_name('engineering_preview.png')
            if preview.is_file():add(preview)
            relocation=drawing.get('relocation')
            if relocation:
                if not relocation.get('ok') or relocation['source_drawing_sha256']!=drawing['files_sha256']['saved']:raise ValueError('Relocation source mismatch')
                for key in ('drawing','model'):
                    if artifacts.sha256_file(relocation[key])!=relocation['files_sha256'][key]:raise ValueError('Relocation file changed')
                    add(relocation[key])
                add(Path(relocation['drawing']).parent/'relocation_evidence.json')
            links.extend([link(drawing['pdf'],'关联工程图 PDF'),link(drawing['saved'],'SLDDRW')])
        rows.append('<tr><td>'+html.escape(record['id'])+'</td><td>'+html.escape(record['status'])+'</td><td>'+html.escape(record.get('design_status','—'))+'</td><td>'+html.escape('、'.join(pending) or '—')+'</td><td>'+html.escape(drawing.get('status','—'))+'</td><td>'+' · '.join(links)+'</td></tr>')
    page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>P4 参数与工程交付</title><style>body{font:15px/1.6 system-ui;margin:36px;color:#163047;background:#f4f7fa}table{border-collapse:collapse;background:white;width:100%}th,td{padding:12px;border:1px solid #d5dfe7;text-align:left}a{color:#086a99}h1{font-size:26px}</style><h1>P4 参数联动与批量交付</h1><p>参数模板 → 依赖重算 → 原生建模 → 独立测量 → STEP/STL重开 → 关联尺寸与剖视 → 同版交付。工程回归件用于能力验证；泵体和阀体未定尺寸继续待确认。正式工程图门禁保持。移动目录后，原生工程图需重新绑定并核验模型引用。</p><table><tr><th>案例</th><th>流程状态</th><th>设计状态</th><th>待确认参数</th><th>工程图</th><th>文件</th></tr>'+''.join(rows)+'</table><p>批次通过：'+str(result['ok'])+'。归档完整性与几何正确性分别查看清单和每项测量证据。</p></html>'
    if (directory/'verification_summary.json').is_file():
        page=page.replace('</table>','</table><p><a href="verification_summary.json">验证摘要</a> · <a href="capability_notes.md">能力范围与操作说明</a>。泵体采用已验证源件的受限深度派生；全新R2联合求解及逐边完整覆盖仍有限制。</p>')
    (directory/'index.html').write_text(page,encoding='utf-8');add(directory/'index.html')
    manifest={'schema_version':1,'kind':'parameter_workflow','workflow_ok':result['ok'],'files':[
        {'path':p.relative_to(directory).as_posix(),'bytes':p.stat().st_size,'sha256':artifacts.sha256_file(p)} for p in sorted(paths)]}
    mp=directory/'p4_manifest.json';mp.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    target=directory/'p4_workflow.zip'
    with ZipFile(target,'w',ZIP_DEFLATED) as archive:
        for p in sorted(paths):archive.write(p,p.relative_to(directory).as_posix())
        archive.write(mp,'p4_manifest.json')
    digest=artifacts.sha256_file(mp)
    return {'report':str(directory/'index.html'),'zip':str(target),'manifest_sha256':digest,'verification':verify_zip(target,digest)}
