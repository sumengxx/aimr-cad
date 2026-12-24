"""Controlled end-pressure and circular-shaft torsion references, never vessel proof."""
import math
from . import requirements as r,face_targets as faces

def validate(reference,catalog,config,spec):
    fields=('kind','source','axis','length_m','radii_m','stress_relative','displacement_relative');r.keys(reference,fields,fields,'annular reference')
    if reference['kind']!='annular_end_pressure_and_torsion' or not r.text(reference['source']) or reference['axis']!='z' or spec['schema_version']!=2:raise ValueError('当前压力/扭矩基准要求v2与明确Z轴套筒')
    r.positive(reference['length_m'],'基准长度');radii=reference['radii_m']
    if not isinstance(radii,list) or len(radii)!=2 or not all(r.number(v) for v in radii) or not 0<radii[0]<radii[1]:raise ValueError('基准半径无效')
    for key in ('stress_relative','displacement_relative'):
        if not r.number(reference[key]) or not 0<reference[key]<=.1:raise ValueError('独立解析容差无效')
    env={c['axis']:c['value_mm']/1000 for c in catalog['checks'] if c['metric']=='envelope'}
    expected={'x':2*radii[1],'y':2*radii[1],'z':reference['length_m']}
    volume=math.pi*(radii[1]**2-radii[0]**2)*reference['length_m']*1e9
    cylinders=[c['radius_mm']/1000 for c in catalog['checks'] if c['metric']=='cylinder']
    if set(env)!=set(expected) or any(abs(env[k]-v)>1e-12 for k,v in expected.items()) or sorted(cylinders)!=radii or abs(volume-catalog['solid_signature']['volume_mm3'])>1e-6:raise ValueError('解析基准与独立图纸不符')
    for case in spec['cases']:
        if case['load'] is None or any(case[k] is None for k in ('fixed_target','load_target')):continue
        fixed,loaded=(config['targets'][case[k]] for k in ('fixed_target','load_target'))
        if any(faces.kind(t)!='annulus' or t['axis']!='z' or t['radii_m']!=radii or t['center_m'][:2]!=[0,0] for t in (fixed,loaded)) or fixed['normal']!=[0,0,-1] or loaded['normal']!=[0,0,1] or fixed['coordinate_m']!=0 or loaded['coordinate_m']!=reference['length_m']:raise ValueError('基准端面或轴线不符')
        if case['load']['type']=='pressure' and spec['material'] is not None and spec['material']['nu']!=0:raise ValueError('端面压力夹持基准仅验收明确nu=0的合成材料')

def compare(reference,spec,case,level):
    load=case['load'];ri,ro=reference['radii_m'];length=reference['length_m'];material=spec['material'];E=material['E_Pa']
    if load['type']=='pressure':
        stress=load['pressure_Pa'];displacement=stress*length/E;formula='sigma=p; u=pL/E (nu=0, end pressure only)'
    else:
        torque=math.hypot(*load['torque_Nm']);J=math.pi*(ro**4-ri**4)/2;G=E/(2*(1+material['nu']))
        stress=math.sqrt(3)*torque*ro/J;displacement=torque*ro*length/(G*J);formula='von Mises=sqrt(3)*T*ro/J; u=ro*T*L/(GJ); J=pi*(ro^4-ri^4)/2'
    checks=[]
    for metric,expected,key in (('max_von_mises_Pa',stress,'stress_relative'),('max_displacement_m',displacement,'displacement_relative')):
        actual=level.get(metric);error=abs(actual-expected)/expected if r.number(actual) else None
        checks.append({'metric':metric,'reference':expected,'actual':actual,'relative_error':error,'tolerance':reference[key],'passed':error is not None and error<=reference[key]})
    return {'kind':'analytical_crosscheck_only','formula':formula,'source':reference['source'],'checks':checks,'passed':all(c['passed'] for c in checks)}
