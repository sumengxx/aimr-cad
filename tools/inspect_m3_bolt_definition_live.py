"""Inspect this project's saved bolt probe without solving or saving."""
import argparse,gc,site,sys,traceback
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from bridge.sw_session import SWSession,cast
from core import workflow_runner as w
from simulation import runtime as sim

def run(native,keep_open=False):
    native=Path(native).resolve()
    if not native.is_relative_to(ROOT/'output/m3_bolt_probe'):raise ValueError('Only own probe files allowed')
    directory=ROOT/'output/m3_bolt_probe/definition_review'/uuid4().hex[:12];directory.mkdir(parents=True)
    paths=[native,native.parent/'lower.sldprt',native.parent/'upper.sldprt'];before={str(p):w.sha(p) for p in paths}
    data={'native':str(native),'before':before,'accepted':False,'started_at':w.now(),'items':[]};s=None
    with w.lock(ROOT/'output/.p6_cad.lock'):
      try:
        s=SWSession(visible=True)
        if s.documents():raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        m=cast(s.app.OpenDoc6(str(native),2,3,'',0,0),'IModelDoc2');s.model=m
        if m is None:raise RuntimeError('OPEN_FAILED')
        s.app.ActivateDoc2(m.GetTitle(),False,0);cb,cosmos,connection=sim.connect(s.app);data['connection']=connection
        mgr=sim.cast(sim.cast(cosmos.ActiveDoc,'ICWModelDoc').StudyManager,'ICWStudyManager');data['studies']=mgr.StudyCount
        mgr.ActiveStudy=0;study=sim.cast(mgr.GetStudy(0),'ICWStudy')
        lm=sim.cast(study.LoadsAndRestraintsManager,'ICWLoadsAndRestraintsManager')
        for i in range(lm.Count):
            base=sim.cast(sim.object_and_error(lm.GetLoadsAndRestraints(i,0))[0],'ICWLoadsAndRestraints')
            row={'name':base.Name,'type':base.Type,'state':base.State};data['items'].append(row)
            if row['type']!=36:continue
            bolt=sim.cast(base,'ICWBoltConnector');row['properties']={}
            for key in ('BoltUnit','HeadDiameterUnit','HeadDiameterValue','NutDiameterUnit','NutDiameterValue','PreLoadForceType','PreLoadForceValue'):
                row['properties'][key]={'value':getattr(bolt,key),'runtime_id':bolt._oleobj_.raw.GetIDsOfNames(key)}
            row['counts']={}
            for context in ('saved','edit'):
                if context=='edit':bolt.BoltConnectorBeginEdit()
                for key in ('GetSourceEntityCount','GetTargetEntityCount'):
                    try:row['counts'][context+'_'+key]=getattr(bolt,key)()
                    except Exception as exc:row['counts'][context+'_'+key]={'error':str(exc)}
                if context=='edit':row['end_edit']=bolt.BoltConnectorEndEdit()
            row['entities']=[]
            for index in (-1,0,1,2):
                try:
                    entity,sel=base.GetEntityAt(index,0);reference=cast(m.Extension,'IModelDocExtension').GetPersistReference3(entity)
                    component=cast(cast(entity,'IEntity').GetComponent(),'IComponent2') if entity else None
                    row['entities'].append({'index':index,'selection':sel,'reference':list(reference) if reference else None,'component':component.Name2 if component else None})
                except Exception as exc:row['entities'].append({'index':index,'error':str(exc)})
            try:
                info=bolt._oleobj_.raw.GetTypeInfo();row['runtime_typeinfo']={'name':info.GetDocumentation(-1)[0],'members':[]}
                for j in range(info.GetTypeAttr()[6]):
                    desc=info.GetFuncDesc(j);row['runtime_typeinfo']['members'].append({'id':desc[0],'name':info.GetDocumentation(desc[0])[0]})
            except Exception as exc:row['typeinfo_error']=str(exc)
        data['completed']=True
      except Exception as exc:data.update(error=str(exc),traceback=traceback.format_exc());print(data['traceback'],flush=True)
      finally:
        if s and not keep_open:
            s.close_current()
            for doc in s.documents():
                doc=cast(doc,'IModelDoc2')
                if Path(doc.GetPathName()).resolve() in paths:s.app.CloseDoc(doc.GetTitle())
        data['after']={str(p):w.sha(p) for p in paths};data['hashes_unchanged']=data['after']==before
        data['kept_open']=keep_open;data['finished_at']=w.now();w.atomic(directory/'review.json',data)
        print('REVIEW',directory,flush=True)
        for r in data['items']:print({k:v for k,v in r.items() if k not in ('entities','runtime_typeinfo')},flush=True)
    return bool(data.get('error'))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('native');p.add_argument('--keep-open',action='store_true');a=p.parse_args();raise SystemExit(run(a.native,a.keep_open))
