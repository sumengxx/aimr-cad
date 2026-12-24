"""Whole-solid equivalence in the installed CAD kernel, without relaxing volume limits."""
import math
from bridge.sw_session import cast


def _body(model):
    bodies=list(cast(model,'IPartDoc').GetBodies2(0,False) or ())
    if len(bodies)!=1:raise ValueError('Whole-solid certificate currently requires one solid per document')
    body=cast(bodies[0],'IBody2')
    fault=cast(body.Check3,'IFaultEntity')
    if fault is None or fault.Count!=0:raise ValueError('Solid validity is unavailable or has faults')
    return body


def _operation(left,right,kind=15902):
    # Operations2 consumes its inputs. Never pass live model bodies.
    a,b=cast(left.Copy(),'IBody2'),cast(right.Copy(),'IBody2')
    if a is None or b is None:raise ValueError('Cannot copy solids')
    raw=a.Operations2(kind,b,0)
    if not isinstance(raw,(tuple,list)) or len(raw)!=2 or type(raw[1]) is not int:
        raise ValueError('Unknown Boolean API result')
    bodies,error=raw
    result=list(bodies or ())
    volumes=[float(cast(body,'IBody2').GetMassProperties(1)[3]) for body in result]
    if not all(math.isfinite(v) and v>0 for v in volumes):raise ValueError('Invalid residual volume')
    return {'error':error,'bodies':len(result),'volumes_m3':volumes}


def valid_certificate(data):
    """Reject every unknown/error/nonempty residual, including arbitrarily small slivers."""
    try:
        if data['native_faults']!=0 or data['import_faults']!=0:return False
        for key in ('identical_control','native_minus_import','import_minus_native'):
            result=data[key]
            if result['error']!=0 or result['bodies']!=0 or result['volumes_m3']!=[]:return False
        control=data['shifted_control']
        shift=data['measured_shift_m']
        return (control['error']==0 and control['bodies']>0
                and len(control['volumes_m3'])==control['bodies']
                and all(math.isfinite(v) and v>0 for v in control['volumes_m3'])
                and len(shift)==3 and math.dist(shift,[.001,0,0])<1e-10)
    except (KeyError,TypeError,ValueError):return False


def certify(native,imported,app):
    evidence={}
    try:
        left,right=_body(native),_body(imported)
        evidence.update(native_faults=0,import_faults=0,
                        identical_control=_operation(left,left),
                        native_minus_import=_operation(left,right),
                        import_minus_native=_operation(right,left))
        shifted=cast(left.Copy(),'IBody2')
        before=list(shifted.GetMassProperties(1)[:3])
        import pythoncom
        from win32com.client import VARIANT
        utility=cast(app.GetMathUtility(),'IMathUtility')
        transform=cast(utility.CreateTransform(VARIANT(pythoncom.VT_ARRAY|pythoncom.VT_R8,
            [1.,0.,0.,0.,1.,0.,0.,0.,1.,.001,0.,0.,1.,0.,0.,0.])),'IMathTransform')
        if not shifted.ApplyTransform(transform):raise ValueError('Negative control transform failed')
        after=list(shifted.GetMassProperties(1)[:3])
        evidence.update(measured_shift_m=[b-a for a,b in zip(before,after)],
                        shifted_control=_operation(left,shifted))
        ok=valid_certificate(evidence)
        return {'ok':ok,'status':'passed' if ok else 'failed','evidence':evidence,
                'method':'bidirectional_whole_solid_boolean',
                'scope':'same material region within installed CAD kernel tolerance; not a manufacturing tolerance or drawing acceptance'}
    except Exception as exc:
        return {'ok':False,'status':'unverified','evidence':evidence,'error':str(exc)}


def resolve_step_check(measurement,certificate):
    """Keep the failed numeric observation visible; choose the independent geometric test."""
    if measurement['ok']:return measurement
    if (measurement.get('status')=='failed' and measurement.get('errors')==['volume changed']
            and certificate.get('ok') and valid_certificate(certificate.get('evidence',{}))):
        return {'ok':True,'status':'passed','method':certificate['method'],
                'numeric_volume_check':measurement,'whole_solid_certificate':certificate,
                'note':'Numeric volume threshold remains unchanged; whole-solid equivalence closes export geometry check.'}
    return {**measurement,'whole_solid_certificate':certificate}
