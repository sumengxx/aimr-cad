"""Measure parameter variants against explicit input dimensions, not generated features."""
import copy,math
from bridge.sw_session import cast
from . import api_functions as api,artifacts,drawing_requirements as req,section_checks as sections,thread_checks,validator
from pathlib import Path

def source_binding(report,trace_sha256):
    import hashlib
    root=Path(__file__).resolve().parent;digest=hashlib.sha256()
    for name in ('parameter_checks.py','section_checks.py','thread_checks.py','validator.py','fillet_checks.py','schema.py','compiler.py','profile_geometry.py'):
        digest.update(name.encode());digest.update(bytes.fromhex(artifacts.sha256_file(root/name)))
    return {'build_id':report['build_id'],'native_sha256':artifacts.sha256_file(report['saved']),
            'trace_sha256':trace_sha256,'verifier_sha256':digest.hexdigest()}

def measure(model,trace):
    values=trace['values'];rows=[];tolerance=.01
    def row(label,actual,expected,ok):rows.append({'label':label,'actual':actual,'expected':expected,'status':'passed' if ok else 'failed'})
    scan=validator.scan_surfaces(model)
    if not scan.get('complete'):raise ValueError('Independent surface scan unavailable')
    if trace['template_id']=='mounting_plate_v1':
        box=list(cast(model,'IPartDoc').GetPartBox(True));dims=[(box[i+3]-box[i])*1000 for i in range(3)]
        expected=[values[k] for k in ('width','height','thickness')]
        row('外形宽高厚',dims,expected,max(abs(a-b) for a,b in zip(dims,expected))<=tolerance)
        m=values['margin'];w=values['width'];h=values['height'];d=values['hole_diameter']
        positions=[[m,m],[w-m,m],[m,h-m],[w-m,h-m]]
        for x,y in positions:
            required={'center_mm':[x,y,0],'axis':[0,0,1],'radii_mm':[d/2]}
            actual=validator.match_hole(required,scan['cylinders'],radius_tol_mm=tolerance,position_tol_mm=tolerance)
            row('通孔轴与半径',actual,required,actual is not None)
        probes=[{'origin_mm':[x,y,-5],'direction':[0,0,1],'expected_material_mm':[]} for x,y in positions]
        probes.append({'origin_mm':[m/2,m/2,-5],'direction':[0,0,1],'expected_material_mm':[[5,5+values['thickness']]]})
        result=sections.evaluate_group({'probes':probes,'tolerance_mm':tolerance},lambda o,d:sections.trace(model,o,d))
        rows.append({'label':'4孔贯穿与实体厚度','status':result['status'],'actual':result})
        expected_volume=(w*h-math.pi*d*d)*values['thickness']
        actual_volume=api.volume_m3(model)*1e9
        row('解析净体积mm3',actual_volume,expected_volume,abs(actual_volume-expected_volume)<=expected_volume*1e-6)
    else:
        catalog=req.load_catalog(trace['source_requirements_id'])
        checks=copy.deepcopy(catalog['checks']);drill=values['drill_depth'];thread=values['thread_depth']
        selected=[]
        for check in checks:
            if trace['template_id'].startswith('pump') and check['id']=='P-M6DRILL':
                for probe in check['probes']:probe['expected_material_mm']=[[21,46-drill]]
                selected.append(check)
            elif trace['template_id'].startswith('valve') and check['id']=='V-TAPDEPTH':
                for probe in check['probes'][:2]:probe['expected_material_mm']=[[12.5+drill,41],[59,87.5-drill]]
                selected.append(check)
            elif trace['template_id'].startswith('valve') and check['id']=='V-AXIALDEPTH':
                check['probes'][0]['expected_material_mm']=[[53,76-drill]];selected.append(check)
            elif check['metric']=='cosmetic_thread_group':
                for item in check['threads']:item['depth_mm']=thread
                result=thread_checks.evaluate(check,thread_checks.scan(model))
                rows.append({'label':'派生螺纹规格位置及有效深度','status':result['status'],'actual':result})
        for check in selected:
            result=sections.evaluate_group(check,lambda o,d:sections.trace(model,o,d))
            rows.append({'label':check['label']+'（按本次参数重算）','status':result['status'],'actual':result})
        if trace['template_id'].startswith('pump'):
            radii=[]
            for fid in ('P_TOP_R2','P_BASE_R2'):
                feature=cast(cast(model,'IPartDoc').FeatureByName(fid),'IFeature');faces=[]
                for raw in feature.GetFaces() or ():
                    face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
                    if surface.IsCylinder():faces.append(float(surface.CylinderParams[6])*1000)
                radii.append({'feature':fid,'actual_cylindrical_face_radii_mm':faces})
            row('已有圆角解析面半径（不确认逐边完整覆盖）',radii,2,
                all(item['actual_cylindrical_face_radii_mm'] and all(abs(r-2)<=tolerance for r in item['actual_cylindrical_face_radii_mm']) for item in radii))
        if not selected or not any('螺纹' in r['label'] for r in rows):raise ValueError('Independent variant requirements missing')
    return {'ok':bool(rows) and all(r['status']=='passed' for r in rows),'checks':rows,
            'scope':'指定参数和回归剖面测量；产品未定设计项仍待确认，不代表整体设计验收'}
