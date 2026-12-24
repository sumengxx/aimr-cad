"""Export a fresh package from a disk copy, then re-open STEP and verify binary STL."""
import argparse
import copy
import importlib.util
import json
import math
import struct
import shutil
import site
import sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api, artifacts, artifact_geometry as ag, brep_compare, delivery, execution, validator, fillet_checks


def snapshot(model):
    state={**execution.model_state(model),'surfaces':validator.scan_surfaces(model)}
    try:
        raw=cast(model.Extension,'IModelDocExtension').GetMassProperties2(2,0,False)
        if raw and isinstance(raw[0],(list,tuple)):
            if raw[1]!=0:raise RuntimeError('Mass property status is not successful')
            raw=raw[0]
        state['volume_max_accuracy_m3']=float(raw[3])
    except Exception as exc:
        state.update(volume_max_accuracy_m3=None,mass_property_error=str(exc))
    return state


def boundary_points(model):
    points=set()
    for body in cast(model,'IPartDoc').GetBodies2(0,False) or ():
        for raw in cast(body,'IBody2').GetEdges() or ():
            edge=cast(raw,'IEdge')
            edge.GetCurve()
            params=cast(edge.GetCurveParams3(),'ICurveParamData')
            low,high=params.UMinValue,params.UMaxValue
            for fraction in (0,.25,.5,.75,1):
                result=edge.Evaluate2(low+(high-low)*fraction,0)
                if not result or len(result)<4 or struct.unpack('<ii',struct.pack('<d',result[-1]))[0]!=1:
                    raise RuntimeError('Cannot evaluate an edge boundary sample')
                points.add(tuple(round(float(v),12) for v in result[:3]))
    if not points:raise RuntimeError('No boundary samples')
    return sorted(points)


def boundary_deviation(source,target,tolerance_mm=.001):
    faces=[]
    for body in cast(target,'IPartDoc').GetBodies2(0,False) or ():
        for raw in cast(body,'IBody2').GetFaces() or ():
            face=cast(raw,'IFace2');faces.append((face,list(face.GetBox())))
    points=boundary_points(source)
    maximum=0.0
    for p in points:
        candidates=[f for f,box in faces if all(box[i]-.0002<=p[i]<=box[i+3]+.0002 for i in range(3))]
        if not candidates:candidates=[f for f,_ in faces]
        distances=[]
        for face in candidates:
            q=face.GetClosestPointOn(*p)
            if q is None or len(q)<3 or not all(math.isfinite(v) for v in q[:3]):
                raise RuntimeError('Closest-point measurement unavailable')
            distances.append(math.dist(p,q[:3])*1000)
        if not distances:raise RuntimeError('Target has no measured boundary')
        maximum=max(maximum,min(distances))
    return {'ok':maximum<=tolerance_mm,'samples':len(points),'max_deviation_mm':maximum,
            'tolerance_mm':tolerance_mm,'scope':'edge samples against trimmed faces, not a full surface proof'}


