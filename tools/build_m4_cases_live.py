"""Serial native validation of at most three source-bound M4 geometry candidates."""
import argparse,json,math,shutil,site,sys,traceback,zipfile
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w,case_design


def preview(model,path):
    from PIL import Image
    model.ShowNamedView2('*Isometric',7);model.ViewZoomtofit2();model.GraphicsRedraw2()
    bmp=path.with_suffix('.bmp')
    if not model.SaveBMP(str(bmp),1000,800):raise RuntimeError('PREVIEW_FAILED')
    with Image.open(bmp) as im:im.convert('RGB').save(path)
    bmp.unlink()


def shaft_measure(model,values):
    from core import api_functions as api
    dims,_=api.read_part_box_m(model);dims=[v*1000 for v in dims]
    expected=[values['shaft_d'],values['shaft_d'],values['total_h']+4]
    volume=api.volume_m3(model)*1e9;target=math.pi/4*values['shaft_d']**2*(values['total_h']+4)
    okay=api.body_count(model)==1 and max(abs(a-b) for a,b in zip(dims,expected))<.01 and abs(volume-target)<target*1e-6
    return dict(ok=okay,dims_mm=dims,expected_dims_mm=expected,volume_mm3=volume,expected_volume_mm3=target)


def build_part(base,instruction,folder,measurement):
    from core import builder,artifacts
    from bridge.sw_session import cast
    report=builder.build(instruction,session=base,out_dir=folder,visible=True)
    if not report.get('save_ok') or not report.get('validation',{}).get('ok') or not report['validation'].get('verified'):
        raise RuntimeError('CANDIDATE_BUILD_REJECTED')
    actual=measurement(base.model)
    if not actual['ok']:raise RuntimeError('INDEPENDENT_GEOMETRY_FAILED')
    path=Path(report['saved']);sha=w.sha(path);base.close_current()
    raw=base.app.OpenDoc6(str(path),1,3,'',0,0)
    if raw is None:raise RuntimeError('PART_REOPEN_FAILED')
    base.model=cast(raw,'IModelDoc2');reopened=measurement(base.model);base.close_current()
    if not reopened['ok'] or w.sha(path)!=sha:raise RuntimeError('PART_REOPEN_CHANGED')
    if not artifacts.verify_manifest(Path(report['artifact_dir'])/'artifact_manifest.json')['ok']:
        raise RuntimeError('PART_MANIFEST_CHANGED')
    return dict(native=str(path),sha256=sha,report=str(Path(report['artifact_dir'])/'build_report.json'),
                actual=actual,reopened=reopened,read_only_reopen_verified=True,engineering_accepted=False)


