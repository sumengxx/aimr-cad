"""Portable diagnostic candidate evidence; end-transition gate stays closed."""
import math,shutil,sys
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile,ZIP_DEFLATED
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from core.fixture_workflow import verify_release

def main():
    parent=ROOT/'output/p5_constructive_r2/d80e9fa357de';latest=w.read(parent/'latest_verification.json');verified=Path(latest['directory'])
    proof=w.read(verified/'verification.json');audit=w.read(verified/'drawing_audit.json');construction=w.read(parent/'evidence.json');cut=construction['cases'][0]
    if not proof['roundtrip_ok'] or proof['accepted'] is not False or not audit['known_constraints_preserved']:raise ValueError('Candidate evidence incomplete')
    if len(proof['native']['end_caps'])!=2 or len(proof['step']['end_caps'])!=2:raise ValueError('Unresolved end faces must remain visible')
    if [(g['covered_edges'],g['requested_edges']) for g in proof['native']['groups']]!=[(4,4),(5,5)]:raise ValueError('Original radius coverage changed')
    if abs(cut['removed_mm3']-cut['expected_cut_volume_mm3'])>1e-6:raise ValueError('Local cut volume differs from analytic input')
    if w.sha(verified/'candidate.sldprt')!=proof['source_candidate_sha256']:raise ValueError('Verified candidate changed')
    source=w.read(construction['source_report'])
    if source['delivery_status']!='failed' or w.sha(source['saved'])!=construction['source_sha256']:raise ValueError('Original source status/file changed')
    if audit['source_native_sha256']['candidate']!=w.sha(verified/'candidate.sldprt'):raise ValueError('Drawing audit candidate changed')
    out=parent/('delivery_'+uuid4().hex[:8]);out.mkdir()
    for name in ('candidate.sldprt','candidate.step','candidate.stl','isometric.png','bottom_detail.png','verification.json','drawing_audit.json'):shutil.copy2(verified/name,out/name)
    shutil.copy2(parent/'evidence.json',out/'construction.json');shutil.copy2(construction['source_report'],out/'original_failed_report.json')
    shutil.copy2(ROOT/'output/p5_solver_alternatives/a79248aac2cd/evidence.json',out/'solver_alternatives.json')
    for name in ('diagnose_p5_constructive_r2_live.py','verify_p5_constructive_live.py','audit_p5_constructive_live.py','package_p5_constructive.py'):shutil.copy2(ROOT/'tools'/name,out/name)
    review={'accepted':False,'status':'diagnostic_candidate_end_transition_pending','radius_sampling':'9/9 original straight edges; 81 interior points','end_caps':proof['native']['end_caps'],'unknown_design_dimensions':'remain pending; no invented M30/G1/4/transition sizes','original_pump_status':'failed'}
    w.atomic(out/'candidate_status.json',review)
    (out/'index.html').write_text('''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>P5 短边 R2 候选检查</title><style>body{font:17px/1.7 system-ui;max-width:1100px;margin:30px auto;padding:20px;color:#29343c}section{border:1px solid #d2d9df;padding:22px;margin:18px 0}a{color:#165da4}.pending{background:#fff4e4;border-color:#dbac70}img{max-width:100%}td,th{text-align:left;padding:7px 15px;border-bottom:1px solid #ddd}</style><h1>P5：短边 R2 精确构造候选</h1><section class="pending"><strong>候选件内部 R2 采样 9/9 通过；端部过渡尚未确认。</strong><p>原泵体仍保留 failed；本候选 accepted=false，不能据此宣称 P5 或完整产品全面通过。</p><p>短边原坐标 X=58.399219..61.600781、Y=0、Z=0。局部切除使用指定 R2 四分之一圆截面，保持原短边轴向跨度；没有降低半径或扩展相邻曲边范围。</p></section><section><h2>已验证结果</h2><table><tr><th>检查</th><th>结果与范围</th></tr><tr><td>逐边半径</td><td>顶部4/4、底部5/5；共81个内部点，核对实际圆柱R、轴线及裁剪面</td></tr><tr><td>实体与体积</td><td>单实体、CAD检查0故障；包围盒观测前后一致；切除2.748244443 mm³，与解析值一致</td></tr><tr><td>交换一致性</td><td>原生重开与STEP保持同一采样；双向整实体布尔证书通过；STL3672三角形，闭合边异常0</td></tr><tr><td>独立图纸约束</td><td>原件和候选件均16项通过、0失败、5待确认；保留全部已通过项目</td></tr></table><p>STEP数值体积超限观测保留，未放宽1e-6限值；交换一致性使用独立整实体布尔证书和有效位移反例关闭。</p><p><a href="candidate.sldprt">原生候选</a> · <a href="candidate.step">STEP</a> · <a href="candidate.stl">STL</a> · <a href="verification.json">重开及交换证据</a> · <a href="drawing_audit.json">独立图纸复测</a></p><img src="isometric.png" alt="原生候选件等轴视图"></section><section class="pending"><h2>仍开放的端部问题</h2><p>构造在两端各新增一个面积约0.858407346 mm²的小平面，法向为±X。虽然内部R2正确，这两个端面不能当作已确认的光顺过渡。</p><p>继续处理需要明确端部应停止、延伸或如何接到相邻凹曲面；现有图示约束未唯一确定。本轮保留待复核，不自动改变邻接曲边或把新端面升级为合格设计。</p><img src="bottom_detail.png" alt="短边邻域底视局部"><p><a href="construction.json">精确构造与端面记录</a> · <a href="candidate_status.json">候选状态</a> · <a href="original_failed_report.json">原失败报告</a> · <a href="solver_alternatives.json">其他求解尝试</a></p></section></html>''',encoding='utf-8')
    files=w.inventory(out);w.atomic(out/'release_manifest.json',{'scope':'P5 diagnostic candidate only; original product remains failed','accepted':False,'files':files})
    archive=out/'p5_r2_candidate.zip'
    with ZipFile(archive,'x',compression=ZIP_DEFLATED) as z:
        for item in files:z.write(out/item['path'],item['path'])
        z.write(out/'release_manifest.json','release_manifest.json')
    checked=verify_release(archive,w.sha(out/'release_manifest.json'))
    result={'report':str(out/'index.html'),'zip':str(archive),'zip_sha256':w.sha(archive),'manifest_sha256':w.sha(out/'release_manifest.json'),'verification':checked,'accepted':False,'original_pump_status':'failed'}
    w.atomic(parent/'final_delivery.json',result);print(result)
if __name__=='__main__':main()
