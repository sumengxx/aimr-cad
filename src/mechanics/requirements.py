"""SI linear-static contracts: v1 forces; v2 explicit surface pressure/torque."""
import copy,math,re
from pathlib import Path
from core.workflow_runner import digest,sha,read

class RequirementError(ValueError):pass

def number(value):
    try:return type(value) in (int,float) and math.isfinite(value)
    except OverflowError:return False

def vector(value):return isinstance(value,list) and len(value)==3 and all(number(v) for v in value) and number(math.hypot(*value))
def text(value):return isinstance(value,str) and bool(value.strip())
def hex_hash(value):return isinstance(value,str) and bool(re.fullmatch('[0-9a-f]{64}',value))
def keys(value,allowed,required,label):
    if not isinstance(value,dict) or set(value)-set(allowed) or set(required)-set(value):raise RequirementError('字段缺失或未知: '+label)
def positive(value,label):
    if not number(value) or value<=0:raise RequirementError('必须为有限正数: '+label)
def validate(raw):
    spec=copy.deepcopy(raw)
    keys(spec,('schema_version','id','scope','units','material','cases','policy','source'),('schema_version','id','scope','units','material','cases','policy','source'),'spec')
    if type(spec['schema_version']) is not int or spec['schema_version'] not in (1,2) or spec['units']!='SI' or spec['scope'] not in ('benchmark','engineering'):raise RequirementError('未知版本、单位或范围')
    if not isinstance(spec['id'],str) or not spec['id'].strip() or not isinstance(spec['source'],str) or not spec['source'].strip():raise RequirementError('缺少标识/来源')
    missing=[];material=spec['material']
    if material is None:missing.append('material')
    else:
        keys(material,('id','source','confirmed','model','E_Pa','nu','yield_Pa','density_kg_m3'),('id','source','confirmed','model','E_Pa','nu','yield_Pa','density_kg_m3'),'material')
        if material['model']!='linear_elastic_isotropic':raise RequirementError('当前仅支持线弹性各向同性材料')
        if not text(material['id']) or not text(material['source']) or type(material['confirmed']) is not bool:raise RequirementError('材料需标识、来源及确认状态')
        if not material['confirmed']:missing.append('material.confirmed')
        for k in ('E_Pa','yield_Pa','density_kg_m3'):positive(material[k],k)
        if not number(material['nu']) or not -1<material['nu']<.5:raise RequirementError('泊松比超出稳定线弹性范围')
    if not isinstance(spec['cases'],list):raise RequirementError('cases 应为列表')
    if not spec['cases']:missing.append('load_cases')
    ids=[]
    for case in spec['cases']:
        load_key='force_N' if spec['schema_version']==1 else 'load'
        fields=('id','source','confirmed','analysis',load_key,'fixed_target','load_target','limits');keys(case,fields,fields,'case')
        if case['analysis']!='linear_static':raise RequirementError('当前验收仅支持线性静力；其他分析不可沿用此结论')
        if not text(case['id']) or case['id'] in ids or not text(case['source']) or type(case['confirmed']) is not bool:raise RequirementError('工况标识、来源或确认状态无效')
        ids.append(case['id'])
        if not case['confirmed']:missing.append(case['id']+'.confirmed')
        if case[load_key] is None:missing.append(case['id']+'.'+load_key)
        elif spec['schema_version']==1:
            if not vector(case['force_N']) or math.dist(case['force_N'],[0,0,0])<=0:raise RequirementError('力必须为明确的非零SI向量')
        else:
            from .load_cases import validate as validate_load
            validate_load(case['load'])
        for key in ('fixed_target','load_target'):
            if case[key] is None:missing.append(case['id']+'.'+key)
            elif not isinstance(case[key],str) or not case[key].strip():raise RequirementError('受力/固定实体标识无效')
        if case['fixed_target'] is not None and case['fixed_target']==case['load_target']:raise RequirementError('当前单件基准的固定面不能等于加载面')
        if case['limits'] is None:missing.append(case['id']+'.limits')
        else:
            limits=case['limits'];keys(limits,('source','max_von_mises_Pa','max_displacement_m','min_yield_factor'),('source','max_von_mises_Pa','max_displacement_m','min_yield_factor'),'limits')
            if not text(limits['source']):raise RequirementError('验收限值必须有来源')
            for key in ('max_von_mises_Pa','max_displacement_m','min_yield_factor'):positive(limits[key],key)
    fields=('source','force_balance_relative','convergence_relative','max_jacobian_ratio','min_mesh_levels')+(('zero_force_balance_abs_N',) if spec['schema_version']==2 else ())
    policy=spec['policy'];keys(policy,fields,fields,'policy')
    if spec['schema_version']==2:positive(policy['zero_force_balance_abs_N'],'零合力绝对残差N')
    if not text(policy['source']):raise RequirementError('数值验收策略需要来源')
    for key in ('force_balance_relative','convergence_relative'):
        if not number(policy[key]) or not 0<policy[key]<=.1:raise RequirementError('数值相对误差策略必须在(0,0.1]')
    positive(policy['max_jacobian_ratio'],'max_jacobian_ratio')
    if type(policy['min_mesh_levels']) is not int or policy['min_mesh_levels']<3:raise RequirementError('首批要求至少三档网格')
    return {'spec':spec,'requirements_status':'complete' if not missing else 'pending','missing':missing,'spec_sha256':digest(spec)}

