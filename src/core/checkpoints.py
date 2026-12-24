"""Native checkpoint copies and guarded continuation of an unchanged feature prefix."""
from __future__ import annotations

import copy
import json
import shutil
import time
from pathlib import Path
from uuid import uuid4

from bridge.sw_session import cast
from . import api_functions as api, artifacts, artifact_geometry as geometry
from . import execution, validator


def snapshot(model):
    return {**execution.model_state(model), 'surfaces': validator.scan_surfaces(model)}


def _json_write(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2,
                                    allow_nan=False)+'\n', encoding='utf-8')
    temporary.replace(path)


def feature_names_present(features,names):
    for feature in features:
        fid=feature['id']
        if fid in names:continue
        count=len(feature.get('positions',[])) if feature['op']=='hole' else 0
        if count>1 and all(f'{fid}_{i}' in names for i in range(1,count+1)):continue
        return False
    return True


class CheckpointStore:
    def __init__(self, output, instruction, plan, provenance):
        self.root = Path(output).resolve()/'_checkpoints'/uuid4().hex
        self.instruction = instruction
        self.plan = plan
        self.provenance = provenance

    def save(self, checkpoint, model, run, context, *, deferred=False):
        """Only persist a complete, successful, contiguous prefix; never skip a failure."""
        count = self.plan['order'].index(checkpoint['after'])+1
        prefix = self.plan['ordered_features'][:count]
        ids = [feature['id'] for feature in prefix]
        if (deferred or [record['id'] for record in run.records] != ids
                or any(record.get('ok') is not True or record.get('no_effect')
                       for record in run.records)):
            return {'status': 'unavailable', 'reason': 'prefix has failed, deferred or ineffective features'}
        state = snapshot(model)
        if not geometry.compare_snapshots(state, state)['ok']:
            return {'status': 'unverified', 'reason': 'checkpoint geometry observation incomplete'}
        tree = api.feature_tree(model)
        names = {item.split('[', 1)[0] for item in tree}
        if not feature_names_present(prefix,names):
            return {'status': 'unverified', 'reason': 'checkpoint feature identity incomplete'}
        # Keep the native SaveAs path short. The human-readable label is in the manifest.
        directory = self.root/f'{count:03d}_{uuid4().hex[:8]}'
        directory.mkdir(parents=True, exist_ok=False)
        native = directory/'model.sldprt'
        api.clear_selection(model)
        # swSaveAsOptions_Silent | swSaveAsOptions_Copy: do not rename the active document.
        result = model.SaveAs4(str(native), 0, 3, 0, 0)
        if isinstance(result, (tuple, list)):
            result = result[0] if result else False
        if not result or not native.is_file() or native.stat().st_size == 0:
            raise RuntimeError('Native checkpoint copy was not saved')
        context = copy.deepcopy(context)
        context['prev_vol'] = state['volume_m3']
        context['records'] = copy.deepcopy(run.records)
        context['initial'] = run.initial
        documents = {'instruction': self.instruction, 'context': context, 'geometry': state}
        files = {'native': {'path': native.name, 'sha256': artifacts.sha256_file(native)}}
        for role, value in documents.items():
            path = directory/(role+'.json')
            _json_write(path, value)
            files[role] = {'path': path.name, 'sha256': artifacts.sha256_file(path)}
        manifest = {'version': 1, 'created_at': time.time(), 'after': checkpoint['after'],
                    'label': checkpoint['label'], 'completed_ids': ids,
                    'completed_features_sha256': artifacts.instruction_hash(prefix),
                    'instruction_sha256': artifacts.instruction_hash(self.instruction),
                    'code_at_build': self.provenance, 'files': files,
                    'scope': 'resume unchanged prefix, rerun suffix and full validation; no drawing acceptance'}
        path = directory/'checkpoint.json'
        _json_write(path, manifest)
        return {'status': 'saved', 'manifest': str(path), 'completed_ids': ids}


