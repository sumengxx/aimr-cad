"""P5: test each explicitly selected edge on a fresh copy, preserve all source files."""
import argparse,json,math,shutil,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,builder
from parts import pump_body
import pythoncom
from win32com.client import VARIANT

def coordinates(edge):
    e=cast(edge,'IEdge')
    return [[float(v)*1000 for v in cast(p,'IVertex').GetPoint()] for p in (e.GetStartVertex(),e.GetEndVertex())]

def describe_face(raw):
    face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
    row={'area_mm2':float(face.GetArea())*1e6,'box_mm':[v*1000 for v in face.GetBox()]}
    if surface.IsPlane():row.update(kind='plane',normal=list(face.Normal))
    elif surface.IsCylinder():row.update(kind='cylinder',parameters=list(surface.CylinderParams))
    elif surface.IsTorus():row.update(kind='torus',parameters=list(surface.TorusParams))
    else:row['kind']='other'
    return row

def main():
    p=argparse.ArgumentParser();p.add_argument('--group',choices=['top','bottom','both'],default='bottom');args=p.parse_args()
    source_report=next((ROOT/'output/p4_parameter_batch/first_full/pump_variant/_diagnostics').glob('*/build_report.json'))
    report=json.loads(source_report.read_text(encoding='utf-8'));source=Path(report['saved']);source_hash=artifacts.sha256_file(source)
    if not artifacts.verify_manifest(source_report.parent/'artifact_manifest.json')['ok']:raise ValueError('Source manifest failed')
    output=ROOT/'output/p5_fillet_edges'/uuid4().hex[:12];output.mkdir(parents=True)
    features={f['id']:f for f in pump_body.structural_features()}
    session=SWSession(visible=True);original=cast(session.app.ActiveDoc,'IModelDoc2');title=original.GetTitle() if original else None
    records=[]
    try:
        for group,fid,z,expected in [('top','P_FRONT',41,4),('bottom','P_BASE',0,5)]:
            if args.group not in ('both',group):continue
            for index in range(expected):
                target=output/f'{group}_{index}.sldprt';shutil.copy2(source,target)
                model=cast(session.app.OpenDoc6(str(target),1,3,'',0,0),'IModelDoc2')
                if model is None or Path(model.GetPathName()).resolve()!=target.resolve():raise RuntimeError('Wrong copy document')
                session.app.ActivateDoc2(model.GetTitle(),False,0)
                row={'group':group,'index':index,'radius_mm':2}
                try:
                    raw=[item for item in api.find_edges_at_z(model,z) if item[1]=='line']
                    edges=builder._edges_on_profile_at_z(raw,features[fid]['profile'])
                    edges=sorted(edges,key=lambda e:sorted(coordinates(e)))
                    if len(edges)!=expected:raise RuntimeError('Unexpected target count')
                    edge=cast(edges[index],'IEdge');points=coordinates(edge)
                    row.update(ends_mm=points,length_mm=math.dist(*points),adjacent_faces=[describe_face(f) for f in edge.GetTwoAdjacentFaces2()])
                    api.clear_selection(model)
                    selection=cast(cast(model.SelectionManager,'ISelectionMgr').CreateSelectData(),'ISelectData');selection.Mark=1
                    if not cast(edge,'IEntity').Select4(False,selection):raise RuntimeError('Selection failed')
                    row['selected_count']=cast(model.SelectionManager,'ISelectionMgr').GetSelectedObjectCount2(-1)
                    before=api.volume_m3(model);fm=cast(model.FeatureManager,'IFeatureManager')
                    f=cast(fm.FeatureFillet(2,.002,0,0,pythoncom.Empty,pythoncom.Empty,pythoncom.Empty),'IFeature')
                    row['created']=f is not None
                    if f is not None:
                        api.rebuild(model);api.set_feature_name(f,f'P5_{group}_{index}')
                        row.update(default_radius_mm=api.verify_fillet_radius(f,2),removed_mm3=(before-api.volume_m3(model))*1e9,
                                   actual_faces=[describe_face(face) for face in f.GetFaces() or ()])
                        model.SaveAs4(str(output/f'{group}_{index}_result.sldprt'),0,3,0,0)
                except Exception as exc:row.update(error=str(exc),traceback=traceback.format_exc())
                finally:session.app.CloseDoc(model.GetTitle())
                records.append(row)
                (output/'evidence.json').write_text(json.dumps({'source_report':str(source_report),'source_native_sha256':source_hash,'edges':records},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
                print(group,index,'length',round(row.get('length_mm',0),4),'created',row.get('created'),row.get('error',''),flush=True)
        if artifacts.sha256_file(source)!=source_hash:raise RuntimeError('Source modified')
        print('逐边证据:',output/'evidence.json')
    finally:
        if title:session.app.ActivateDoc2(title,False,0)

if __name__=='__main__':main()
