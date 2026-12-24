"""Read-only version/applicability audit for externally produced M4 evidence.

Existing mechanics contracts own numerical engineering acceptance. This adapter
does not solve, change studies, or promote a historical benchmark to engineering.
"""
from pathlib import Path
from . import workflow_runner as w

ROLES={'fixture.sldasm','housing.sldprt','shaft.sldprt'}


def bound_file(root,binding):
    relative=Path(binding['path']);path=(root/relative).resolve()
    if relative.is_absolute() or not path.is_relative_to(root.resolve()):raise ValueError('EVIDENCE_PATH_BOUNDARY')
    if not path.is_file() or w.sha(path)!=binding['sha256']:raise ValueError('EVIDENCE_FILE_CHANGED')
    return path


def historical_records(audit_path,root=w.ROOT):
    root=Path(root).resolve();history=w.read(audit_path);rows=[]
    if not isinstance(history.get('records'),list) or not 1<=len(history['records'])<=32:
        raise ValueError('BOUNDED_EXTERNAL_RECORDS_REQUIRED')
    seen=set()
    for row in history['records']:
        if row['id'] in seen:raise ValueError('DUPLICATE_EXTERNAL_RECORD_ID')
        seen.add(row['id']);files={k:bound_file(root,row[k]) for k in ('evidence','plan','probe_source')}
        plan=w.read(files['plan']);evidence=w.read(files['evidence'])
        hashes=plan.get('copy_sha256',{})
        if set(hashes)!=ROLES or hashes!=evidence.get('copy_sha256'):
            raise ValueError('EXTERNAL_PLAN_AND_EVIDENCE_VERSION_MISMATCH')
        if any(row.get(k)!=plan.get(k) or row.get(k)!=evidence.get(k)
               for k in ('case','scope','joint_model','material')):
            raise ValueError('EXTERNAL_AUDIT_METADATA_CHANGED')
        if row.get('load_N')!=plan.get('load_N') or plan.get('load_N')!=evidence.get('arguments',{}).get('load'):
            raise ValueError('EXTERNAL_LOAD_BINDING_CHANGED')
        if (row.get('mesh_mm')!=plan.get('mesh_mm') or plan.get('mesh_mm')!=evidence.get('arguments',{}).get('mesh')
                or plan.get('friction')!=evidence.get('friction')
                or evidence.get('source_sha256')!=w.sha(files['probe_source'])):
            raise ValueError('EXTERNAL_MESH_OR_PROBE_BINDING_CHANGED')
        if (row.get('audit')!=evidence.get('audit')
                or row.get('recorded_audit_available')!=isinstance(evidence.get('audit'),dict)):
            raise ValueError('EXTERNAL_RECORDED_AUDIT_CHANGED')
        if row.get('solver_error')!=evidence.get('solver_error') or row.get('stage')!=evidence.get('stage'):
            raise ValueError('EXTERNAL_SOLVER_STATUS_CHANGED')
        source=Path(plan['source']).resolve()
        if not source.is_relative_to(root):raise ValueError('EXTERNAL_SOURCE_PATH_BOUNDARY')
        if any(w.sha(source/name)!=sha for name,sha in hashes.items()):
            raise ValueError('EXTERNAL_ORIGINAL_GEOMETRY_CHANGED')
        rows.append(dict(id=row['id'],case=row['case'],mesh_mm=row['mesh_mm'],scope=row['scope'],
                         stage=row['stage'],solver_error=row['solver_error'],joint_model=row['joint_model'],
                         model_sha256=hashes,material=row['material'],load_N=row['load_N'],
                         recorded_audit_available=row['recorded_audit_available'],
                         record_integrity_verified=True,source_files={k:str(v) for k,v in files.items()}))
    return history,rows


def compare(candidate,record,task):
    current=candidate['model_sha256'];old=record['model_sha256']
    if set(current)!=ROLES or set(old)!=ROLES:raise ValueError('COMPLETE_ASSEMBLY_AND_PART_BINDINGS_REQUIRED')
    matches={name:current[name]==old[name] for name in sorted(ROLES)}
    changed=[name for name,match in matches.items() if not match]
    issues=[]
    if changed:issues.append('MODEL_VERSION_DIFFERS')
    if candidate['id']==record['case'] and changed:issues.append('SAME_LABEL_DOES_NOT_IDENTIFY_SAME_MODEL')
    if record['scope']!='engineering':issues.append('BENCHMARK_SCOPE_NOT_ENGINEERING')
    if record['stage']!='completed' or type(record['solver_error']) is not int or record['solver_error']!=0:
        issues.append('EXTERNAL_SOLVE_NOT_SUCCESSFUL')
    if record.get('recorded_audit_available') is not True:issues.append('HISTORICAL_AUDIT_MISSING')
    if record.get('record_integrity_verified') is not True:issues.append('RECORD_INTEGRITY_NOT_VERIFIED')
    missing=[name for name,value in task['engineering_inputs'].items() if value is None]
    if missing:issues.append('CURRENT_ENGINEERING_INPUTS_MISSING')
    # A static CAD mate between a loose bore and shaft establishes geometry;
    # it does not establish a bonded physical connection for force transfer.
    if record['joint_model']=='bonded':issues.append('BONDED_CONNECTION_NOT_JUSTIFIED_BY_GEOMETRIC_MATES')
    return dict(candidate=candidate['id'],record=record['id'],record_case_label=record['case'],
                file_version_matches=matches,changed_files=changed,issues=issues,
                missing_current_engineering_inputs=missing,
                exact_model_version_match=not changed,
                matching_parts_only=all(matches[name] for name in ('housing.sldprt','shaft.sldprt')) and bool(changed),
                mechanical_inheritance='blocked' if issues else 'requires_independent_mechanical_assessment',
                engineering_accepted=False)


def current_candidates(receipt_path,root=w.ROOT):
    root=Path(root).resolve();receipt=w.read(receipt_path)
    state_path=Path(receipt['state_path']).resolve()
    if not state_path.is_relative_to(root) or w.sha(state_path)!=receipt['state_sha256']:
        raise ValueError('CURRENT_NATIVE_STATE_CHANGED')
    state=w.read(state_path)
    if state['stage']!='completed_static_task_geometry' or receipt['status']!=state['stage']:
        raise ValueError('COMPLETED_CURRENT_GEOMETRY_REQUIRED')
    result=[]
    for row in state['candidates']:
        if row.get('read_only_reopen_verified') is not True or row['task_evaluation']['passed'] is not True:
            raise ValueError('CURRENT_CANDIDATE_NOT_VERIFIED')
        paths={'fixture.sldasm':Path(row['assembly']['saved']).resolve(),
               'housing.sldprt':Path(row['housing']['native']).resolve(),
               'shaft.sldprt':Path(row['shaft']['native']).resolve()}
        hashes={'fixture.sldasm':row['assembly']['sha256'],
                'housing.sldprt':row['housing']['sha256'],'shaft.sldprt':row['shaft']['sha256']}
        for name,path in paths.items():
            if not path.is_relative_to(root) or w.sha(path)!=hashes[name]:raise ValueError('CURRENT_NATIVE_FILE_CHANGED')
            copied=paths['fixture.sldasm'].parent/name
            if w.sha(copied)!=hashes[name]:raise ValueError('DELIVERY_COMPONENT_VERSION_CHANGED')
        result.append(dict(id=row['id'],outer_d_mm=row['outer_d_mm'],model_sha256=hashes))
    return receipt,state,result
