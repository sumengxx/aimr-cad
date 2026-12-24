"""M2 joint drawing/model/load binding. Missing/stale geometry cannot enter FEA."""
import math,re
from pathlib import Path
from core import workflow_runner as w,drawing_requirements as drawings,schema
from . import requirements as r,face_targets as faces,beam_reference,annular_reference,load_cases

def project_path(value):
    if not r.text(value):raise ValueError('输入路径不能为空')
    return w.inside(w.ROOT,w.ROOT/value)

def source_files():
    sources=w.sources()
    for name in ('run_m2.py','tools/run_m2_live.py','tools/make_preview.py'):
        p=w.ROOT/name
        if p.is_file():sources[name]=w.sha(p)
    return sources

def prepare(config_path):
    path=project_path(str(config_path));config=w.read(path)
    fields=('schema_version','instruction','mechanical','requirements_id','scope','targets','mesh_sizes_mm','moment_balance_abs_Nm')+(('simulation_session_policy',) if config.get('schema_version')==2 else ())
    r.keys(config,fields,fields,'M2 config')
    if type(config['schema_version']) is not int or config['schema_version'] not in (1,2) or config['scope']!='controlled_drawing_pilot':raise ValueError('M2仅验收受控单件图纸流程，不接受客户工程合格标签')
    instruction=project_path(config['instruction']);mechanical=project_path(config['mechanical']);raw=w.read(instruction);norm=schema.validate_instruction(raw);spec=w.read(mechanical);r.validate(spec)
    if spec['scope']!='benchmark':raise ValueError('受控验证件必须保留benchmark范围')
    if spec['schema_version']==2 and (config['schema_version']!=2 or config['simulation_session_policy']!='reload_when_no_documents'):raise ValueError('v2表面载荷必须明确空文档会话隔离策略')
    if spec['schema_version']==1 and config['schema_version']!=1:raise ValueError('v1力保持原会话契约')
    if norm.get('requirements_id')!=config['requirements_id'] or config['requirements_id'] not in ('m2_sleeve_a','m2_rect_beam_b','m2_sleeve_load_c'):raise ValueError('仅支持已登记受控验证件；构建与独立需求必须一致')
    if (spec['schema_version']==2)!=(config['requirements_id']=='m2_sleeve_load_c'):raise ValueError('v1力与v2表面载荷不能跨受控基准混用')
    catalog=drawings.load_catalog(config['requirements_id'])
    errors=drawings.source_errors(catalog)
    if errors:raise ValueError('图纸来源已变化: '+repr(errors))
    signature=catalog['solid_signature']
    r.keys(signature,('volume_mm3','faces','planar_faces','cylindrical_faces'),('volume_mm3','faces','planar_faces','cylindrical_faces'),'solid signature')
    r.positive(signature['volume_mm3'],'图纸解析净体积')
    if any(type(signature[k]) is not int or signature[k]<0 for k in ('faces','planar_faces','cylindrical_faces')) or signature['faces']<=0 or signature['faces']!=signature['planar_faces']+signature['cylindrical_faces']:raise ValueError('实体组成需求无效')
    targets=config['targets']
    if not isinstance(targets,dict) or len(targets)<2:raise ValueError('需要明确两个不同的端面实体')
    for name,target in targets.items():
        if not r.text(name):raise ValueError('端面标识不能为空')
        faces.validate(target)
    for case in spec['cases']:
        if not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,47}',case['id']):raise ValueError('工况ID必须为安全的ASCII名称')
        if any(case[k] is not None and case[k] not in targets for k in ('fixed_target','load_target')):raise ValueError('未知加载或固定目标')
        if all(case[k] is not None for k in ('fixed_target','load_target')):
            a,b=(targets[case[k]] for k in ('fixed_target','load_target'))
            if math.dist(a['center_m'],b['center_m'])<1e-8 and math.dist(a['normal'],b['normal'])<1e-8:raise ValueError('加载和固定目标不能是同一几何面')
            if spec['schema_version']==2 and case['load'] is not None:load_cases.wrench(case,b)
    if config['requirements_id']=='m2_rect_beam_b':beam_reference.validate(catalog['mechanical_reference'],catalog,config,spec)
    if config['requirements_id']=='m2_sleeve_load_c':annular_reference.validate(catalog['mechanical_reference'],catalog,config,spec)
    sizes=config['mesh_sizes_mm']
    if not isinstance(sizes,list) or len(sizes)<spec['policy']['min_mesh_levels'] or not all(r.number(v) and v>0 for v in sizes) or any(b>=a for a,b in zip(sizes,sizes[1:])):raise ValueError('必须至少三档递减网格')
    r.positive(config['moment_balance_abs_Nm'],'力矩绝对平衡阈值')
    files=[path,instruction,mechanical,w.ROOT/drawings.CATALOGS[config['requirements_id']]]+[w.ROOT/s['path'] for s in catalog['sources']]
    sources=source_files()
    data={'config':config,'instruction':norm,'mechanical':spec,'catalog':catalog,'files':[{'path':str(p),'sha256':w.sha(p)} for p in files],'sources':sources}
    data['fingerprint']=w.digest(data);return data

