"""Add four explicitly simplified split washers to a verified reference assembly."""
import argparse
import json
from pathlib import Path
import shutil
import site
import sys
import traceback
from uuid import uuid4
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from parts import pump_spring_washer as washer


def observe(model):
    from build_pump_assembly_parts_live import observe as geometry
    from core import section_checks,api_functions as api
    actual=geometry(model)
    actual['sections']=section_checks.evaluate_group(washer.sections(),lambda o,d:section_checks.trace(model,o,d))
    actual['feature_tree']=api.feature_tree(model)
    return actual


def check_stack(observed):
    rows={r['instance']:r for r in observed['components']};result=[]
    if any(r['fixed'] != (r['instance']=='2') for r in rows.values()):
        raise RuntimeError('ONLY_BODY_MAY_BE_FIXED')
    for i in range(1,5):
        z=rows[f'9_{i}']['origin_mm'][2]
        bottom=z-(rows['4']['origin_mm'][2]+5)
        top=rows[f'8_{i}']['origin_mm'][2]+20-z-washer.load_spec()['dimensions_mm']['thickness']
        if abs(bottom)>.001 or abs(top)>.001: raise RuntimeError('WASHER_CONTACT_GAP')
        result.append(dict(instance=f'9_{i}',bottom_gap_mm=bottom,top_gap_mm=top))
    return result


def preview(model,path):
    from PIL import Image
    model.ShowNamedView2('*Isometric',7);model.ViewZoomtofit2();model.GraphicsRedraw2()
    bmp=path.with_suffix('.bmp')
    if not model.SaveBMP(str(bmp),1200,900): raise RuntimeError('PREVIEW_FAILED')
    with Image.open(bmp) as im: im.convert('RGB').save(path)
    bmp.unlink()


