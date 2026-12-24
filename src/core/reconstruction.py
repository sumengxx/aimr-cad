"""One JSON contract for drawing-derived recipes and independent acceptance tables."""
import ntpath
import os
import re
import shutil
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path, PureWindowsPath
from . import drawing_requirements as dr,workflow_runner as w,schema,compiler,drawing_audit,task_requirements
from validation.engine import validate_compliance


WORKSPACE_ENV = 'AIMR_USER_WORKSPACE'
_AGENT_WORKSPACE = ContextVar('aimr_agent_workspace', default=None)
_REPO_INPUTS = frozenset({'examples', 'output', 'requirements', '练习', '竞赛图纸'})
_SENSITIVE_SUFFIXES = {'.key', '.pem', '.pfx', '.p12', '.bin'}
_WINDOWS_RESERVED = getattr(ntpath, 'isreserved', lambda name: PureWindowsPath(name).is_reserved())


def _check_path_parts(path):
    # Check the Windows spelling too, so a saved plan has the same policy on both hosts.
    windows = PureWindowsPath(path)
    if windows.drive.startswith(('\\\\?\\', '\\\\.\\')):
        raise ValueError('UNSAFE_PATH_COMPONENT')
    parts = windows.parts[1:] if windows.anchor else windows.parts
    for part in parts:
        name = part.casefold()
        if (name == '..' or ':' in name or name.endswith((' ', '.'))
                or _WINDOWS_RESERVED(part)):
            raise ValueError('UNSAFE_PATH_COMPONENT')
        if (name == '.env' or name.startswith('.env.') or name in {'.git', '.aws', '.codex', '.agents', 'settings.bin'}
                or name in _SENSITIVE_SUFFIXES or PureWindowsPath(name).suffix in _SENSITIVE_SUFFIXES):
            raise ValueError('PROTECTED_FILE')


def bounded_path(base, path):
    """Validate both the supplied path and its resolved target before use."""
    base = Path(base)
    raw = Path(path)
    _check_path_parts(raw)
    if raw.anchor and not raw.is_absolute():
        raise ValueError('INPUT_PATH_BOUNDARY')
    candidate = base / raw
    value = candidate.resolve()
    _check_path_parts(value)
    if not candidate.is_relative_to(base) or not value.is_relative_to(base):
        raise ValueError('INPUT_PATH_BOUNDARY')
    return value


def authorized_workspace(value=None):
    raw = value if value is not None else os.environ.get(WORKSPACE_ENV)
    if raw is None or raw == '':
        return None
    _check_path_parts(Path(raw))
    path = Path(raw).resolve(strict=True)
    _check_path_parts(path)
    root = w.ROOT.resolve()
    if not path.is_dir() or root.is_relative_to(path) or (
            path.is_relative_to(root) and not path.is_relative_to(root / 'output')):
        raise ValueError('INVALID_AIMR_USER_WORKSPACE: choose a user project directory')
    return path


@contextmanager
def agent_workspace(workspace=None):
    if workspace is None and _AGENT_WORKSPACE.get() is not None:
        yield
        return
    token = _AGENT_WORKSPACE.set((authorized_workspace(workspace),))
    try:
        yield
    finally:
        _AGENT_WORKSPACE.reset(token)


def user_workspace():
    context = _AGENT_WORKSPACE.get()
    return context[0] if context is not None else authorized_workspace()


def workspace_path(path):
    raw = Path(path)
    _check_path_parts(raw)
    root = w.ROOT.resolve()
    workspace = user_workspace()
    restricted = _AGENT_WORKSPACE.get() is not None or workspace is not None or os.environ.get('AIMR_AGENT_PREFLIGHT') == '1'
    if not restricted:
        return bounded_path(root, raw)

    # Explicit prefixes avoid ambiguity when both roots contain the same relative name.
    prefix = raw.parts[0] if raw.parts else None
    if prefix in ('@workspace', '@aimr'):
        base = workspace if prefix == '@workspace' else root
        if base is None:
            raise ValueError('AIMR_USER_WORKSPACE_REQUIRED')
        raw = Path(*raw.parts[1:])
        if raw.anchor:
            raise ValueError('INPUT_PATH_BOUNDARY')
        candidate = base / raw
    elif raw.is_absolute():
        candidate = raw
    else:
        if raw.anchor or not raw.parts:
            raise ValueError('INPUT_PATH_BOUNDARY')
        candidate = (root if prefix in _REPO_INPUTS else workspace or root) / raw

    if workspace is not None and candidate.is_relative_to(workspace):
        return bounded_path(workspace, candidate)
    for folder in _REPO_INPUTS:
        base = root / folder
        if candidate.is_relative_to(base):
            return bounded_path(base, candidate)
    raise ValueError('INPUT_PATH_BOUNDARY')