def load_checkpoint(path, instruction, plan, provenance):
    """Validate every input before opening SolidWorks or trusting serialized context."""
    path = Path(path).resolve()
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('version') not in (1, 2):
        raise ValueError('Unsupported checkpoint version')
    files = manifest.get('files') or {}
    loaded = {}
    roles = ['native', 'instruction', 'context', 'geometry']
    if manifest['version']==2:roles.append('adoption')
    for role in roles:
        entry = files[role]
        member = artifacts._inside(path.parent, path.parent/entry['path'])
        if not member.is_file() or artifacts.sha256_file(member) != entry['sha256']:
            raise ValueError('Checkpoint file changed or missing: '+role)
        loaded[role] = member if role == 'native' else json.loads(member.read_text(encoding='utf-8'))
    old = loaded['instruction']
    if artifacts.instruction_hash(old) != manifest.get('instruction_sha256'):
        raise ValueError('Checkpoint instruction binding changed')
    source = manifest.get('code_at_build') or {}
    if (not source.get('runtime_source_sha256')
            or source['runtime_source_sha256'] != provenance.get('runtime_source_sha256')):
        raise ValueError('Runtime source changed; use a fresh build')
    # Allow a new output name and corrections strictly after the saved prefix.
    def global_settings(value):
        return {key: item for key, item in value.items() if key not in ('features', 'name')}
    if global_settings(old) != global_settings(instruction):
        raise ValueError('Global requirements or review settings changed; use a fresh build')
    ids = manifest.get('completed_ids') or []
    prefix = plan['ordered_features'][:len(ids)]
    if (not ids or ids[-1] != manifest.get('after') or plan['order'][:len(ids)] != ids
            or artifacts.instruction_hash(prefix) != manifest.get('completed_features_sha256')):
        raise ValueError('Completed upstream features or dependency order changed')
    old_by_id = {feature['id']: feature for feature in old['features']}
    if artifacts.instruction_hash([old_by_id[fid] for fid in ids]) != manifest['completed_features_sha256']:
        raise ValueError('Saved feature prefix is not bound to the instruction')
    context = loaded['context']
    required = ('states', 'bounds_list', 'holes_by_id', 'chamfer_done', 'pattern_done',
                'hole_methods', 'junctions_done', 'prev_vol', 'partial_contacts',
                'warnings', 'initial', 'records')
    if any(key not in context for key in required):
        raise ValueError('Checkpoint execution context is incomplete')
    records = context.get('records') or []
    if ([record.get('id') for record in records] != ids
            or any(record.get('ok') is not True or record.get('no_effect') for record in records)):
        raise ValueError('Checkpoint prefix contains incomplete execution')
    if not geometry.compare_snapshots(loaded['geometry'], loaded['geometry'])['ok']:
        raise ValueError('Checkpoint geometry is unverified')
    if manifest['version']==2:
        _validate_adoption(loaded['adoption'], manifest, loaded['context'], loaded['geometry'])
    return {**loaded, 'manifest': manifest, 'manifest_path': str(path)}


def _adoption_context(parent_context, state, parent_geometry=None):
    context=copy.deepcopy(parent_context)
    migration=None
    if abs(context['prev_vol']-state['volume_m3'])>1e-12:
        basis=state
        shifted=False
        if parent_geometry is not None:
            if not geometry.compare_snapshots(parent_geometry,state)['ok']:
                raise ValueError('Requalified geometry differs from bound parent snapshot')
            shifted=abs(parent_geometry['volume_m3']-state['volume_m3'])>1e-12
            if shifted:basis=parent_geometry
        last=context['records'][-1];after=last.get('state_after') or {}
        if (last.get('ok') is not True or not isinstance(after.get('volume_m3'),(int,float))
                or abs(after['volume_m3']-basis['volume_m3'])>1e-12
                or after.get('bodies')!=basis['bodies'] or after.get('dims_mm')!=basis['dims_mm']):
            raise ValueError('Stale context lacks a matching successful prefix measurement')
        migration=dict(field='prev_vol',before=context['prev_vol'],after=state['volume_m3'],
                       basis='successful_prefix_record_and_requalified_native')
        if shifted:
            migration.update(basis='successful_parent_record_and_snapshot_matched_requalified_native',
                             parent_volume_m3=parent_geometry['volume_m3'])
        context['prev_vol']=state['volume_m3']
    return context,migration


def _validate_adoption(receipt, manifest, context, state):
    required = ['parent_geometry_matches','baseline_requirements_passed','native_feature_ids_retained',
                'sketch_geometry_retained','all_sketches_fully_defined','closed_without_saving']
    if (receipt.get('version')!=1 or receipt.get('qualified') is not True
            or any(receipt.get('facts',{}).get(k) is not True for k in required)
            or receipt.get('native_sha256')!=manifest['files']['native']['sha256']
            or receipt.get('target_instruction_sha256')!=manifest['instruction_sha256']
            or receipt.get('prefix_sha256')!=manifest['completed_features_sha256']
            or receipt.get('current_runtime_sha256')!=manifest['code_at_build']['runtime_source_sha256']):
        raise ValueError('Adopted checkpoint qualification is missing or inconsistent')
    bindings=receipt.get('input_bindings') or {}
    parent=receipt.get('parent_checkpoint')
    paths={}
    for name,digest in bindings.items():
        key=Path(name).resolve()
        if key in paths and paths[key]!=digest:raise ValueError('Conflicting adopted checkpoint path bindings')
        paths[key]=digest
    source=receipt.get('source_native')
    if (not isinstance(parent,str) or not isinstance(source,str)
            or Path(parent).resolve() not in paths or receipt.get('parent_checkpoint_sha256')!=paths[Path(parent).resolve()]
            or not receipt.get('historical_runtime_sha256')
            or paths.get(Path(source).resolve())!=receipt.get('native_sha256')):
        raise ValueError('Adopted checkpoint parent lineage is missing')
    for name,digest in bindings.items():
        path=Path(name)
        if not path.is_file() or artifacts.sha256_file(path)!=digest:
            raise ValueError('Adopted checkpoint lineage changed: '+name)
    historical=json.loads(Path(parent).read_text(encoding='utf-8'))
    for entry in historical['files'].values():
        member=artifacts._inside(Path(parent).parent,Path(parent).parent/entry['path'])
        if paths.get(member)!=entry['sha256']:
            raise ValueError('Adopted checkpoint lacks a bound parent member')
    if (historical['code_at_build']['runtime_source_sha256']!=receipt['historical_runtime_sha256']
            or historical['completed_features_sha256']!=receipt['prefix_sha256']
            or historical['completed_ids']!=manifest['completed_ids']):
        raise ValueError('Adopted checkpoint parent prefix or runtime changed')
    parent_context=json.loads((Path(parent).parent/historical['files']['context']['path']).read_text(encoding='utf-8'))
    parent_geometry=json.loads((Path(parent).parent/historical['files']['geometry']['path']).read_text(encoding='utf-8'))
    expected,migration=_adoption_context(parent_context,state,parent_geometry)
    if (context!=expected or receipt.get('context_migration')!=migration
            or receipt.get('qualified_volume_m3')!=state['volume_m3']):
        raise ValueError('Adopted checkpoint context migration differs from qualified evidence')


