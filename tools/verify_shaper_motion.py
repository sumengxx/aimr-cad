"""Compare actual native arrays/CSV with independent, fixed design kinematics."""
import csv,hashlib,json,math,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core.shaper_kinematics import state


def read_csv(path):
    raw=path.read_bytes()
    try:text=raw.decode('utf-8-sig')
    except UnicodeDecodeError:text=raw.decode('gb18030')
    rows=list(csv.reader(text.splitlines()));return rows[1],[(float(r[0]),float(r[1])) for r in rows[2:] if r]


def verify(path):
    path=path.resolve();out=path.parent;native=json.loads(path.read_text(encoding='utf-8-sig'));plan=json.loads((ROOT/'examples/shaper_practice.json').read_text(encoding='utf-8'));p=plan['parameters']
    times=native['time_s'];assert len(times)>=26 and abs(times[0])<1e-9 and abs(times[-1]-p['period_s'])<1e-9
    assert all(b>a for a,b in zip(times,times[1:])) and native['active_motor_count']==1
    keys=['ram_position_raw','ram_velocity_raw','ram_acceleration_raw','crank_omega_raw','lever_omega_raw','lever_alpha_raw']
    factors=[1000,1000,1000,1,1,1];units=['(mm)','(mm/sec)','(mm/sec**2)','(deg/sec)','(deg/sec)','(deg/sec**2)']
    unit_evidence={}
    for key,factor,unit in zip(keys,factors,units):
        a=native[key];assert len(a)==len(times) and all(math.isfinite(v) for v in a)
        header,rows=read_csv(Path(native[key+'_csv']));assert unit in header[1],header
        assert len(rows)==len(times) and max(abs(t-r[0]) for t,r in zip(times,rows))<1e-8
        assert max(abs(v*factor-r[1]) for v,r in zip(a,rows))<1e-6
        unit_evidence[key]=header
    rows=[];errors={k:0 for k in keys}
    for i,t in enumerate(times):
        expected=state(t,p);values=[expected['R_m'][0]*1000,expected['ram_velocity_m_s']*1000,expected['ram_acceleration_m_s2']*1000,
                                 math.degrees(p['omega_rad_s']),math.degrees(expected['lever_omega_rad_s']),math.degrees(expected['lever_alpha_rad_s2'])]
        row={'time_s':t}
        for key,factor,value in zip(keys,factors,values):
            raw=native[key][i]*factor;row[key]=raw;row[key+'_expected']=value;errors[key]=max(errors[key],abs(raw-value))
        rows.append(row)
    limits=dict(zip(keys,[.05,1,20,.01,.01,.1]));passed=all(errors[k]<=limits[k] for k in keys)
    reversals=[i for i in range(1,len(times)-1) if abs(native['ram_velocity_raw'][i]*1000)<.001 and native['ram_velocity_raw'][i-1]>0 and native['ram_velocity_raw'][i+1]<0]
    assert len(reversals)==1, 'Native cutting/return reversal is not unique'
    cut_index=reversals[0];tcut=times[cut_index]-times[0];treturn=times[-1]-times[cut_index]
    assert abs(tcut-p['cutting_time_s'])<1e-8 and abs(tcut/treturn-p['quick_return'])<1e-6
    assert all(v>0 for v in native['ram_velocity_raw'][1:cut_index]) and all(v<0 for v in native['ram_velocity_raw'][cut_index+1:-1])
    report=dict(status='passed' if passed else 'failed',state_file=path.name,state_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                actual_sample_count=len(times),native_max_errors=errors,tolerances=limits,unit_evidence=unit_evidence,
                native_crank_speed_deg_s=[min(native['crank_omega_raw']),max(native['crank_omega_raw'])],
                native_stroke_mm=(native['ram_position_raw'][cut_index]-native['ram_position_raw'][0])*1000,
                cutting_time_s=tcut,return_time_s=treturn,quick_return=tcut/treturn,fitted_parameters=[],
                assembly_sha256=native['assembly_sha256'])
    outpath=path.with_name(path.stem+'_comparison.json');outpath.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    with path.with_name(path.stem+'_comparison.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    if passed:
        import matplotlib;matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        reference=[state(i/1440,p) for i in range(1441)];fig,axes=plt.subplots(3,1,figsize=(10,8),sharex=True)
        for ax,key,ek,label in zip(axes,keys[:3],('R_m','ram_velocity_m_s','ram_acceleration_m_s2'),('X (mm)','Velocity (mm/s)','Acceleration (mm/s²)')):
            y=[(s[ek][0] if ek=='R_m' else s[ek])*1000 for s in reference];ax.plot([s['time_s'] for s in reference],y,label='Independent analysis');ax.plot(times,[r[key] for r in rows],'o',ms=3,label='SolidWorks native');ax.axvline(tcut,color='gray',ls='--');ax.grid(alpha=.2);ax.set_ylabel(label)
        axes[0].legend();axes[0].set_title('Shaper — analytical / native Motion comparison');axes[-1].set_xlabel('Time (s)');fig.tight_layout();fig.savefig(out/'motion_comparison.png',dpi=180);plt.close(fig)
    print(json.dumps(report,ensure_ascii=False,indent=2));return passed


if __name__=='__main__':raise SystemExit(0 if verify(Path(sys.argv[1])) else 1)
