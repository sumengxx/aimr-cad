"""Independent controlled-prism checks; never substitutes for FEA or user data."""
import math
from . import requirements as r,face_targets as faces

def validate(reference,catalog,config,spec):
    r.keys(reference,('kind','source','axis','length_m','section_sizes_m','stress_relative','displacement_relative'),('kind','source','axis','length_m','section_sizes_m','stress_relative','displacement_relative'),'beam reference')
    if reference['kind']!='rectangular_cantilever' or not r.text(reference['source']) or reference['axis'] not in ('x','y','z'):raise ValueError('解析基准无效')
    axis='xyz'.index(reference['axis']);r.positive(reference['length_m'],'基准长度')
    dims=reference['section_sizes_m']
    if not r.vector(dims) or dims[axis]!=0 or any(dims[i]<=0 for i in range(3) if i!=axis):raise ValueError('截面尺寸无效')
    for key in ('stress_relative','displacement_relative'):
        if not r.number(reference[key]) or not 0<reference[key]<=.1:raise ValueError('解析核对容差必须在(0,10%]')
    expected=[reference['length_m'] if i==axis else dims[i] for i in range(3)]
    envelope={c['axis']:c['value_mm']/1000 for c in catalog['checks'] if c['metric']=='envelope'}
    if set(envelope)!=set('xyz') or any(abs(expected[i]-envelope[a])>1e-12 for i,a in enumerate('xyz')) or abs(math.prod(expected)*1e9-catalog['solid_signature']['volume_mm3'])>1e-6:raise ValueError('解析基准与独立图纸不一致')
    # This specific verification uses nu=0 to avoid a Poisson-clamp singularity.
    if spec['material'] is not None and spec['material']['nu']!=0:raise ValueError('当前解析对照要求明确的合成泊松比0材料')
    for case in spec['cases']:
        if case['force_N'] is None or any(case[k] is None for k in ('fixed_target','load_target')):continue
        force=case['force_N']
        if sum(v!=0 for v in force)!=1:raise ValueError('当前解析对照只支持分开的轴向或单向弯曲工况')
        fixed=config['targets'][case['fixed_target']];load=config['targets'][case['load_target']]
        if any(faces.kind(t)!='rectangle' or t['axis']!=reference['axis'] for t in (fixed,load)):raise ValueError('解析基准端面类型不符')
        if abs(abs(load['coordinate_m']-fixed['coordinate_m'])-reference['length_m'])>1e-12 or any(abs(load['center_m'][i]-fixed['center_m'][i])>1e-12 for i in range(3) if i!=axis):raise ValueError('基准跨距或端面同心性不符')
        for t in (fixed,load):
            if any(abs(t['bounds_m'][1][i]-t['bounds_m'][0][i]-dims[i])>1e-12 for i in range(3) if i!=axis):raise ValueError('基准截面尺寸不符')

def compare(reference,spec,case,level):
    axis='xyz'.index(reference['axis']);direction=next(i for i,v in enumerate(case['force_N']) if v!=0)
    force=abs(case['force_N'][direction]);length=reference['length_m'];dims=reference['section_sizes_m'];area=math.prod(dims[i] for i in range(3) if i!=axis);E=spec['material']['E_Pa']
    if direction==axis:
        stress=force/area;displacement=force*length/(E*area);formula='F/A; FL/(EA)'
    else:
        inertia=area*dims[direction]**2/12
        stress=force*length*dims[direction]/(2*inertia);displacement=force*length**3/(3*E*inertia);formula='FLc/I; FL^3/(3EI), Euler-Bernoulli (no shear correction)'
    checks=[]
    for metric,expected,tolerance in (('max_von_mises_Pa',stress,reference['stress_relative']),('max_displacement_m',displacement,reference['displacement_relative'])):
        actual=level.get(metric);error=abs(actual-expected)/expected if r.number(actual) else None
        checks.append({'metric':metric,'reference':expected,'actual':actual,'relative_error':error,'tolerance':tolerance,'passed':error is not None and error<=tolerance})
    return {'kind':'analytical_crosscheck_only','formula':formula,'source':reference['source'],'checks':checks,'passed':all(c['passed'] for c in checks)}
