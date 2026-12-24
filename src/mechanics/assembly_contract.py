"""M3 bounded assembly contract; independent geometry, unilateral load path and SI results."""
import math,re
from pathlib import Path
from core import workflow_runner as w,schema
from . import requirements as r,single_part

RECIPE='guided_two_blocks_v1'
OPTIONS={'solver_type':7,'soft_spring':False,'inertial_relief':False,'large_displacement':False,'mesh_quality':1,'mesher_type':0,'contact_accuracy':True,'penalty_scale':1.}

def source_files():
    out=w.sources()
    for name in ('run_m3.py','tools/run_m3_live.py'):
        out[name]=w.sha(w.ROOT/name)
    return out

def prepare(path):
    path=single_part.project_path(str(path));c=w.read(path)
    fields=('schema_version','recipe','scope','source','reference','components','material','cases','mesh_sizes_mm','policy','limits','simulation_session_policy')
    r.keys(c,fields,fields,'M3')
    if type(c['schema_version']) is not int or c['schema_version']!=1 or c['recipe']!=RECIPE or c['scope']!='benchmark' or not r.text(c['source']) or c['simulation_session_policy']!='reload_when_no_documents':raise ValueError('M3仅支持有来源的受控双柱装配及空文档隔离')
    refpath=single_part.project_path(c['reference']);ref=w.read(refpath)
    if ref.get('recipe')!=RECIPE or ref.get('units')!='SI' or ref.get('dimensions_m')!=[.01,.01,.02] or ref.get('origins_m')!={'lower':[0,0,0],'upper':[0,0,.02]}:raise ValueError('独立双柱图纸参考不完整/不支持')
    drawing=single_part.project_path(ref['drawing']['path'])
    if w.sha(drawing)!=ref['drawing']['sha256']:raise ValueError('独立图纸来源变化')
    files=[path,refpath,drawing];instructions={}
    if not isinstance(c['components'],list) or len(c['components'])!=2 or [x.get('id') for x in c['components']]!=['lower','upper']:raise ValueError('必须独立 lower/upper 两零件')
    for comp in c['components']:
        r.keys(comp,('id','instruction','translation_m'),('id','instruction','translation_m'),'component')
        if not r.vector(comp['translation_m']):raise ValueError('组件平移必须有限SI向量')
        p=single_part.project_path(comp['instruction']);files.append(p);instructions[comp['id']]=schema.validate_instruction(w.read(p))
    # Reuse the existing material/limit validators without inventing physical loads.
    m=c['material'];r.keys(m,('id','source','confirmed','model','E_Pa','nu','yield_Pa','density_kg_m3'),('id','source','confirmed','model','E_Pa','nu','yield_Pa','density_kg_m3'),'material')
    if m['confirmed'] is not True or m['model']!='linear_elastic_isotropic' or not r.number(m['nu']) or m['nu']!=0 or not r.text(m['id']) or not r.text(m['source']):raise ValueError('本基准明确要求已确认的合成ν=0线弹性材料')
    for k in ('E_Pa','yield_Pa','density_kg_m3'):r.positive(m[k],k)
    limits=c['limits'];fields=('source','max_von_mises_Pa','max_displacement_m','min_yield_factor');r.keys(limits,fields,fields,'limits')
    if not r.text(limits['source']):raise ValueError('限值缺少来源')
    for k in fields[1:]:r.positive(limits[k],k)
    p=c['policy'];fields=('source','relative','displacement_abs_m','zero_force_abs_N','zero_stress_abs_Pa','moment_abs_Nm','max_jacobian_ratio');r.keys(p,fields,fields,'policy')
    if not r.text(p['source']):raise ValueError('策略缺少来源')
    for k in fields[1:]:r.positive(p[k],k)
    if p['relative']>.02 or p['displacement_abs_m']>2e-8 or p['zero_force_abs_N']>.1 or p['zero_stress_abs_Pa']>1000 or p['moment_abs_Nm']>.001 or p['max_jacobian_ratio']>10:raise ValueError('不得放宽首批基准验收界限')
    sizes=c['mesh_sizes_mm']
    if not isinstance(sizes,list) or len(sizes)!=3 or not all(r.number(v) and v>0 for v in sizes) or any(b>=a for a,b in zip(sizes,sizes[1:])):raise ValueError('需三档严格递减网格')
    cases=c['cases'];ids=set()
    if not isinstance(cases,list) or not cases:raise ValueError('需要明确工况')
    for case in cases:
        fields=('id','source','confirmed','connection','drive_m');r.keys(case,fields,fields,'case')
        if not isinstance(case['id'],str) or not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,47}',case['id']) or case['id'] in ids or not r.text(case['source']) or case['confirmed'] is not True:raise ValueError('工况ID/来源/确认无效')
        ids.add(case['id'])
        if case['connection'] not in ('bonded','no_penetration','free') or not r.number(case['drive_m']) or not 0<abs(case['drive_m'])<=1e-5:raise ValueError('只允许受控连接与明确小位移')
    data={'config':c,'reference':ref,'instructions':instructions,'files':[{'path':str(p),'sha256':w.sha(p)} for p in files],'sources':source_files()};data['fingerprint']=w.digest(data);return data