def _ray_origin_warnings(normalized,spec):
    """Advisory only: positive-feature union bounds are not actual body bounds."""
    bounds=compiler.union_bounds_mm(compiler.static_states(normalized['features']))
    if bounds is None:return []
    warnings=[]
    for check in spec['checks']:
        if check['metric']!='ray_group':continue
        for index,probe in enumerate(check['probes']):
            origin=probe['origin_mm']
            if all(bounds[i]-1e-4<=origin[i]<=bounds[i+3]+1e-4 for i in range(3)):
                warnings.append(dict(code='RAY_ORIGIN_IN_ESTIMATED_BODY_ENVELOPE',
                    check_id=check['id'],probe_index=index,origin_mm=list(origin),
                    estimated_bounds_mm=list(bounds),
                    scope='Advisory positive-feature union; gaps, cuts and later features are not resolved. '
                          'Native rays still require an origin outside every actual body envelope.'))
    return warnings


def _verify_drawing_sources(sources):
    bindings = {}
    for row in sources:
        path = workspace_path(row['path'])
        digest = w.sha(path)
        if digest != row['sha256']:
            raise ValueError('DRAWING_SOURCE_CHANGED: ' + str(path))
        bindings[str(path)] = digest
    return bindings


def _assess_workspace_task(contract, audit, audit_result):
    """Adapt source-bound v3 task lengths to the existing exact drawing solver."""
    task = task_requirements
    fields = {'version', 'id', 'task', 'scope', 'unit', 'unit_evidence', 'sources', 'dimensions', 'equations'}
    if (not isinstance(contract, dict) or set(contract) != fields
            or type(contract['version']) is not int or contract['version'] != 1 or not task._text(contract['id'])
            or contract['task'] != 'drawing_reconstruction' or contract['scope'] != 'linear_lengths'):
        raise ValueError('EXPLICIT_DRAWING_TASK_REQUIREMENTS_CONTRACT_REQUIRED')
    unit = contract['unit']
    if unit is not None and (not isinstance(unit, str) or unit not in task.UNITS):
        raise ValueError('UNSUPPORTED_TASK_LENGTH_UNIT')
    sources = contract['sources']
    if not isinstance(sources, list) or not 1 <= len(sources) <= 16:
        raise ValueError('TASK_SOURCES_REQUIRED')
    declared = set()
    for row in sources:
        if (not isinstance(row, dict) or set(row) != {'path', 'sha256'} or not task._text(row['path'])
                or not isinstance(row['sha256'], str) or not re.fullmatch('[a-f0-9]{64}', row['sha256'])):
            raise ValueError('INVALID_TASK_SOURCE')
        declared.add(row['path'])
    bindings = _verify_drawing_sources(sources)
    if len(bindings) != len(sources):
        raise ValueError('TASK_SOURCE_BOUNDARY_OR_DUPLICATE')

    def require_provenance(row, fields):
        if (not isinstance(row, dict) or set(row) != fields | {'source', 'evidence'}
                or not isinstance(row['source'], str) or row['source'] not in declared or not task._text(row['evidence'])):
            raise ValueError('TASK_SOURCE_AND_EVIDENCE_REQUIRED')

    evidence = contract['unit_evidence']
    if unit is None:
        if evidence is not None:
            raise ValueError('UNKNOWN_UNIT_CANNOT_HAVE_CONFIRMATION')
    else:
        require_provenance(evidence, set())

    dimensions = task._rows(contract['dimensions'], 'DIMENSIONS', 128)
    equations = contract['equations']
    if not isinstance(equations, list) or len(equations) > 256:
        raise ValueError('INVALID_TASK_EQUATIONS')
    equations = task._rows(equations, 'EQUATIONS', 256) if equations else {}
    solver_dims, ambiguous = {}, []
    for key, row in dimensions.items():
        status = row.get('status')
        if status not in ('known', 'derived', 'unknown', 'ambiguous'):
            raise ValueError('EXPLICIT_TASK_DIMENSION_STATUS_REQUIRED')
        extra = {'value'} if status == 'known' else {'alternatives'} if status == 'ambiguous' else set()
        require_provenance(row, {'id', 'status'} | extra)
        if status == 'known':
            solver_dims[key] = dict(kind='given', value_mm=task._number(row['value']))
        else:
            solver_dims[key] = dict(kind='unknown')
        if status == 'ambiguous':
            values = row['alternatives']
            if (not isinstance(values, list) or not 2 <= len(values) <= 16
                    or len(set(task._number(v) for v in values)) != len(values)):
                raise ValueError('DISTINCT_AMBIGUOUS_ALTERNATIVES_REQUIRED')
            ambiguous.append(key)

    solver_eqs = {}
    for key, row in equations.items():
        require_provenance(row, {'id', 'coefficients', 'constant'})
        coefs = row['coefficients']
        if not isinstance(coefs, dict) or not coefs or set(coefs) - set(dimensions):
            raise ValueError('INVALID_TASK_LINEAR_EQUATION')
        coefs = {name: task._number(value) for name, value in coefs.items()}
        if not any(coefs.values()):
            raise ValueError('INVALID_TASK_LINEAR_EQUATION')
        solver_eqs[key] = dict(coefficients=coefs, constant_mm=task._number(row['constant']))

    issues = ['AMBIGUOUS_DIMENSIONS'] if ambiguous else []
    closure = None
    if unit is None:
        issues.append('UNIT_UNCONFIRMED')
    else:
        closure = drawing_audit.solve(solver_dims, solver_eqs)
        for row in closure['dimensions'].values():
            if row['status'] == 'SOLVED_UNIQUE':
                exact = task.Fraction(row['exact_mm']) * task.UNITS[unit]
                row.update(exact_mm=str(exact), value_mm=float(exact))
        for row in closure['contradictions']:
            row['residual_mm'] = str(task.Fraction(row['residual_mm']) * task.UNITS[unit])
        if closure['status'] != 'SOLVED_UNIQUE':
            issues.append(closure['status'])
        closure['scope'] = 'Exact linear length equalities converted from ' + unit + ' to mm.'
    result = dict(id=contract['id'], task=contract['task'], source_unit=unit, ready=not issues,
                  issues=issues, declared_statuses={key: row['status'] for key, row in dimensions.items()},
                  ambiguous_dimensions=ambiguous, solver=closure, input_bindings=bindings,
                  scope='Declared linear lengths only; source transcription and unit evidence need independent review.',
                  geometry_verified=False, engineering_accepted=False)
    resolved_audit = {**audit, 'sources': [{**row, 'path': str(workspace_path(row['path']))}
                                         for row in audit['sources']]}
    return task.bind_drawing(result, resolved_audit, audit_result)


