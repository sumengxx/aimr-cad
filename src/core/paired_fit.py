"""Offline extreme-size arithmetic for an explicitly identified diameter pair.

No ISO fit lookup, manufacturing recommendation, CAD or mechanical acceptance.
Missing limits remain missing; nominal sizes never become tolerance limits.
"""
from decimal import Decimal
from . import parameters

SCALE={'mm':Decimal(1),'m':Decimal(1000),'um':Decimal('.001')}


def audit(pair):
    result=dict(id=pair.get('id'),status='needs_input',scope='offline_geometric_interval_audit',
                engineering_accepted=False,cad_called=False,issues=[],nominal_clearance_mm=None,
                limit_clearance_mm=None,classification=None,requirement_status='not_evaluated')
    def issue(code):result['issues'].append(code)
    sides=[]
    for role in ('hole','shaft'):
        side=pair.get(role)
        if not isinstance(side,dict):issue(role.upper()+'_DIMENSION_MISSING');continue
        if not all(isinstance(side.get(k),str) and side[k].strip() for k in ('component_id','feature_id','source')):
            issue(role.upper()+'_IDENTITY_OR_SOURCE_MISSING')
        if side.get('dimension_kind')!='diameter':issue(role.upper()+'_DIMENSION_IS_NOT_DIAMETER')
        if side.get('unit') not in SCALE:issue(role.upper()+'_UNIT_UNSUPPORTED')
        if not parameters.number(side.get('nominal')) or side['nominal']<=0:issue(role.upper()+'_NOMINAL_INVALID')
        sides.append(side)
    if len(sides)!=2 or result['issues']:return result
    if (sides[0]['component_id'],sides[0]['feature_id'])==(sides[1]['component_id'],sides[1]['feature_id']):
        issue('PAIR_OBJECTS_NOT_DISTINCT');return result
    def mm(value,side):return Decimal(str(value))*SCALE[side['unit']]
    nominal=mm(sides[0]['nominal'],sides[0])-mm(sides[1]['nominal'],sides[1])
    result['nominal_clearance_mm']=dict(diametral=float(nominal),radial=float(nominal/2))
    bounds=[]
    for role,side in zip(('hole','shaft'),sides):
        limits=side.get('limits')
        if limits is None:issue(role.upper()+'_SIZE_LIMITS_MISSING');continue
        if (not isinstance(limits,dict) or set(limits)!={'lower','upper'}
                or any(not parameters.number(v) or v<=0 for v in limits.values())
                or limits['lower']>limits['upper']):
            issue(role.upper()+'_SIZE_LIMITS_INVALID');continue
        bounds.append([mm(limits['lower'],side),mm(limits['upper'],side)])
    if result['issues']:return result
    h,s=bounds;low,high=h[0]-s[1],h[1]-s[0]
    result['limit_clearance_mm']=dict(diametral=[float(low),float(high)],radial=[float(low/2),float(high/2)])
    result['classification']=('clearance' if low>0 else 'equal_at_limit' if low==0
                              else 'interference' if high<0 else 'equal_at_limit' if high==0 else 'transition')
    required=pair.get('required_diametral_clearance_mm')
    if required is None:result['requirement_status']='not_specified'
    elif (not isinstance(required,dict) or set(required)!={'lower','upper'}
            or any(not parameters.number(v) for v in required.values()) or required['lower']>required['upper']):
        issue('CLEARANCE_REQUIREMENT_INVALID');return result
    else:
        result['requirement_status']='met' if low>=Decimal(str(required['lower'])) and high<=Decimal(str(required['upper'])) else 'violated'
    result['status']='offline_geometric_interval_audit'
    return result
