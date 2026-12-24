"""Explicit, bounded parameter templates; arithmetic only, no executable expressions."""
import ast
import copy
import hashlib
import json
import math
import operator

OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv}

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def number(value):
    return type(value) in (int,float) and math.isfinite(value)

def evaluate(expression,values):
    if not isinstance(expression,str) or len(expression)>300:raise ValueError('Invalid parameter expression')
    def walk(node):
        if isinstance(node,ast.Expression):return walk(node.body)
        if isinstance(node,ast.Constant) and number(node.value):return node.value
        if isinstance(node,ast.Name) and node.id in values and number(values[node.id]):return values[node.id]
        if isinstance(node,ast.BinOp) and type(node.op) in OPS:return OPS[type(node.op)](walk(node.left),walk(node.right))
        if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.UAdd,ast.USub)):
            return walk(node.operand)*(1 if isinstance(node.op,ast.UAdd) else -1)
        raise ValueError('Unsupported expression or unresolved parameter')
    try:result=walk(ast.parse(expression,mode='eval'))
    except (ArithmeticError,SyntaxError,RecursionError) as exc:raise ValueError('Invalid arithmetic') from exc
    if not number(result):raise ValueError('Non-finite derived value')
    return float(result)

def resolve(template,overrides=None,parent=None):
    if template.get('schema_version')!=1:raise ValueError('Unsupported parameter template')
    if parent and (parent.get('template_id')!=template['id'] or parent.get('template_sha256')!=digest(template)):
        raise ValueError('Parent belongs to a different template revision')
    definitions=template['parameters'];overrides=overrides or {}
    if set(overrides)-set(definitions):raise ValueError('Unknown parameter override')
    values={};provenance={}
    for name,spec in definitions.items():
        if not spec.get('source'):raise ValueError('Parameter source missing: '+name)
        if spec.get('status')=='pending':
            if spec.get('default') is not None or name in overrides:raise ValueError('Pending design dimension is locked: '+name)
            values[name]=None;provenance[name]={**spec,'value':None};continue
        value=overrides.get(name,(parent or {}).get('values',{}).get(name,spec['default']))
        if not number(value) or not spec['min']<=value<=spec['max']:raise ValueError('Parameter out of bounds: '+name)
        values[name]=float(value);provenance[name]={**spec,'value':float(value),'value_origin':'variant_input' if value!=spec['default'] else 'template_default'}
    derived=template.get('derived',{});pending=dict(derived)
    if set(derived)&set(values):raise ValueError('Duplicate derived parameter')
    while pending:
        progress=False
        for name,expr in list(pending.items()):
            names={n.id for n in ast.walk(ast.parse(expr,mode='eval')) if isinstance(n,ast.Name)}
            if names<=set(values):
                values[name]=evaluate(expr,values);del pending[name];progress=True
        if not progress:raise ValueError('Cyclic or missing parameter dependency')
    for rule in template.get('constraints',[]):
        if evaluate(rule['expression'],values)<=0:raise ValueError('Constraint failed: '+rule['label'])
    if 'factory' in template:
        if template['factory']=='pump_body':from parts.pump_body import diagnostic_instruction
        elif template['factory']=='valve2':from parts.valve2 import diagnostic_instruction
        else:raise ValueError('Unknown controlled part factory')
        instruction=diagnostic_instruction()
        by_id={f['id']:f for f in instruction['features']}
        for binding in template['bindings']:
            for fid in binding['features']:
                by_id[fid][binding['field']]=values[binding['parameter']]
    else:
        def expand(value):
            if isinstance(value,dict):
                if set(value)=={'$expr'}:return evaluate(value['$expr'],values)
                return {k:expand(v) for k,v in value.items()}
            if isinstance(value,list):return [expand(v) for v in value]
            return value
        instruction=expand(copy.deepcopy(template['instruction']))
    changed=[name for name,spec in definitions.items() if values[name]!=spec.get('default')]
    source_requirements=instruction.get('requirements_id')
    if changed and source_requirements:
        instruction.pop('requirements_id')
        instruction.setdefault('review_reasons',[]).append('参数派生方案；原图尺寸表仅作来源，不用于派生尺寸验收')
    before=(parent or {}).get('instruction',{})
    previous={f['id']:f for f in before.get('features',[])}
    affected=[f['id'] for f in instruction['features'] if f!=previous.get(f['id'])]
    trace={'schema_version':1,'template_id':template['id'],'template_sha256':digest(template),
           'values':values,'parameter_sources':provenance,'derived_expressions':derived,
           'changed_from_default':changed,'changed_from_parent':[n for n in definitions if parent and values[n]!=parent['values'][n]],
           'affected_features':affected,'source_requirements_id':source_requirements,
           'pending_dimensions':[n for n in definitions if definitions[n].get('status')=='pending'],
           'parent_trace_sha256':digest(parent) if parent else None,'instruction':instruction,
           'instruction_sha256':digest(instruction),'scope':template['scope']}
    return trace
