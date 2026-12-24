"""Native verification of the exact export boundary used by the pilot pipeline."""
import argparse,json,shutil,site,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'src')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import native_session_guard,workflow_runner as w


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',required=True,type=int);ap.add_argument('--output',required=True);a=ap.parse_args()
    source=ROOT/'output/manufacturing_annotations/20261105/native_1/state.json';prior=w.read(source)
    if prior['stage']!='completed' or not prior['qualified']:raise RuntimeError('QUALIFIED_SOURCE_REQUIRED')
    bindings={str(source):w.sha(source),**prior['saved_hashes']}
    if any(w.sha(p)!=h for p,h in bindings.items()):raise RuntimeError('SOURCE_CHANGED')
    out=w.inside(ROOT/'output',ROOT/a.output);out.mkdir(parents=True,exist_ok=False)
    model=out/'drawing_model.sldprt';drawing=out/'engineering.slddrw'
    src_model=next(Path(p) for p in prior['saved_hashes'] if p.lower().endswith('.sldprt'))
    src_drawing=next(Path(p) for p in prior['saved_hashes'] if p.lower().endswith('.slddrw'))
    shutil.copyfile(src_model,model);shutil.copyfile(src_drawing,drawing)
    contract=dict(version=1,required_dimensions=[r['name'] for r in prior['baseline']['observation']['dimensions']])
    state=dict(stage='preflight',started_at=w.now(),input_bindings=bindings,contract=contract,solver_calls=0,
               engineering_accepted=False,manufacturing_accepted=False,new_drawing_native_attempts=0)
    start=time.perf_counter();w.atomic(out/'state.json',state)
    with native_session_guard.session(a.native_pid,visible=True,inputs=list(bindings),instruction=contract) as (base,receipt):
        from bridge.sw_session import cast
        from drawing.session import DrawingSession
        from drawing.manufacturing_annotations import display_dimensions
        from drawing.pipeline import save_drawing_outputs
        state['session_receipt']=str(receipt)
        w.atomic(out/'source_manifest.json',w.read(receipt))
        if not base.app.ReplaceReferencedDocument(str(drawing),str(src_model),str(model)):raise RuntimeError('REBIND_FAILED')
        s=DrawingSession(base_session=base);s.part=cast(base.app.OpenDoc6(str(model),1,1,'',0,0),'IModelDoc2')
        s.model=cast(base.app.OpenDoc6(str(drawing),3,1,'',0,0),'IModelDoc2');s.drawing=cast(s.model,'IDrawingDoc');s.activate_drawing()
        display=next(d for d,row in display_dimensions(s) if row['name']=='RD3@工程图视图1')
        display.SetOverride(True,.0099)
        state['negative']=save_drawing_outputs(s,out/'rejected.slddrw',out/'rejected.pdf',display_contract=contract)
        state['negative']['actual_override_mm']=float(display.GetOverrideValue())*1000
        if not state['negative']['blocked'] or (out/'rejected.slddrw').exists() or (out/'rejected.pdf').exists():raise RuntimeError('BAD_DISPLAY_WAS_EXPORTED')
        display.SetOverride(False,0.)
        state['positive']=save_drawing_outputs(s,drawing,out/'engineering.pdf',display_contract=contract)
        if not (state['positive']['saved_ok'] and state['positive']['pdf_ok']):raise RuntimeError('GOOD_EXPORT_FAILED')
        docs=[cast(d,'IModelDoc2') for d in base.app.GetDocuments() or ()]
        if any(Path(d.GetPathName()).resolve() not in {model,drawing} for d in docs):raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
        for title in [d.GetTitle() for d in docs]:base.app.CloseDoc(title)
        state.update(stage='completed',qualified=True,open_documents=[],saved_hashes={str(p):w.sha(p) for p in (model,drawing,out/'engineering.pdf')})
        w.atomic(out/'state.json',state)
    state.update(finished_at=w.now(),elapsed_s=time.perf_counter()-start);w.atomic(out/'state.json',state)
    print('PILOT_EXPORT_GATE_PASSED');return 0


if __name__=='__main__':raise SystemExit(main())