def load_batch(path):
    path=workspace_path(path);data=w.read(path)
    if set(data)!={'schema_version','id','scope','assessment','items'} or data['schema_version'] not in (1,2,3):
        raise ValueError('INVALID_RECONSTRUCTION_BATCH')
    if data['scope']!='nominal_drawing_geometry' or data['assessment'] not in ('known_reference_transfer','unseen_drawing_trial'):
        raise ValueError('EXPLICIT_GEOMETRY_SCOPE_REQUIRED')
    if not isinstance(data['items'],list) or not 1<=len(data['items'])<=16:raise ValueError('BATCH_LIMIT_16')
    seen=set();items=[];bindings={str(path):w.sha(path)}
    for item in data['items']:
        fields={'id','role','requirements_file','instruction'}
        if data['schema_version']>=2:fields.add('drawing_audit_file')
        if data['schema_version']==3:fields.add('task_requirements_file')
        if set(item)!=fields:raise ValueError('INVALID_RECONSTRUCTION_ITEM')
        key=item['id']
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}',key) or key in seen:
            raise ValueError('INVALID_OR_DUPLICATE_ITEM_ID')
        seen.add(key)
        if item['role'] not in ('reference','negative_control'):raise ValueError('INVALID_ITEM_ROLE')
        req_path = workspace_path(item['requirements_file'])
        local_requirements = req_path.is_relative_to(w.ROOT)
        if local_requirements:
            spec = dr.load_path(req_path)
            requirement_id = 'file:' + req_path.relative_to(w.ROOT).as_posix()
        else:
            candidate = w.read(req_path)
            key_pattern = r'[A-Za-z][A-Za-z0-9_-]{0,79}'
            if (req_path.suffix.casefold() != '.json' or not isinstance(candidate.get('id'), str)
                    or not re.fullmatch(key_pattern, candidate['id'])):
                raise ValueError('INVALID_EXTERNAL_REQUIREMENTS_ID')
            spec = dr.validate_spec(candidate, candidate['id'])
            # The browser/CLI schema can bind an in-repo table by ID. For an
            # authorized external preflight, bind the loaded table and hash directly.
            requirement_id = None
        source_bindings = _verify_drawing_sources(spec['sources'])
        if item['instruction'].get('requirements_id') not in (None,requirement_id):
            raise ValueError('CONFLICTING_REQUIREMENTS_BINDING')
        instruction = item['instruction']
        draft = (data['schema_version'] == 3 and set(instruction) == {'version', 'unit', 'name', 'features'}
                 and instruction['version'] == '2.0' and instruction['unit'] == 'mm'
                 and isinstance(instruction['name'], str) and bool(instruction['name'].strip())
                 and instruction['features'] == []
                 and any(c['critical'] and c['metric'] == 'manual' for c in spec['checks']))
        normalized = ({**instruction, 'requirements_id': requirement_id} if draft else
                      schema.validate_instruction({**instruction, 'requirements_id': requirement_id}))
        if normalized['version']!='2.0':raise ValueError('V2_RECIPE_REQUIRED')
        checks_by_id={c['id']:c for c in spec['checks']}
        for feature in normalized['features']:
            if feature['op'] not in ('cut_sweep', 'cut_revolve'):continue
            selected=[checks_by_id.get(key) for key in feature['verification_checks']]
            if (any(c is None or not c['critical'] or c['metric'] not in ('ray_group','volume','cylinder') for c in selected)
                    or not any(c and c['metric']=='ray_group' for c in selected)):
                label = 'SWEEP' if feature['op']=='cut_sweep' else 'REVOLVE_CUT'
                raise ValueError(label+'_REQUIRES_INDEPENDENT_CRITICAL_SECTION_CHECKS: '+feature['id'])
        if not draft:
            comp=validate_compliance(normalized)
            if not comp.ok:raise ValueError('COMPLIANCE_REJECTED: '+key)
        blocked=[c['id'] for c in spec['checks'] if c['critical'] and c['metric']=='manual']
        compile_issues=([dict(code='FEATURE_RECIPE_REQUIRED')] if draft else
                        compiler.plan_errors(compiler.compile_plan(normalized)))
        if compile_issues:blocked.append('FEATURE_PLAN_INVALID')
        audit=None;audit_result=None
        task_result=None
        if data['schema_version']>=2:
            audit_path=workspace_path(item['drawing_audit_file']);audit=w.read(audit_path)
            audit_result=drawing_audit.preflight(audit,normalized,spec)
            bindings[str(audit_path)]=w.sha(audit_path)
            if not audit_result['ready']:blocked.append('DRAWING_AUDIT_INCOMPLETE')
        if data['schema_version']==3:
            task_path=workspace_path(item['task_requirements_file'])
            task_contract = w.read(task_path)
            if user_workspace() is not None:
                task_result = _assess_workspace_task(task_contract, audit, audit_result)
            else:
                for source in task_contract.get('sources', []):
                    workspace_path(source['path'])
                task_result=task_requirements.assess(task_contract)
                task_result=task_requirements.bind_drawing(task_result,audit,audit_result)
            bindings[str(task_path)]=w.sha(task_path)
            bindings.update(task_result['input_bindings'])
            if not task_result['ready']:blocked.append('TASK_REQUIREMENTS_NOT_CLOSED')
        bindings[str(req_path)]=w.sha(req_path)
        bindings.update(source_bindings)
        items.append(dict(id=key,role=item['role'],instruction=normalized,requirements=spec,
            requirements_path=str(req_path),preflight_status='blocked_requirements' if blocked else 'ready_for_native',
            unresolved_critical_checks=blocked,preflight_warnings=_ray_origin_warnings(normalized,spec),
            compiler_preflight=dict(ready=not compile_issues,issues=compile_issues),
            drawing_audit=audit,drawing_audit_preflight=audit_result,task_requirements_preflight=task_result))
    return dict(id=data['id'],scope=data['scope'],assessment=data['assessment'],items=items,input_bindings=bindings,
                part_specific_python_required=False,mechanical_status='not_run',engineering_accepted=False)


