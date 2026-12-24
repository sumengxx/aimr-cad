"""Bounded alternative face-blend trials on the same short edge; no source edits."""
import json,math,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,builder,fillet_checks
from parts.pump_body import structural_features
from win32com.client import VARIANT
import pythoncom
out=ROOT/'output/p5_face_fillet'/uuid4().hex[:12];out.mkdir(parents=True)
source_report=next((ROOT/'output/p4_parameter_batch/first_full/pump_variant/_diagnostics').glob('*/build_report.json'))
report=json.loads(source_report.read_text(encoding='utf-8'));source=Path(report['saved']);digest=artifacts.sha256_file(source)
s=SWSession(visible=True);original=cast(s.app.ActiveDoc,'IModelDoc2');title=original.GetTitle() if original else None;rows=[]
try:
 for case in ('legacy','definition','definition_reverse'):
  target=out/(case+'.sldprt');shutil.copy2(source,target);m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2');s.app.ActivateDoc2(m.GetTitle(),False,0)
  row={'method':case,'radius_mm':2}
  try:
   profile=structural_features()[0]['profile'];edges=builder._edges_on_profile_at_z([p for p in api.find_edges_at_z(m,0) if p[1]=='line'],profile)
   short=[e for e in edges if math.dist(*[cast(v,'IVertex').GetPoint() for v in (cast(e,'IEdge').GetStartVertex(),cast(e,'IEdge').GetEndVertex())])*1000<4]
   if len(short)!=1:raise RuntimeError('Short-edge identity changed')
   frozen=fillet_checks.capture(short,2);faces=[cast(f,'IFace2') for f in cast(short[0],'IEdge').GetTwoAdjacentFaces2()]
   if case.endswith('reverse'):faces.reverse()
   api.clear_selection(m)
   for index,face in enumerate(faces):
    selection=cast(cast(m.SelectionManager,'ISelectionMgr').CreateSelectData(),'ISelectData');selection.Mark=2 if index==0 else 4
    if not cast(face,'IEntity').Select4(index>0,selection):raise RuntimeError('Face selection failed')
   fm=cast(m.FeatureManager,'IFeatureManager')
   if case=='legacy':raw=fm.FeatureFillet(2,.002,2,0,pythoncom.Empty,pythoncom.Empty,pythoncom.Empty)
   else:
    data=cast(fm.CreateDefinition(1),'ISimpleFilletFeatureData2');data.Initialize(2)
    data.DefaultRadius=.002;data.PropagateToTangentFaces=False;data.CurvatureContinuous=False;data.ConicTypeForCrossSectionProfile=0;data.IsMultipleRadius=False
    for i,face in enumerate(faces,1):data.SetFaces(i,VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_DISPATCH,[face]))
    raw=fm.CreateFeature(data)
   f=cast(raw,'IFeature');row['created']=f is not None
   if f:
    api.rebuild(m);row['coverage']=fillet_checks.measure(m,frozen);row['radius_readback_mm']=api.verify_fillet_radius(f,2)
    m.SaveAs4(str(out/(case+'_result.sldprt')),0,3,0,0)
  except Exception as exc:row['error']=str(exc)
  finally:s.app.CloseDoc(m.GetTitle())
  rows.append(row);(out/'evidence.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');print(row,flush=True)
 assert artifacts.sha256_file(source)==digest
 print(out)
finally:
 if title:s.app.ActivateDoc2(title,False,0)
