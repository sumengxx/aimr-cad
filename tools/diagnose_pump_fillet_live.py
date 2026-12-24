"""Isolated API option diagnostics; never modify source part or reduce radius."""
import json,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts
import pythoncom
from win32com.client import VARIANT
out=ROOT/'output/p4_fillet_diagnostics'/uuid4().hex[:10];out.mkdir(parents=True)
source=next((ROOT/'output/p4_parameter_batch/first_full/pump_variant/_diagnostics').glob('*/build_report.json'))
d=json.loads(source.read_text(encoding='utf-8'));source_part=Path(d['saved']);before=artifacts.sha256_file(source_part)
s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None;results=[]
try:
 for index,(options,kind) in enumerate([(2,'overflow1'),(2,'overflow2'),(2,'single')]):
  target=out/(str(index)+'.sldprt');shutil.copy2(source_part,target);m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2')
  try:
   s.app.ActivateDoc2(m.GetTitle(),False,0)
   edges=[edge for edge,kind2,p in api.find_edges_at_z(m,41) if kind2=='line'];api.clear_selection(m)
   if kind=='single':edges=edges[:1]
   selection=cast(cast(m.SelectionManager,'ISelectionMgr').CreateSelectData(),'ISelectData');selection.Mark=1
   for i,e in enumerate(edges):
    if not cast(e,'IEntity').Select4(i>0,selection):raise RuntimeError('Selection failed')
   radius=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,[.002]*len(edges)) if kind=='typed_radii' else VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,[]) if kind=='typed_empty' else pythoncom.Empty if kind=='empty' else None
   overflow=1 if kind=='overflow1' else 2 if kind=='overflow2' else 0
   v0=api.volume_m3(m);f=cast(cast(m.FeatureManager,'IFeatureManager').FeatureFillet(options,.002,0,overflow,radius,pythoncom.Empty,pythoncom.Empty),'IFeature');api.rebuild(m)
   row={'options':options,'array':kind,'edge_count':len(edges),'created':f is not None,'volume_removed_mm3':(v0-api.volume_m3(m))*1e9}
   if f:
    data=cast(f.GetDefinition(),'ISimpleFilletFeatureData2');row.update(radius_mm=data.DefaultRadius*1000,edges=data.GetEdgeCount())
   results.append(row);print(row,flush=True)
  except Exception as e:results.append({'options':options,'array':kind,'error':str(e)});print(results[-1],flush=True)
  finally:s.app.CloseDoc(m.GetTitle())
 assert artifacts.sha256_file(source_part)==before
 (out/'evidence.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');print(out)
finally:
 if title:s.app.ActivateDoc2(title,False,0)
