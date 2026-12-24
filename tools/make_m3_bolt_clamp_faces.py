"""Split external coupon faces for finite-area clamps without removing material."""
import math,shutil,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from bridge.sw_session import SWSession,cast
from core import api_functions as api,workflow_runner as w

def features(model):
    rows=[];f=cast(model.FirstFeature(),'IFeature')
    while f is not None:
        rows.append((f.Name,f.GetTypeName2(),f));f=cast(f.GetNextFeature(),'IFeature')
    return rows

def geometry(model):
    bodies=list(cast(model,'IPartDoc').GetBodies2(0,False) or ());rows=[]
    for raw in bodies:
      for rawface in cast(raw,'IBody2').GetFaces():
        f=cast(rawface,'IFace2');surface=cast(f.GetSurface(),'ISurface');circles=[]
        for rawedge in f.GetEdges():
            curve=cast(cast(rawedge,'IEdge').GetCurve(),'ICurve')
            if curve.IsCircle():circles.append(list(curve.CircleParams))
        rows.append({'face':f,'plane':surface.IsPlane(),'normal':list(f.Normal),'area_m2':f.GetArea(),'box_m':list(f.GetBox()),'circles':circles})
    return {'bodies':len(bodies),'volume_m3':api.volume_m3(model),'bounds_m':list(api.read_part_box_m(model)[1]),'faces':rows}

def serial(g):return {**g,'faces':[{k:v for k,v in r.items() if k!='face'} for r in g['faces']]}

def main():
    radius=.0075;base=ROOT/'output/m3_bolt_probe/bb5e4bc31899';out=ROOT/'output/m3_bolt_probe/clamp_geometry'/uuid4().hex[:12];out.mkdir(parents=True);shutil.copy2(__file__,out/'tool_source.py')
    plan={'kind':'surface_partition_only','clamp_radius_m':radius,'head_radius_m':.005,'hole_radius_m':.003,'solid_dimensions_m':[.02,.02,.005],'scope':'benchmark','accepted':False,'base':{n:{'path':str(base/(n+'.sldprt')),'sha256':w.sha(base/(n+'.sldprt'))} for n in ('lower','upper')}};w.atomic(out/'plan.json',plan)
    data={'started_at':w.now(),'plan_sha256':w.sha(out/'plan.json'),'tool_sha256':w.sha(__file__),'accepted':False,'parts':[],'stage':'created'};s=None
    print('CLAMP_GEOMETRY',out,flush=True)
    with w.lock(ROOT/'output/.p6_cad.lock'):
      try:
        s=SWSession(visible=True)
        if s.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        for name,sign in [('lower',-1),('upper',1)]:
            native=out/(name+'.sldprt');shutil.copy2(base/(name+'.sldprt'),native);m=cast(s.app.OpenDoc6(str(native),1,1,'',0,0),'IModelDoc2');s.model=m
            if m is None:raise RuntimeError('OPEN_FAILED')
            before=geometry(m);targets=[r for r in before['faces'] if r['plane'] and abs(r['normal'][2]-sign)<1e-9]
            if before['bodies']!=1 or len(targets)!=1:raise RuntimeError('BASE_FACE_SET')
            target=targets[0]['face'];old_features={x[0] for x in features(m)};m.ClearSelection2(True)
            if not cast(target,'IEntity').Select4(False,None):raise RuntimeError('SKETCH_FACE_SELECTION')
            sm=cast(m.SketchManager,'ISketchManager');sm.InsertSketch(True)
            if m.GetActiveSketch2() is None:raise RuntimeError('NO_ACTIVE_SKETCH')
            if sm.CreateCircleByRadius(0.,0.,0.,radius) is None:raise RuntimeError('CIRCLE_CREATION')
            sm.InsertSketch(True);m.ClearSelection2(True);new_sketches=[r for r in features(m) if r[0] not in old_features and r[1] in ('ProfileFeature','3DProfileFeature')]
            if len(new_sketches)!=1:raise RuntimeError('NEW_SKETCH_AMBIGUOUS')
            sketch=new_sketches[0][2];sketch.Name='M3_CLAMP_SPLIT_SKETCH'
            if not sketch.Select2(False,4):raise RuntimeError('SPLIT_SKETCH_MARK')
            sd=cast(cast(m.SelectionManager,'ISelectionMgr').CreateSelectData(),'ISelectData');sd.Mark=1
            if not cast(target,'IEntity').Select4(True,sd):raise RuntimeError('SPLIT_FACE_MARK')
            m.InsertSplitLineProject(False,False);m.ClearSelection2(True);m.ForceRebuild3(False);after=geometry(m)
            split=[r for r in after['faces'] if r['plane'] and abs(r['normal'][2]-sign)<1e-9]
            if after['bodies']!=1 or len(after['faces'])!=len(before['faces'])+1 or len(split)!=2:raise RuntimeError('SPLIT_TOPOLOGY')
            if abs(after['volume_m3']-before['volume_m3'])>1e-14 or max(abs(a-b) for a,b in zip(after['bounds_m'],before['bounds_m']))>1e-12:raise RuntimeError('SPLIT_CHANGED_SOLID')
            expected=sorted([.02**2-math.pi*radius**2,math.pi*(radius**2-.003**2)])
            if max(abs(a-b) for a,b in zip(sorted(r['area_m2'] for r in split),expected))>1e-12:raise RuntimeError('CLAMP_AREA_MISMATCH')
            if any(not any(abs(c[6]-radius)<1e-10 and math.hypot(c[0],c[1])<1e-10 for c in r['circles']) for r in split):raise RuntimeError('SPLIT_CIRCLE_MISMATCH')
            if not s.save_as(native):raise RuntimeError('SAVE_FAILED')
            data['parts'].append({'name':name,'before':serial(before),'after':serial(after),'native_sha256':w.sha(native),'features':[(n,t) for n,t,_ in features(m)]});s.close_current();w.atomic(out/'geometry.json',data)
        data['source_parts_unchanged']=all(w.sha(Path(r['path']))==r['sha256'] for r in plan['base'].values())
        if not data['source_parts_unchanged']:raise RuntimeError('SOURCE_PART_CHANGED')
        data['stage']='completed'
      except Exception as exc:data.update(stage='failed',error=str(exc),traceback=traceback.format_exc());print(data['traceback'],flush=True)
      finally:
        if s:s.close_current()
        data['finished_at']=w.now();w.atomic(out/'geometry.json',data)
    print(data['stage'],out,flush=True);return data['stage']!='completed'
if __name__=='__main__':raise SystemExit(main())
