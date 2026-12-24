"""Fixed physical-coordinate contract; native CSV independently establishes units."""
import csv,hashlib,json,math,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core.press_feed_kinematics import state
from verify_shaper_motion import read_csv

def verify(path):
    path=path.resolve();out=path.parent;n=json.loads(path.read_text(encoding='utf-8-sig'))
    plan=json.loads((ROOT/'examples/press_feed_practice.json').read_text(encoding='utf-8'));p=plan['parameters']
    ts=n['time_s'];assert len(ts)>=301 and abs(ts[0])<1e-9 and abs(ts[-1]-3)<1e-9 and all(b>a for a,b in zip(ts,ts[1:]))
    assert n['stage'].startswith('completed_') and n['active_motor_count']==2 and n['study_type']==4
    keys=['punch_position_raw','punch_velocity_raw','punch_acceleration_raw','crank_omega_raw','upper_omega_raw','lower_omega_raw','stock_position_raw','stock_velocity_raw','stock_acceleration_raw']
    factors=[1000]*3+[1]*3+[1000]*3;units=['(mm)','(mm/sec)','(mm/sec**2)']+['(deg/sec)']*3+['(mm)','(mm/sec)','(mm/sec**2)'];unit_evidence={}
    for k,fac,unit in zip(keys,factors,units):
        assert len(n[k])==len(ts) and all(math.isfinite(v) for v in n[k]);header,rows=read_csv(Path(n[k+'_csv']))
        assert unit in header[1] and len(rows)==len(ts)
        assert max(abs(t-r[0]) for t,r in zip(ts,rows))<1e-8 and max(abs(v*fac-r[1]) for v,r in zip(n[k],rows))<1e-6
        unit_evidence[k]=header
    # These are geometric reference points, established from the saved native geometry.
    assert abs(n['punch_position_raw'][0]+p['pin_bottom_m'])*1000<.02
    assert abs(n['stock_position_raw'][0]+.3)*1000<.02
    errors={k:0. for k in keys};rows=[];reference=[state(t,p) for t in ts]
    for i,(t,s) in enumerate(zip(ts,reference)):
        a=s['press'];f=s['feed'];expect=[a['B_m'][1]*1000,a['pin_velocity_m_s']*1000,a['pin_acceleration_m_s2']*1000,360,math.degrees(f['roller_omega_rad_s']),-math.degrees(f['roller_omega_rad_s']),(-.3+f['advance_m'])*1000,f['velocity_m_s']*1000,f['acceleration_m_s2']*1000]
        row={'time_s':t}
        for k,fac,v in zip(keys,factors,expect):row[k]=n[k][i]*fac;row[k+'_expected']=v;errors[k]=max(errors[k],abs(row[k]-v))
        rows.append(row)
    limits=dict(zip(keys,[.05,1,20,.01,.05,.05,.05,1,20]))
    holds=[i for i,t in enumerate(ts) if (t%1)<.25-1e-9 or (t%1)>.75+1e-9]
    hv=max(abs(n['stock_velocity_raw'][i])*1000 for i in holds);ha=max(abs(n['stock_acceleration_raw'][i])*1000 for i in holds)
    pitch=[];origin=n['stock_position_raw'][0]
    for cycle in (1,2,3):
        i=min(range(len(ts)),key=lambda i:abs(ts[i]-cycle));assert abs(ts[i]-cycle)<1e-8
        pitch.append((n['stock_position_raw'][i]-origin)*1000);origin=n['stock_position_raw'][i]
    feed_window=[i for i,t in enumerate(ts) if .25-1e-9<=t%1<=.75+1e-9]
    clearance=min((n['punch_position_raw'][i]-p['tool_length_m']-p['sheet_top_y_m'])*1000 for i in feed_window)
    noslip=max(abs(v-p['roller_radius_m']*math.radians(w))*1000 for v,w in zip(n['stock_velocity_raw'],n['upper_omega_raw']))
    counter=max(abs(u+l) for u,l in zip(n['upper_omega_raw'],n['lower_omega_raw']))
    passed=all(errors[k]<=limits[k] for k in keys) and hv<=.05 and ha<=2 and all(abs(x-30)<=.05 for x in pitch) and clearance>=10 and noslip<.05 and counter<.01
    report=dict(status='passed' if passed else 'failed',state_file=path.name,state_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),assembly_sha256=n['assembly_sha256'],actual_sample_count=len(ts),native_max_errors=errors,tolerances=limits,unit_evidence=unit_evidence,
        pitch_each_cycle_mm=pitch,hold_max_velocity_mm_s=hv,hold_max_acceleration_mm_s2=ha,native_sample_min_feed_clearance_mm=clearance,continuous_analytic_min_clearance_mm=p['min_feed_clearance_m']*1000,noslip_max_error_mm_s=noslip,counterrotation_max_error_deg_s=counter,
        measurement_contract='punch bore-axis origin Y; stock face origin X=-300mm at home; axes fixed global XYZ',fitted_parameters=[],scope='rigid prescribed motion; process overlap/grip/strength not forming validation')
    path.with_name(path.stem+'_comparison.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    with path.with_name(path.stem+'_comparison.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    if passed:
        import matplotlib;matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig,axes=plt.subplots(3,2,figsize=(12,8),sharex=True)
        for col,indexes in enumerate(((0,1,2),(6,7,8))):
            for ax,j,label in zip(axes[:,col],indexes,('Position (mm)','Velocity (mm/s)','Acceleration (mm/s2)')):
                k=keys[j];ax.plot(ts,[r[k+'_expected'] for r in rows],label='Independent analysis');ax.plot(ts,[r[k] for r in rows],'.',ms=2,label='SolidWorks');ax.set_ylabel(label);ax.grid(alpha=.2)
                for cycle in range(3):ax.axvspan(cycle+.25,cycle+.75,color='#20b0a0',alpha=.1)
        axes[0,0].set_title('Punch');axes[0,1].set_title('Stock');axes[0,0].legend();axes[-1,0].set_xlabel('Time (s)');axes[-1,1].set_xlabel('Time (s)');fig.tight_layout();fig.savefig(out/'motion_comparison.png',dpi=170);plt.close(fig)
    print(json.dumps({k:v for k,v in report.items() if k!='unit_evidence'},ensure_ascii=False,indent=2));return passed

if __name__=='__main__':raise SystemExit(0 if verify(Path(sys.argv[1])) else 1)