def write_adopted_checkpoint(directory, parent, instruction, plan, provenance, native, state, receipt):
    """Create a new qualified lineage; never alter or rebind the historical checkpoint."""
    ids=parent['manifest']['completed_ids']
    prefix=plan['ordered_features'][:len(ids)]
    if (plan['order'][:len(ids)]!=ids
            or artifacts.instruction_hash(prefix)!=parent['manifest']['completed_features_sha256']):
        raise ValueError('Adoption cannot alter the completed prefix or dependency order')
    comparison=geometry.compare_snapshots(parent['geometry'],state)
    if not comparison['ok']:raise ValueError('Adoption native geometry differs from parent')
    context,migration=_adoption_context(parent['context'],state,parent['geometry'])
    receipt=copy.deepcopy(receipt)
    receipt.update(context_migration=migration,qualified_volume_m3=state['volume_m3'])
    manifest=dict(version=2,created_at=time.time(),after=ids[-1],label='qualified_adoption',completed_ids=ids,
        completed_features_sha256=artifacts.instruction_hash(prefix),instruction_sha256=artifacts.instruction_hash(instruction),
        code_at_build=provenance,files={'native':dict(path='model.sldprt',sha256=artifacts.sha256_file(native))},
        scope='Qualified adoption of an existing editable native prefix, then strict suffix continuation; not a fresh build')
    _validate_adoption(receipt,manifest,context,state)
    directory=Path(directory).resolve();directory.mkdir(parents=True,exist_ok=False)
    shutil.copyfile(native,directory/'model.sldprt')
    if artifacts.sha256_file(directory/'model.sldprt')!=manifest['files']['native']['sha256']:
        raise ValueError('Adoption native copy changed')
    for role,value in [('instruction',instruction),('context',context),('geometry',state),('adoption',receipt)]:
        path=directory/(role+'.json');_json_write(path,value)
        manifest['files'][role]=dict(path=path.name,sha256=artifacts.sha256_file(path))
    _json_write(directory/'checkpoint.json',manifest)
    return directory/'checkpoint.json'


def open_checkpoint(bundle, session, output):
    """Edit a new disk copy; leave the checkpoint and all existing documents intact."""
    directory = Path(output).resolve()/'_resume_work'/uuid4().hex
    directory.mkdir(parents=True, exist_ok=False)
    target = directory/'resumed.sldprt'
    shutil.copy2(bundle['native'], target)
    expected_hash = bundle['manifest']['files']['native']['sha256']
    if artifacts.sha256_file(target) != expected_hash:
        raise ValueError('Checkpoint copy hash mismatch')
    model = cast(session.app.OpenDoc6(str(target), 1, 1, '', 0, 0), 'IModelDoc2')
    if model is None:
        raise RuntimeError('Cannot reopen checkpoint copy')
    # Close only the exact new document we own if validation fails.
    if Path(model.GetPathName()).resolve() != target.resolve():
        raise RuntimeError('Unexpected checkpoint document; existing document left open')
    try:
        api.rebuild(model)
        comparison = geometry.compare_snapshots(bundle['geometry'], snapshot(model))
        names = {item.split('[', 1)[0] for item in api.feature_tree(model)}
        by_id={feature['id']:feature for feature in bundle['instruction']['features']}
        prefix=[by_id[fid] for fid in bundle['manifest']['completed_ids']]
        if not comparison['ok'] or not feature_names_present(prefix,names):
            raise ValueError('Reopened checkpoint differs from its stored geometry or feature names')
    except Exception:
        session.app.CloseDoc(model.GetTitle())
        raise
    session.model = model
    return model, {'checkpoint': bundle['manifest_path'], 'working_copy': str(target),
                   'completed_ids': bundle['manifest']['completed_ids'], 'reopen': comparison,
                   'source_native_sha256': expected_hash}