def assembly(base,folder,housing,shaft,values):
    from bridge.sw_session import cast
    from assembly.session import AssemblySession
    from assembly.verification import _snapshot,_cylinder,_bottom
    from build_pump_core_live import close_owned
    from core import api_functions as api
    folder.mkdir();paths={'housing':folder/'housing.sldprt','shaft':folder/'shaft.sldprt'}
    for name,row in [('housing',housing),('shaft',shaft)]:shutil.copyfile(row['native'],paths[name])
    s=AssemblySession(base_session=base,visible=True);s.new_assembly()
    h=cast(s.add_component(str(paths['housing'])),'IComponent2');c=cast(s.add_component(str(paths['shaft']),[0,0,3]),'IComponent2')
    if not s.fix_component(h):raise RuntimeError('FIX_HOUSING_FAILED')
    s.clear_selection()
    if c.IsFixed():
        if not c.Select4(False,None,False):raise RuntimeError('FLOAT_SHAFT_SELECTION_FAILED')
        s.assembly.UnfixComponent();s.clear_selection()
    entity=lambda component,face:cast(component.GetCorresponding(face),'IEntity')
    s.add_mate('concentric',entity(h,_cylinder(h,values['bore_d']/2)),entity(c,_cylinder(c,values['shaft_d']/2)))
    s.add_mate('coincident',entity(h,_bottom(h)),entity(c,_bottom(c)))
    api.rebuild(s.model)
    def observe():
        observed=_snapshot(s,values,values['shaft_d']/2)
        refs={Path(cast(raw,'IComponent2').GetPathName()).resolve() for raw in s.assembly.GetComponents(True) or ()}
        if refs!=set(paths.values()):raise RuntimeError('ASSEMBLY_DEPENDENCY_PATH_MISMATCH')
        if not observed['fixed_housing'] or observed['shaft_constraint_status'] not in (2,3):raise RuntimeError('INVALID_NATIVE_CONSTRAINT_STATUS')
        if not observed['alignment']['ok'] or not observed['clearance']['ok'] or observed['interference']['count']!=0:
            raise RuntimeError('ASSEMBLY_GEOMETRY_FAILED')
        return observed
    before=observe();path=folder/'fixture.sldasm'
    if not s.save(path)[0]:raise RuntimeError('ASSEMBLY_SAVE_FAILED')
    sha=w.sha(path);preview(s.model,folder/'assembly.png');close_owned(s.app,path,paths.values())
    raw=base.app.OpenDoc6(str(path),2,3,'',0,0)
    if raw is None:raise RuntimeError('ASSEMBLY_REOPEN_FAILED')
    s.model=cast(raw,'IModelDoc2');s.assembly=cast(raw,'IAssemblyDoc');after=observe();close_owned(s.app,path,paths.values())
    if before['transforms']!=after['transforms'] or w.sha(path)!=sha:raise RuntimeError('SAVED_ASSEMBLY_CHANGED')
    if w.sha(paths['housing'])!=housing['sha256'] or w.sha(paths['shaft'])!=shaft['sha256']:raise RuntimeError('COMPONENT_COPY_CHANGED')
    return dict(saved=str(path),sha256=sha,before=before,reopened=after,read_only_reopen_verified=True,
                scope='Two components / two native mates, 24 local clearance samples, zero static interference; no load or full-motion acceptance.')


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--plan',required=True);ap.add_argument('--directory',required=True)
    ap.add_argument('--delivery',required=True);ap.add_argument('--native-pid',type=int,required=True);args=ap.parse_args()
    plan=w.read(args.plan)
    if plan!=case_design.generate(plan['request']):raise ValueError('DESIGN_PLAN_SOURCE_OR_CONTENT_CHANGED')
    if plan['status']!='geometry_candidates_ready' or not 1<=len(plan['candidates'])<=3:raise ValueError('FIRST_BATCH_REQUIRES_ONE_TO_THREE_CANDIDATES')
    out=Path(args.directory).resolve();delivery=Path(args.delivery).resolve()
    if not out.is_relative_to(ROOT/'output/m4_case_design') or not delivery.is_relative_to(ROOT/'deliverables'):
        raise ValueError('OUTPUT_BOUNDARY')
    if out.exists() or delivery.exists() or delivery.with_suffix('.zip').exists():raise ValueError('FRESH_DIRECTORIES_REQUIRED')
    out.mkdir(parents=True);delivery.mkdir(parents=True)
    inputs=['src/core/case_design.py','tools/build_m4_cases_live.py','run_case_design.py','tests/test_case_design.py',
            'requirements/cases/stepped_flange_v1.json','examples/m4_flange_request.json']
    frozen=out/'source'
    for p in inputs:
        dest=frozen/p;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/p,dest)
    binding=dict(created_at=w.now(),sources=w.sources(),files={p:w.sha(ROOT/p) for p in inputs},
                 plan_path=str(Path(args.plan).resolve()),plan_sha256=w.sha(args.plan))
    w.atomic(out/'source_manifest.json',binding);w.atomic(delivery/'design_plan.json',plan)
    state=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid,source_digest=w.digest(binding['sources']),
        plan_sha256=binding['plan_sha256'],candidates=[],engineering_accepted=False,mechanical_status='not_run')
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            from bridge.sw_session import SWSession
            from core.complex_checks import measure
            from parts.stepped_flange_fixture import shaft_instruction
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            base=SWSession.attach_existing(args.native_pid,visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with pending.open('x',encoding='utf-8') as f:json.dump(dict(token=uuid4().hex,run=str(out),pid=args.native_pid),f)
            state['native_revision']=base.app.RevisionNumber();w.atomic(out/'state.json',state)
            for candidate in plan['candidates']:
                cid=candidate['id'];trace=candidate['trace'];v=trace['values']
                state.update(stage='building_candidate',current_candidate=cid);w.atomic(out/'state.json',state)
                housing=build_part(base,trace['instruction'],out/cid/'housing',lambda m:measure(m,trace))
                shaft_plan=shaft_instruction(v);shaft_plan['name']='M4-配套参考轴-'+cid
                shaft_plan['review_reasons']=['受控几何间隙参考轴，不是轴承选型、承载能力或公差配合验收。']
                shaft=build_part(base,shaft_plan,out/cid/'shaft',lambda m:shaft_measure(m,v))
                state.update(stage='assembling_candidate');w.atomic(out/'state.json',state)
                observed=assembly(base,delivery/cid,housing,shaft,v)
                volume=next(c['actual'] for c in housing['actual']['checks'] if c['label']=='解析净体积含两处R2去料')
                row=dict(id=cid,housing=housing,shaft=shaft,assembly=observed,geometry_status='passed',
                    nominal_volume_mm3=candidate['estimated_volume_mm3'],native_volume_mm3=volume,
                    outer_hole_material_margin_mm=candidate['outer_hole_material_margin_mm'],
                    requirements_status='needs_review',mechanical_status='not_run',engineering_accepted=False)
                state['candidates'].append(row);w.atomic(out/'state.json',state);w.atomic(delivery/cid/'geometry_evidence.json',row)
                print(cid+': geometry, two real mates, 0.1mm local radial clearance and read-only reopen passed',flush=True)
            if case_design.generate(plan['request'])!=plan:raise RuntimeError('CASE_EVIDENCE_CHANGED_DURING_BUILD')
            if w.sources()!=binding['sources'] or any(w.sha(ROOT/p)!=v for p,v in binding['files'].items()):raise RuntimeError('SOURCES_CHANGED_DURING_BUILD')
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
            state.update(stage='completed_geometry_benchmark',finished_at=w.now(),open_documents=[],delivery=str(delivery))
            w.atomic(out/'state.json',state);w.atomic(delivery/'native_validation.json',state)
            shutil.copyfile(case_design.CATALOG,delivery/'case_catalog.json');shutil.copyfile(out/'source_manifest.json',delivery/'source_manifest.json')
            lines=['# M4受控案例设计首批','',
                '来源为已有完整几何验证的P6法兰测试案例，不是客户工程案例。按接口自动选择p6_large，迁移并生成3种外径候选；未指定几何参数显式继承该案例。材料、载荷、支承/接触和工程阈值未提供，未运行仿真，所有候选engineering_accepted=false。',
                '', '| 候选 | 外径mm | 原生净体积mm³ | 安装孔外缘材料余量mm | 几何 |', '|---|---:|---:|---:|---|']
            for row,c in zip(state['candidates'],plan['candidates']):
                lines.append(f"| {row['id']} | {c['trace']['values']['outer_d']:g} | {row['native_volume_mm3']:.6f} | {row['outer_hole_material_margin_mm']:g} | 通过 |")
            lines.extend(['','体积较小与安装孔外缘材料余量较大构成几何取舍，不能据此判断刚度、应力、安全系数或选择工程最优方案。',
                '','各候选目录含fixture.sldasm、housing.sldprt、shaft.sldprt及装配预览。保留两件依赖；三个装配各有2条真实配合、当前位置干涉0，24点局部径向间隙0.1mm，保留绕轴转动自由度。已验证当前交付目录原路径只读重开，未验证任意迁移、全运动、交换文件或新工程图。',
                '','M3几何参考装配及待定项另行冻结，M3力学交由用户指定的另一个AI；本包不把M3或M4整体标为已验收。'])
            (delivery/'README.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
            w.atomic(delivery/'manifest.json',dict(created_at=w.now(),files=w.inventory(delivery),scope='All files except this manifest'))
            archive=delivery.with_suffix('.zip')
            with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED) as z:
                for p in delivery.rglob('*'):
                    if p.is_file():z.write(p,p.relative_to(delivery.parent))
            with zipfile.ZipFile(archive) as z:
                if z.testzip() is not None:raise RuntimeError('ZIP_CORRUPT')
            if any(w.sha(delivery/r['path'])!=r['sha256'] for r in w.read(delivery/'manifest.json')['files']):raise RuntimeError('DELIVERY_CHANGED')
            state.update(archive=str(archive),archive_sha256=w.sha(archive),archive_bytes=archive.stat().st_size)
            w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json')
            w.atomic(out/'end_session_receipt.json',dict(checked_at=w.now(),native_pid=args.native_pid,open_documents=[],
                assembly_pending=False,m3_guard='clear',mechanical_status='not_run',source_digest=state['source_digest']))
            print('M4 first geometry benchmark completed; all three native assemblies packaged.',flush=True)
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now())
        w.atomic(out/'state.json',state);print(state['error'],flush=True);return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