def verify_inputs(inputs):
    errors=[]
    if w.digest({k:v for k,v in inputs.items() if k!='fingerprint'})!=inputs.get('fingerprint'):errors.append('INPUT_RECEIPT_CHANGED')
    for f in inputs.get('files',[]):
        try:
            if w.sha(f['path'])!=f['sha256']:errors.append('INPUT_CHANGED')
        except OSError:errors.append('INPUT_UNAVAILABLE')
    if inputs.get('sources')!=source_files():errors.append('SOURCE_CHANGED')
    return errors

def transform(origin):return [1.,0,0,0,1.,0,0,0,1.,*origin,1.,0,0,0]

def geometry_errors(snapshot,inputs):
    errors=[];rows=snapshot.get('components',[])
    if len(rows)!=2 or {r.get('id') for r in rows}!={'lower','upper'}:return ['COMPONENT_SET_MISMATCH']
    for row in rows:
        origin=inputs['reference']['origins_m'][row['id']]
        if len(row.get('transform',[]))!=16 or any(not r.number(a) or abs(a-b)>1e-9 for a,b in zip(row.get('transform',[]),transform(origin))):errors.append('COMPONENT_TRANSFORM_MISMATCH')
        if row.get('body_count')!=1 or row.get('faces')!=6 or row.get('planar_faces')!=6 or row.get('edge_count')!=12:errors.append('COMPONENT_TOPOLOGY_MISMATCH')
        expected=[-.005,-.005,0,.005,.005,.02]
        if len(row.get('local_bounds_m',[]))!=6 or any(abs(a-b)>1e-8 for a,b in zip(row.get('local_bounds_m',[]),expected)):errors.append('COMPONENT_DIMENSION_MISMATCH')
        if not r.number(row.get('volume_m3')) or abs(row['volume_m3']-2e-6)>2e-12:errors.append('COMPONENT_VOLUME_MISMATCH')
        if row.get('suppressed') is not False or row.get('fixed') is not True:errors.append('COMPONENT_POSITION_UNVERIFIED')
        proofs=row.get('face_proofs',{})
        if set(proofs)!={'x+','x-','y+','y-','z+','z-'}:errors.append('COMPONENT_FACES_UNVERIFIED')
        else:
            for key,f in proofs.items():
                axis='xyz'.index(key[0]);normal=[0.,0.,0.];normal[axis]=1. if key[1]=='+' else -1.;box=expected.copy();box[axis]=box[axis+3]=expected[axis+(3 if key[1]=='+' else 0)]
                if f.get('normal')!=normal or not r.number(f.get('area_m2')) or abs(f['area_m2']-(.0001 if axis==2 else .0002))>1e-10 or len(f.get('box_m',[]))!=6 or any(abs(a-b)>1e-8 for a,b in zip(f.get('box_m',[]),box)):errors.append('COMPONENT_FACE_MISMATCH')
    return sorted(set(errors))

def reference(case,c):
    u=case['drive_m'];opening=case['connection']=='no_penetration' and u>0
    stress=0. if opening else abs(u)*c['material']['E_Pa']/.04
    force=stress*.0001
    return {'opening':opening,'stress_Pa':stress,'bottom_Fz_N':0. if opening else -math.copysign(force,u),'top_Fz_N':0. if opening else math.copysign(force,u),'lower_u_m':0. if opening else u/2,'upper_u_m':u if opening else u/2,'gap_m':u if opening else 0.}