def verify_inputs(data):
    problems=[]
    payload={k:v for k,v in data.items() if k!='fingerprint'}
    if w.digest(payload)!=data.get('fingerprint'):problems.append('INPUT_RECEIPT_CHANGED')
    for item in data.get('files',[]):
        try:
            if w.sha(item['path'])!=item['sha256']:problems.append('DRAWING_OR_REQUIREMENTS_CHANGED')
        except (OSError,ValueError,KeyError):problems.append('INPUT_UNAVAILABLE')
    for name,digest in data.get('sources',{}).items():
        try:
            if w.sha(project_path(name))!=digest:problems.append('SOURCE_CHANGED')
        except (OSError,ValueError):problems.append('SOURCE_UNAVAILABLE')
    current=set(source_files())
    if current!=set(data.get('sources',{})):problems.append('SOURCE_INVENTORY_CHANGED')
    return sorted(set(problems))

def cross(a,b):return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]

def reaction_moment(raw,force,*,zero_force_abs_N=None):
    """Sum r×R + nodal moments at fixed nodes; bound free-node residuals."""
    if not isinstance(raw,dict) or not r.vector(force):raise ValueError('反力输入无效')
    if math.hypot(*force)==0:r.positive(zero_force_abs_N,'零合力的明确反力残差阈值')
    points=raw.get('support_nodes_m',[]);values=raw.get('reaction_by_node',[])
    if not isinstance(points,list) or not points or len(points)%4 or not all(r.number(v) for v in points) or not isinstance(values,list) or not values or len(values)%9 or not all(r.number(v) for v in values):raise ValueError('节点坐标/反力布局不可验证')
    nodes={}
    for i in range(0,len(points),4):
        node=points[i]
        if node<=0 or int(node)!=node or node in nodes:raise ValueError('固定节点编号无效')
        nodes[node]=points[i+1:i+4]
    moments=[[],[],[]];outside=0.;seen=set()
    for i in range(0,len(values),9):
        node=values[i]
        if node<=0 or int(node)!=node or node in seen:raise ValueError('反力节点编号无效')
        seen.add(node);rf=values[i+1:i+4];nm=values[i+5:i+8]
        if node not in nodes:
            outside+=math.hypot(*rf)
            if math.hypot(*nm)>1e-8:raise ValueError('非固定节点存在未解释的力矩')
            continue
        value=cross(nodes[node],rf)
        for j in range(3):moments[j].append(value[j]+nm[j])
    outside_limit=math.hypot(*force)*1e-5 if math.hypot(*force) else zero_force_abs_N
    if not set(nodes)<=seen or outside>outside_limit:raise ValueError('固定节点不完整或自由节点反力残差过大')
    result=[math.fsum(v) for v in moments]
    if not r.vector(result) or not r.number(outside):raise ValueError('力矩非有限')
    return result,outside

