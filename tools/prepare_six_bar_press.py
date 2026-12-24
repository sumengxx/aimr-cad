"""Refine screened candidates; source-bound design and independent static evidence."""
import csv,hashlib,json,math,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core.six_bar_press import complete_design,geometry,state,unit_output_statics,root
OUT=ROOT/'output/motion_practice/six_bar_press_20261030'
screen=json.loads((OUT/'screening_candidates.json').read_text(encoding='utf-8'))
refined=[]
for candidate in screen['top_candidates'][:3]:
    p=complete_design(candidate);gs=[geometry(p['alpha0_rad']+(p['alpha_dead_rad']-p['alpha0_rad'])*i/720,p) for i in range(721)]
    q1=root(lambda q:geometry(q,p)['y_m']-p['y_bottom_m']-.001,p['alpha0_rad'],p['alpha_dead_rad'])
    force=unit_output_statics(q1,p)
    refined.append(dict(parameters=p,stroke_mm=p['stroke_m']*1000,force_gain_at_1mm=1/force['hand_force_per_output'],
        min_rocker_angle_deg=min(g['rocker_angle_deg'] for g in gs),max_output_pressure_deg=max(g['output_pressure_deg'] for g in gs),
        max_normalized_jacobian_condition=max(g['normalized_jacobian_condition'] for g in gs),static_at_1mm=force))
p=refined[0]['parameters'];source=json.loads((OUT/'source_receipt.json').read_text(encoding='utf-8'))
plan=dict(status='designed_not_native_verified',source=source,architecture='source six-bar: ground, left rocker, ternary handle, right rocker, output rod, vertical ram;6R+1P,F=1',
 parameters=p,drive='prescribed handle absolute orientation; sinusoidal forward/return over2s; equivalent kinematic input, no motor hardware claim',
 force_scope='offline ideal quasistatic +1N output resistance, downward grip effort; no gravity/inertia/friction/material/FEA',
 native_point_contract='handle part origin at grip H, ram part origin at E; global Y measured directly',
 tolerances=dict(position_mm=.05,velocity_mm_s=1,acceleration_mm_s2=20,angular_velocity_deg_s=.05,force_ratio_relative=.02))
(ROOT/'examples/six_bar_press.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
(OUT/'refined_comparison.json').write_text(json.dumps(refined,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
rows=[]
with (OUT/'handle_velocity_rad_s.txt').open('w',encoding='ascii') as f:
    for i in range(2001):
        s=state(i/1000,p);f.write(f"{s['time_s']:.10f} {s['handle_omega_rad_s']:.15g}\n")
        rows.append(dict(time_s=s['time_s'],alpha_deg=math.degrees(s['alpha_rad']),ram_y_mm=s['y_m']*1000,ram_v_mm_s=s['ram_velocity_m_s']*1000,ram_a_mm_s2=s['ram_acceleration_m_s2']*1000,hand_y_mm=s['hand_y_m']*1000,hand_v_mm_s=s['hand_velocity_m_s']*1000,hand_a_mm_s2=s['hand_acceleration_m_s2']*1000))
with (OUT/'analytical_reference.csv').open('w',newline='',encoding='utf-8-sig') as f:
    w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
summary=dict(selected=refined[0],deadcentre_deg=math.degrees(p['alpha_dead_rad']),deadcentre_geometry=geometry(p['alpha_dead_rad'],p),
 unit_statics_deadcentre=unit_output_statics(p['alpha_dead_rad'],p),native='not_run',claim='screened tradeoff, not global optimum; exact deadcentre has no finite force-gain rating')
(OUT/'analytical_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
import matplotlib;matplotlib.use('Agg')
import matplotlib.pyplot as plt
fig,axs=plt.subplots(3,1,figsize=(10,8),sharex=True)
for ax,key,label in zip(axs,('ram_y_mm','ram_v_mm_s','ram_a_mm_s2'),('Ram Y (mm)','Velocity (mm/s)','Acceleration (mm/s2)')):
    ax.plot([r['time_s'] for r in rows],[r[key] for r in rows]);ax.grid(alpha=.2);ax.set_ylabel(label)
axs[0].set_title('Six-bar press — independent fixed-branch analytical cycle');axs[-1].set_xlabel('Time (s)');fig.tight_layout();fig.savefig(OUT/'analytical_cycle.png',dpi=170);plt.close(fig)
print(json.dumps({k:summary[k] for k in ('deadcentre_deg','unit_statics_deadcentre','claim')},ensure_ascii=False,indent=2));print('stroke_mm',p['stroke_m']*1000,'gain_1mm',refined[0]['force_gain_at_1mm'])