def points(values,stride):
    if not isinstance(values,list) or not values or len(values)%stride or not all(r.number(v) for v in values):raise ValueError('节点数组布局/数值无效')
    out={}
    for i in range(0,len(values),stride):
        n=values[i]
        if n<=0 or n!=int(n) or n in out:raise ValueError('节点ID重复或无效')
        out[n]=values[i+1:i+stride]
    return out

def pair_interface_nodes(lower,upper,mode):
    a,b=points(lower,4),points(upper,4)
    def grid(nodes):
        out={}
        for node,xyz in nodes.items():
            key=tuple(round(v,8) for v in xyz)
            if key in out:raise ValueError('界面重叠节点无法唯一配对')
            out[key]=(node,xyz)
        return out
    aa,bb=grid(a),grid(b)
    if set(aa)!=set(bb) or not aa:raise ValueError('接触界面没有一一匹配的网格节点')
    distance=max(math.dist(aa[k][1],bb[k][1]) for k in aa)
    if distance>5e-9:raise ValueError('接触配对节点位置不符')
    if mode=='bonded' and set(a)!=set(b):raise ValueError('兼容粘结没有共享节点')
    if mode=='no_penetration' and set(a)&set(b):raise ValueError('单边接触错误地共享了节点')
    return {'count':len(a),'max_distance_m':distance,'shared':mode=='bonded'}

def raw_metrics(raw):
    if raw.get('units')!={'stress':'Pa','displacement':'m','force':'N','moment':'Nm','coordinate':'m'}:raise ValueError('结果单位不符')
    reactions=points(raw['reaction_by_node'],9);boundaries=raw['boundaries'];sets={k:points(v['nodes'],4) for k,v in boundaries.items()};all_points={}
    for group in sets.values():
        for n,p in group.items():
            if n in all_points and math.dist(all_points[n],p)>1e-9:raise ValueError('节点坐标不一致')
            all_points[n]=p
    if not set(all_points)<=set(reactions):raise ValueError('缺失边界节点反力')
    sums={key:[math.fsum(reactions[n][i] for n in ns) for i in (0,1,2)] for key,ns in sets.items()}
    support=set().union(*(set(sets[k]) for k in ('bottom','top','guides')))
    outside=math.fsum(math.hypot(*v[:3]) for n,v in reactions.items() if n not in support)
    if any(math.hypot(*v[4:7])>1e-8 for n,v in reactions.items() if n not in support):raise ValueError('非约束节点出现未解释的节点力矩')
    moment=[[],[],[]]
    for n in support:
        f=reactions[n];value=single_part.cross(all_points[n],f[:3])
        for j in range(3):moment[j].append(value[j]+f[4+j])
    total=[math.fsum(v[i] for v in reactions.values()) for i in range(3)]
    axial_support=set(sets['bottom'])|set(sets['top'])
    guide_l1=math.fsum(math.hypot(*reactions[n][:2],*([reactions[n][2]] if n not in axial_support else [])) for n in sets['guides'])
    uz={}
    for k in ('bottom','top','interface_lower','interface_upper'):
        values=points(boundaries[k]['u_z'],2)
        if set(values)!=set(sets[k]):raise ValueError('界面位移节点与几何节点不对应')
        uz[k]=[v[0] for v in values.values()]
    stress=raw['stress'];disp=raw['displacement']
    if not isinstance(stress,list) or not isinstance(disp,list) or len(stress)!=4 or len(disp)!=4 or not all(r.number(v) for v in stress+disp) or stress[3]<0 or disp[3]<0:raise ValueError('应力/位移极值无效')
    gap=[min(uz['interface_upper'])-max(uz['interface_lower']),max(uz['interface_upper'])-min(uz['interface_lower'])]
    return {'stress_Pa':stress[3],'displacement_m':disp[3],'reaction_N':total,'moment_Nm':[math.fsum(v) for v in moment],'boundary_reactions_N':sums,'guide_l1_N':guide_l1,'free_reaction_l1_N':outside,'u_z':uz,'gap_bounds_m':gap}

