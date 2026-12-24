"""Freeze a supplemental read-recovery report; never alters prior deliveries."""
import argparse
import html
from pathlib import Path
import shutil
import sys
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w
from review_m3_saved_connector_once import validate_association


def build(reads, batch=None):
    cohort=None
    if batch is not None:
        from m3_saved_read_batch_review import ledger
        batch,plan,state=ledger(batch)
        if state['stage']!='completed' or state.get('current'):
            raise ValueError('COHORT_NOT_COMPLETED')
        expected={r['source'] for r in plan['rows']}
        if len(state['completed'])!=len(expected) or {r['source'] for r in state['completed']}!=expected:
            raise ValueError('COHORT_COVERAGE_MISMATCH')
        for row in state['completed']:
            if w.sha(Path(row['read'])/'review.json')!=row['read_sha256']:
                raise ValueError('COHORT_READ_CHANGED')
        reads=[Path(r['read']) for r in state['completed']]
        cohort={'ledger':str(batch),'plan_sha256':w.sha(batch/'plan.json'),
            'state_sha256':w.sha(batch/'state.json'),'source_batch':plan['source_batch'],
            'source_batch_sha256':plan['source_batch_sha256'],
            'source_numerical_status':plan['source_numerical_status'],
            'excluded':plan['excluded'],'interruptions':state.get('interruptions',[])}
    rows=[]
    for path in reads:
        path=w.inside(ROOT/'output/m3_bolt_probe/safe_connector_review',path)
        r=w.read(path/'review.json');e=Path(r['evidence']);source=w.read(e)
        bound=validate_association(e,Path(r['gui_binding']['association']))
        worker=r['worker']
        if not (r['ok'] and r['hashes_unchanged'] and r['copy_hashes_unchanged']
                and worker.get('native_call_returned') and worker.get('exact_equal')
                and worker.get('max_abs_difference')==0 and len(worker.get('forces',[]))==16
                and worker['forces']==source['connector_forces']):raise ValueError('READ_NOT_VERIFIED')
        if any(worker.get(key) is not False for key in ('solver_run','saved','plugin_reloaded','com_cleanup')):
            raise ValueError('UNEXPECTED_NATIVE_MUTATION')
        if not all(w.sha(e.parent/n)==v for n,v in source['artifacts'].items()):raise ValueError('SOURCE_CHANGED')
        if not (path/'native_call_resolved.json').exists():raise ValueError('NATIVE_RESERVATION_UNRESOLVED')
        closed=w.read(path/'guard_resolution_review.json')
        if not (closed['read_completed'] and closed['exact_16_component_match']
                and closed['original_and_copy_hashes_unchanged'] and closed['ui_empty_observed']
                and closed['open_document_count']==0 and closed['active_document_is_null']):
            raise ValueError('NORMAL_CLOSE_NOT_VERIFIED')
        rows.append({'source_attempt':e.parent.name,'arguments':source['arguments'],'read':str(path),
            'review_sha256':w.sha(path/'review.json'),'source_sha256':w.sha(e),
            'association':bound['association'],'csv_sha256':bound['csv_sha256'],
            'component_count':16,'exact_equal':True,'max_abs_difference':0.,
            'solver_run':False,'saved':False,'plugin_reloaded':False,
            'original_and_copy_hashes_unchanged':True,'forces':worker['forces']})
    if len({r['source_attempt'] for r in rows})!=len(rows):raise ValueError('DUPLICATE_SOURCE')
    out=ROOT/'output/m3_bolt_probe/read_recovery_delivery'/uuid4().hex[:12];out.mkdir(parents=True)
    count=len(rows)
    if not count:raise ValueError('NO_VERIFIED_STUDIES')
    data={'created_at':w.now(),'scope':'saved_connector_read_recovery','engineering_accepted':False,
          'mechanical_status':'unverified','verified_studies':len(rows),'studies':rows,
          'verified_components':16*count,'cohort':cohort,
          'remaining':'Original numerical gates, convergence, missing original results and complete M3 remain unfinished'}
    w.atomic(out/'report.json',data)
    for idx,row in enumerate(rows):
        dest=out/'evidence'/str(idx+1);dest.mkdir(parents=True)
        read=Path(row['read']);case=Path(row['association'])
        shutil.copy2(w.read(read/'review.json')['evidence'],dest/'source_evidence.json')
        for name in ('review.json','worker.json','worker.log','gui_binding.json','tool_source.py',
                     'native_guard_source.py','native_call_resolved.json','guard_resolution_review.json','empty_session_preflight.json'):
            shutil.copy2(read/name,dest/name)
        for name in ('plan.json','session.json','gui_connector_resultants.csv','csv_verification.json',
                     'csv_compare_source.py','gui_association_observation.json','tool_source.py'):
            shutil.copy2(case/name,dest/('association_'+name))
        if (case/'stream_framing_review.json').exists():shutil.copy2(case/'stream_framing_review.json',dest/'stream_framing_review.json')
    shutil.copy2(ROOT/'docs/M3-保存后连接器读取恢复.md',out/'recovery_notes.md')
    shutil.copy2(__file__,out/'report_tool_source.py')
    if cohort is not None:
        shutil.copy2(batch/'plan.json',out/'cohort_plan.json')
        shutil.copy2(batch/'state.json',out/'cohort_state.json')
        shutil.copy2(cohort['source_batch'],out/'original_batch.json')
    coverage=(f'原批次固定清单{count}/{len(plan["rows"])}份完整研究已复核。原正向1.2mm错误24缺少完整结果，仍排除；一次GUI阶段隔夜中断单独保留，不计成功。'
              if cohort is not None else f'本次覆盖{count}份指定研究。')
    table=''.join('<tr><td>'+html.escape(r['source_attempt'])+'</td><td>'+str(r['arguments']['ux'])+
        '</td><td>'+str(r['arguments']['mesh'])+'</td><td>16 / 16</td><td>0</td><td><a href="evidence/'+str(i+1)+'/review.json">读取凭据</a></td></tr>' for i,r in enumerate(rows))
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>M3 保存后读取恢复</title>
<style>body{font:16px/1.7 system-ui,sans-serif;color:#223344;background:#f5f7fa;margin:0}main{max-width:960px;margin:48px auto;padding:32px;background:white;border:1px solid #d8e0e8}h1{font-size:28px}p{max-width:800px}strong{color:#17664b}table{width:100%;border-collapse:collapse;margin:24px 0}td,th{text-align:left;padding:12px;border-bottom:1px solid #dde3e8}small{color:#596b7d}a{color:#245da6}</style>
<main><small>M3 · 2026-10-25 · 保存后结果复核补充</small><h1>连接器完整结果读取：'''+str(count)+'''份研究完成</h1><p><strong>'''+str(count)+'''份独立研究，共'''+str(16*count)+'''个分量与原始实时结果逐项一致，最大差为0。</strong>原件和副本SHA保持一致；各次读取没有重新求解、保存模型或重载插件，均已正常关闭并核查零文档。</p>
<table><thead><tr><th>源研究</th><th>顶面X位移 / m</th><th>网格 / mm</th><th>逐项一致</th><th>最大差</th><th>证据</th></tr></thead><tbody>'''+table+'''</tbody></table>
<p>已复现顺序：来源绑定副本 → 指定副本结果目录 → 界面列出并导出连接器力 → 同一已开会话API读取。官方校验按钮禁用，未称校验通过；尚未证明其中哪个单独步骤决定成功。</p>
<p>'''+coverage+''' 五工况三网格的原数值门槛、收敛和完整M3工程验收仍未完成，工程状态保持unverified。读取一致性不改变原数值失败。</p>
<p><a href="recovery_notes.md">操作与适用范围</a> · <a href="report.json">完整数据与来源哈希</a> · <a href="manifest.json">文件清单</a></p></main></html>'''
    (out/'index.html').write_text(page,encoding='utf-8')
    w.atomic(out/'manifest.json',{'files':w.inventory(out)})
    manifest=w.read(out/'manifest.json')
    if not all(w.sha(out/row['path'])==row['sha256'] for row in manifest['files']):raise ValueError('MANIFEST_MISMATCH')
    return out


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--read',action='append');parser.add_argument('--batch')
    args=parser.parse_args()
    if bool(args.read)==bool(args.batch):parser.error('Choose either --read or --batch')
    print(build([(ROOT/p).resolve() for p in (args.read or [])],(ROOT/args.batch).resolve() if args.batch else None))