def package(base,out,state,keys):
    from bridge.sw_session import cast
    from assembly.session import AssemblySession
    from build_pump_hardware_live import snapshot
    from build_pump_core_live import close_owned
    dest=ROOT/'deliverables'/out.parent.name
    dest.mkdir(exist_ok=False);(dest/'components').mkdir()
    paths={int(n):dest/'components'/Path(p).name for n,p in state['component_paths'].items()}
    originals={state['saved']:state['sha256'],**{p:w.sha(p) for p in state['component_paths'].values()}}
    for n,p in state['component_paths'].items(): shutil.copyfile(p,paths[int(n)])
    asm=dest/Path(state['saved']).name;shutil.copyfile(state['saved'],asm)
    w.atomic(dest/'native_state.json',dict(stage='rebinding',started_at=w.now(),native_pid=state['native_pid']))
    for n,p in state['component_paths'].items():
        if not base.app.ReplaceReferencedDocument(str(asm),p,str(paths[int(n)])):
            raise RuntimeError('PACKAGE_REBIND_FAILED: '+n)
    sha=w.sha(asm);raw=base.app.OpenDoc6(str(asm),2,3,'',0,0)
    if raw is None: raise RuntimeError('PACKAGE_OPEN_FAILED')
    s=AssemblySession(base_session=base);s.model=cast(raw,'IModelDoc2');s.assembly=cast(raw,'IAssemblyDoc')
    observed=snapshot(s,paths,keys,layout=washer);contacts=check_stack(observed)
    close_owned(base.app,asm,paths.values())
    if w.sha(asm)!=sha or any(w.sha(p)!=v for p,v in originals.items()): raise RuntimeError('PACKAGE_SOURCE_CHANGED')
    if {r['instance']:r['transform'] for r in observed['components']} != state['verified_transforms']:
        raise RuntimeError('PACKAGE_TRANSFORMS_CHANGED')
    w.atomic(dest/'native_state.json',dict(stage='completed_with_open_requirements',checked_at=w.now(),
        native_pid=state['native_pid'],saved=str(asm),sha256=sha,observed=observed,contacts=contacts,
        source_files_unchanged=True,engineering_accepted=False,mechanical_status='not_run'))
    for p in ('assembled.png','part_9.png','part_9_review.json','build_source_manifest.json'):
        shutil.copyfile(out/p,dest/p)
    shutil.copyfile(washer.SPEC,dest/'washer_requirements.json')
    w.atomic(dest/'build_evidence.json',state)
    w.atomic(dest/'layout.json',dict(poses=washer.poses(),mates=washer.mates()))
    (dest/'README.md').write_text('''# 齿轮泵18实例参考装配

打开本目录SLDASM并保留components内12件SLDPRT依赖。螺栓和弹簧垫圈各一个原生文件复用4次，18实例/37条真实配合已保存重开，交付副本全部引用已显式重绑定并再次只读核对。

本轮9号垫圈为可编辑的压平开口参考件：内径6.1、外径9.3、厚1.6毫米，带沿+X的0.8毫米宽直槽。尺寸来自3DSOURCE GB/T93-1987 M6参数行。图库要求补全个人资料，已取消，未下载或复用厂商CAD；本件由原生拉伸与切除建立。直槽、切口方向及压平状态均为显式简化；未包含自由态螺旋、标准切口角/端部细节，也未验证实际压紧变形和预紧力，因此不能称完整弹簧垫圈制造模型。

原始干涉仍为4处M6公称外径与泵体螺纹底孔的包络重叠，每对约63.9314立方毫米；没有新增重叠。全部配对与体积保留于native_state.json。四个垫圈底部与盖凸台、顶部与螺栓头下接触间距均为零。此结论不包含实体螺旋牙型或完整运动验收。

完整目标17项/23实例尚未完成。11/14/17按用户确认保留待定；15号球未装入：原图球座有角度未定的锥形过渡，现有泵盖候选未建此段，不能用直角孔口计算球心冒充真实就座。16号垫圈依赖17号接头。泵体R2/G1/4、齿根、钻尖、销深度和垫片轮廓等既有未定项保持。其余14实例原有的参考范围与限制仍适用。

仅完成本轮几何与装配核对，未运行或修改仿真。
''',encoding='utf-8')
    w.atomic(dest/'manifest.json',dict(created_at=w.now(),scope='All files except this manifest',files=w.inventory(dest)))
    archive=dest.with_suffix('.zip')
    with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED) as z:
        for p in dest.rglob('*'):
            if p.is_file(): z.write(p,p.relative_to(dest.parent))
    with zipfile.ZipFile(archive) as z:
        if z.testzip() is not None: raise RuntimeError('ZIP_INTEGRITY_FAILED')
    if any(w.sha(dest/r['path'])!=r['sha256'] for r in w.read(dest/'manifest.json')['files']):
        raise RuntimeError('PACKAGE_MANIFEST_CHANGED')
    result=dict(package=str(dest),archive=str(archive),archive_bytes=archive.stat().st_size,
                archive_sha256=w.sha(archive),native_sha256=sha,contacts=contacts)
    w.atomic(out/'package_receipt.json',result)
    return result


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',required=True,type=int)
    ap.add_argument('--directory',required=True);args=ap.parse_args()
    spec=washer.load_spec();out=Path(args.directory).resolve()
    if not out.is_relative_to(ROOT/'output/assembly_reconstruction'): raise ValueError('OUTPUT_BOUNDARY')
    out.mkdir(parents=True,exist_ok=False)
    source=ROOT/'deliverables/gear_pump_14_instances_20261026'
    if any(w.sha(source/r['path'])!=r['sha256'] for r in w.read(source/'manifest.json')['files']):
        raise ValueError('PREVIOUS_PACKAGE_CHANGED')
    old=w.read(source/'native_state.json')
    sources={int(c['part_id']):c['path'] for c in old['observed']['components']}
    frozen=out/'source';frozen.mkdir()
    inputs=['src/parts/pump_spring_washer.py','requirements/pump_spring_washer.json',
            'tools/build_pump_washers_live.py','tools/build_pump_hardware_live.py',
            'tests/test_pump_spring_washer.py']
    for p in inputs:
        dest=frozen/p;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/p,dest)
    source_manifest=dict(created_at=w.now(),sources=w.sources(),files={p:w.sha(ROOT/p) for p in inputs})
    w.atomic(out/'build_source_manifest.json',source_manifest)
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    state=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid,source_digest=w.digest(source_manifest['sources']),
               runner_sha256=w.sha(__file__),spec_sha256=w.sha(washer.SPEC),engineering_accepted=False,
               mechanical_status='not_run',accepted=False,unresolved=spec['assumptions'])
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            from bridge.sw_session import SWSession,cast
            from core import builder,api_functions as api,artifacts
            from assembly.session import AssemblySession
            from assembly.mate_references import ComponentFaceIndex
            from build_pump_hardware_live import snapshot
            from build_pump_core_live import close_owned
            require_clear(ROOT)
            if pending.exists(): raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            base=SWSession.attach_existing(args.native_pid,visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None: raise RuntimeError('IDLE_SESSION_REQUIRED')
            with pending.open('x',encoding='utf-8') as f:
                json.dump(dict(token=uuid4().hex,run=str(out),pid=args.native_pid),f)
            state.update(stage='building_washer',native_revision=base.app.RevisionNumber());w.atomic(out/'state.json',state)
            plan=washer.instruction();w.atomic(out/'part_9_instruction.json',plan)
            report=builder.build(plan,session=base,out_dir=out/'part_9',visible=True)
            if not report.get('save_ok') or not report.get('validation',{}).get('ok') or not report['validation'].get('verified'):
                raise RuntimeError('WASHER_BUILD_REJECTED')
            actual=observe(base.model);review=washer.review(actual)
            w.atomic(out/'part_9_review.json',dict(actual=actual,review=review))
            if review['geometry_status']!='passed': raise RuntimeError('WASHER_GEOMETRY_REJECTED: '+str(review))
            path=Path(report['saved']);sha=w.sha(path);preview(base.model,out/'part_9.png');base.close_current()
            raw=base.app.OpenDoc6(str(path),1,3,'',0,0);base.model=cast(raw,'IModelDoc2')
            if base.model is None: raise RuntimeError('WASHER_REOPEN_FAILED')
            reopened=observe(base.model);saved_review=washer.review(reopened);base.close_current()
            if saved_review['geometry_status']!='passed' or w.sha(path)!=sha: raise RuntimeError('WASHER_REOPEN_CHANGED')
            if not artifacts.verify_manifest(Path(report['artifact_dir'])/'artifact_manifest.json')['ok']:
                raise RuntimeError('WASHER_MANIFEST_CHANGED')
            state['part_9']=dict(native=str(path),sha256=sha,actual=actual,review=review,reopened=reopened,
                                 read_only_reopen_verified=True,report=str(Path(report['artifact_dir'])/'build_report.json'))
            sources[9]=str(path);original_hashes={p:w.sha(p) for p in sources.values()}
            folder=out/'components';folder.mkdir();paths={}
            for n,p in sources.items():
                dest=folder/f'part_{n:02d}.sldprt';shutil.copyfile(p,dest);paths[n]=dest
            s=AssemblySession(base_session=base,visible=True);s.new_assembly()
            state.update(stage='assembling',owned_assembly_title=s.model.GetTitle(),
                component_paths={str(n):str(p) for n,p in paths.items()},source_hashes=original_hashes);w.atomic(out/'state.json',state)
            import pythoncom
            from win32com.client import VARIANT
            utility=cast(s.app.GetMathUtility(),'IMathUtility');components={};keys={}
            for key,pose in washer.poses().items():
                c=cast(s.add_component(str(paths[washer.part_id(key)])),'IComponent2');s.clear_selection()
                if c.IsFixed():
                    if not c.Select4(False,None,False): raise RuntimeError('UNFIX_SELECTION_FAILED')
                    s.assembly.UnfixComponent();s.clear_selection()
                c.Transform2=cast(utility.CreateTransform(VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,
                    pose['rotation']+[v/1000 for v in pose['at']]+[1,0,0,0])),'IMathTransform')
                components[key]=c;keys[str(c.Name2)]=key
                if key=='2' and not s.fix_component(c): raise RuntimeError('BODY_FIX_FAILED')
            indices={key:ComponentFaceIndex(c) for key,c in components.items()};state['mates_applied']=[]
            for m in washer.mates():
                state.update(stage='mating',current_mate=m['id']);w.atomic(out/'state.json',state)
                s.app.ActivateDoc2(s.model.GetTitle(),False,0)
                feat=s.add_mate(m['kind'],indices[m['a']['part']].entity(m['a']),indices[m['b']['part']].entity(m['b']),
                    flip=m['flip'],distance_mm=m['distance'])
                api.set_feature_name(feat,m['id']);state['mates_applied'].append(m['id']);print('Mate '+m['id'],flush=True)
            api.rebuild(s.model);before=snapshot(s,paths,keys,layout=washer);contacts=check_stack(before)
            w.atomic(out/'before_save.json',before)
            asm=out/'齿轮泵-18实例-压平开口垫圈参考装配.sldasm'
            if not s.save(asm)[0]: raise RuntimeError('ASSEMBLY_SAVE_FAILED')
            state.update(saved=str(asm),sha256=w.sha(asm));w.atomic(out/'state.json',state)
            preview(s.model,out/'assembled.png');close_owned(s.app,asm,paths.values())
            raw=base.app.OpenDoc6(str(asm),2,3,'',0,0)
            if raw is None: raise RuntimeError('ASSEMBLY_REOPEN_FAILED')
            s.model=cast(raw,'IModelDoc2');s.assembly=cast(raw,'IAssemblyDoc')
            after=snapshot(s,paths,keys,layout=washer);check_stack(after);w.atomic(out/'after_reopen.json',after)
            close_owned(s.app,asm,paths.values())
            transforms=lambda observed:{r['instance']:r['transform'] for r in observed['components']}
            if transforms(before)!=transforms(after): raise RuntimeError('REOPEN_TRANSFORMS_CHANGED')
            if w.sha(asm)!=state['sha256'] or any(w.sha(p)!=v for p,v in original_hashes.items()): raise RuntimeError('SOURCE_FILES_CHANGED')
            state.update(stage='packaging',instances=18,bom_types=12,native_mates=37,contacts=contacts,
                interference=after['interference'],verified_transforms=transforms(after),read_only_reopen_verified=True)
            w.atomic(out/'state.json',state);state['delivery']=package(base,out,state,keys)
            if w.digest(w.sources())!=state['source_digest'] or any(w.sha(ROOT/p)!=v for p,v in source_manifest['files'].items()):
                raise RuntimeError('SOURCES_CHANGED_DURING_BUILD')
            if base.app.GetDocuments() or base.app.ActiveDoc is not None: raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
            state.update(stage='completed_with_open_requirements',finished_at=w.now(),open_documents=[])
            w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json')
            print('18 reference instances / 37 mates; package rebound and reopened; 4 nominal-thread overlaps, no other overlaps',flush=True)
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now())
        w.atomic(out/'state.json',state);print(state['error'],flush=True);return 1
    return 0


if __name__=='__main__': raise SystemExit(main())
