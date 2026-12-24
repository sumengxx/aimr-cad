"""Guarded, read-only comparison of this exercise's two saved assemblies."""
import importlib.util
import json
import math
import os
import site
import sys
import time
import traceback
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from build_slider_crank_live import observe
from probe_motion_live import processes

OUT=ROOT/'output/motion_practice/slider_crank_20261029'
PENDING=ROOT/'output/assembly_reconstruction/native_call_pending.json'
PATHS=[OUT/'geometry_checkpoint.sldasm',OUT/'native/slider_crank.sldasm']


def close_own(app):
    from bridge.sw_session import cast
    rows=[]
    for raw in app.GetDocuments() or ():
        doc=cast(raw,'IModelDoc2');rows.append((doc.GetType(),doc.GetPathName(),doc.GetTitle()))
    for typ,path,title in sorted(rows,key=lambda x:x[0]!=2):
        if path and (Path(path).resolve() in PATHS or Path(path).resolve().is_relative_to(OUT/'native')):
            if app.GetOpenDocumentByName(path) is not None:app.CloseDoc(title)


def main():
    state={'stage':'preflight','started_at':w.now()};base=None;owned=False
    frozen=w.sources();extra={str(p):w.sha(p) for p in [*PATHS,ROOT/'tools/slider_crank_motion.cs',OUT/'swmotionstudy_generated.py']}
    state['source_binding']={'sources':frozen,'extra':extra}
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            from bridge.sw_session import SWSession,cast
            require_clear(ROOT)
            if PENDING.exists():raise RuntimeError('ASSEMBLY_GUARD_ACTIVE')
            rows=processes();state['processes_before']=rows
            others=[r for r in rows if r['ProcessId']!=os.getpid()]
            if others:raise RuntimeError('OTHER_NATIVE_OR_WORKER_PRESENT: '+str(others))
            with PENDING.open('x',encoding='utf8') as f:json.dump({'worker':__file__,'phase':'readonly_version_audit','client_pid':os.getpid(),'run':str(OUT)},f)
            owned=True
            base=SWSession(visible=True);state['native_pid']=base.app.GetProcessID();state['revision']=base.app.RevisionNumber()
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            spec=importlib.util.spec_from_file_location('motion_audit_typelib',OUT/'swmotionstudy_generated.py')
            mm=importlib.util.module_from_spec(spec);spec.loader.exec_module(mm)
            state['versions']=[]
            for path in PATHS:
                model=cast(base.app.OpenDoc6(str(path),2,3,'',0,0),'IModelDoc2')
                if model is None:raise RuntimeError('READONLY_OPEN_FAILED '+str(path))
                row=observe(base.app,model);row['file_sha256']=w.sha(path)
                cs=cast(model,'IAssemblyDoc').GetComponents(True) or ()
                row['components']=[{'path':cast(c,'IComponent2').GetPathName(),'suppression':cast(c,'IComponent2').GetSuppression()} for c in cs]
                row['crank_angle_deg']=math.degrees(math.atan2(row['points_m']['B'][1],row['points_m']['B'][0]))
                manager=mm.IMotionStudyManager(cast(model.Extension,'IModelDocExtension').GetMotionStudyManager()._oleobj_)
                row['motion_studies']=[]
                for name in manager.GetMotionStudyNames() or ():
                    study=mm.IMotionStudy(manager.GetMotionStudy(name)._oleobj_)
                    row['motion_studies'].append({'name':name,'type':study.StudyType,'duration_s':study.GetDuration(),'motion_feature_count':study.GetMotionFeaturesCount()})
                state['versions'].append(row);w.atomic(OUT/'version_audit_state.json',state)
                close_own(base.app)
            a,b=state['versions']
            delta=max(abs(v-u) for name in a['points_m'] for v,u in zip(a['points_m'][name],b['points_m'][name]))*1000
            state['point_difference_mm']=delta
            state['feature_identity_equal']=[(x['id'],x['name'],x['type']) for x in a['health']['features']]==[(x['id'],x['name'],x['type']) for x in b['health']['features']]
            state['same_component_paths']=sorted(c['path'] for c in a['components'])==sorted(c['path'] for c in b['components'])
            if delta>.01 or not state['feature_identity_equal'] or not state['same_component_paths']:raise RuntimeError('CURRENT_VERSION_REQUIRES_REVIEW')
            if not b['fixed_base'] or any(b['moving_fixed'].values()):raise RuntimeError('FIXED_STATE_CHANGED')
            if abs(b['crank_angle_deg']-45)>.01:raise RuntimeError('INITIAL_PHASE_CHANGED')
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
            if w.sources()!=frozen or any(w.sha(p)!=s for p,s in extra.items()):raise RuntimeError('READONLY_OR_SOURCE_CHANGED')
            state.update(stage='readonly_version_audit_passed',finished_at=w.now(),guard_retained=False)
            PENDING.rename(OUT/('version_audit_completed_'+str(time.time_ns())+'.json'));owned=False
            w.atomic(OUT/'version_audit_state.json',state)
            print(json.dumps({'stage':state['stage'],'native_pid':state['native_pid'],'point_difference_mm':delta,'feature_identity_equal':state['feature_identity_equal'],'current_studies':b['motion_studies']},ensure_ascii=False));return 0
    except Exception as exc:
        state.update(stage='needs_review',error=str(exc),traceback=traceback.format_exc())
        if owned and base is not None:
            try:
                close_own(base.app)
                if not base.app.GetDocuments() and base.app.ActiveDoc is None:
                    PENDING.rename(OUT/('version_audit_failed_returned_closed_'+str(time.time_ns())+'.json'));owned=False
            except Exception as cleanup:state['cleanup_error']=str(cleanup)
        state['guard_retained']=owned;w.atomic(OUT/'version_audit_state.json',state);print(state['traceback']);return 1


if __name__=='__main__':raise SystemExit(main())