def assess(inputs,geometry,evidence=None):
    issues=verify_inputs(inputs)
    try:
        if w.sha(geometry['native'])!=geometry['native_sha256']:issues.append('GEOMETRY_FILE_CHANGED')
        if not isinstance(geometry['receipts'],list) or {Path(item['path']).name for item in geometry['receipts']}!={'geometry_audit.json','build_result.json'}:issues.append('GEOMETRY_RECEIPTS_MISSING')
        for item in geometry['receipts']:
            if w.sha(item['path'])!=item['sha256']:issues.append('GEOMETRY_RECEIPT_CHANGED')
    except (OSError,KeyError,TypeError,ValueError):issues.append('GEOMETRY_UNAVAILABLE')
    if geometry.get('input_fingerprint')!=inputs['fingerprint']:issues.append('GEOMETRY_REVISION_MISMATCH')
    if issues:return {'geometry_status':'unverified','mechanical_status':'unverified','engineering_accepted':False,'findings':sorted(set(issues)),'cases':[]}
    model=geometry['model_binding']
    if Path(model.get('native','')).resolve()!=Path(geometry['native']).resolve() or model.get('native_sha256')!=geometry['native_sha256'] or model.get('m2_context_sha256')!=inputs['fingerprint'] or model.get('geometry_status')!=geometry.get('geometry_status'):
        return {'geometry_status':'unverified','mechanical_status':'unverified','engineering_accepted':False,'findings':['MODEL_BINDING_MISMATCH'],'cases':[]}
    spec=inputs['mechanical'];wrenches=None
    if spec['schema_version']==2 and r.validate(spec)['requirements_status']=='complete':wrenches={c['id']:load_cases.wrench(c,inputs['config']['targets'][c['load_target']]) for c in spec['cases']}
    out=r.assess(spec,model,evidence,wrenches=wrenches);out['engineering_accepted']=False
    out['scope']=inputs['config']['scope'];out['joint_input_fingerprint']=inputs['fingerprint']
    if evidence is None or out['mechanical_status'] in ('not_run','unverified'):return out
    for case in inputs['mechanical']['cases']:
        verdict=next(c for c in out['cases'] if c['id']==case['id']);row=next(c for c in evidence['cases'] if c['case_id']==case['id'])
        if verdict['pending']:continue
        target=inputs['config']['targets'][case['load_target']];wrench=load_cases.wrench(case,target);force=wrench['force_N'];applied=[a+b for a,b in zip(cross(target['center_m'],force),wrench['torque_Nm'])]
        for setup in row['setup_readback']:
            if spec['schema_version']==2 and not load_cases.readback_matches(setup,case,target):verdict['errors'].append('SURFACE_LOAD_MISMATCH')
            for role,key in (('fixed','fixed_target'),('load','load_target')):
                actual=setup.get(role+'_proof',{});expected=inputs['config']['targets'][case[key]]
                if not faces.proof_matches(actual,expected):verdict['errors'].append('ENTITY_PROOF_MISMATCH')
        for level in row['meshes']:
            try:
                raw=w.read(level['raw_results_path']);actual,outside=reaction_moment(raw,force,zero_force_abs_N=spec['policy'].get('zero_force_balance_abs_N'))
                if raw.get('coordinate_unit')!='m' or raw.get('reaction_moment_unit')!='Nm':raise ValueError('力矩单位缺失')
                fixed=inputs['config']['targets'][case['fixed_target']]
                for i in range(0,len(raw['support_nodes_m']),4):
                    p=raw['support_nodes_m'][i+1:i+4]
                    if not faces.contains(fixed,p):raise ValueError('固定节点坐标与实体不符')
                if not r.vector(level.get('reaction_moment_Nm')) or math.dist(actual,level['reaction_moment_Nm'])>1e-8:raise ValueError('力矩摘要不一致')
                if math.hypot(*[a+b for a,b in zip(actual,applied)])>inputs['config']['moment_balance_abs_Nm']:verdict['errors'].append('MOMENT_IMBALANCE')
            except (ValueError,KeyError,TypeError,OSError):verdict['pending'].append('MOMENT_UNVERIFIED')
        if inputs['config']['requirements_id']=='m2_rect_beam_b':
            verdict['reference_check']=beam_reference.compare(inputs['catalog']['mechanical_reference'],inputs['mechanical'],case,row['meshes'][-1])
            if not verdict['reference_check']['passed']:verdict['errors'].append('ANALYTICAL_CROSSCHECK_FAILED')
        if inputs['config']['requirements_id']=='m2_sleeve_load_c':
            verdict['reference_check']=annular_reference.compare(inputs['catalog']['mechanical_reference'],spec,case,row['meshes'][-1])
            if not verdict['reference_check']['passed']:verdict['errors'].append('ANALYTICAL_CROSSCHECK_FAILED')
        verdict['errors']=sorted(set(verdict['errors']));verdict['pending']=sorted(set(verdict['pending']));verdict['status']='failed' if verdict['errors'] else 'unverified' if verdict['pending'] else 'passed'
    statuses=[c['status'] for c in out['cases']];out['mechanical_status']='failed' if 'failed' in statuses else 'unverified' if 'unverified' in statuses else 'passed'
    return out
