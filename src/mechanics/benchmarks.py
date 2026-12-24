"""Explicit synthetic benchmark inputs and independent elementary references."""
import math
SOURCE='M1 明确的合成验证输入，不是客户材料、设计限值或实际工况'

def spec(kind='axial_bar',control='nominal'):
    if kind not in ('axial_bar','cantilever'):raise ValueError('Unknown benchmark')
    # Compression uses the documented positive inward normal-force magnitude.
    if control not in ('nominal','overload') or control=='overload' and kind!='axial_bar':raise ValueError('Unsupported control')
    force=[0.,0.,-3000. if control=='overload' else -1000.] if kind=='axial_bar' else [0.,10.,0.]
    return {'schema_version':1,'id':'m1_'+kind+'_'+control,'scope':'benchmark','units':'SI','source':SOURCE,
            'material':{'id':'synthetic_linear_E200GPa_nu0','model':'linear_elastic_isotropic','confirmed':True,'source':SOURCE,'E_Pa':200e9,'nu':0.,'yield_Pa':250e6,'density_kg_m3':7800.},
            'cases':[{'id':'nominal','source':SOURCE,'confirmed':True,'analysis':'linear_static','force_N':force,'fixed_target':'z_min','load_target':'z_max',
                      'limits':{'source':SOURCE,'max_von_mises_Pa':20e6,'max_displacement_m':.0001,'min_yield_factor':2.}}],
            'policy':{'source':'M1数值回归验收策略：反力1%、相邻末两档结果2%、Jacobian<=10，非制造标准','force_balance_relative':.01,'convergence_relative':.02,'max_jacobian_ratio':10.,'min_mesh_levels':3}}

def geometry():return {'length_m':.1,'width_m':.01,'height_m':.01,'source':SOURCE}

def reference(kind,requirements,dimensions=None):
    d=dimensions or geometry();m=requirements['material'];f=requirements['cases'][0]['force_N'];L,b,h=d['length_m'],d['width_m'],d['height_m']
    if kind=='axial_bar':
        if f[:2]!=[0.,0.]:raise ValueError('Axial benchmark requires axial force')
        stress=abs(f[2])/(b*h);displacement=abs(f[2])*L/(m['E_Pa']*b*h)
        formula='sigma=F/A; u=FL/(EA)'
    elif kind=='cantilever':
        if f[0]!=0 or f[2]!=0:raise ValueError('Beam reference requires global Y transverse force')
        I=b*h**3/12;stress=abs(f[1])*L*h/(2*I);displacement=abs(f[1])*L**3/(3*m['E_Pa']*I)
        formula='Euler-Bernoulli: sigma=FLh/(2I); u=FL^3/(3EI); I=bh^3/12; excludes shear and clamp-local peaks'
    else:raise ValueError('Unknown reference')
    return {'kind':'analytical_reference','stress_Pa':stress,'displacement_m':displacement,'reaction_force_N':[-v for v in f],
            'yield_factor':m['yield_Pa']/stress,'formula':formula,'scope':'独立解析参考，不是有限元求解证据；梁根局部峰值不与梁理论直接等同'}
