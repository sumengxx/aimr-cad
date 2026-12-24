"""Fixed-origin native CSV / kinematics / finite mechanical advantage comparison."""
import csv,hashlib,json,math,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core.six_bar_press import state,unit_output_statics
from verify_shaper_motion import read_csv

def verify(path):
    path=path.resolve();out=path.parent;n=json.loads(path.read_text(encoding='utf-8-sig'));p=json.loads((ROOT/'examples/six_bar_press.json').read_text(encoding='utf-8'))['parameters']
    ts=n['time_s'];assert n['stage'].startswith('completed_') and len(ts)==201 and n['active_motor_count']==1 and n['study_type']==4
    assert abs(ts[0])<1e-9 and abs(ts[-1]-2)<1e-9 and all(b>a for a,b in zip(ts,ts[1:]))
    keys=['ram_position_raw','ram_velocity_raw','ram_acceleration_raw','hand_position_raw','hand_velocity_raw','hand_acceleration_raw','handle_omega_raw','left_omega_raw','right_omega_raw']
    factors=[1000]*6+[1]*3;units=['(mm)','(mm/sec)','(mm/sec**2)']*2+['(deg/sec)']*3
    errors={k:0 for k in keys};units_seen={};rows=[];gain_errors=[]
    for k,fac,unit in zip(keys,factors,units):
        header,data=read_csv(Path(n[k+'_csv']));assert unit in header[1] and len(data)==len(ts);assert len(n[k])==len(ts) and all(math.isfinite(v) for v in n[k])
        assert max(abs(t-r[0]) for t,r in zip(ts,data))<1e-8 and max(abs(v*fac-r[1]) for v,r in zip(n[k],data))<1e-6;units_seen[k]=header
    g0=state(0,p);assert abs(n['ram_position_raw'][0]-g0['y_m'])*1000<.02 and abs(n['hand_position_raw'][0]-g0['hand_y_m'])*1000<.02
    for i,t in enumerate(ts):
        g=state(t,p);expected=[g['y_m']*1000,g['ram_velocity_m_s']*1000,g['ram_acceleration_m_s2']*1000,g['hand_y_m']*1000,g['hand_velocity_m_s']*1000,g['hand_acceleration_m_s2']*1000,math.degrees(g['handle_omega_rad_s']),math.degrees(g['left_omega_rad_s']),math.degrees(g['right_omega_rad_s'])]
        row=dict(time_s=t)
        for k,fac,v in zip(keys,factors,expected):row[k]=n[k][i]*fac;row[k+'_expected']=v;errors[k]=max(errors[k],abs(row[k]-v))
        lift=g['y_m']-p['y_bottom_m']
        if .0005<=lift<=.005 and abs(n['ram_velocity_raw'][i])>.002:
            actual=n['hand_velocity_raw'][i]/n['ram_velocity_raw'][i];s=unit_output_statics(g['alpha_rad'],p);expected_gain=1/s['hand_force_per_output'];gain_errors.append(abs(actual/expected_gain-1))
        rows.append(row)
    limits=dict(zip(keys,[.05,1,20,.05,1,20,.05,.05,.05]));assert gain_errors
    mid=min(range(len(ts)),key=lambda i:abs(ts[i]-1));bottom_error=abs(n['ram_position_raw'][mid]-p['y_bottom_m'])*1000
    passed=all(errors[k]<=limits[k] for k in keys) and max(gain_errors)<=.02 and bottom_error<=.05
    r=dict(status='passed' if passed else 'failed',state_file=path.name,state_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),assembly_sha256=n['assembly_sha256'],native_sample_count=len(ts),native_max_errors=errors,tolerances=limits,unit_evidence=units_seen,
      native_stroke_mm=(n['ram_position_raw'][0]-n['ram_position_raw'][mid])*1000,bottom_position_error_mm=bottom_error,finite_gain_samples=len(gain_errors),max_finite_gain_relative_error=max(gain_errors),measurement_contract='handle part origin=grip H;ram part origin=E;global Y',fitted_parameters=[],scope='native kinematics plus ideal offline unit-output statics; not load capacity')
    path.with_name(path.stem+'_comparison.json').write_text(json.dumps(r,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    with path.with_name(path.stem+'_comparison.csv').open('w',newline='',encoding='utf-8-sig') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    if passed:
        import matplotlib;matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig,axs=plt.subplots(3,2,figsize=(12,8),sharex=True)
        for col,offset in ((0,0),(1,3)):
            for ax,j,label in zip(axs[:,col],range(offset,offset+3),('Y (mm)','Velocity (mm/s)','Acceleration (mm/s2)')):
                k=keys[j];ax.plot(ts,[r[k+'_expected'] for r in rows],label='Independent analysis');ax.plot(ts,[r[k] for r in rows],'.',ms=2,label='SolidWorks');ax.set_ylabel(label);ax.grid(alpha=.2)
        axs[0,0].set_title('Ram E');axs[0,1].set_title('Grip H');axs[0,0].legend();axs[-1,0].set_xlabel('Time (s)');axs[-1,1].set_xlabel('Time (s)');fig.tight_layout();fig.savefig(out/'motion_comparison.png',dpi=170);plt.close(fig)
    print(json.dumps({k:v for k,v in r.items() if k!='unit_evidence'},ensure_ascii=False,indent=2));return passed
if __name__=='__main__':raise SystemExit(0 if verify(Path(sys.argv[1])) else 1)
