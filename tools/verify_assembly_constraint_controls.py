"""Controlled C3 public-entry and under/full/over-constraint native checks."""
import argparse
from pathlib import Path
import shutil
import site
import sys
import time
import traceback

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import native_session_guard,workflow_runner as w


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',type=int,required=True);ap.add_argument('--output',required=True)
    args=ap.parse_args();out=w.inside(ROOT/'output',ROOT/args.output);out.mkdir(parents=True,exist_ok=False)
    timer=time.perf_counter();state=dict(stage='preflight',started_at=w.now(),scope='controlled_three_plane_mate_coupon',
        native_pid=args.native_pid,solver_calls=0,engineering_accepted=False,cases=[])
    w.atomic(out/'state.json',state)
    source=ROOT/'output/m4_case_design/downstream_repair_20261030/attempt_1'
    inputs=[source/'baseline.sldprt',source/'working.sldprt'];parts=out/'parts';parts.mkdir()
    bindings={str(p):w.sha(p) for p in inputs}
    copies=[parts/'base.sldprt',parts/'child.sldprt']
    for original,destination in zip(inputs,copies):shutil.copyfile(original,destination)
    try:
        from assembly.builder import build_assembly
        from assembly.session import AssemblySession
        from assembly import geom
        from bridge.sw_session import cast

        def snapshot(base,model):
            asm=cast(model,'IAssemblyDoc');components=asm.GetComponents(False) or ()
            rows=[]
            for raw in components:
                component=cast(raw,'IComponent2');data=list(cast(component.Transform2,'IMathTransform').ArrayData)
                rows.append(dict(path=str(Path(component.GetPathName()).resolve()),fixed=bool(component.IsFixed()),
                                 constrained_status=int(component.GetConstrainedStatus()),transform=data))
            mates=[];feature=cast(model.FirstFeature(),'IFeature')
            while feature is not None:
                if feature.GetTypeName2()=='MateGroup':
                    mate=cast(feature.GetFirstSubFeature(),'IFeature')
                    while mate is not None:
                        error=mate.GetErrorCode2()
                        mates.append(dict(name=str(mate.Name),type=str(mate.GetTypeName2()),error=list(error)))
                        mate=cast(mate.GetNextSubFeature(),'IFeature')
                feature=cast(feature.GetNextFeature(),'IFeature')
            return dict(components=rows,mates=mates)

        def close_owned(base):
            base.close_current()
            for document in list(base.app.GetDocuments() or ()):
                document=cast(document,'IModelDoc2');path=Path(document.GetPathName()).resolve()
                if not path.is_relative_to(out):raise RuntimeError('UNEXPECTED_DOCUMENT_DURING_CONSTRAINT_TEST')
                base.app.CloseDoc(document.GetTitle())

        mate_pairs=[('top','bottom'),('left','left'),('front','front')]
        saved_full=None
        for label,count,expected_status in [('under',2,2),('full',3,3)]:
            instruction=dict(version='1.0',unit='mm',name='coupon_'+label,
                components=[dict(part=str(copies[0]),at=[0,0,0],fixed=True,role='ground'),
                            dict(part=str(copies[1]),at=[0,0,12],fixed=False,role='moving')],
                mates=[dict(type='coincident',a=dict(component=0,face=a),b=dict(component=1,face=b))
                       for a,b in mate_pairs[:count]])
            state['stage']='building_'+label;w.atomic(out/'state.json',state)
            report=build_assembly(instruction,out/label,native_pid=args.native_pid)
            if not report['ok']:raise RuntimeError('PUBLIC_ASSEMBLY_BUILD_REJECTED: '+label)
            path=Path(report['saved']);before=w.sha(path)
            with native_session_guard.session(args.native_pid,inputs=[path,*copies]) as (base,receipt):
                model=base.model=cast(base.app.OpenDoc6(str(path),2,3,'',0,0),'IModelDoc2')
                if model is None:raise RuntimeError('CONSTRAINT_READONLY_OPEN_FAILED')
                observed=snapshot(base,model)
                moving=[r for r in observed['components'] if Path(r['path'])==copies[1]]
                fixed=[r for r in observed['components'] if Path(r['path'])==copies[0]]
                passed=(len(moving)==len(fixed)==1 and fixed[0]['fixed'] and not moving[0]['fixed']
                        and moving[0]['constrained_status']==expected_status
                        and len(observed['mates'])==count and all(row['error'][0]==0 for row in observed['mates'])
                        and max(abs(v) for v in fixed[0]['transform'][9:12])<1e-8
                        and max(abs(a-b) for a,b in zip(moving[0]['transform'][9:12],[0,0,.012]))<1e-8)
                close_owned(base)
            passed=passed and w.sha(path)==before
            state['cases'].append(dict(label=label,expected_native_status=expected_status,passed=passed,
                saved=str(path),sha256=before,report=report,observation=observed,read_receipt=str(receipt)))
            w.atomic(out/'state.json',state)
            if not passed:raise RuntimeError('NATIVE_CONSTRAINT_CONTROL_FAILED: '+label)
            if label=='full':saved_full=path

        negative=out/'overdefined_diagnostic.sldasm';shutil.copyfile(saved_full,negative)
        positive_sha=w.sha(saved_full)
        state['stage']='overconstraint_negative';w.atomic(out/'state.json',state)
        with native_session_guard.session(args.native_pid,inputs=[saved_full,*copies]) as (base,receipt):
            model=base.model=cast(base.app.OpenDoc6(str(negative),2,1,'',0,0),'IModelDoc2')
            if model is None:raise RuntimeError('OVERCONSTRAINT_COPY_OPEN_FAILED')
            session=AssemblySession(base_session=base);session.model=model;session.assembly=cast(model,'IAssemblyDoc')
            components={str(Path(cast(c,'IComponent2').GetPathName()).resolve()):cast(c,'IComponent2')
                        for c in session.assembly.GetComponents(False) or ()}
            first=geom.find_planar_face(geom.body_face_boxes(components[str(copies[0])]),'top')
            second=geom.find_planar_face(geom.body_face_boxes(components[str(copies[1])]),'bottom')
            if first is None or second is None:raise RuntimeError('NEGATIVE_REFERENCE_FACE_NOT_FOUND')
            session.clear_selection()
            if not cast(first,'IEntity').Select4(False,None) or not cast(second,'IEntity').Select4(True,None):
                raise RuntimeError('NEGATIVE_REFERENCE_SELECTION_FAILED')
            # Existing coincident planes require 0mm; request an incompatible 1mm.
            result=session.assembly.AddMate4(5,2,False,.001,.001,.001,0.,0.,0.,0.,0.,False,False,0)
            if not isinstance(result,(tuple,list)) or len(result)!=2 or type(result[1]) is not int:
                raise RuntimeError('OVERCONSTRAINT_RESULT_NOT_CLASSIFIED')
            feature,status=result;observed=snapshot(base,model)
            rejected=(status!=1 or any(row['error'][0]!=0 for row in observed['mates'])
                      or any(row['constrained_status'] in (4,5,6) for row in observed['components']))
            state['overconstraint']=dict(passed=rejected,requested_distance_mm=1,existing_coincident_distance_mm=0,
                native_add_mate_status=status,returned_feature=feature is not None,observation=observed,
                receipt=str(receipt),diagnostic_only=True)
            # Only completed, classified native calls reach this cleanup.
            close_owned(base)
        if w.sha(saved_full)!=positive_sha or any(w.sha(p)!=sha for p,sha in bindings.items()):
            raise RuntimeError('ACCEPTED_SOURCE_CHANGED_DURING_NEGATIVE_CONTROL')
        state.update(stage='completed' if rejected else 'negative_control_failed',ended_at=w.now(),
                     elapsed_seconds=time.perf_counter()-timer,source_bindings=bindings)
        w.atomic(out/'state.json',state)
        print(f"{state['stage']}; under/full controls={len(state['cases'])}; overconstraint rejected={rejected}; solver calls=0")
        return 0 if rejected else 2
    except BaseException as exc:
        state.update(stage='failed_needs_review',error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc())
        w.atomic(out/'state.json',state);raise


if __name__=='__main__':raise SystemExit(main())
