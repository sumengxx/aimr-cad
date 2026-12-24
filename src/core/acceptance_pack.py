"""Read a verified batch into a portable report without changing its verdict or files."""
from __future__ import annotations

import hashlib
import html
import json
import shutil
from collections import Counter
from pathlib import Path, PurePosixPath
from urllib.parse import quote
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from . import artifacts, wall_checks

REQUIRED_ROLES = {'sldprt', 'report', 'instruction', 'step', 'stl', 'preview', 'glb',
                  'artifact_observations', 'view_front', 'view_right', 'view_isometric'}


def summarize(report):
    validation = report.get('validation') or {}
    drawing = validation.get('drawing_requirements') or {}
    checks = drawing.get('checks') or []
    counts = Counter(row.get('status', 'unverified') for row in checks)
    pending = [row for row in checks if row.get('status') != 'passed']
    roundtrip = report.get('artifact_roundtrip') or {}
    export_ok = (roundtrip.get('status') == 'passed'
                 and all((roundtrip.get('checks', {}).get(k) or {}).get('ok') is True
                         for k in ('native', 'step', 'stl')))
    failed = (report.get('delivery_status') == 'failed' or counts['failed'] > 0
              or validation.get('status') == 'failed'
              or any(f.get('severity') == 'error' for f in validation.get('findings', [])))
    accepted = (not failed and export_ok and bool(checks) and not pending
                and report.get('accepted') is True and report.get('ok') is True
                and report.get('delivery_status') == 'accepted'
                and validation.get('ok') is True and validation.get('verified') is True
                and drawing.get('ok') is True and drawing.get('verified') is True
                and not drawing.get('source_errors') and not report.get('review_reasons')
                and not any(f.get('severity') == 'warning' for f in validation.get('findings', [])))
    status = 'failed' if failed else 'accepted' if accepted else 'needs_review'
    return {'build_id': report['build_id'], 'name': report.get('name', report['build_id']),
            'status': status, 'source_delivery_status': report.get('delivery_status'),
            'drawing_counts': dict(counts), 'pending': pending,
            'roundtrip_status': roundtrip.get('status', 'not_run'), 'roundtrip_ok': export_ok,
            'scope': 'Existing drawing checks and recorded export evidence only; unresolved design items remain pending.'}


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def _html(report, summary, records):
    escape = lambda value: html.escape(str(value), quote=True)
    detail = lambda value: '<pre>' + escape(json.dumps(value, ensure_ascii=False, indent=2)) + '</pre>'
    names = {'passed': '通过', 'failed': '失败', 'unverified': '待确认',
             'needs_review': '待复核诊断件', 'accepted': '现有验收规则通过', 'not_run': '未执行'}
    roles = {row['role']: row for row in records}
    link = lambda row, label: '<a href="' + quote(row['path'], safe='/') + '">' + escape(label) + '</a>'
    rows = []
    for row in report.get('validation', {}).get('drawing_requirements', {}).get('checks', []):
        status = row.get('status', 'unverified')
        rows.append('<tr><td>' + escape(row['id']) + '</td><td>' + escape(row.get('label', ''))
                    + '</td><td class="' + escape(status) + '">' + escape(names.get(status, status))
                    + '</td><td><details><summary>查看尺寸、依据和实测值</summary>' + detail(row) + '</details></td></tr>')
    views = ''.join('<figure><img alt="' + escape(label) + '" src="' + quote(roles[role]['path'], safe='/')
                    + '"><figcaption>' + escape(label) + '</figcaption></figure>'
                    for role, label in [('view_front', '正视'), ('view_right', '右视'), ('view_isometric', '轴测')])
    counts = summary['drawing_counts']
    files = ' · '.join(link(row, row['role']) for row in records if row['role'] != 'source_manifest')
    reasons = report.get('review_reasons') or []
    step = (report.get('artifact_roundtrip', {}).get('checks') or {}).get('step') or {}
    numeric_note = ('<p class="notice">STEP 数值体积观测仍超限；交换几何另经整实体双向差集证书通过。'
                    '原数值、限值及证书见下方证据。该证书适用于当前 CAD 内核容差。</p>'
                    if step.get('numeric_volume_check', {}).get('status') == 'failed' else '')
    wall_section = ''
    if summary.get('wall_scan'):
        scan = summary['wall_scan']; wall_rows = []
        for group in scan['groups']:
            chord = group.get('minimum_observed_chord')
            minimum = ('%.6g mm，坐标 %s' % (chord['length_mm'], chord['midpoint_mm'])) if chord else '无可用材料弦'
            wall_rows.append('<tr><td>'+escape(group['id'])+' / '+escape(group['axis'])+'</td><td>'
                             +escape(group['rays'])+'</td><td>'+escape(group['measurements'])+'</td><td>'
                             +escape(minimum)+'</td><td>'+escape(group.get('minimum_required_mm') or '未确认')+'</td></tr>')
        wall_section = ('<section><h2>方向性材料弦长采样</h2><p>共 '+str(scan['ray_count'])
                        +' 条双向核对射线；测量状态 '+escape(scan['measurement_status'])
                        +'。未确认限值时仅记录观测，不判定壁厚合格。</p>'
                        '<p class="notice">表中最小值只来自本组采样弦长，不是法向壁厚或全域最小壁厚。空射线、相切歧义和失败观测均保留。</p>'
                        '<table><tr><th>分组 / 方向</th><th>射线数</th><th>观测计数</th><th>最小观测材料弦</th><th>已确认限值</th></tr>'
                        +''.join(wall_rows)+'</table><p>'+link(roles['wall_report'], '完整测量与覆盖范围 JSON')+' · '
                        +link(roles['wall_samples_csv'], '逐条采样 CSV')+'</p></section>')
        if scan.get('followup_summary'):
            advanced=scan['followup_summary']
            wall_section+='<section><h2>歧义邻域复测与法向厚度</h2><p>原未知射线 '+str(advanced['original_unknown_count'])+' 条，邻域复测 '+str(advanced['neighbor_ray_count'])+' 条；原始未知记录完整保留。</p><p>法向样本 '+str(advanced['normal_samples'])+' 个，已测 '+str(advanced['normal_measured'])+'，未确认 '+str(advanced['normal_unknown'])+'。有限采样不代表全域最小壁厚；缺少确认阈值时不判设计合格。</p><p>'+link(roles['normal_samples_csv'],'法向厚度 CSV')+' · '+link(roles['neighborhood_samples_csv'],'邻域复测 CSV')+'</p></section>'
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>模型验收记录</title>
<style>body{font:16px/1.6 system-ui,sans-serif;background:#f4f6f8;color:#24313b;margin:0}main{max-width:1150px;margin:auto;padding:32px}h1{font-size:28px}section{background:white;padding:24px;margin:20px 0;border:1px solid #dce1e5;border-radius:8px}table{border-collapse:collapse;width:100%}td,th{text-align:left;vertical-align:top;padding:10px;border-bottom:1px solid #e3e7eb}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}a{color:#175ca6}figure{margin:0;min-width:0}img{width:100%;height:260px;object-fit:contain}figcaption{text-align:center}.views{display:grid;grid-template-columns:repeat(3,1fr);gap:15px}.passed{color:#236347}.failed{color:#ae2929}.unverified,.notice{color:#805500}.banner{font-size:20px;font-weight:650}.muted{color:#566470;font-size:14px}@media(max-width:750px){main{padding:12px}.views{grid-template-columns:1fr}td,th{padding:5px}section{padding:14px}}@media print{body{background:white}main{padding:0}section{break-inside:avoid}details{display:block}}</style>
<main><p class="muted">P3 · 离线批次验收记录</p><h1>''' + escape(summary['name']) + '''</h1>
<p class="muted">批次 ''' + escape(summary['build_id']) + '''</p>
<section><p class="banner">''' + escape(names[summary['status']]) + '''</p><p>图纸检查：通过 ''' + str(counts.get('passed', 0)) + ' 项 / 待确认 ' + str(sum(v for k, v in counts.items() if k not in ('passed', 'failed'))) + ' 项 / 失败 ' + str(counts.get('failed', 0)) + ''' 项。</p>
<p>原生 / STEP / STL 重开与交换检查：''' + ('通过' if summary['roundtrip_ok'] else '未全部通过或尚未执行') + '''。批次文件哈希已核对。</p>
<p class="muted">未定尺寸继续保留待确认。指定剖面和路径的验证不覆盖全部流道或最小壁厚；装饰螺纹回读不表示已建立实体牙型。文件完整性与交换几何一致性不能代替设计确认。</p>''' + numeric_note + '''</section>
<section><h2>模型视图</h2><div class="views">''' + views + '''</div><p>''' + link(roles['preview'], '打开离线交互预览') + '''</p></section>
<section><h2>逐项验收</h2><table><thead><tr><th>编号</th><th>图纸要求</th><th>状态</th><th>证据</th></tr></thead><tbody>''' + ''.join(rows) + '''</tbody></table></section>
<section><h2>原构建复核记录</h2><p class="muted">保留构建时原文；已验证的具体项目以逐项验收表为准。</p>''' + detail(reasons) + '''</section>
''' + wall_section + '''<section><h2>交换几何证据</h2><details><summary>展开原生、STEP 与 STL 观测</summary>''' + detail(report.get('artifact_roundtrip')) + '''</details></section>
<section><h2>同批文件</h2><p>''' + files + '''</p><p><a href="pack_manifest.json">打包清单与 SHA256</a> · <a href="acceptance_summary.json">验收摘要 JSON</a></p>
<p class="muted">ZIP 解压后打开本页即可使用。原构建报告内的绝对路径保留作为来源记录；本页文件链接使用包内相对路径。</p></section></main></html>'''


def _safe_name(value):
    path = PurePosixPath(value)
    if (not value or value == '.' or '\\' in value or ':' in value or path.is_absolute()
            or '..' in path.parts or path.as_posix() != value):
        raise ValueError('Unsafe archive path')
    return path.as_posix()


def verify_zip(path, *, expected_manifest_sha256=None):
    """Verify the exact archive members against its manifest and optional external hash."""
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names):
            raise ValueError('Duplicate archive member')
        if any(_safe_name(name) != name for name in names):
            raise ValueError('Noncanonical archive member')
        manifest_bytes = archive.read('pack_manifest.json')
        digest = hashlib.sha256(manifest_bytes).hexdigest()
        if expected_manifest_sha256 is not None and digest != expected_manifest_sha256:
            raise ValueError('Pack manifest changed')
        manifest = json.loads(manifest_bytes)
        if manifest.get('schema_version') != 1 or not manifest.get('build_id') or not manifest.get('files'):
            raise ValueError('Invalid pack identity or schema')
        expected = {'pack_manifest.json'}
        for item in manifest['files']:
            name = _safe_name(item['path'])
            if name in expected:
                raise ValueError('Duplicate manifest path')
            expected.add(name)
            raw = archive.read(name)
            if len(raw) != item['bytes'] or hashlib.sha256(raw).hexdigest() != item['sha256']:
                raise ValueError('Archive file changed: ' + name)
        if set(names) != expected:
            raise ValueError('Unexpected archive contents')
        source_raw = archive.read('source_artifact_manifest.json')
        source = json.loads(source_raw)
        if (hashlib.sha256(source_raw).hexdigest() != manifest['source_manifest_sha256']
                or source.get('build_id') != manifest['build_id']):
            raise ValueError('Source batch binding changed')
        if not REQUIRED_ROLES.issubset({row['role'] for row in source['files']}):
            raise ValueError('Incomplete source export roles')
        for row in source['files']:
            raw = archive.read('files/'+_safe_name(row['path']))
            if len(raw) != row['bytes'] or hashlib.sha256(raw).hexdigest() != row['sha256']:
                raise ValueError('Source artifact binding changed')
        summary = json.loads(archive.read('acceptance_summary.json'))
        if summary != manifest['summary'] or summary['build_id'] != manifest['build_id']:
            raise ValueError('Summary batch binding changed')
        if manifest.get('wall_report'):
            wall = json.loads(archive.read(manifest['wall_report']))
            source_roles = {row['role']: row for row in source['files']}
            binding = {'build_id': manifest['build_id'],
                       'report_sha256': source_roles['report']['sha256'],
                       'native_sha256': source_roles['sldprt']['sha256'],
                       'manifest_sha256': manifest['source_manifest_sha256']}
            if wall.get('source') != binding:
                raise ValueError('Archived wall measurement belongs to another batch')
            for item in wall['attachments']:
                linked = (PurePosixPath(manifest['wall_report']).parent/_safe_name(item['path'])).as_posix()
                if hashlib.sha256(archive.read(linked)).hexdigest() != item['sha256']:
                    raise ValueError('Archived wall attachment changed')
        archive.getinfo('index.html')
        return {'ok': True, 'build_id': manifest['build_id'], 'members': len(names),
                'manifest_sha256': digest, 'scope': 'portable_archive_integrity_only'}


def create_pack(report_path, *, wall_report=None):
    report_path = Path(report_path).resolve()
    directory = report_path.parent
    source_manifest = directory/'artifact_manifest.json'
    integrity = artifacts.verify_manifest(source_manifest)
    if not integrity['ok']:
        raise ValueError('Source batch integrity failed: ' + '; '.join(integrity['errors']))
    manifest_hash = artifacts.sha256_file(source_manifest)
    manifest = json.loads(source_manifest.read_text(encoding='utf-8'))
    report = json.loads(report_path.read_text(encoding='utf-8'))
    records = manifest['files']
    relative_paths = [_safe_name(item['path']) for item in records]
    if len(set(relative_paths)) != len(relative_paths):
        raise ValueError('Duplicate artifact path')
    roles = {row['role']: row for row in records}
    if not REQUIRED_ROLES.issubset(roles):
        raise ValueError('Complete P2 export roles required')
    if (Path(report['artifact_dir']).resolve() != directory
            or artifacts._inside(directory, directory/roles['report']['path']) != report_path
            or Path(report['artifact_manifest']).resolve() != source_manifest
            or report['build_id'] != manifest['build_id']
            or report.get('artifact_roundtrip') != manifest.get('roundtrip')
            or report.get('delivery_status') != manifest.get('drawing_delivery_status')
            or report.get('code_provenance') != manifest.get('code_at_build')):
        raise ValueError('Report and manifest batch binding mismatch')
    bound = {'sldprt': report['saved'], 'instruction': directory/'instruction.json',
             **{k: report[k] for k in ('step', 'stl', 'preview', 'glb', 'artifact_observations')},
             **{'view_'+k: v for k, v in report['regression_views'].items()}}
    for role in REQUIRED_ROLES - {'report'}:
        if artifacts._inside(directory, bound[role]) != (directory/roles[role]['path']).resolve():
            raise ValueError('Artifact role binding mismatch: ' + role)
    summary = summarize(report)
    wall_value, wall_files = wall_checks.load_evidence(wall_report, report_path) if wall_report else (None, [])
    if wall_value:
        summary['wall_scan'] = {k: v for k, v in wall_value['observation'].items() if k != 'samples'}
        if wall_value.get('followup'):summary['wall_scan']['followup_summary']=wall_value['followup']['summary']
        if summary['wall_scan']['status'] == 'failed':
            summary['status'] = 'failed'
        elif summary['wall_scan']['status'] != 'passed' and summary['status'] == 'accepted':
            summary['status'] = 'needs_review'
    out = directory/('acceptance_'+uuid4().hex[:12])
    out.mkdir(exist_ok=False)
    copied = []
    for item in records:
        source = artifacts._inside(directory, directory/item['path'])
        target = out/'files'/item['path']
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if artifacts.sha256_file(target) != item['sha256']:
            raise ValueError('Artifact changed during copy')
        copied.append({**item, 'path': target.relative_to(out).as_posix()})
    for source in wall_files:
        role='wall_report' if source==wall_files[0] else next(item['role'] for item in wall_value['attachments']
                    if (Path(wall_report).parent/item['path']).resolve()==source)
        target = out/'wall_evidence'/source.name
        target.parent.mkdir(exist_ok=True)
        source_hash = artifacts.sha256_file(source); shutil.copy2(source, target)
        if artifacts.sha256_file(target) != source_hash:
            raise ValueError('Wall measurement changed during copy')
        copied.append({'role': role, 'path': target.relative_to(out).as_posix(), 'status': 'present',
                       'bytes': target.stat().st_size, 'sha256': source_hash})
    manifest_copy = out/'source_artifact_manifest.json'
    shutil.copy2(source_manifest, manifest_copy)
    if (artifacts.sha256_file(manifest_copy) != manifest_hash
            or artifacts.sha256_file(source_manifest) != manifest_hash):
        raise ValueError('Source manifest changed during packaging')
    _write_json(out/'acceptance_summary.json', summary)
    (out/'index.html').write_text(_html(report, summary, copied), encoding='utf-8')
    files = [out/item['path'] for item in copied]
    files.extend([manifest_copy, out/'acceptance_summary.json', out/'index.html'])
    pack_manifest = {'schema_version': 1, 'build_id': report['build_id'],
                     'source_manifest_sha256': manifest_hash,
                     'code_at_build': manifest.get('code_at_build'),
                     'code_at_pack': artifacts.code_provenance(), 'summary': summary,
                     'files': [{'path': file.relative_to(out).as_posix(), 'bytes': file.stat().st_size,
                                'sha256': artifacts.sha256_file(file)} for file in files]}
    if wall_value:
        pack_manifest['wall_report'] = next(row['path'] for row in copied if row['role'] == 'wall_report')
    _write_json(out/'pack_manifest.json', pack_manifest)
    manifest_sha = artifacts.sha256_file(out/'pack_manifest.json')
    prefix = 'verified' if summary['status'] == 'accepted' else 'diagnostic'
    archive_path = out/(prefix+'_'+report['build_id']+'.zip')
    with ZipFile(archive_path, 'x', compression=ZIP_DEFLATED) as archive:
        for file in files+[out/'pack_manifest.json']:
            archive.write(file, file.relative_to(out).as_posix())
    verified = verify_zip(archive_path, expected_manifest_sha256=manifest_sha)
    receipt = {'build_id': report['build_id'], 'status': summary['status'],
               'report': str(out/'index.html'), 'zip': str(archive_path),
               'zip_sha256': artifacts.sha256_file(archive_path), 'verification': verified}
    _write_json(out/'pack_receipt.json', receipt)
    return receipt
