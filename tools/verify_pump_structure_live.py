# -*- coding: utf-8 -*-
"""New-document live test for the inferred pump structure, before ports/finishing."""
import json
import site
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
runtime=ROOT/'output/p1_runtime/pywin32'
if runtime.is_dir(): site.addsitedir(str(runtime))
from bridge.sw_session import SWSession
from core import api_functions as api, compiler, validator, delivery
from parts.pump_body import structural_features, assumptions


def main():
    session=SWSession(visible=True)
    model=session.new_part()
    features=structural_features()
    for f in features:
        made=api.extrude_profile_at(model,f['plane'],f['profile'],f['depth'],f['start_offset'],f['merge'])
        api.set_feature_name(made,f['id'])
        api.rebuild(model)
        print('已建立:',f['id'],flush=True)
    curves,unsupported=compiler.expected_profile_curves(features,{})
    plan={'order':[f['id'] for f in features],'expected_bodies':1,
          'expected_dims_mm':[140,100,41],'expected_curves':curves,'unverified_curve_features':unsupported}
    val=validator.validate_model(model,{},plan)
    dims,_=api.read_part_box_m(model)
    exact=all(abs(a*1000-b)<=.2 for a,b in zip(dims,[140,100,41]))
    report=delivery.save_delivery(session,'泵体-推导结构实机检查',ROOT/'output/p1_pump_structure_live',val,
                                 dims_ok=exact,review_reasons=assumptions())
    report.update(validation=val,plan=plan,evidence='SolidWorks live structure test',
                  component_test_passed=bool(val['ok'] and exact and report['save_ok']))
    if report['save_ok']:
        step=Path(report['saved']).with_suffix('.step')
        if api.export_step(model,step): report['step']=str(step)
    delivery.write_report(report)
    print(json.dumps({'component_test_passed':report['component_test_passed'],'saved':report['saved'],
                      'validation':val['summary']},ensure_ascii=False,indent=2))
    return 0 if report['component_test_passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())