def binding(native,geometry_status,*,build_id,model_kind='part'):
    if geometry_status not in ('passed','failed','unverified'):raise RequirementError('未知几何状态')
    if model_kind not in ('part','assembly'):raise RequirementError('未知模型种类')
    if not text(build_id):raise RequirementError('模型必须绑定构建标识')
    return {'native':str(Path(native).resolve()),'native_sha256':sha(native),'geometry_status':geometry_status,'build_id':build_id,'model_kind':model_kind}

def input_hash(spec,model):return digest({'requirements':validate(spec)['spec'],'model':model})

def assess(spec,model,evidence=None,*,wrenches=None):
    """Never promote analytical references or solver success alone to FEA pass."""
    requirement=validate(spec);findings=[]
    if not isinstance(model,dict):raise RequirementError('模型绑定应为对象')
    result={'requirements_status':requirement['requirements_status'],'geometry_status':model.get('geometry_status','unverified'),
            'mechanical_status':'unverified' if requirement['missing'] else 'not_run','engineering_accepted':False,'scope':spec['scope'],'findings':findings,'cases':[]}
    def issue(code,detail):findings.append({'code':code,'detail':detail})
    if requirement['missing']:issue('INPUT_PENDING',requirement['missing'])
    if spec['schema_version']==2 and not requirement['missing']:
        if not isinstance(wrenches,dict) or set(wrenches)!={c['id'] for c in spec['cases']} or any(not isinstance(v,dict) or not vector(v.get('force_N')) or not vector(v.get('torque_Nm')) or math.hypot(*v['force_N'],*v['torque_Nm'])<=0 for v in (wrenches or {}).values()):issue('WRENCH_UNVERIFIED','表面压力/扭矩需要经已绑定几何解析的全局载荷')
    if model.get('geometry_status')!='passed':issue('GEOMETRY_NOT_PASSED',model.get('geometry_status'))
    if model.get('model_kind')!='part':issue('UNSUPPORTED_MODEL_KIND','M0/M1尚未验收装配力学')
    if not hex_hash(model.get('native_sha256')) or not text(model.get('build_id')) or not text(model.get('native')):issue('INVALID_MODEL_BINDING','模型版本/文件摘要缺失')
    else:
        try:
            if sha(model['native'])!=model['native_sha256']:issue('MODEL_CHANGED','模型文件与绑定摘要不符')
        except (KeyError,OSError):issue('MODEL_UNAVAILABLE','模型不可读或未绑定')
    if evidence is None:
        if findings:result['mechanical_status']='unverified'
        return result
    if findings:result['mechanical_status']='unverified';return result
    if not isinstance(evidence,dict):issue('INVALID_EVIDENCE','结果应为对象');result['mechanical_status']='unverified';return result
    if evidence.get('input_sha256')!=input_hash(spec,model):issue('STALE_ANALYSIS','材料/工况/限值/模型版本已变化')
    if evidence.get('backend')!='solidworks_simulation' or evidence.get('kind')!='finite_element':issue('NOT_FEA_EVIDENCE','解析值、示例或假后端不能替代真实求解')
    rows=evidence.get('cases',[])
    if not isinstance(rows,list) or not all(isinstance(c,dict) and isinstance(c.get('case_id'),str) for c in rows) or len(rows)!=len(spec['cases']) or {c.get('case_id') for c in rows}!={c['id'] for c in spec['cases']}:issue('CASE_SET_MISMATCH','工况缺失、重复或多余')
    if findings:result['mechanical_status']='unverified';return result
    failed=False;unknown=False
    for case in spec['cases']:
        applied_force=case['force_N'] if spec['schema_version']==1 else wrenches[case['id']]['force_N']
        row=next(r for r in rows if r['case_id']==case['id']);errors=[];pending=[];levels=row.get('meshes',[])
        if row.get('solver_status')!='success' or type(row.get('solver_error')) is not int or row['solver_error']!=0:errors.append('SOLVER_FAILED')
        if row.get('setup_verified') is not True:pending.append('SETUP_UNVERIFIED')
        if not isinstance(levels,list) or not all(isinstance(level,dict) for level in levels) or len(levels)<spec['policy']['min_mesh_levels']:pending.append('MESH_LEVELS_MISSING');levels=[]
        for level in levels:
            if type(level.get('mesh_error')) is not int or level['mesh_error']!=0 or type(level.get('solver_error')) is not int or level['solver_error']!=0:errors.append('MESH_OR_SOLVER_FAILED')
            for key in ('max_von_mises_Pa','max_displacement_m','size_m','worst_jacobian'):
                if not number(level.get(key)) or level[key]<=0:pending.append('RESULT_UNAVAILABLE_'+key)
            if not vector(level.get('reaction_force_N')):pending.append('REACTION_UNAVAILABLE')
            else:
                residual=math.hypot(*[a+b for a,b in zip(applied_force,level['reaction_force_N'])]);scale=math.hypot(*applied_force)
                limit=scale*spec['policy']['force_balance_relative'] if scale else spec['policy']['zero_force_balance_abs_N']
                if residual>limit:errors.append('FORCE_IMBALANCE')
            if type(level.get('nodes')) is not int or type(level.get('elements')) is not int or min(level['nodes'],level['elements'])<=0:pending.append('MESH_UNAVAILABLE')
            if number(level.get('worst_jacobian')) and level['worst_jacobian']>spec['policy']['max_jacobian_ratio']:errors.append('MESH_QUALITY_FAILED')
        setups=row.get('setup_readback',[])
        if not isinstance(setups,list) or len(setups)!=len(levels) or not levels:pending.append('SETUP_READBACK_MISSING')
        else:
            expected={'EX':spec['material']['E_Pa'],'NUXY':spec['material']['nu'],'DENS':spec['material']['density_kg_m3'],'SIGYLD':spec['material']['yield_Pa']}
            for setup in setups:
                if not isinstance(setup,dict):pending.append('SETUP_READBACK_MISSING');continue
                props=setup.get('material',{})
                if not isinstance(props,dict) or any(not number(props.get(k)) or abs(props[k]-v)>max(abs(v)*1e-8,1e-12) for k,v in expected.items()):errors.append('MATERIAL_MISMATCH')
                if not vector(setup.get('force_N')) or math.dist(setup['force_N'],applied_force)>1e-8:errors.append('LOAD_MISMATCH')
                if any(type(setup.get(k)) is not int or setup[k]!=0 for k in ('fixed_type','force_unit','analysis_type','mesh_type','material_units','material_model')) or setup.get('targets_verified') is not True:pending.append('BOUNDARY_SETUP_UNVERIFIED')
                if setup.get('fixed_target')!=case['fixed_target'] or setup.get('load_target')!=case['load_target']:errors.append('TARGET_MISMATCH')
                options=setup.get('options',{})
                if not isinstance(options,dict) or type(options.get('solver_type')) is not int or options['solver_type']!=7 or any(options.get(k) is not False for k in ('soft_spring','inertial_relief','large_displacement')) or type(options.get('mesh_quality')) is not int or options['mesh_quality']!=1:pending.append('SOLVER_OPTIONS_UNVERIFIED')
        if levels and not pending:
            if any(b['size_m']>=a['size_m'] or b['nodes']<=a['nodes'] for a,b in zip(levels,levels[1:])):errors.append('MESH_NOT_REFINED')
            a,b=levels[-2:]
            for key in ('max_von_mises_Pa','max_displacement_m'):
                if abs(b[key]-a[key])/max(abs(b[key]),1e-30)>spec['policy']['convergence_relative']:errors.append('NOT_CONVERGED_'+key)
            # A coarse grid failure cannot be hidden by choosing only a finer value.
            for level in levels:
                if level['max_von_mises_Pa']>case['limits']['max_von_mises_Pa']:errors.append('STRESS_LIMIT')
                if level['max_displacement_m']>case['limits']['max_displacement_m']:errors.append('DISPLACEMENT_LIMIT')
                if spec['material']['yield_Pa']/level['max_von_mises_Pa']<case['limits']['min_yield_factor']:errors.append('YIELD_FACTOR_LIMIT')
        artifacts=row.get('artifacts',[])
        if not isinstance(artifacts,list) or not artifacts or any(not isinstance(item,dict) or not text(item.get('path')) or not hex_hash(item.get('sha256')) for item in artifacts):pending.append('RESULT_FILES_MISSING');artifacts=[]
        paths=[item['path'] for item in artifacts]
        if len(paths)!=len(set(paths)):pending.append('DUPLICATE_ARTIFACT')
        if not any(Path(p).suffix.lower()=='.sldprt' for p in paths) or len([p for p in paths if Path(p).suffix.lower()=='.cwr'])<len(levels):pending.append('NATIVE_SOLVER_FILES_MISSING')
        for item in artifacts:
            try:
                if sha(item['path'])!=item['sha256']:pending.append('RESULT_FILE_CHANGED')
            except (OSError,ValueError):pending.append('RESULT_FILE_UNAVAILABLE')
        for level in levels:
            raw_path=level.get('raw_results_path')
            if not text(raw_path) or raw_path not in paths:pending.append('RAW_RESULT_MISSING');continue
            try:
                raw=read(raw_path)
                if not isinstance(raw,dict) or raw.get('stress_unit')!='Pa' or raw.get('displacement_unit')!='m' or raw.get('reaction_force_unit')!='N' or raw.get('reaction_stride')!=9:raise ValueError('units/layout')
                for name,key in (('stress','max_von_mises_Pa'),('displacement','max_displacement_m')):
                    values=raw.get(name)
                    if not isinstance(values,list) or len(values)!=4 or not all(number(v) for v in values) or not number(level.get(key)) or abs(values[3]-level[key])>max(abs(values[3])*1e-10,1e-15):raise ValueError('summary')
                reactions=raw.get('reaction_by_node',[])
                if not isinstance(reactions,list) or not reactions or len(reactions)%9 or not all(number(v) for v in reactions):raise ValueError('reaction layout')
                actual=[math.fsum(reactions[j+i] for j in range(0,len(reactions),9)) for i in (1,2,3)]
                if not vector(level.get('reaction_force_N')) or math.dist(actual,level['reaction_force_N'])>1e-7:raise ValueError('reaction summary')
            except (OSError,ValueError,TypeError,KeyError,OverflowError):pending.append('RAW_RESULT_INCONSISTENT')
        status='failed' if errors else 'unverified' if pending else 'passed';failed|=bool(errors);unknown|=bool(pending)
        result['cases'].append({'id':case['id'],'status':status,'errors':sorted(set(errors)),'pending':sorted(set(pending))})
    result['mechanical_status']='failed' if failed else 'unverified' if unknown else 'passed'
    result['engineering_accepted']=spec['scope']=='engineering' and result['mechanical_status']=='passed'
    return result
