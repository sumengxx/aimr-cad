"""Inspect a bound checkpoint's extrusion definitions read-only; never save or solve."""
import argparse
from pathlib import Path
import site
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'src')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import native_session_guard, native_feature_state as health, native_extrusion as extrusion
from core import sketch_definition as sd, workflow_runner as w


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('plan')
    parser.add_argument('--native-pid', required=True, type=int)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    plan_path = w.inside(ROOT, ROOT/args.plan)
    plan = w.read(plan_path)
    bindings = {str(plan_path):w.sha(plan_path), **plan['input_bindings']}
    if any(w.sha(p) != h for p,h in bindings.items()):raise RuntimeError('BOUND_INPUT_CHANGED')
    out = w.inside(ROOT/'output', ROOT/args.output)
    out.mkdir(parents=True,exist_ok=False)
    state = dict(stage='preflight',started_at=w.now(),input_bindings=bindings,solver_calls=0)
    w.atomic(out/'state.json',state)
    start = time.perf_counter()
    try:
        with native_session_guard.session(args.native_pid,visible=True,inputs=list(bindings),instruction=plan) as (base,receipt):
            from bridge.sw_session import cast
            state['session_receipt'] = str(receipt)
            model = cast(base.app.OpenDoc6(plan['source_model'],1,3,'',0,0),'IModelDoc2')
            if model is None or Path(model.GetPathName()).resolve()!=Path(plan['source_model']).resolve():
                raise RuntimeError('BOUND_MODEL_OPEN_FAILED')
            state['stage'] = 'reading_definitions';w.atomic(out/'state.json',state)
            state['health'] = health.snapshot(model)
            feature_ids = plan.get('feature_ids',[f['id'] for f in state['health']['features'] if f['type'] in ('Extrusion','ICE')])
            sketch_ids = plan.get('sketch_ids',[f['id'] for f in state['health']['features'] if f['type'] in ('ProfileFeature','3DProfileFeature')])
            state['extrusions'] = [extrusion.observe(health.by_id(model,fid)) for fid in feature_ids]
            state['sketches'] = [sd.observe(health.by_id(model,sid)) for sid in sketch_ids]
            if plan.get('export_geometry',False):
                from drawing.parameter_drawing import geometry
                state['drawing_geometry']=[{k:v for k,v in row.items() if k!='edge'} for row in geometry(model)]
            if plan.get('view_outputs'):
                from PIL import Image
                options={'front':('*Front',1),'back':('*Back',2),'isometric':('*Isometric',7)}
                if not set(plan['view_outputs'])<=set(options):raise ValueError('EXPLICIT_STANDARD_VIEWS_REQUIRED')
                state['view_outputs']={}
                for name in plan['view_outputs']:
                    model.ShowNamedView2(*options[name]);model.ClearSelection2(True)
                    model.ViewZoomtofit2();model.ViewZoomout();model.GraphicsRedraw2()
                    bmp=out/(name+'.bmp');png=out/(name+'.png')
                    if not model.SaveBMP(str(bmp),1200,900):raise RuntimeError('BOUND_VIEW_EXPORT_FAILED')
                    with Image.open(bmp) as im:im.convert('RGB').save(png)
                    bmp.unlink();state['view_outputs'][name]=dict(path=str(png),sha256=w.sha(png))
            if plan.get('inspect_edges',False):
                from core import edge_blend_checks
                state['edge_inventory'],_ = edge_blend_checks.inspect(model)
                edges=list(cast(cast(model,'IPartDoc').GetBodies2(0,False)[0],'IBody2').GetEdges() or ())
                for row in state['edge_inventory']['edges']:
                    edge=cast(edges[row['index']-1],'IEdge');curve=cast(edge.GetCurve(),'ICurve')
                    if curve.IsCircle():row['circle_params_m']=list(curve.CircleParams)
                    if curve.IsLine():row['line_params_m']=list(curve.LineParams)
                    row['adjacent_surfaces']=[]
                    for raw in edge.GetTwoAdjacentFaces2() or ():
                        face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
                        info=dict(box_m=list(face.GetBox()),face_in_surface_sense=bool(face.FaceInSurfaceSense()))
                        if surface.IsPlane():info.update(kind='plane',parameters=list(surface.PlaneParams))
                        elif surface.IsCylinder():info.update(kind='cylinder',parameters=list(surface.CylinderParams))
                        elif surface.IsCone():info.update(kind='cone',parameters=list(surface.ConeParams))
                        else:info['kind']='other'
                        row['adjacent_surfaces'].append(info)
            state['all_sketches_fully_defined'] = bool(state['sketches']) and all(s['status']==3 for s in state['sketches'])
            if not state['health']['healthy'] or (plan.get('require_fully_defined',True) and not state['all_sketches_fully_defined']):
                raise RuntimeError('CHECKPOINT_HEALTH_OR_REQUIRED_SKETCH_DEFINITION_FAILED')
            docs = [cast(d,'IModelDoc2') for d in base.app.GetDocuments() or ()]
            if any(Path(d.GetPathName()).resolve()!=Path(plan['source_model']).resolve() for d in docs):
                raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
            for doc in docs:base.app.CloseDoc(doc.GetTitle())
            if any(w.sha(p)!=h for p,h in bindings.items()):raise RuntimeError('READONLY_INPUT_CHANGED')
            state.update(stage='completed',qualified=True,documents_empty=True,finished_at=w.now(),elapsed_s=time.perf_counter()-start)
            w.atomic(out/'state.json',state)
        print('CHECKPOINT_FEATURE_INSPECTION_PASSED')
    except BaseException as exc:
        state.update(stage='failed_needs_review',error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc())
        w.atomic(out/'state.json',state)
        raise


if __name__=='__main__':main()