def setup_errors(setup,case,inputs):
    errors=[];c=inputs['config']
    if setup.get('options')!=OPTIONS or setup.get('analysis_type')!=0 or setup.get('mesh_type')!=0:errors.append('SOLVER_OPTIONS_UNVERIFIED')
    if geometry_errors(setup.get('assembly',{}),inputs):errors.append('ANALYSIS_ASSEMBLY_MISMATCH')
    if setup.get('global_contact')!=[0,0] or setup.get('component_contact_count')!=1 or setup.get('component_contacts')!=[{'type':0,'option':0,'global':True,'state':0}]:errors.append('GLOBAL_CONTACT_MISMATCH')
    props={'EX':c['material']['E_Pa'],'NUXY':0.,'DENS':c['material']['density_kg_m3'],'SIGYLD':c['material']['yield_Pa']}
    mats=setup.get('materials',{})
    if set(mats)!={'lower','upper'} or any(v!={'unit':0,'model':0,'properties':props} for v in mats.values()):errors.append('COMPONENT_MATERIAL_MISMATCH')
    if setup.get('bottom_type')!=0 or setup.get('guide_types')!=[3]*4 or setup.get('top_type')!=5 or setup.get('top_unit')!=2 or setup.get('top_translation')!=[False,False,True,0.,0.,case['drive_m']] or setup.get('top_reverse')!=[False,False,case['drive_m']<0,False,False,False]:errors.append('BOUNDARY_SETUP_MISMATCH')
    contact=setup.get('contact')
    if case['connection'] in ('bonded','no_penetration','free'):
        expected={'type':{'bonded':1,'no_penetration':0,'free':3}[case['connection']],'options':2 if case['connection']=='bonded' else 0,'friction':False,'coefficient':0.,'state':0,'source_count':1,'target_count':1,'source_component':'lower','source_face':'z+','target_component':'upper','target_face':'z-'}
        if contact!=expected or setup.get('contact_set_count')!=1:errors.append('CONTACT_TYPE_MISMATCH')
        entities=setup.get('contact_entities',{})
        if not isinstance(entities,dict) or set(entities)!={'source','target'}:errors.append('CONTACT_ENTITIES_UNVERIFIED')
        else:
            for role,name,normal in [('source','lower',[0,0,1]),('target','upper',[0,0,-1])]:
                entity=entities[role]
                if type(entity.get('selection_type_raw')) is not int or not entity.get('actual_reference') or entity.get('actual_reference')!=entity.get('expected_reference') or entity.get('component')!=name or entity.get('normal')!=normal:errors.append('CONTACT_ENTITIES_UNVERIFIED')
    if setup.get('targets_verified') is not True:errors.append('TARGETS_UNVERIFIED')
    isolation=setup.get('isolation',{})
    if isolation.get('policy')!='reload_when_no_documents' or isolation.get('unload_status')!=0 or isolation.get('load_status') not in (0,2):errors.append('SESSION_ISOLATION_UNVERIFIED')
    return errors

