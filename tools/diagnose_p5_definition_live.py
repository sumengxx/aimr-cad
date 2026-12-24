"""Compare the supported constant-radius definition API on unchanged pump copies."""
import json, math, shutil, site, sys, traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,builder
from parts.pump_body import structural_features
from win32com.client import VARIANT
import pythoncom

out=ROOT/'output/p5_definition'/uuid4().hex[:12];out.mkdir(parents=True)
path=next((ROOT/'output/p4_parameter_batch/first_full/pump_variant/_diagnostics').glob('*/build_report.json'))
report=json.loads(path.read_text(encoding='utf-8'));source=Path(report['saved']);digest=artifacts.sha256_file(source)
if not artifacts.verify_manifest(path.parent/'artifact_manifest.json')['ok']:raise ValueError('Source manifest invalid')
s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None;rows=[]
profiles={f['id']:f['profile'] for f in structural_features()}
cases=[('top',0,False,False),('bottom',0,False,False)]
cases += [('short',overflow,keep,round_) for overflow,keep,round_ in [(0,False,False),(1,False,False),(2,False,False),(0,True,False),(0,True,True)]]
try:
 for index,(group,overflow,keep,round_) in enumerate(cases):
  target=out/f'case_{index}.sldprt';shutil.copy2(source,target)
  m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2');s.app.ActivateDoc2(m.GetTitle(),False,0)
  row={'group':group,'overflow':overflow,'keep_features':keep,'round_corners':round_,'radius_mm':2}
  try:
   z=41 if group=='top' else 0;fid='P_FRONT' if group=='top' else 'P_BASE'
   edges=builder._edges_on_profile_at_z([p for p in api.find_edges_at_z(m,z) if p[1]=='line'],profiles[fid])
   if len(edges)!=(4 if group=='top' else 5):raise RuntimeError('Unexpected target count')
   if group=='short':
    edges=[e for e in edges if math.dist(*[cast(v,'IVertex').GetPoint() for v in (cast(e,'IEdge').GetStartVertex(),cast(e,'IEdge').GetEndVertex())])*1000<4]
    if len(edges)!=1:raise RuntimeError('Short-edge identity mismatch')
   api.clear_selection(m)
   selection=cast(cast(m.SelectionManager,'ISelectionMgr').CreateSelectData(),'ISelectData');selection.Mark=1
   for i,e in enumerate(edges):
    if not cast(e,'IEntity').Select4(i>0,selection):raise RuntimeError('Selection failed')
   fm=cast(m.FeatureManager,'IFeatureManager')
   data=cast(fm.CreateDefinition(1),'ISimpleFilletFeatureData2')  # swFmFillet
   if not data.Initialize(0):raise RuntimeError('Initialize constant-radius failed')
   data.OverflowType=overflow;data.KeepFeatures=keep;data.RoundCorners=round_
   data.PropagateToTangentFaces=False;data.IsMultipleRadius=False
   data.ConicTypeForCrossSectionProfile=0;data.CurvatureContinuous=False
   data.DefaultRadius=.002
   row['definition_radius_mm']=data.DefaultRadius*1000
   row['selection_count']=cast(m.SelectionManager,'ISelectionMgr').GetSelectedObjectCount2(-1)
   # Explicit typed dispatch array, avoiding ambiguous SAFEARRAY(VARIANT).
   data.Edges=VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_DISPATCH,[cast(e,'IEdge') for e in edges])
   before=api.volume_m3(m);f=cast(fm.CreateFeature(data),'IFeature')
   row['created']=f is not None
   if f:
    api.rebuild(m);row['radius_readback_mm']=api.verify_fillet_radius(f,2)
    row['removed_mm3']=(before-api.volume_m3(m))*1e9
    row['edge_count']=cast(f.GetDefinition(),'ISimpleFilletFeatureData2').GetEdgeCount()
    m.SaveAs4(str(out/f'result_{index}.sldprt'),0,3,0,0)
  except Exception as e:row.update(error=str(e),traceback=traceback.format_exc())
  finally:s.app.CloseDoc(m.GetTitle())
  rows.append(row);print(row,flush=True);(out/'evidence.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 assert artifacts.sha256_file(source)==digest
 print(out)
finally:
 if title:s.app.ActivateDoc2(title,False,0)