def package(report_path):
    report_path=report_path.resolve()
    report=json.loads(report_path.read_text(encoding='utf-8'))
    directory=Path(report['artifact_dir']).resolve()
    if directory!=report_path.parent or not directory.is_relative_to(ROOT/'output'):
        raise ValueError('Only explicit project output batches can be packaged')
    source=artifacts._inside(directory,report['saved'])
    instruction_path=directory/'instruction.json'
    if not instruction_path.exists():
        instruction_path=artifacts._inside(directory,Path(report['history'])/'instruction.json')
        report.setdefault('instruction_binding_origin','same_batch_history')
    else:
        report.setdefault('instruction_binding_origin','existing_batch_snapshot')
    instruction=json.loads(instruction_path.read_text(encoding='utf-8'))
    package_id='package_'+uuid4().hex[:12]
    out=directory/package_id;out.mkdir(exist_ok=False)
    (out/'original_report.json').write_bytes(report_path.read_bytes())
    for key in ('step','stl','preview','glb','regression_views','artifact_observations'):
        report.pop(key,None)
    report['requested_artifact_roles']=['sldprt','report','instruction','step','stl','preview','glb',
                                        'view_front','view_right','view_isometric','artifact_observations']
    source_hash=artifacts.sha256_file(source)
    native_copy=out/(package_id+'.sldprt')
    shutil.copy2(source,native_copy)
    if artifacts.sha256_file(native_copy)!=source_hash:raise ValueError('Native snapshot copy mismatch')
    session=SWSession(visible=True)
    app=session.app
    original=cast(app.ActiveDoc,'IModelDoc2')
    original_title=original.GetTitle() if original is not None else None
    owned=[]
    evidence={}
    try:
        model=cast(app.OpenDoc6(str(native_copy),1,3,'',0,0),'IModelDoc2')
        if model is None:raise RuntimeError('Cannot open native snapshot from disk')
        owned.append(model.GetTitle())
        if Path(model.GetPathName()).resolve()!=native_copy.resolve():
            raise RuntimeError('Unexpected active native document')
        api.rebuild(model)
        source_state=snapshot(model)
        fillet_targets=[(r['id'],r['detail']['fillet_evidence']['targets'])
            for r in (report.get('execution') or {}).get('features',[]) if (r.get('detail') or {}).get('fillet_evidence')]
        native_fillets=[{'id':fid,**fillet_checks.measure(model,targets)} for fid,targets in fillet_targets]
        old_state={'dims_mm':report['dims_mm'],'bodies':report.get('bodies') or report['validation']['surface']['bodies'],
                   'volume_m3':report.get('_volume_m3',report.get('volume_m3')),
                   'surfaces':report['validation']['surface']}
        evidence['native']=ag.compare_snapshots(old_state,source_state)
        print('本批原生文件重开:',evidence['native']['status'])
        if not evidence['native']['ok']:raise RuntimeError('Reopened native file differs from report')
        step=out/'model.step'
        if not api.export_step(model,step):raise RuntimeError('Fresh STEP export failed')
        report['step']=str(step)
        # swconst.tlb: swExportStlUnits=211, swSTLBinaryFormat=69; swMM=0.
        previous_units=app.GetUserPreferenceIntegerValue(211)
        previous_binary=app.GetUserPreferenceToggle(69)
        try:
            app.SetUserPreferenceIntegerValue(211,0)
            app.SetUserPreferenceToggle(69,True)
            if app.GetUserPreferenceIntegerValue(211)!=0 or not app.GetUserPreferenceToggle(69):
                raise RuntimeError('STL export settings not confirmed')
            stl=out/'model.stl'
            if not api.export_stl(model,stl):raise RuntimeError('Fresh STL export failed')
        finally:
            app.SetUserPreferenceIntegerValue(211,previous_units)
            app.SetUserPreferenceToggle(69,previous_binary)
            if (app.GetUserPreferenceIntegerValue(211)!=previous_units
                    or app.GetUserPreferenceToggle(69)!=previous_binary):
                raise RuntimeError('Cannot confirm restoration of prior STL settings')
        report['stl']=str(stl)
        evidence['stl']=ag.compare_stl(source_state,ag.binary_stl_stats(stl))
        print('本批STL网格:',evidence['stl']['status'])
        views={}
        for label,name,view_id in [('front','*Front',1),('right','*Right',4),('isometric','*Isometric',7)]:
            api.clear_selection(model)
            model.ShowNamedView2(name,view_id);model.ViewZoomtofit2();model.GraphicsRedraw2()
            path=out/('view_'+label+'.png')
            res=model.SaveAs4(str(path),0,1,0,0)
            ok=bool(res[0]) if isinstance(res,(tuple,list)) else bool(res)
            if not ok or not path.is_file() or not path.stat().st_size:raise RuntimeError('View export failed: '+label)
            views[label]=str(path)
        report['regression_views']=views
        spec=importlib.util.spec_from_file_location('batch_preview',ROOT/'tools/make_preview.py')
        preview=importlib.util.module_from_spec(spec);spec.loader.exec_module(preview)
        html=preview.make_preview(stl,out_dir=out/'preview')
        report['preview']=str(html)
        report['glb']=str(out/'preview/model.glb')
        data=app.GetImportFileData(str(step))
        imported=cast(app.LoadFile4(str(step),'r',data,0),'IModelDoc2')
        if imported is None:raise RuntimeError('Cannot reopen STEP')
        owned.append(imported.GetTitle())
        api.rebuild(imported)
        step_state=snapshot(imported)
        if fillet_targets:
            step_fillets=[{'id':fid,**fillet_checks.measure(imported,targets)} for fid,targets in fillet_targets]
            evidence['fillet_edge_preservation']=fillet_checks.compare_observations(native_fillets,step_fillets)
            print('逐边圆角导出一致性:',evidence['fillet_edge_preservation']['ok'],
                  '完整设计覆盖:',evidence['fillet_edge_preservation']['design_coverage_ok'])
        step_measurement=ag.compare_snapshots(source_state,step_state,
                                             volume_key='volume_max_accuracy_m3')
        evidence['step']=step_measurement
        if step_measurement.get('errors')==['volume changed']:
            certificate=brep_compare.certify(model,imported,app)
            evidence['step']=brep_compare.resolve_step_check(step_measurement,certificate)
        print('本批STEP重开:',evidence['step']['status'])
        if not evidence['step']['ok']:
            evidence['boundary_native_to_step']=boundary_deviation(model,imported)
            evidence['boundary_step_to_native']=boundary_deviation(imported,model)
            print('双向边界采样:',evidence['boundary_native_to_step'],evidence['boundary_step_to_native'])
        (out/'geometry_observations.json').write_text(json.dumps(
            {'native':source_state,'step':step_state},ensure_ascii=False,indent=2),encoding='utf-8')
        report['artifact_observations']=str(out/'geometry_observations.json')
        if artifacts.sha256_file(source)!=source_hash:raise RuntimeError('Original native file changed during export')
        report['artifact_roundtrip']={'status':'passed' if all(r['ok'] for r in evidence.values()) else 'failed',
                                      'checks':evidence,'source_part_sha256':source_hash,
                                      'scope':'disk native, STEP cylinders/body/dimensions/volume, STL mesh; drawing status unchanged'}
    except Exception as exc:
        report['artifact_roundtrip']={'status':'failed','checks':evidence,'error':str(exc),
                                      'source_part_sha256':source_hash}
        print('产物检查失败:',exc)
    finally:
        for title in reversed(owned):app.CloseDoc(title)
        if original_title:
            try:app.ActivateDoc2(original_title,False,0)
            except Exception:pass
    report['artifact_package_id']=package_id
    delivery.write_report(report,instruction=instruction)
    result=artifacts.verify_manifest(report['artifact_manifest'])
    print('批次清单:',report['artifact_manifest'])
    print(json.dumps({'integrity':result,'roundtrip':report['artifact_roundtrip']['status']},ensure_ascii=False,indent=2))
    return result['ok'] and report['artifact_roundtrip']['status']=='passed'


def main():
    parser=argparse.ArgumentParser(description='导出同批STEP/STL/预览并实机重开核验')
    parser.add_argument('reports',nargs='+',type=Path)
    args=parser.parse_args()
    results=[package(path) for path in args.reports]
    return 0 if all(results) else 1


if __name__=='__main__':raise SystemExit(main())
