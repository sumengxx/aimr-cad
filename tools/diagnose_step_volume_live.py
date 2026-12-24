"""Read disk copies and compare whole-body Booleans, with identical/shifted controls."""
import json
import shutil
import site
import sys
from pathlib import Path
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession,cast
from core import api_functions as api,artifacts


def bodies(model):
    return [cast(body,'IBody2') for body in cast(model,'IPartDoc').GetBodies2(0,False) or ()]


def operation(left,right,kind=15902):
    a,b=cast(left.Copy(),'IBody2'),cast(right.Copy(),'IBody2')
    raw=a.Operations2(kind,b,0)
    if not isinstance(raw,(list,tuple)) or len(raw)!=2 or not isinstance(raw[1],int):
        raise RuntimeError('Unknown Operations2 result shape: '+repr(raw))
    result,error=raw
    result=list(result or ())
    return {'error':error,'bodies':len(result),
            'volumes_m3':[float(cast(body,'IBody2').GetMassProperties(1)[3]) for body in result]}


def measures(model):
    ext=cast(model.Extension,'IModelDocExtension')
    result={}
    for accuracy in (0,1,2):
        raw=ext.GetMassProperties2(accuracy,0,False)
        status=raw[1] if isinstance(raw[0],(tuple,list)) else None
        values=raw[0] if status is not None else raw
        result['extension_'+str(accuracy)]={'volume':values[3],'area':values[4],'status':status}
    result['body_volume']=[body.GetMassProperties(1)[3] for body in bodies(model)]
    mp=cast(ext.CreateMassProperty(),'IMassProperty')
    for accuracy in (0,1,2):
        try:
            mp.Accuracy=accuracy
            result['mass_property_'+str(accuracy)]={'volume':mp.Volume,'accuracy_readback':mp.Accuracy}
        except Exception as exc:result['mass_property_'+str(accuracy)]={'error':str(exc)}
    return result


def main():
    report_path=Path(sys.argv[1]).resolve()
    report=json.loads(report_path.read_text(encoding='utf-8'))
    directory=ROOT/'output/p2_step_volume_diagnosis'/uuid4().hex[:12]
    directory.mkdir(parents=True,exist_ok=False)
    source=Path(report['saved']);source_hash=artifacts.sha256_file(source)
    native=directory/'source.sldprt';shutil.copy2(source,native)
    step=directory/'source.step';shutil.copy2(Path(report['step']),step)
    session=SWSession(visible=True);owned=[]
    original=cast(session.app.ActiveDoc,'IModelDoc2')
    title=original.GetTitle() if original is not None else None
    try:
        a=cast(session.app.OpenDoc6(str(native),1,3,'',0,0),'IModelDoc2')
        if a is None or Path(a.GetPathName()).resolve()!=native:raise RuntimeError('Wrong native copy')
        owned.append(a.GetTitle());api.rebuild(a)
        data=session.app.GetImportFileData(str(step))
        b=cast(session.app.LoadFile4(str(step),'r',data,0),'IModelDoc2')
        if b is None:raise RuntimeError('STEP import failed')
        owned.append(b.GetTitle());api.rebuild(b)
        aa,bb=bodies(a),bodies(b)
        if len(aa)!=1 or len(bb)!=1:raise RuntimeError('Diagnostic requires one solid per part')
        out={'native':measures(a),'step':measures(b),
             'native_fault_count':cast(aa[0].Check3,'IFaultEntity').Count,
             'step_fault_count':cast(bb[0].Check3,'IFaultEntity').Count,
             'identical_control':operation(aa[0],aa[0]),
             'native_minus_step':operation(aa[0],bb[0]),
             'step_minus_native':operation(bb[0],aa[0]),
             'intersection':operation(aa[0],bb[0],15901)}
        shifted=cast(aa[0].Copy(),'IBody2')
        math=cast(session.app.GetMathUtility(),'IMathUtility')
        import pythoncom
        from win32com.client import VARIANT
        transform=cast(math.CreateTransform(VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,
            [1.,0.,0.,0.,1.,0.,0.,0.,1.,.001,0.,0.,1.,0.,0.,0.])),'IMathTransform')
        out['control_transform']=list(transform.ArrayData)
        out['control_center_before']=list(shifted.GetMassProperties(1)[:3])
        if not shifted.ApplyTransform(transform):raise RuntimeError('Control transform failed')
        out['shifted_control_box_m']=list(shifted.GetBodyBox())
        out['control_center_after']=list(shifted.GetMassProperties(1)[:3])
        out['shifted_control']=operation(aa[0],shifted)
        if out['shifted_control']['bodies']==0 or sum(out['shifted_control']['volumes_m3'])<=0:
            raise RuntimeError('Negative control failed to detect shifted solid')
        if artifacts.sha256_file(source)!=source_hash:raise RuntimeError('Source changed')
        out['source_unchanged']=True
        path=directory/'diagnosis.json'
        path.write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(out,ensure_ascii=False,indent=2));print('诊断:',path)
    finally:
        for name in reversed(owned):session.app.CloseDoc(name)
        if title:session.app.ActivateDoc3(title,False,0,0)


if __name__=='__main__':main()