def level_errors(level,raw,case,inputs):
    c=inputs['config'];p=c['policy'];ref=reference(case,c);errors=[];m=raw_metrics(raw)
    if level.get('metrics')!=m:errors.append('RAW_SUMMARY_MISMATCH')
    if case['connection'] in ('bonded','no_penetration'):
        try:
            pairing=pair_interface_nodes(raw['boundaries']['interface_lower']['nodes'],raw['boundaries']['interface_upper']['nodes'],case['connection'])
            if level.get('setup',{}).get('node_pairing')!=pairing:errors.append('CONTACT_NODE_PAIRING_MISMATCH')
        except ValueError:errors.append('CONTACT_NODE_PAIRING_MISMATCH')
    for key,z in [('bottom',0.),('top',.04),('interface_lower',.02),('interface_upper',.02)]:
        for point in points(raw['boundaries'][key]['nodes'],4).values():
            if abs(point[2]-z)>5e-9 or any(abs(v)>.005000005 for v in point[:2]):errors.append('BOUNDARY_NODE_POSITION_MISMATCH')
    for x,y,z in points(raw['boundaries']['guides']['nodes'],4).values():
        if min(abs(abs(x)-.005),abs(abs(y)-.005))>5e-9 or not -5e-9<=z<=.040000005:errors.append('GUIDE_NODE_POSITION_MISMATCH')
    def near(value,expected,absolute):return abs(value-expected)<=max(abs(expected)*p['relative'],absolute)
    if not near(m['stress_Pa'],ref['stress_Pa'],p['zero_stress_abs_Pa']):errors.append('ANALYTIC_STRESS_MISMATCH')
    if not near(m['boundary_reactions_N']['bottom'][2],ref['bottom_Fz_N'],p['zero_force_abs_N']) or not near(m['boundary_reactions_N']['top'][2],ref['top_Fz_N'],p['zero_force_abs_N']):errors.append('LOAD_PATH_MISMATCH')
    if math.hypot(*m['reaction_N'])>p['zero_force_abs_N']:errors.append('FORCE_IMBALANCE')
    if math.hypot(*m['moment_Nm'])>p['moment_abs_Nm']:errors.append('MOMENT_IMBALANCE')
    if m['guide_l1_N']>p['zero_force_abs_N'] or m['free_reaction_l1_N']>p['zero_force_abs_N']:errors.append('UNEXPLAINED_REACTION')
    for key,expected in [('bottom',0.),('top',case['drive_m']),('interface_lower',ref['lower_u_m']),('interface_upper',ref['upper_u_m'])]:
        if any(abs(v-expected)>p['displacement_abs_m'] for v in m['u_z'][key]):errors.append('INTERFACE_DISPLACEMENT_MISMATCH')
    if any(abs(g-ref['gap_m'])>p['displacement_abs_m'] for g in m['gap_bounds_m']):errors.append('CONTACT_GAP_MISMATCH')
    if case['connection']=='no_penetration':
        force=abs(ref['bottom_Fz_N']);f=[]
        for key,sign in [('interface_lower',-1),('interface_upper',1)]:
            v=raw['boundaries'][key].get('contact_force_N')
            if not isinstance(v,list) or len(v)!=4 or not all(r.number(n) for n in v):errors.append('CONTACT_FORCE_UNVERIFIED');continue
            if not near(v[2],sign*force,p['zero_force_abs_N']) or math.hypot(*v[:2])>p['zero_force_abs_N'] or abs(v[3]-math.hypot(*v[:3]))>1e-5:errors.append('CONTACT_FORCE_MISMATCH')
            f.append(v[:3])
        if len(f)==2 and math.hypot(*[a+b for a,b in zip(*f)])>p['zero_force_abs_N']:errors.append('CONTACT_ACTION_REACTION_MISMATCH')
    else:
        # Bonded contact forces are not exposed by GetContactForcesAndFriction;
        # independently integrate interface internal forces with the free-body API.
        if case['connection']=='bonded':
            for key,sign in [('interface_lower',1),('interface_upper',-1)]:
                f=raw['boundaries'][key].get('freebody')
                expected=sign*ref['top_Fz_N']
                if not isinstance(f,list) or len(f)!=8 or not all(r.number(v) for v in f) or not near(f[2],expected,p['zero_force_abs_N']):errors.append('BONDED_TRANSFER_MISMATCH')
    if case['connection']=='free':errors.append('LOAD_PATH_DISCONNECTED')
    if m['stress_Pa']>c['limits']['max_von_mises_Pa']:errors.append('STRESS_LIMIT')
    if m['displacement_m']>c['limits']['max_displacement_m']:errors.append('DISPLACEMENT_LIMIT')
    if m['stress_Pa'] and c['material']['yield_Pa']/m['stress_Pa']<c['limits']['min_yield_factor']:errors.append('YIELD_FACTOR_LIMIT')
    if type(level.get('nodes')) is not int or type(level.get('elements')) is not int or min(level['nodes'],level['elements'])<=0 or not r.number(level.get('worst_jacobian')) or not 0<level['worst_jacobian']<=p['max_jacobian_ratio']:errors.append('MESH_QUALITY_FAILED')
    return sorted(set(errors))