def prepare_execution(batch, item_ids=None, resume_specs=()):
    """Select work and validate explicit checkpoints before any CAD access."""
    resumes = {}
    for value in resume_specs:
        key, separator, path = value.partition('=')
        if not separator or not key or not path or key in resumes:
            raise ValueError('RESUME_REQUIRES_UNIQUE_ITEM_EQUALS_CHECKPOINT')
        resumes[key] = path
    selected = list(item_ids or resumes or [item['id'] for item in batch['items']])
    known = {item['id'] for item in batch['items']}
    if len(set(selected)) != len(selected) or not set(selected) <= known:
        raise ValueError('UNKNOWN_OR_DUPLICATE_SELECTED_ITEM')
    if not set(resumes) <= set(selected):
        raise ValueError('RESUME_ITEM_NOT_SELECTED')
    result = {**batch, 'items': [], 'input_bindings': dict(batch['input_bindings'])}
    provenance = None
    for original in batch['items']:
        if original['id'] not in selected:
            continue
        item = {**original, 'execution_mode': 'full_build'}
        if item['id'] in resumes:
            from . import artifacts, checkpoints
            if item['preflight_status'] != 'ready_for_native':
                raise ValueError('RESUME_CANNOT_BYPASS_REQUIREMENTS: ' + item['id'])
            path = bounded_path(w.ROOT / 'output/reconstruction', workspace_path(resumes[item['id']]))
            manifest = w.read(path)
            for entry in manifest['files'].values():
                bounded_path(path.parent, entry['path'])
            plan = compiler.compile_plan(item['instruction'])
            if provenance is None:
                provenance = artifacts.code_provenance(w.ROOT)
            bundle = checkpoints.load_checkpoint(path, item['instruction'], plan, provenance)
            manifest = bundle['manifest']
            item.update(resume_from=str(path), execution_mode='checkpoint_resume',
                        resume_plan=dict(after=manifest['after'],
                            reused_feature_ids=manifest['completed_ids'],
                            reused_feature_count=len(manifest['completed_ids']),
                            remaining_feature_count=len(plan['order'])-len(manifest['completed_ids'])))
            for member in [path, *(path.parent / entry['path'] for entry in manifest['files'].values())]:
                member = bounded_path(path.parent, member)
                result['input_bindings'][str(member)] = w.sha(member)
        result['items'].append(item)
    return result


