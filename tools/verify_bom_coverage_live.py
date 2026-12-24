"""One guarded 3-instance/2-part fixture for native BOM and balloon coverage."""
import argparse,copy,json,shutil,site,sys,time,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w
from verify_datum_cuts_live import frozen_sources


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',required=True,type=int);ap.add_argument('--output',required=True);ap.add_argument('--reuse');args=ap.parse_args()
    out=w.inside(ROOT/'output',ROOT/args.output);out.mkdir(parents=True,exist_ok=False)
    source=ROOT/'output/m4_case_design/20261028_static_locator/native_1/state.json';old=w.read(source)
    parts=[('housing',old['candidates'][0]['housing']),('shaft',old['common_shaft'])]
    bindings={str(source):w.sha(source)}
    for name,row in parts:
        if w.sha(row['native'])!=row['sha256']:raise RuntimeError('SOURCE_PART_HASH_CHANGED')
        bindings[row['native']]=row['sha256']
    from drawing.template import template_for
    from drawing.bomtable import find_bom_template
    drawing_template=template_for('A3')[0];bom_template=Path(find_bom_template())
    bindings[str(drawing_template)]=w.sha(drawing_template);bindings[str(bom_template)]=w.sha(bom_template)
    reused=None
    if args.reuse:
        reuse=w.inside(ROOT/'output',ROOT/args.reuse);reused=w.read(reuse/'state.json')
        if reused['stage']!='completed':raise RuntimeError('COMPLETED_FIXTURE_REQUIRED')
        for path,sha in reused['saved_hashes'].items():
            if w.sha(path)!=sha:raise RuntimeError('SAVED_FIXTURE_HASH_CHANGED')
            bindings[path]=sha
        bindings[str(reuse/'state.json')]=w.sha(reuse/'state.json');bindings[str(reuse/'contract.json')]=w.sha(reuse/'contract.json')
    frozen=frozen_sources();timer=time.perf_counter()
    state=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid,input_bindings=bindings,
               engineering_accepted=False,manufacturing_accepted=False,scope='Controlled BOM fixture; not a physical functional assembly',solver_calls=0)
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json';w.atomic(out/'state.json',state)
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
            from bridge.sw_session import SWSession,cast
            from assembly.session import AssemblySession
            from drawing.session import DrawingSession
            from drawing import bomtable,assembly_coverage as coverage
            from core import api_functions as api
            from run_reconstruct import preview
            base=SWSession.attach_existing(args.native_pid,visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            w.atomic(out/'source_manifest.json',dict(sources=frozen,input_bindings=bindings))
            for relative in frozen:
                dest=out/'source'/relative;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/relative,dest)
            with pending.open('x',encoding='utf-8') as f:json.dump(dict(token=uuid4().hex,pid=args.native_pid,run=str(out),operation='native_bom_balloon_fixture'),f)
            if reused is not None:
                from types import SimpleNamespace
                contract=w.read(reuse/'contract.json');assembly=Path(contract['assembly'])
                paths={Path(p).stem:Path(p) for p in reused['saved_hashes'] if Path(p).suffix.lower()=='.sldprt'}
                drawing=next(Path(p) for p in reused['saved_hashes'] if Path(p).suffix.lower()=='.slddrw')
                a=SimpleNamespace(model=cast(base.app.OpenDoc6(str(assembly),2,3,'',0,0),'IModelDoc2'))
                ds=DrawingSession(base_session=base);ds.model=cast(base.app.OpenDoc6(str(drawing),3,3,'',0,0),'IModelDoc2');ds.drawing=cast(ds.model,'IDrawingDoc')
                ds.activate_drawing();state.update(execution_mode='readonly_saved_fixture',insertion_source=str(reuse/'state.json'),insertion=reused['insertion'],new_components=0,new_bom_tables=0)
            else:
                paths={}
                for name,row in parts:
                    paths[name]=out/(name+'.sldprt');shutil.copy2(row['native'],paths[name])
                a=AssemblySession(base_session=base);a.new_assembly();components=[]
                for label,kind,position in [('housing','housing',[0,0,0]),('shaft_a','shaft',[-65,0,0]),('shaft_b','shaft',[65,0,0])]:
                    component=a.add_component(str(paths[kind]),position);component.Name2=label
                    if not a.fix_component(component):raise RuntimeError('FIXTURE_COMPONENT_NOT_FIXED')
                    components.append(dict(instance=str(component.Name2),model=str(paths[kind]),configuration=str(component.ReferencedConfiguration)))
                api.rebuild(a.model);assembly=out/'bom_fixture.sldasm'
                if not a.save(assembly)[0]:raise RuntimeError('ASSEMBLY_SAVE_FAILED')
                config=str(cast(cast(a.model.ConfigurationManager,'IConfigurationManager').ActiveConfiguration,'IConfiguration').Name)
                contract=dict(version=1,mode='parts_only',assembly=str(assembly),configuration=config,components=components,
                    pending_items=['零件材料、公差及完整制造标注未验收','本固定位置试件无实际配合或承载用途'])
                ds=DrawingSession(base_session=base);ds.new_drawing(drawing_template);ds.open_part(str(assembly));ds.activate_drawing()
                if not ds.create_1st_angle_views(str(assembly)):raise RuntimeError('FIXTURE_VIEWS_FAILED')
                state.update(stage='creating_bom');w.atomic(out/'state.json',state)
                state['insertion']=bomtable.insert_bom(ds,'A3',balloons=True)
                api.rebuild(ds.model);drawing=out/'bom_fixture.slddrw'
            w.atomic(out/'contract.json',contract)
            observed=coverage.observe(ds,a.model);state['baseline']=observed;state['baseline_check']=coverage.evaluate(contract,observed)
            if reused is None and not ds.save(drawing)[0]:raise RuntimeError('DRAWING_SAVE_FAILED')
            preview(ds.model,out/'drawing.png')
            ds.model.ViewZoomtofit2();ds.model.GraphicsRedraw2()
            bmp=out/'drawing_full.bmp'
            if not ds.model.SaveBMP(str(bmp),1800,1300):raise RuntimeError('DRAWING_PREVIEW_FAILED')
            from PIL import Image
            with Image.open(bmp) as im:im.convert('RGB').save(out/'drawing_full.png')
            bmp.unlink()
            saved_hashes={str(p):w.sha(p) for p in [assembly,drawing,*paths.values()]}
            state['offline_negative_controls']=[]
            if observed['balloons']:
                bad=copy.deepcopy(observed);bad['balloons'][0]['item']='999'
                state['offline_negative_controls'].append(dict(kind='wrong_balloon_number',result=coverage.evaluate(contract,bad)))
            if observed['tables'] and observed['tables'][0]['rows']:
                bad=copy.deepcopy(observed);bad['tables'][0]['rows'][0]['quantity']=99
                state['offline_negative_controls'].append(dict(kind='wrong_quantity',result=coverage.evaluate(contract,bad)))
            # Native fault on the in-memory drawing; the accepted file is never overwritten.
            for view in ds.views():
                notes=[cast(n,'INote') for n in view.GetNotes() or ()]
                notes=[n for n in notes if n.IsBomBalloon()]
                if notes:
                    note=notes[0];note.SetBomBalloonText(1,'999',note.GetBomBalloonTextStyle(False),note.GetBomBalloonText(False))
                    api.rebuild(ds.model)
                    bad=coverage.observe(ds,a.model);state['native_wrong_balloon']=dict(observation=bad,result=coverage.evaluate(contract,bad))
                    break
            def close_owned():
                docs=[cast(d,'IModelDoc2') for d in base.app.GetDocuments() or ()]
                allowed={p.resolve() for p in [assembly,drawing,*paths.values()]}
                if any(Path(d.GetPathName()).resolve() not in allowed for d in docs):raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
                titles=[d.GetTitle() for d in docs]
                for title in titles:base.app.CloseDoc(title)
                if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
            close_owned()
            if any(w.sha(p)!=sha for p,sha in saved_hashes.items()):raise RuntimeError('UNSAVED_NEGATIVE_CHANGED_DISK')
            assembly_model=cast(base.app.OpenDoc6(str(assembly),2,3,'',0,0),'IModelDoc2')
            ds=DrawingSession(base_session=base);ds.model=cast(base.app.OpenDoc6(str(drawing),3,3,'',0,0),'IModelDoc2');ds.drawing=cast(ds.model,'IDrawingDoc')
            base.app.ActivateDoc2(ds.model.GetTitle(),False,0)
            state['reopened']=coverage.observe(ds,assembly_model);state['reopened_check']=coverage.evaluate(contract,state['reopened'])
            close_owned()
            if frozen_sources()!=frozen or any(w.sha(p)!=sha for p,sha in bindings.items()):raise RuntimeError('SOURCE_OR_INPUT_CHANGED')
            if any(w.sha(p)!=sha for p,sha in saved_hashes.items()):raise RuntimeError('READONLY_REOPEN_CHANGED_DISK')
            qualified=(state['baseline_check']['ok'] and state['reopened_check']['ok']
                and 'UNKNOWN_BALLOON_ITEM' in state.get('native_wrong_balloon',{}).get('result',{}).get('issues',[])
                and all(not n['result']['ok'] for n in state['offline_negative_controls']))
            state.update(stage='completed',qualified=qualified,finished_at=w.now(),elapsed_s=time.perf_counter()-timer,
                         saved_hashes=saved_hashes,open_documents=[],source_originals_unchanged=True)
            w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json')
            print('BOM fixture qualified='+str(qualified));return 0 if qualified else 2
    except BaseException as exc:
        state.update(stage='failed_needs_review',error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc(),finished_at=w.now())
        w.atomic(out/'state.json',state);raise


if __name__=='__main__':raise SystemExit(main())
