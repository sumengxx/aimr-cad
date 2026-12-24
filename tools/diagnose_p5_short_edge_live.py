"""Bounded same-R2 short-edge solver settings; fresh copy per experiment."""
import json,math,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,builder
from parts.pump_body import structural_features
import pythoncom
out=ROOT/'output/p5_short_edge'/uuid4().hex[:12];out.mkdir(parents=True)
path=next((ROOT/'output/p4_parameter_batch/first_full/pump_variant/_diagnostics').glob('*/build_report.json'))
report=json.loads(path.read_text(encoding='utf-8'));source=Path(report['saved']);digest=artifacts.sha256_file(source)
s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None;rows=[]
profile=structural_features()[0]['profile']
try:
 for options,overflow in [(3,0),(130,0),(34,0),(162,0),(2,1),(2,2)]:
  target=out/f'options_{options}_{overflow}.sldprt';shutil.copy2(source,target)
  m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2');s.app.ActivateDoc2(m.GetTitle(),False,0)
  row={'options':options,'overflow':overflow,'radius_mm':2}
  try:
   edges=builder._edges_on_profile_at_z([p for p in api.find_edges_at_z(m,0) if p[1]=='line'],profile)
   found=[]
   for e in edges:
    e=cast(e,'IEdge');points=[cast(v,'IVertex').GetPoint() for v in (e.GetStartVertex(),e.GetEndVertex())]
    if math.dist(*points)*1000<4:found.append(e)
   if len(found)!=1:raise RuntimeError('Short-edge identity mismatch')
   selection=cast(cast(m.SelectionManager,'ISelectionMgr').CreateSelectData(),'ISelectData');selection.Mark=1
   api.clear_selection(m)
   if not cast(found[0],'IEntity').Select4(False,selection):raise RuntimeError('Short-edge selection failed')
   f=cast(cast(m.FeatureManager,'IFeatureManager').FeatureFillet(options,.002,0,overflow,pythoncom.Empty,pythoncom.Empty,pythoncom.Empty),'IFeature')
   row['created']=f is not None
   if f:
    api.rebuild(m);row['radius_readback_mm']=api.verify_fillet_radius(f,2)
    m.SaveAs4(str(out/f'result_{options}_{overflow}.sldprt'),0,3,0,0)
  except Exception as e:row['error']=str(e)
  finally:s.app.CloseDoc(m.GetTitle())
  rows.append(row);print(row,flush=True);(out/'evidence.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 assert artifacts.sha256_file(source)==digest
 print(out)
finally:
 if title:s.app.ActivateDoc2(title,False,0)
