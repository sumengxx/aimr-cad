"""Read saved geometry, explicit fit limits and external records; no CAD or solver."""
import argparse
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import paired_fit,case_qualification as q,workflow_runner as w


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True);args=parser.parse_args()
    out=Path(args.output).resolve()
    if not out.is_relative_to(ROOT/'output/m4_case_design') or out.exists():raise ValueError('FRESH_QUALIFICATION_OUTPUT_REQUIRED')
    receipt_path=ROOT/'output/m4_case_design/20261028_static_locator/FINAL_RECEIPT.json'
    task_path=ROOT/'requirements/m4_static_locator_task_20261028.json'
    fit_path=ROOT/'requirements/m4_static_locator_fit_20261028.json'
    history_path=ROOT/'output/m4_completion_20261028/external_analysis_evidence_audit.json'
    receipt,state,candidates=q.current_candidates(receipt_path)
    task=w.read(task_path);pair=w.read(fit_path)
    if w.digest(task)!=receipt['task_sha256']:raise ValueError('CURRENT_TASK_CHANGED')
    if pair['hole']['nominal']!=task['fixed_parameters']['bore_d'] or pair['shaft']['nominal']!=task['shaft']['diameter_mm']:
        raise ValueError('FIT_PAIR_NOMINALS_DIFFER_FROM_TASK')
    history,records=q.historical_records(history_path)
    comparisons=[q.compare(c,record,task) for c in candidates for record in records]
    fit=paired_fit.audit(pair)
    gaps=[dict(id='actual_application',status='missing',needed_for='real task applicability'),
          dict(id='manufacturing_process_and_finish',status='missing',needed_for='manufacturing applicability'),
          dict(id='diameter_size_limits_and_datums',status=fit['status'],needed_for='worst-case fit and alignment'),
          *[dict(id=name,status='missing' if value is None else 'provided_unqualified',needed_for='engineering assessment')
            for name,value in task['engineering_inputs'].items()],
          dict(id='physical_axial_retention',status='not_present_in_model',needed_for='axial force or retention claims')]
    result=dict(created_at=w.now(),status='needs_input',scope='offline_manufacturing_and_external_evidence_audit',
                task_id=task['id'],geometry_status='historical_nominal_geometry_verified_by_receipt_and_sha',
                fit=fit,current_candidates=candidates,external_records=records,external_comparisons=comparisons,
                historical_convergence=dict(passed=history['convergence_passed'],
                    C01_stress_relative_change=history['C01_stress_relative_change'],
                    required_relative_change_max=history['required_relative_change_max']),
                gaps=gaps,engineering_accepted=False,cad_called=False,solver_called=False,
                qualification_limit='Version/applicability audit only; no independent FEA result assessment or new native measurement')
    paths={receipt_path,Path(receipt['state_path']),task_path,fit_path,history_path,Path(__file__)}
    for record in records:paths.update(Path(p) for p in record['source_files'].values())
    sources=w.sources();out.mkdir(parents=True)
    w.atomic(out/'qualification.json',result)
    w.atomic(out/'source_binding.json',dict(created_at=w.now(),source_digest=w.digest(sources),sources=sources,
        files={p.relative_to(ROOT).as_posix():w.sha(p) for p in sorted(paths)},
        previous_native_source_digest=receipt['source_digest'],historical_native_not_rerun=True))
    print(f"Fit: {fit['status']}; {len(records)} external records / {len(comparisons)} version comparisons; CAD/solver calls=0")
    return 0


if __name__=='__main__':raise SystemExit(main())
