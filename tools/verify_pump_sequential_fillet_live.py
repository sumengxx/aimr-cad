import json,math,shutil,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,builder,finishing,validator
from parts import pump_body


def fillet_lines_sequential(model, original_edges, radius_mm, name):
    """Same-radius solver for an explicit straight-edge set, with exact midpoint coverage.

    Every requested edge must remain independently selectable; missing or overlapping
    matches fail. No radius or edge-range relaxation is permitted.
    """
    from bridge.sw_session import cast
    targets=[]
    for edge in original_edges:
        curve=cast(cast(edge,'IEdge').GetCurve(),'ICurve')
        if not curve.IsLine():raise RuntimeError('Sequential finishing only supports straight edges')
        a=cast(cast(edge,'IEdge').GetStartVertex(),'IVertex').GetPoint()
        b=cast(cast(edge,'IEdge').GetEndVertex(),'IVertex').GetPoint()
        points=[[v*1000 for v in p] for p in (a,b)]
        targets.append({'ends_mm':points,'midpoint_mm':[(x+y)/2 for x,y in zip(*points)]})
    created=[]
    for index,target in enumerate(targets):
        q=target['midpoint_mm'];matches=[]
        for edge,kind,points in api.find_edges_at_z(model,q[2]):
            if kind!='line':continue
            a,b=points;length=math.dist(a,b)
            if length>.001 and abs(math.dist(a,q)+math.dist(q,b)-length)<1e-6:matches.append(edge)
        if len(matches)!=1:raise RuntimeError(f'Sequential R{radius_mm} edge {index+1} has {len(matches)} matches')
        feature,via=api.fillet_edges(model,matches,radius_mm)
        fid=f'{name}_{index+1}';api.set_feature_name(feature,fid)
        data=cast(cast(feature,'IFeature').GetDefinition(),'ISimpleFilletFeatureData2')
        if data.GetEdgeCount()!=1:raise RuntimeError('Sequential fillet edge count differs')
        created.append({'id':fid,'radius_mm':api.verify_fillet_radius(feature,radius_mm),
                        'edge_count':1,'target':target,'method':via})
    return created


out=ROOT/'output/p4_fillet_diagnostics'/('sequential_'+uuid4().hex[:10]);out.mkdir(parents=True)
report=next((ROOT/'output/p4_parameter_batch/first_full/pump_variant/_diagnostics').glob('*/build_report.json'))
d=json.loads(report.read_text(encoding='utf-8'));source=Path(d['saved']);digest=artifacts.sha256_file(source)
target=out/'observed.sldprt';shutil.copy2(source,target)
s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
m=cast(s.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2');s.app.ActivateDoc2(m.GetTitle(),False,0)
features={f['id']:f for f in pump_body.structural_features()};results=[];v0=api.volume_m3(m)
try:
 for name,fid,z,count in [('P_TOP_R2','P_FRONT',41,4),('P_BASE_R2','P_BASE',0,5)]:
  raw=[row for row in api.find_edges_at_z(m,z) if row[1]=='line'];edges=builder._edges_on_profile_at_z(raw,features[fid]['profile'])
  if len(edges)!=count:raise RuntimeError('Unexpected input edge count')
  created=fillet_lines_sequential(m,edges,2,name);results.append({'group':name,'created':created});print(name,created,flush=True)
 api.rebuild(m);scan=validator.scan_surfaces(m)
 if api.body_count(m)!=1 or not scan['complete'] or api.volume_m3(m)>=v0:raise RuntimeError('No verified fillet material removal')
 if not s.app.ActiveDoc:raise RuntimeError('No active doc')
 m.SaveAs4(str(out/'result.sldprt'),0,3,0,0)
 assert artifacts.sha256_file(source)==digest
 (out/'evidence.json').write_text(json.dumps({'ok':True,'groups':results,'removed_mm3':(v0-api.volume_m3(m))*1e9,'surfaces':scan},ensure_ascii=False,indent=2)+'\n',encoding='utf-8');print(out)
finally:
 s.app.CloseDoc(m.GetTitle())
 if title:s.app.ActivateDoc2(title,False,0)