def require_task_closure(batch):
    """Run before any native session/guard creation, including empty batches."""
    invalid=[item['id'] for item in batch['items']
             if not item.get('compiler_preflight',dict(ready=True))['ready']]
    if invalid:
        raise ValueError('FEATURE_PLAN_INVALID: '+', '.join(invalid))
    blocked = [item['id'] for item in batch['items']
               if item.get('task_requirements_preflight') is not None
               and not item['task_requirements_preflight']['ready']]
    if blocked:
        raise ValueError('TASK_REQUIREMENTS_NOT_CLOSED: ' + ', '.join(blocked))


def agent_preflight_digest(batch):
    """Bind the single source-audited plan and executor used by the Agent workflow."""
    if len(batch['items']) != 1 or batch['items'][0]['role'] != 'reference':
        raise ValueError('AGENT_REQUIRES_ONE_REFERENCE_PART')
    item = batch['items'][0]
    if item['drawing_audit_preflight'] is None or item['task_requirements_preflight'] is None:
        raise ValueError('AGENT_REQUIRES_SCHEMA_V3_DRAWING_AND_TASK_AUDITS')
    if item['drawing_audit_preflight']['scope'] != 'complete_part':
        raise ValueError('AGENT_REQUIRES_COMPLETE_PART_AUDIT')
    if item['preflight_status'] != 'ready_for_native':
        return None
    executor_files = ('run_reconstruct.py', 'tools/m3_native_guard.py')
    return w.digest(dict(batch=batch, sources=w.sources(),
                         executor={name: w.sha(w.ROOT / name) for name in executor_files}))


