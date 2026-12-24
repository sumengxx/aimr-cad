"""Read analytic radii of faces actually owned by the final native fillet features."""
import json,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import artifacts
case=json.loads((ROOT/'output/p4_parameter_batch/final_full/pump_variant/case_result.json').read_text(encoding='utf-8'))
d=json.loads(Path(case['report']).read_text(encoding='utf-8'));out=ROOT/'output/p4_fillet_diagnostics'/('analytic_audit_'+uuid4().hex[:10]);out.mkdir(parents=True)
source=Path(d['saved']);before=artifacts.sha256_file(source);target=out/'observed.sldprt';shutil.copy2(source,target)
s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2');rows=[]
try:
 for name in ('P_TOP_R2','P_BASE_R2'):
  feature=cast(cast(m,'IPartDoc').FeatureByName(name),'IFeature');faces=[]
  for raw in feature.GetFaces() or ():
   face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
   if surface.IsCylinder():faces.append({'kind':'cylinder','radius_mm':float(surface.CylinderParams[6])*1000,'area_mm2':face.GetArea()*1e6})
   elif surface.IsTorus():faces.append({'kind':'torus','minor_radius_mm':float(surface.TorusParams[7])*1000})
   else:faces.append({'kind':'other','area_mm2':face.GetArea()*1e6})
  row={'feature':name,'faces':faces};rows.append(row);print(row,flush=True)
 assert artifacts.sha256_file(source)==before
 (out/'evidence.json').write_text(json.dumps({'source_native_sha256':before,'faces':rows},ensure_ascii=False,indent=2)+'\n',encoding='utf-8');print(out)
finally:
 s.app.CloseDoc(m.GetTitle())
 if title:s.app.ActivateDoc2(title,False,0)
