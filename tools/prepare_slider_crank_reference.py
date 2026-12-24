"""Generate an offline reference figure and auditable constraint checks, no CAD."""
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from core.slider_crank import motion, position

OUT = ROOT / 'output/motion_practice/slider_crank_20261029/formula_supplement'


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    plan = json.loads((ROOT / 'examples/slider_crank_practice.json').read_text(encoding='utf8'))
    r, length = plan['crank_radius_mm']/1000, plan['rod_center_distance_mm']/1000
    assert plan['offset_mm'] == 0
    maxima = dict(length_m=0., velocity_m_s=0., acceleration_m_s2=0.)
    count = 0
    for branch in (-1, 1):
        for omega in (-math.pi, math.pi):
            for i in range(145):
                theta = i*math.pi/72
                b, c, _ = position(theta, r, length, branch=branch)
                dx, dy = c[0]-b[0], c[1]-b[1]
                vb = (-omega*b[1], omega*b[0])
                ab = (-omega**2*b[0], -omega**2*b[1])
                vx = vb[0] + dy*vb[1]/dx
                ax = ab[0] + dy*ab[1]/dx - ((vx-vb[0])**2 + vb[1]**2)/dx
                row = motion(theta, omega, r, length, branch=branch)
                maxima['length_m'] = max(maxima['length_m'], abs(math.hypot(dx,dy)-length))
                maxima['velocity_m_s'] = max(maxima['velocity_m_s'], abs(vx-row['velocity_m_s']))
                maxima['acceleration_m_s2'] = max(maxima['acceleration_m_s2'], abs(ax-row['acceleration_m_s2']))
                count += 1
    assert all(v < 1e-12 for v in maxima.values())
    with (OUT/'reference_samples.csv').open('w',encoding='utf-8-sig',newline='') as f:
        wr = csv.writer(f)
        wr.writerow(['theta_deg','branch','omega_rad_s','B_X_mm','B_Y_mm','C_X_mm','vC_X_mm_s','aC_X_mm_s2','origin'])
        for branch in (1,-1):
            for theta_deg in (0,45,90,135,180,225,270,315,360):
                row = motion(math.radians(theta_deg), math.pi, r, length, branch=branch)
                wr.writerow([theta_deg,branch,math.pi,*[v*1000 for v in row['crank_pin_m']],row['slider_m'][0]*1000,row['velocity_m_s']*1000,row['acceleration_m_s2']*1000,'offline_analytic_not_native'])

    # Standard plotting for an exact geometric diagram; this is not a native animation.
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams['font.sans-serif'] = ['Microsoft YaHei','SimHei','DejaVu Sans']
    plt.rcParams['axes.unicode_minus'] = False
    fig = plt.figure(figsize=(12,8), layout='constrained', facecolor='#faf9f6')
    grid = fig.add_gridspec(2,2,height_ratios=[1.05,1])
    ax = fig.add_subplot(grid[0,:])
    theta0 = math.radians(plan['initial_angle_deg'])
    b, c, _ = position(theta0,r,length)
    _, left, _ = position(theta0,r,length,branch=-1)
    bx, by, cx, lx = b[0]*1000,b[1]*1000,c[0]*1000,left[0]*1000
    ax.axhline(0,color='#9b9b94',lw=1)
    ax.add_patch(plt.Circle((bx,by),length*1000,fill=False,color='#d1cfc7',ls=':',lw=1))
    ax.plot([0,bx],[0,by],lw=5,color='#c67667',solid_capstyle='round',label='曲柄 r=25 mm')
    ax.plot([bx,cx],[by,0],lw=4,color='#4c7772',solid_capstyle='round',label='连杆 L=100 mm，当前 σ=+1')
    ax.plot([bx,lx],[by,0],lw=2,ls='--',color='#b4a995',label='另一根 σ=−1（未采用）')
    ax.scatter([0,bx,cx,lx],[0,by,0,0],s=55,color=['#434c50','#c67667','#4c7772','#b4a995'],zorder=5)
    for x,y,label,off in [(0,0,'O：固定轴',(-20,-24)),(bx,by,'B：曲柄销',(0,13)),(cx,0,'C：滑块销/质心同 X',(-53,-25)),(lx,0,'C−',(-8,-22))]:
        ax.annotate(label,(x,y),xytext=off,textcoords='offset points',fontsize=10)
    ax.annotate('',(133,0),(118,0),arrowprops={'arrowstyle':'->','color':'#434c50'})
    ax.text(124,4,'+X',fontsize=10)
    ax.annotate('',(0,55),(0,38),arrowprops={'arrowstyle':'->','color':'#434c50'})
    ax.text(2,49,'+Y',fontsize=10)
    ax.text(52,51,'初始角 = 45°   |   +Z 垂直纸面向外\n固定导路 y = 0；右根保持整周期连续',fontsize=11,color='#434c50')
    ax.set(xlim=(-100,140),ylim=(-32,65),aspect='equal',xlabel='全局 X / mm',ylabel='全局 Y / mm')
    ax.set_title('曲柄滑块：两种几何根与测量点（XY 投影）',loc='left',fontsize=15)
    ax.legend(loc='upper left',fontsize=9,frameon=False)
    t = [i/200 for i in range(401)]
    data = [motion(theta0+math.pi*v,math.pi,r,length) for v in t]
    px = fig.add_subplot(grid[1,0]);vx = fig.add_subplot(grid[1,1])
    px.plot(t,[v['slider_m'][0]*1000 for v in data],color='#4c7772',lw=2,label='绝对位置 xC(t)')
    px.plot(t,[(v['slider_m'][0]-c[0])*1000 for v in data],color='#b4a995',ls='--',lw=2,label='位移 xC(t)−xC(0)')
    px.set(title='位置与位移要分清',xlabel='t / s',ylabel='mm');px.legend(fontsize=9)
    vx.plot(t,[v['velocity_m_s']*1000 for v in data],color='#c67667',lw=2)
    vx.axhline(0,color='#9b9b94',lw=.8)
    vx.set_title('全局 X 有符号速度，示例 ω=+π rad/s',fontsize=12)
    vx.set(xlabel='t / s',ylabel='mm/s')
    for axis in (px,vx):axis.grid(alpha=.2)
    fig.suptitle('离线解析参考 · 不是 SolidWorks 运动结果',fontsize=12,color='#8b6958')
    fig.savefig(OUT/'geometry_and_measurement.png',dpi=150)
    fig.savefig(OUT/'geometry_and_measurement.svg')
    plt.close(fig)
    report = {
        'status':'passed_limited_offline_constraint_checks',
        'cases':count,'branches':[-1,1],'constant_speeds_rad_s':[-math.pi,math.pi],
        'theta_grid':'0..360 deg inclusive, step 2.5 deg',
        'method':'independent differentiated vector loop constraints vs explicit-root derivatives',
        'max_absolute_error':maxima,'absolute_tolerance_si':1e-12,
        'minimum_horizontal_rod_projection_mm':math.sqrt(length**2-r**2)*1000,
        'initial_positive_direction_reference':motion(theta0,math.pi,r,length),
        'source_sha256':hashlib.sha256((ROOT/'src/core/slider_crank.py').read_bytes()).hexdigest(),
        'plan_sha256':hashlib.sha256((ROOT/'examples/slider_crank_practice.json').read_bytes()).hexdigest(),
        'native_run_this_round':False,'full_cycle_interference':'not_run',
        'card_independent_test':'not_repeated_see_EVIDENCE_LEDGER.md',
        'limits':['zero offset','rigid planar links','0 < r < L','constant omega','not a complete RRP velocity solver','no native motion acceptance','no force or dynamics acceptance']}
    (OUT/'offline_verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'cases':count,'errors':maxima,'figure':str(OUT/'geometry_and_measurement.png')},ensure_ascii=False))


if __name__=='__main__':main()
