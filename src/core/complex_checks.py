"""Independent CAD observations against the explicit P5 regression inputs."""
import math
from bridge.sw_session import cast
from . import api_functions as api,section_checks,thread_checks,validator
from parts.stepped_flange_fixture import expected_volume,SCOPE

def measure(model,trace):
    v=trace['values'];rows=[];scan=validator.scan_surfaces(model)
    def row(label,actual,expected,passed):rows.append({'label':label,'actual':actual,'expected':expected,'status':'passed' if passed else 'failed'})
    if not scan['complete']:raise RuntimeError('Incomplete independent surface scan')
    box=list(cast(model,'IPartDoc').GetPartBox(True));actual=[(box[i+3]-box[i])*1000 for i in range(3)]
    expected=[v['outer_d'],v['outer_d'],v['total_h']];row('外径包络与总高',actual,expected,max(abs(a-b) for a,b in zip(actual,expected))<.02)
    for label,radius in [('颈部',v['neck_d']/2),('顶部',v['tip_d']/2),('贯通轴孔',v['bore_d']/2)]:
        match=validator.match_hole({'axis':[0,0,1],'center_mm':[0,0,0],'radii_mm':[radius]},scan['cylinders'],radius_tol_mm=.01,position_tol_mm=.01)
        row(label,match,radius,match is not None)
    p=v['bolt_pcd']/2;positions=[[p,0],[0,p],[-p,0],[0,-p]]
    for xy in positions:
        match=validator.match_hole({'axis':[0,0,1],'center_mm':[*xy,0],'radii_mm':[v['bolt_d']/2]},scan['cylinders'],radius_tol_mm=.01,position_tol_mm=.01)
        row('阵列孔轴与半径',match,xy,match is not None)
    probes=[{'origin_mm':[*xy,-5],'direction':[0,0,1],'expected_material_mm':[]} for xy in positions+[[0,0]]]
    probes.append({'origin_mm':[v['bore_d']/2+1,0,-5],'direction':[0,0,1],'expected_material_mm':[[5,5+v['total_h']]]})
    for xy in [[18,18],[-18,-18]]:probes.append({'origin_mm':[*xy,-5],'direction':[0,0,1],'expected_material_mm':[[5,5+v['base_t']-v['drill_depth']]]})
    sections=section_checks.evaluate_group({'probes':probes,'tolerance_mm':.01},lambda o,d:section_checks.trace(model,o,d))
    rows.append({'label':'阵列孔贯穿、盲孔底厚与轴向实体区间','status':sections['status'],'actual':sections})
    check={'threads':[{'center_mm':[*xy,v['base_t']],'axis':[0,0,1],'diameter_mm':6,'edge_radius_mm':2.5,'apply_thread':0,'depth_mm':v['thread_depth'],'spec':'M6'} for xy in [[18,18],[-18,-18]]], 'tolerance_mm':.01}
    threads=thread_checks.evaluate(check,thread_checks.scan(model));rows.append({'label':'M6装饰螺纹规格与有效深度','status':threads['status'],'actual':threads})
    tori=[]
    for raw in cast(cast(model,'IPartDoc').GetBodies2(0,False)[0],'IBody2').GetFaces() or ():
        face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
        if surface.IsTorus():tori.append((face,list(surface.TorusParams)))
    for label,z,radius,sign in [('底部R2',v['fillet_r'],v['outer_d']/2,-1),('顶部R2',v['total_h']-v['fillet_r'],v['tip_d']/2,1)]:
        candidates=[face for face,p in tori if math.dist([x*1000 for x in p[:3]],[0,0,z])<.01 and abs(abs(p[5])-1)<1e-6 and abs(p[6]*1000-(radius-v['fillet_r']))<.01 and abs(p[7]*1000-v['fillet_r'])<.01]
        distances=[]
        for az in (0,45,90,180,270):
            for cross in (20,45,70):
                theta=math.radians(cross);rho=radius-v['fillet_r']+v['fillet_r']*math.cos(theta)
                point=[rho*math.cos(math.radians(az)),rho*math.sin(math.radians(az)),z+sign*v['fillet_r']*math.sin(theta)]
                values=[math.dist(point,[x*1000 for x in face.GetClosestPointOn(*[x/1000 for x in point])[:3]]) for face in candidates]
                distances.append(min(values) if values else None)
        row(label+'解析环面及15个裁剪面点',distances,{'r':v['fillet_r'],'major_r':radius-v['fillet_r'],'z':z},all(d is not None and d<.01 for d in distances))
    volume=api.volume_m3(model)*1e9;expected=expected_volume(v)
    row('解析净体积含两处R2去料',volume,expected,abs(volume-expected)/expected<=1e-6)
    return {'ok':all(r['status']=='passed' for r in rows),'scope':SCOPE+'；环面点采样不证明任意端部或全局最小壁厚','checks':rows}
