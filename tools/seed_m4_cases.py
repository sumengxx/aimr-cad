"""Record verified P6 geometry cases for the first bounded M4 design benchmark."""
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src')]
from core import workflow_runner as w,parameters
from parts.stepped_flange_fixture import template


def main():
    run=ROOT/'output/p6_workflow/run1';state=w.read(run/'state.json')
    if state['status']!='complete':raise ValueError('P6_NOT_COMPLETE')
    dest=ROOT/'requirements/cases/stepped_flange_v1.json'
    if dest.exists():raise ValueError('CASE_CATALOG_ALREADY_EXISTS')
    rows=[];t=template()
    for name in ('base','large','boundary'):
        stage='build_'+name;receipt=w.receipt(run,state,stage);case=receipt['result']['case']
        trace=w.read(case['trace']);report=w.read(case['report']);measure=w.read(case['measurements'])
        if not case['ok'] or not measure['ok'] or not report['accepted']:
            raise ValueError('UNACCEPTED_SOURCE_CASE')
        if trace['template_sha256']!=parameters.digest(t):raise ValueError('TEMPLATE_REVISION_CHANGED')
        evidence={k:dict(path=Path(case[k]).relative_to(ROOT).as_posix(),sha256=w.sha(case[k]))
                  for k in ('trace','report','measurements')}
        native=Path(report['saved']);evidence['native']=dict(path=native.relative_to(ROOT).as_posix(),sha256=w.sha(native))
        receipt_path=Path(state['stages'][stage]['receipt'])
        evidence['stage_receipt']=dict(path=receipt_path.relative_to(ROOT).as_posix(),sha256=w.sha(receipt_path))
        rows.append(dict(id='p6_'+name,family=t['id'],kind='controlled_geometry_benchmark',
                         values=trace['values'],geometry_status='passed',mechanical_status='not_run',
                         material=None,load_cases=[],engineering_accepted=False,evidence=evidence))
    w.atomic(dest,dict(schema_version=1,id='m4_stepped_flange_geometry_cases',created_at=w.now(),
        source_state=dict(path=(run/'state.json').relative_to(ROOT).as_posix(),sha256=w.sha(run/'state.json')),
        template_sha256=parameters.digest(t),scope='Three synthetic P6 geometry cases; no customer engineering or mechanical acceptance.',cases=rows))
    print('Recorded three verified geometry cases:',dest)


if __name__=='__main__':main()
