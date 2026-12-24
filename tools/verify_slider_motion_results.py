"""Compare recorded native Motion arrays with the fixed 30 rpm design contract."""
import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from core.slider_crank import motion


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def native_csv(path):
    data = path.read_bytes()
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = data.decode('gb18030')
    rows = list(csv.reader(text.splitlines()))
    return rows[1], [(float(r[0]), float(r[1])) for r in rows[2:] if r]


def verify(path):
    state = json.loads(path.read_text(encoding='utf-8-sig'))
    contract_path = path.parent / 'formula_supplement/measurement_contract.json'
    contract = json.loads(contract_path.read_text(encoding='utf-8'))
    definition = contract['definition']
    times = state['time_s']
    positions = state['slider_displacement_raw']
    velocities = state['slider_velocity_raw']
    angular_times = state['angular_time_s']
    angular = state['crank_angular_velocity_raw']
    assert len(times) >= 3 and all(len(a) == len(times) for a in (positions, velocities, angular_times, angular))
    assert all(math.isfinite(x) for a in (times, positions, velocities, angular_times, angular) for x in a)
    assert all(b > a for a, b in zip(times, times[1:]))
    assert max(abs(a-b) for a,b in zip(times, angular_times)) < 1e-9
    assert abs(times[0]) < 1e-9 and abs(times[-1]-definition['duration_s']) < 1e-9
    position_csv = Path(state.get('position_csv_path', path.parent / 'slider_position_native.csv'))
    velocity_csv = Path(state.get('velocity_csv_path', path.parent / 'slider_velocity_native.csv'))
    ph, pc = native_csv(position_csv)
    vh, vc = native_csv(velocity_csv)
    assert '(mm)' in ph[1] and '(mm/sec)' in vh[1], (ph, vh)
    assert len(pc) == len(vc) == len(times)
    assert max(abs(t-r[0]) for t,r in zip(times,pc)) < 1e-9
    assert max(abs(t-r[0]) for t,r in zip(times,vc)) < 1e-9
    assert max(abs(p*1000-r[1]) for p,r in zip(positions,pc)) < 1e-8
    assert max(abs(v*1000-r[1]) for v,r in zip(velocities,vc)) < 1e-8
    angular_evidence = None
    if state.get('angular_csv_path'):
        ah, ac = native_csv(Path(state['angular_csv_path']))
        assert '(deg/sec)' in ah[1] and len(ac) == len(times), ah
        assert max(abs(t-r[0]) for t,r in zip(times,ac)) < 1e-9
        assert max(abs(w-r[1]) for w,r in zip(angular,ac)) < 1e-7
        angular_evidence = dict(header=ah,sha256=sha(Path(state['angular_csv_path'])),speed_rpm=angular[0]/6)
    sign = 1 if angular[0] > 0 else -1
    omega = sign * definition['input_speed_rpm'] * 2 * math.pi / 60
    rows = []
    for t,p,v,w in zip(times,positions,velocities,angular):
        expected = motion(math.radians(definition['initial_angle_deg'])+omega*t, omega, branch=definition['branch'])
        rows.append(dict(time_s=t, x_native_mm=p*1000, x_expected_mm=expected['slider_m'][0]*1000,
                         vx_native_mm_s=v*1000, vx_expected_mm_s=expected['velocity_m_s']*1000,
                         crank_angular_velocity_raw=w))
    pe = max(abs(r['x_native_mm']-r['x_expected_mm']) for r in rows)
    ve = max(abs(r['vx_native_mm_s']-r['vx_expected_mm_s']) for r in rows)
    ae = max(abs(w-sign*definition['input_speed_rpm']*6) for w in angular)
    active_motors = sum(not m.get('suppressed',False) for m in state.get('motor_definitions',[]))
    # Direction alone is calibrated; speed, phase and time are never fitted.
    report = dict(status='passed' if pe <= contract['tolerances']['position_mm'] and ve <= contract['tolerances']['velocity_mm_s'] and ae <= .01 and active_motors==1 else 'failed',
                  state_file=str(path), state_sha256=sha(path), contract_sha256=sha(contract_path),
                  sample_count=len(times), time_range_s=[times[0],times[-1]], global_direction_sign=sign,
                  expected_speed_rpm=definition['input_speed_rpm'], expected_omega_rad_s=omega,
                  position_max_error_mm=pe, velocity_max_error_mm_s=ve,
                  position_tolerance_mm=contract['tolerances']['position_mm'], velocity_tolerance_mm_s=contract['tolerances']['velocity_mm_s'],
                  position_definition='absolute global X; native t=0 equals independently measured pin X',
                  native_csv_units=dict(position=ph,velocity=vh),
                  csv_hashes={str(p):sha(p) for p in (position_csv,velocity_csv)},
                  angular_raw_range=[min(angular),max(angular)], fitted_parameters=[])
    report.update(angular_speed_max_error_deg_s=ae,active_rotary_motor_count=active_motors)
    report['angular_csv_evidence'] = angular_evidence
    report_path = path.with_name(path.stem+'_comparison.json')
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    with path.with_name(path.stem+'_comparison.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    return report


if __name__ == '__main__':
    parser=argparse.ArgumentParser();parser.add_argument('state',type=Path)
    args=parser.parse_args();result=verify(args.state.resolve())
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if result['status']=='passed' else 1)