def assess(inputs,geometry,evidence=None):
    findings=verify_inputs(inputs);result={'requirements_status':'complete','geometry_status':geometry.get('geometry_status','unverified'),'mechanical_status':'not_run','engineering_accepted':False,'scope':'benchmark','findings':findings,'cases':[]}
    if geometry.get('input_fingerprint')!=inputs['fingerprint']:findings.append('GEOMETRY_INPUT_MISMATCH')
    for item in geometry.get('artifacts',[]):
        try:
            if w.sha(item['path'])!=item['sha256']:findings.append('GEOMETRY_FILE_CHANGED')
        except OSError:findings.append('GEOMETRY_FILE_UNAVAILABLE')
    if not geometry.get('artifacts') or not any(Path(f['path']).suffix.lower()=='.sldasm' for f in geometry.get('artifacts',[])):findings.append('ASSEMBLY_NATIVE_MISSING')
    if geometry_errors(geometry.get('snapshot',{}),inputs) or result['geometry_status']!='passed':findings.append('GEOMETRY_NOT_PASSED')
    if findings:result['mechanical_status']='unverified';return result
    if evidence is None:return result
    if evidence.get('backend')!='solidworks_simulation' or evidence.get('kind')!='finite_element' or evidence.get('input_fingerprint')!=inputs['fingerprint'] or evidence.get('geometry_sha256')!=w.digest(geometry):findings.append('STALE_OR_INVALID_ANALYSIS')
    rows=evidence.get('cases',[]);cases=inputs['config']['cases']
    if not isinstance(rows,list) or len(rows)!=len(cases) or {x.get('case_id') for x in rows}!={x['id'] for x in cases}:findings.append('CASE_SET_MISMATCH')
    if findings:result['mechanical_status']='unverified';return result
    for case in cases:
        row=next(x for x in rows if x['case_id']==case['id']);errors=[];pending=[];levels=row.get('meshes',[])
        if row.get('solver_status')!='success' or type(row.get('solver_error')) is not int or row['solver_error']!=0:pending.append('SOLVER_UNVERIFIED')
        if len(levels)!=3:pending.append('MESH_LEVELS_MISSING')
        for index,level in enumerate(levels):
            artifacts=level.get('artifacts',[]);paths={x['path'] for x in artifacts}
            required={level.get('raw_results_path'),level.get('analysis_native'),*(x.get('path') for x in level.get('dependencies',[]))}
            if not required<=paths or not any(Path(p).suffix.lower()=='.cwr' for p in paths) or len(level.get('dependencies',[]))!=2:pending.append('RESULT_FILES_MISSING')
            if Path(level.get('analysis_native','')).suffix.lower()!='.sldasm':pending.append('ASSEMBLY_NATIVE_MISSING')
            expected_deps={x['id']:x['sha256'] for x in geometry['snapshot']['components']}
            deps=level.get('dependencies',[])
            if {Path(x.get('path','')).stem for x in deps}!=set(expected_deps) or any(x.get('sha256')!=expected_deps.get(Path(x.get('path','')).stem) or x.get('geometry_sha256')!=x.get('sha256') for x in deps):pending.append('ASSEMBLY_DEPENDENCY_MISMATCH')
            for component in level.get('setup',{}).get('assembly',{}).get('components',[]):
                if component.get('sha256')!=expected_deps.get(component.get('id')) or component.get('path') not in {x.get('path') for x in deps}:pending.append('ANALYSIS_REFERENCE_MISMATCH')
            for f in artifacts:
                try:
                    if w.sha(f['path'])!=f['sha256']:pending.append('RESULT_FILE_CHANGED')
                except OSError:pending.append('RESULT_FILE_UNAVAILABLE')
            try:
                raw=w.read(level['raw_results_path']);errors.extend(level_errors(level,raw,case,inputs));errors.extend(setup_errors(level['setup'],case,inputs))
                if type(level.get('solver_error')) is not int or level['solver_error']!=0 or level.get('size_mm')!=inputs['config']['mesh_sizes_mm'][index]:pending.append('SOLVER_MESH_UNVERIFIED')
            except (OSError,ValueError,KeyError,TypeError,OverflowError):pending.append('RAW_OR_SETUP_UNVERIFIED')
        if len(levels)==3:
            if any(b['nodes']<=a['nodes'] for a,b in zip(levels,levels[1:])):errors.append('MESH_NOT_REFINED')
            a,b=levels[-2:];p=inputs['config']['policy']
            for key,tol in [('stress_Pa',p['zero_stress_abs_Pa']),('displacement_m',p['displacement_abs_m'])]:
                x,y=a['metrics'][key],b['metrics'][key]
                if abs(y-x)>max(abs(y)*p['relative'],tol):errors.append('NOT_CONVERGED_'+key)
            for boundary in ('bottom','top'):
                x,y=a['metrics']['boundary_reactions_N'][boundary][2],b['metrics']['boundary_reactions_N'][boundary][2]
                if abs(y-x)>max(abs(y)*p['relative'],p['zero_force_abs_N']):errors.append('NOT_CONVERGED_TRANSFER')
        status='failed' if errors else 'unverified' if pending else 'passed';result['cases'].append({'id':case['id'],'status':status,'errors':sorted(set(errors)),'pending':sorted(set(pending))})
    result['mechanical_status']='failed' if any(x['status']=='failed' for x in result['cases']) else 'unverified' if any(x['status']=='unverified' for x in result['cases']) else 'passed'
    return result
