"""Cross-family geometry case lookup and parameter transfer from bound evidence."""
from pathlib import Path
from . import parameters, workflow_runner as w, schema

INDEX=w.ROOT/'output/m4_completion_20261028/case_evidence_index.json'


def load(path=INDEX):
    data=w.read(path)
    if data.get('schema_version')!=1 or data.get('status')!='archived_geometry_evidence_index_verified':
        raise ValueError('VERIFIED_GEOMETRY_INDEX_REQUIRED')
    cases=data.get('cases')
    if not isinstance(cases,list) or not cases or len(cases)>256:
        raise ValueError('BOUNDED_CASE_INDEX_REQUIRED')
    result=[];seen=set();templates={}
    for case in cases:
        if case['id'] in seen:raise ValueError('DUPLICATE_CASE_ID')
        seen.add(case['id'])
        if case.get('geometry_evidence_status')!='verified_archived_evidence' or case.get('engineering_accepted') is not False:
            raise ValueError('EXPLICIT_GEOMETRY_ONLY_CASE_REQUIRED')
        files={}
        for role,binding in case['evidence'].items():
            relative=Path(binding['path']);file=(w.ROOT/relative).resolve()
            if relative.is_absolute() or not file.is_relative_to(w.ROOT.resolve()):raise ValueError('CASE_PATH_BOUNDARY')
            if not file.is_file() or w.sha(file)!=binding['sha256']:raise ValueError('CASE_EVIDENCE_CHANGED')
            files[role]=file
        if not {'trace','report','native','template','instruction'}<=set(files):raise ValueError('MISSING_CASE_EVIDENCE')
        template=w.read(files['template']);trace=w.read(files['trace']);report=w.read(files['report'])
        if (case['family']!=template['id'] or trace['template_id']!=template['id']
                or trace['template_sha256']!=parameters.digest(template) or case['parameters']!=trace['values']):
            raise ValueError('CASE_PARAMETER_OR_FAMILY_IDENTITY_MISMATCH')
        previous=templates.setdefault(case['family'],trace['template_sha256'])
        if previous!=trace['template_sha256']:raise ValueError('INCOMPATIBLE_TEMPLATES_WITH_SAME_FAMILY_ID')
        if not report.get('accepted') or Path(report['saved']).resolve()!=files['native']:
            raise ValueError('CASE_NATIVE_NOT_VERIFIED')
        # Re-evaluate recorded values; parameters and recipe must remain tied to the template.
        rebuilt=parameters.resolve(template,{key:trace['values'][key] for key in template['parameters']})
        if (schema.validate_instruction(rebuilt['instruction'])['features']!=
                schema.validate_instruction(trace['instruction'])['features']):
            raise ValueError('CASE_TRACE_RECIPE_MISMATCH')
        if (schema.validate_instruction(w.read(files['instruction']))['features']!=
                schema.validate_instruction(trace['instruction'])['features']):
            raise ValueError('CASE_TRACE_AND_NATIVE_BUILD_INSTRUCTION_MISMATCH')
        result.append(dict(case=case,template=template,trace=trace))
    return result


def transfer(request,index_path=INDEX):
    if (not isinstance(request,dict) or set(request)!={'id','family','parameters','purpose'}
            or request.get('purpose')!='geometry_case_transfer'
            or not isinstance(request['id'],str) or not request['id'].strip()
            or not isinstance(request['parameters'],dict) or not request['parameters']):
        raise ValueError('EXPLICIT_GEOMETRY_TRANSFER_REQUEST_REQUIRED')
    rows=[row for row in load(index_path) if row['case']['family']==request['family']]
    if not rows:raise ValueError('UNSUPPORTED_CASE_FAMILY')
    definitions=rows[0]['template']['parameters']
    if set(request['parameters'])-set(definitions):raise ValueError('UNKNOWN_FAMILY_PARAMETER')
    if any(not parameters.number(value) for value in request['parameters'].values()):
        raise ValueError('FINITE_TRANSFER_PARAMETERS_REQUIRED')
    ranked=sorted(rows,key=lambda row:(sum(abs(row['case']['parameters'][key]-value)/
        (definitions[key]['max']-definitions[key]['min'] or 1) for key,value in request['parameters'].items()),row['case']['id']))
    rejected=[]
    for source in ranked:
        try:
            trace=parameters.resolve(source['template'],request['parameters'],parent=source['trace'])
        except ValueError as exc:
            rejected.append(dict(id=source['case']['id'],reason=str(exc)));continue
        instruction=schema.validate_instruction(trace['instruction'])
        unchanged=trace['values']==source['trace']['values']
        return dict(id=request['id'],scope='geometry_case_transfer_only',family=request['family'],
            source_case=source['case']['id'],source_evidence=source['case']['evidence'],
            trace=trace,instruction=instruction,
            inherited_parameters={key:trace['values'][key] for key in definitions if key not in request['parameters']},
            reuse_existing_native_eligible=unchanged,
            native_geometry_status='archived_case_verified' if unchanged else 'not_built',
            independent_requirements_status='source_case_only' if unchanged else 'new_independent_requirements_required',
            rejected_sources=rejected,engineering_accepted=False,mechanical_status='not_inherited',
            source_applicability=source['case'].get('applicability_note',source['case']['kind']))
    return dict(id=request['id'],scope='geometry_case_transfer_only',family=request['family'],
                status='no_feasible_transfer',rejected_sources=rejected,engineering_accepted=False)
