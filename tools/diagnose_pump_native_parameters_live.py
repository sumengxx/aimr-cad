import json,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,parameter_checks
source_report=ROOT/'output/p1_p2_pump_closeout/_diagnostics/20261022T140611_124321Z_41249c79/build_report.json'
d=json.loads(source_report.read_text(encoding='utf-8'));source=Path(d['saved']);digest=artifacts.sha256_file(source)
out=ROOT/'output/p4_fillet_diagnostics'/('native_parameters_'+uuid4().hex[:10]);out.mkdir(parents=True);target=out/'pump_parameter_copy.sldprt';shutil.copy2(source,target)
trace=json.loads((ROOT/'output/p4_parameter_batch/first_full/pump_variant/parameter_trace.json').read_text(encoding='utf-8'))
s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2');s.app.ActivateDoc2(m.GetTitle(),False,0);records=[]
try:
 f=cast(m.FirstFeature(),'IFeature')
 while f is not None:
  if 'P_M6' in str(f.Name) or str(f.Name) in ('P_TOP_R2','P_BASE_R2'):
   row={'name':str(f.Name),'type':f.GetTypeName2()}
   if str(f.Name) in ('P_TOP_R2','P_BASE_R2'):
    data=cast(f.GetDefinition(),'ISimpleFilletFeatureData2');row.update(radius=data.DefaultRadius*1000,edges=data.GetEdgeCount())
   else:
    try:
     data=cast(f.GetDefinition(),'IExtrudeFeatureData2');row['depth_before']=data.GetDepth(True)*1000
     accessed=data.AccessSelections(m,None)
     if not accessed:raise RuntimeError('Cannot access cut selections')
     try:data.SetDepth(True,.018);row['modified']=bool(f.ModifyDefinition(data,m,None))
     finally:data.ReleaseSelectionAccess()
    except Exception as e:row['error']=str(e)
   records.append(row);print(row,flush=True)
  f=cast(f.GetNextFeature(),'IFeature')
 # Change only cosmetic-thread definitions; their exact physical edges stay bound.
 def walk(f):
  while f is not None:
   if f.GetTypeName2()=='CosmeticThread':
    data=cast(f.GetDefinition(),'ICosmeticThreadFeatureData');data.BlindDepth=.016
    if not f.ModifyDefinition(data,m,None):raise RuntimeError('Thread update failed')
   sub=cast(f.GetFirstSubFeature(),'IFeature')
   if sub:walk_sub(sub)
   f=cast(f.GetNextFeature(),'IFeature')
 def walk_sub(f):
  while f:
   if f.GetTypeName2()=='CosmeticThread':
    data=cast(f.GetDefinition(),'ICosmeticThreadFeatureData');data.BlindDepth=.016
    if not f.ModifyDefinition(data,m,None):raise RuntimeError('Thread update failed')
   f=cast(f.GetNextSubFeature(),'IFeature')
 walk(cast(m.FirstFeature(),'IFeature'));api.rebuild(m)
 measured=parameter_checks.measure(m,trace);print('独立测量',measured['ok'],flush=True)
 (out/'evidence.json').write_text(json.dumps({'records':records,'measurements':measured},ensure_ascii=False,indent=2),encoding='utf-8')
 if measured['ok']:m.SaveAs4(str(out/'result.sldprt'),0,3,0,0)
 assert artifacts.sha256_file(source)==digest
 print(out)
finally:
 s.app.CloseDoc(m.GetTitle())
 if title:s.app.ActivateDoc2(title,False,0)
