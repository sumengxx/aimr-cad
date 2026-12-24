"""Recheck an existing P5 recovery without repeating or changing its features."""
import json,site,sys,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,fillet_checks

out=Path(sys.argv[1]).resolve()
if not out.is_relative_to(ROOT/'output/p5_fillet_recovery'):raise ValueError('Expected explicit P5 output')
path=out/'evidence.json';evidence=json.loads(path.read_text(encoding='utf-8'))
evidence['prior_attempt_note']='此前OpenDoc6打开STEP时RPC失败，未算作STEP通过；本次使用项目既有LoadFile4导入流程'
s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None;owned=[]
def write():path.write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
try:
 for label,file in [('native_reopened',out/'recovery.sldprt'),('step_reopened',out/'recovery.step')]:
  digest=artifacts.sha256_file(file)
  result=s.app.LoadFile4(str(file),'r',s.app.GetImportFileData(str(file)),0) if file.suffix=='.step' else s.app.OpenDoc6(str(file),1,3,'',0,0)
  m=cast(result,'IModelDoc2')
  if m is None:raise RuntimeError('Cannot reopen '+label)
  owned.append(m.GetTitle());s.app.ActivateDoc2(m.GetTitle(),False,0);api.rebuild(m)
  evidence[label]={'sha256':digest,'bodies':api.body_count(m),'groups':[{'id':g['id'],**fillet_checks.measure(m,g['targets'])} for g in evidence['groups']]}
  print(label,[(r['id'],r['covered_edges']) for r in evidence[label]['groups']],flush=True);write()
  s.app.CloseDoc(m.GetTitle());owned.pop()
  assert artifacts.sha256_file(file)==digest
 legacy_report=next((ROOT/'output/p1_p2_pump_closeout/_diagnostics').glob('*/build_report.json'))
 legacy_source=Path(json.loads(legacy_report.read_text(encoding='utf-8'))['saved']);digest=artifacts.sha256_file(legacy_source)
 legacy_copy=out/'legacy_audit_copy.sldprt'
 if not legacy_copy.exists():shutil.copy2(legacy_source,legacy_copy)
 m=cast(s.app.OpenDoc6(str(legacy_copy),1,3,'',0,0),'IModelDoc2');owned.append(m.GetTitle());s.app.ActivateDoc2(m.GetTitle(),False,0)
 evidence['legacy_negative_control']={'source_report':str(legacy_report),'source_sha256':digest,
   'groups':[{'id':g['id'],**fillet_checks.measure(m,g['targets'])} for g in evidence['groups']]}
 print('legacy negative control',[(r['id'],r['covered_edges']) for r in evidence['legacy_negative_control']['groups']],flush=True)
 assert artifacts.sha256_file(legacy_source)==digest
 source=Path(json.loads(Path(evidence['source_report']).read_text(encoding='utf-8'))['saved'])
 assert artifacts.sha256_file(source)==evidence['source_sha256']
 write();print(path)
finally:
 for doc in reversed(owned):s.app.CloseDoc(doc)
 if title:s.app.ActivateDoc2(title,False,0)
