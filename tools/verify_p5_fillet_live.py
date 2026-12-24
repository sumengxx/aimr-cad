"""Exercise production recovery, independently remeasure saved and STEP copies."""
import json,shutil,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,builder,fillet_checks,fillet_operations
from parts.pump_body import structural_features

out=ROOT/'output/p5_fillet_recovery'/uuid4().hex[:12];out.mkdir(parents=True)
path=next((ROOT/'output/p4_parameter_batch/first_full/pump_variant/_diagnostics').glob('*/build_report.json'))
report=json.loads(path.read_text(encoding='utf-8'));source=Path(report['saved']);digest=artifacts.sha256_file(source)
if not artifacts.verify_manifest(path.parent/'artifact_manifest.json')['ok']:raise ValueError('Source manifest invalid')
s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
profiles={f['id']:f['profile'] for f in structural_features()};evidence={'source_report':str(path),'source_sha256':digest,'groups':[]};owned=[]
try:
 target=out/'recovery.sldprt';shutil.copy2(source,target)
 m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2');owned.append(m.GetTitle());s.app.ActivateDoc2(m.GetTitle(),False,0)
 for group,z,fid,count in [('P_TOP_R2',41,'P_FRONT',4),('P_BASE_R2',0,'P_BASE',5)]:
  edges=builder._edges_on_profile_at_z([p for p in api.find_edges_at_z(m,z) if p[1]=='line'],profiles[fid])
  if len(edges)!=count:raise RuntimeError('Unexpected explicit edge count')
  try:
   feature,result=fillet_operations.fillet_lines(m,edges,2,group);result['logical_completed']=True
  except fillet_operations.FilletCoverageError as exc:
   result=exc.evidence;result.update(logical_completed=False,error=str(exc))
  evidence['groups'].append({'id':group,**result})
  print(group,result['coverage']['covered_edges'],'/',count,'logical completed',result['logical_completed'],flush=True)
  (out/'evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 api.rebuild(m)
 saved=m.SaveAs4(str(target),0,3,0,0);saved=saved[0] if isinstance(saved,(list,tuple)) else saved
 if not saved or not target.is_file():raise RuntimeError('Native save failed')
 step=out/'recovery.step'
 if not api.export_step(m,step):raise RuntimeError('STEP export failed')
 evidence['native_sha256']=artifacts.sha256_file(target);evidence['step_sha256']=artifacts.sha256_file(step)
 for label,name,vid in [('isometric','*Isometric',7),('bottom','*Bottom',6)]:
  api.clear_selection(m);m.ShowNamedView2(name,vid);m.ViewZoomtofit2();m.GraphicsRedraw2();m.SaveAs4(str(out/f'{label}.png'),0,1,0,0)
 s.app.CloseDoc(m.GetTitle());owned.pop()
 for label,file in [('native_reopened',target),('step_reopened',step)]:
  m=cast(s.app.LoadFile4(str(file),'r',s.app.GetImportFileData(str(file)),0) if file.suffix=='.step' else s.app.OpenDoc6(str(file),1,3,'',0,0),'IModelDoc2');owned.append(m.GetTitle());s.app.ActivateDoc2(m.GetTitle(),False,0)
  evidence[label]={'bodies':api.body_count(m),'groups':[{ 'id':g['id'],**fillet_checks.measure(m,g['targets'])} for g in evidence['groups']]}
  print(label,[(r['id'],r['covered_edges']) for r in evidence[label]['groups']],flush=True)
  (out/'evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
  s.app.CloseDoc(m.GetTitle());owned.pop()
 # A prior partial native must fail the same frozen original edge obligations.
 legacy_report=next((ROOT/'output/p1_p2_pump_closeout/_diagnostics').glob('*/build_report.json'))
 legacy_source=Path(json.loads(legacy_report.read_text(encoding='utf-8'))['saved']);legacy_digest=artifacts.sha256_file(legacy_source)
 legacy_copy=out/'legacy_audit_copy.sldprt';shutil.copy2(legacy_source,legacy_copy)
 m=cast(s.app.OpenDoc6(str(legacy_copy),1,3,'',0,0),'IModelDoc2');owned.append(m.GetTitle());s.app.ActivateDoc2(m.GetTitle(),False,0)
 evidence['legacy_negative_control']={'source_report':str(legacy_report),'source_sha256':legacy_digest,
   'groups':[{'id':g['id'],**fillet_checks.measure(m,g['targets'])} for g in evidence['groups']]}
 print('legacy control',[(r['id'],r['covered_edges']) for r in evidence['legacy_negative_control']['groups']],flush=True)
 assert artifacts.sha256_file(legacy_source)==legacy_digest and artifacts.sha256_file(source)==digest
 (out/'evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');print(out)
finally:
 for doc in reversed(owned):s.app.CloseDoc(doc)
 if title:s.app.ActivateDoc2(title,False,0)
