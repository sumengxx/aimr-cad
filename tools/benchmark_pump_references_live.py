"""Serial read-only A/B comparison against the frozen pre-optimization selector."""
import argparse
import importlib.util
import json
from pathlib import Path
import site
import statistics
import sys
import time
import traceback
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from parts import pump_core
from assembly.mate_references import ComponentFaceIndex


class CountedComponent:
    def __init__(self,component):self.component=component;self.scans=0
    def GetModelDoc2(self):self.scans+=1;return self.component.GetModelDoc2()
    def GetCorresponding(self,face):return self.component.GetCorresponding(face)


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',required=True,type=int);ap.add_argument('--directory',required=True);args=ap.parse_args()
    root=ROOT/'output/modeling_speed/20261026';out=Path(args.directory).resolve()
    if not out.is_relative_to(root):raise ValueError('BENCHMARK_OUTPUT_BOUNDARY')
    out.mkdir(exist_ok=False)
    frozen=root/'before_build_pump_core_live.py';assert w.sha(frozen)==w.read(root/'before.json')['runner_sha256']
    module_spec=importlib.util.spec_from_file_location('frozen_reference_baseline',frozen)
    old=importlib.util.module_from_spec(module_spec);module_spec.loader.exec_module(old)
    package=ROOT/'deliverables/gear_pump_core_20261026';receipt=w.read(package/'native_state.json')
    paths={int(c['id']):Path(c['path']) for c in receipt['observed']['components']}
    originals={str(package/r['path']):r['sha256'] for r in w.read(package/'manifest.json')['files']}
    assert all(w.sha(p)==h for p,h in originals.items())
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    state=dict(stage='preflight',started_at=w.now(),source_digest=w.digest(w.sources()),runner_sha256=w.sha(__file__),baseline_runner_sha256=w.sha(frozen),passes=[])
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from bridge.sw_session import SWSession,cast
            from assembly.session import AssemblySession
            from build_pump_core_live import close_owned,snapshot
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            base=SWSession.attach_existing(args.native_pid,visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with pending.open('x',encoding='utf-8') as f:json.dump(dict(token=uuid4().hex,run=str(out),pid=args.native_pid),f)
            w.atomic(out/'state.json',state)
            raw=base.app.OpenDoc6(receipt['saved'],2,3,'',0,0)
            if raw is None:raise RuntimeError('BENCHMARK_ASSEMBLY_OPEN_FAILED')
            s=AssemblySession(base_session=base);s.model=cast(raw,'IModelDoc2');s.assembly=cast(raw,'IAssemblyDoc')
            reverse={p.resolve():n for n,p in paths.items()}
            components={reverse[Path(cast(c,'IComponent2').GetPathName()).resolve()]:cast(c,'IComponent2') for c in s.assembly.GetComponents(True) or ()}
            assert set(components)==set(pump_core.poses())
            references=[m[key] for m in pump_core.mates() for key in ('a','b')]
            expected=None
            for label in ('baseline','cached','cached','baseline'):
                state['stage']=label;w.atomic(out/'state.json',state)
                counted={n:CountedComponent(c) for n,c in components.items()};indices={n:ComponentFaceIndex(c) for n,c in counted.items()}
                started=time.perf_counter()
                selected=[old.entity(counted[r['part']],r) if label=='baseline' else indices[r['part']].entity(r) for r in references]
                seconds=time.perf_counter()-started
                if expected is None:expected=selected
                equality=[int(base.app.IsSame(a,b)) for a,b in zip(expected,selected)]
                if equality!=[1]*34:raise RuntimeError('NATIVE_REFERENCE_IDENTITY_CHANGED: '+str(equality))
                row=dict(mode=label,seconds=seconds,component_scans=sum(c.scans for c in counted.values()),lookups=len(selected),same_native_entities=equality)
                state['passes'].append(row);w.atomic(out/'state.json',state);print(label+': '+str(round(seconds,3))+'s / scans='+str(row['component_scans'])+' / same 34 native entities',flush=True)
            observed=snapshot(s,paths);w.atomic(out/'assembly_snapshot.json',observed)
            close_owned(base.app,receipt['saved'],paths.values())
            if any(w.sha(p)!=h for p,h in originals.items()):raise RuntimeError('READ_ONLY_BENCHMARK_CHANGED_FILE')
            times={label:statistics.median(p['seconds'] for p in state['passes'] if p['mode']==label) for label in ('baseline','cached')}
            state.update(stage='completed',finished_at=w.now(),median_seconds=times,speedup=times['baseline']/times['cached'],reduction_percent=(1-times['cached']/times['baseline'])*100,
                         source_files_unchanged=True,open_documents=[],scope='34 face-reference lookups only; both cached passes include first scan of all 8 components; excludes assembly loading, mate solving, geometry creation, and final verification')
            w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json')
            print('Read-only A/B completed: '+str(state['speedup'])+'x reference lookup speedup',flush=True)
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now());w.atomic(out/'state.json',state);raise
    return 0


if __name__=='__main__':raise SystemExit(main())
