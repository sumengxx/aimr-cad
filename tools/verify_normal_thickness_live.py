"""Independent analytic slab, blind-hole floor and off-axis cylindrical-shell normal tests."""
import json,math,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts,builder,section_checks,wall_followup


def main():
    output=ROOT/'output/p3_normal_reference'/uuid4().hex[:12]
    base={'id':'F1','op':'extrude','plane':'front','profile':{'type':'rect','x':0,'y':0,'w':20,'h':20},'depth':10}
    cases=[('slab',[base],[5,5,30],[0,0,-1],10.),
           ('blind_floor',[base,{'id':'H1','op':'hole','on':'F1.top','diameter':6,'positions':[[10,10]],'depth':6,'through':False}],[10,10,30],[0,0,-1],4.),
           ('curved_shell',[{'id':'F1','op':'extrude','plane':'front','profile':{'type':'circle','cx':0,'cy':0,'r':10},'depth':12},
                            {'id':'H1','op':'hole','on':'F1.top','diameter':14,'positions':[[0,0]],'through':True}],
            [20,3,6],[-1,0,0],3.)]
    s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');title=active.GetTitle() if active else None
    results=[]
    try:
        for name,features,origin,direction,expected in cases:
            report=builder.build({'version':'2.0','unit':'mm','name':'P3法向基准_'+name,
                                  'review_reasons':['解析基准回归件，不作为产品设计交付'],'features':features},session=s,out_dir=output)
            if not report['validation']['ok']:raise RuntimeError('Fixture build failed: '+name)
            m=s.model;body=cast(cast(m,'IPartDoc').GetBodies2(0,False)[0],'IBody2')
            bounds=[v*1000 for v in body.GetBodyBox()]
            observation=section_checks.trace(m,origin,direction,include_hits=True)
            seed=next((x for x in observation['face_hits'] if x['entering']),None)
            if seed is None:raise RuntimeError('No CAD boundary normal')
            observer=lambda o,d:section_checks.trace(m,o,d)
            measured=wall_followup.normal_thickness(seed,observer,bounds)
            if measured['measurement_status']!='measured' or abs(measured['thickness_mm']-expected)>.001:
                raise RuntimeError('Analytic normal reference failed: '+json.dumps(measured))
            moved={**seed,'point_mm':[p+.05*n for p,n in zip(seed['point_mm'],seed['outward_normal'])]}
            negative=wall_followup.normal_thickness(moved,observer,bounds)
            if negative['measurement_status']=='measured':raise RuntimeError('Off-surface seed was accepted')
            results.append({'case':name,'expected_mm':expected,'measured':measured,
                            'off_surface_control':negative,'source_report':str(Path(report['artifact_dir'])/'build_report.json'),
                            'native_sha256':artifacts.sha256_file(report['saved'])})
            print(name,measured['thickness_mm'],'mm; displaced-seed rejected',flush=True)
            s.close_current()
        evidence={'ok':True,'cases':results,'code_at_verification':artifacts.code_provenance(),
                  'scope':'Three analytic fixtures and displaced-boundary controls, not global thickness proof'}
        path=output/'normal_reference_evidence.json';path.write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print('法向基准证据:',path)
    finally:
        s.close_current()
        if title:s.app.ActivateDoc3(title,False,0,0)


if __name__=='__main__':main()