def agent_native_processes():
    """List relevant Windows processes without attaching to COM."""
    import json
    import os
    import subprocess

    if os.name != 'nt':
        raise RuntimeError('SOLIDWORKS_REQUIRES_WINDOWS')
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    script = ("[Console]::OutputEncoding = [Text.UTF8Encoding]::new(); "
              "ConvertTo-Json -Compress -InputObject @(Get-Process -ErrorAction Stop | Select-Object Id,ProcessName)")
    try:
        output = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', script],
                                check=True, capture_output=True, encoding='utf-8', timeout=15,
                                creationflags=subprocess.CREATE_NO_WINDOW).stdout
        processes = [(row['ProcessName'].casefold(), row['Id']) for row in json.loads(output)]
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError('NATIVE_PROCESS_INVENTORY_UNAVAILABLE') from exc
    solvers = {'star', 'mesh', 'runstudy', 'sldworks_fs', 'standard', 'explicit', 'abaqus'}
    return dict(solidworks_pids=[pid for name, pid in processes if name == 'sldworks'],
                solver_processes=[dict(name=name, pid=pid) for name, pid in processes if name in solvers])


def require_agent_native_host(pid):
    processes = agent_native_processes()
    if processes['solidworks_pids'] != [pid]:
        raise RuntimeError('EXACT_SINGLE_NATIVE_PID_REQUIRED')
    if processes['solver_processes']:
        raise RuntimeError('SOLVER_PROCESS_ACTIVE')


@contextmanager
def _measurement_spec(spec, directory):
    if directory is None:
        yield spec
        return
    from .app_paths import ENV_DATA_DIR

    sources = []
    _verify_drawing_sources(spec['sources'])
    for row in spec['sources']:
        path = workspace_path(row['path'])
        if path.is_relative_to(w.ROOT):
            reference = path.relative_to(w.ROOT).as_posix()
        else:
            # Use the evaluator's existing @tasks resolver for an immutable
            # copy of an authorized drawing outside its legacy repo root.
            name = row['sha256'] + path.suffix
            copy = directory / '.aimr_tasks' / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            if not copy.exists():
                with copy.open('xb') as stream, path.open('rb') as source:
                    shutil.copyfileobj(source, stream)
            if w.sha(copy) != row['sha256']:
                raise ValueError('OBSERVATION_SOURCE_CHANGED: ' + str(path))
            reference = '@tasks/' + name
        sources.append({**row, 'path': reference})

    previous = os.environ.get(ENV_DATA_DIR)
    os.environ[ENV_DATA_DIR] = str(directory)
    try:
        yield {**spec, 'sources': sources}
    finally:
        if previous is None:
            os.environ.pop(ENV_DATA_DIR)
        else:
            os.environ[ENV_DATA_DIR] = previous


def observe(model,spec,*,audit=None,instruction=None,observation_directory=None):
    from . import api_functions as api,validator,section_checks,thread_checks,edge_blend_checks
    dims,box=api.read_part_box_m(model);scan=validator.scan_surfaces(model)
    maximum=spec.get('volume_accuracy')=='maximum'
    volume=api.volume_m3(model,accuracy=2) if maximum else api.volume_m3(model)
    actual=dict(dims_mm=[v*1000 for v in dims],box_m=list(box),body_count=api.body_count(model),
                volume_mm3=volume*1e9 if volume is not None else None,surface_scan=scan)
    if maximum:actual['volume_accuracy']='maximum'
    with _measurement_spec(spec, observation_directory) as measured_spec:
        evidence=dr.evaluate_spec(measured_spec,dims_mm=actual['dims_mm'],cylinders=scan['cylinders'],
            surfaces_verified=scan['complete'],body_count=actual['body_count'],volume_mm3=actual['volume_mm3'],
            surface_counts=scan,section_observer=section_checks.observer(model),
            thread_observer=lambda:thread_checks.scan(model),blend_observer=lambda check:edge_blend_checks.measure(model,check))
    evidence['sources'] = spec['sources']
    result=dict(actual=actual,drawing_requirements=evidence)
    if audit is not None:
        result['drawing_audit']=drawing_audit.verify(audit,instruction,spec,evidence['checks'],api.feature_tree(model))
    return result


def verdict(report,observed):
    """A recipe-consistent model alone cannot clear the independent drawing gate."""
    independent=observed['drawing_requirements']
    if any(c['critical'] and c['status']=='failed' for c in independent['checks']):return 'drawing_mismatch'
    if 'drawing_audit' in observed and not observed['drawing_audit']['geometry_verified']:return 'needs_review'
    if not report.get('accepted') or not independent['ok'] or not independent['verified']:return 'needs_review'
    return 'nominal_geometry_passed'
