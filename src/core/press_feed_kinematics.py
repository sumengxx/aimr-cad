"""Offset crank press and phase-synchronised servo roll feed, rigid SI model."""
import math


def design(r=.030,l=.120,offset=.010,rpm=60.,pitch=.030,roller=.020,thickness=.002,
           feed_start_deg=90.,feed_end_deg=270.,clearance=.010,cycles=3):
    values=(r,l,offset,rpm,pitch,roller,thickness,clearance)
    if not all(math.isfinite(v) for v in values) or min(r,l,rpm,pitch,roller,thickness,clearance)<=0 or l<=r+abs(offset):
        raise ValueError('finite, positive and full-turn reachable geometry required')
    if not 0<=feed_start_deg<feed_end_deg<=360 or not isinstance(cycles,int) or cycles<1:raise ValueError('invalid feed interval/cycles')
    bottom=math.sqrt((l+r)**2-offset**2);top=math.sqrt((l-r)**2-offset**2)
    theta0=math.atan2(-bottom,offset);theta_top=math.atan2(top,-offset)
    top_phase=(theta_top-theta0)%(2*math.pi);period=60/rpm;tool=.080
    p=dict(r_m=r,l_m=l,offset_m=offset,rpm=rpm,omega_rad_s=2*math.pi/period,theta0_rad=theta0,
           period_s=period,cycles=cycles,duration_s=cycles*period,stroke_m=bottom-top,
           pin_bottom_m=bottom,pin_top_m=top,top_phase_rad=top_phase,tool_length_m=tool,
           sheet_top_y_m=-(bottom+tool-thickness-.001),sheet_thickness_m=thickness,pitch_m=pitch,roller_radius_m=roller,
           feed_start_rad=math.radians(feed_start_deg),feed_end_rad=math.radians(feed_end_deg),clearance_required_m=clearance)
    points=[p['feed_start_rad'],p['feed_end_rad']]
    points += [q for q in (0,top_phase,2*math.pi) if p['feed_start_rad']<=q<=p['feed_end_rad']]
    p['min_feed_clearance_m']=min(press(q/p['omega_rad_s'],p)['clearance_m'] for q in points)
    if p['min_feed_clearance_m']<clearance:raise ValueError('feed interval overlaps the punch approach zone')
    return p


def press(t,p):
    r,l,e,w,theta0=(p[k] for k in ('r_m','l_m','offset_m','omega_rad_s','theta0_rad'))
    theta=theta0+w*t;ax=r*math.cos(theta);ay=r*math.sin(theta)
    avx=-r*w*math.sin(theta);avy=r*w*math.cos(theta);aax=-r*w*w*math.cos(theta);aay=-r*w*w*math.sin(theta)
    u=e-ax;ud=-avx;udd=-aax;q=math.sqrt(l*l-u*u)
    by=ay-q;vy=avy+u*ud/q;acc=aay+(ud*ud+u*udd)/q+u*u*ud*ud/q**3
    tip=by-p['tool_length_m'];delta=math.atan2(-q,u)
    return dict(theta_rad=theta,A_m=(ax,ay),B_m=(e,by),tip_y_m=tip,pin_velocity_m_s=vy,pin_acceleration_m_s2=acc,
                rod_angle_rad=delta,rod_omega_rad_s=ud/q,rod_alpha_rad_s2=udd/q+u*ud*ud/q**3,
                A_velocity_m_s=(avx,avy),A_acceleration_m_s2=(aax,aay),clearance_m=tip-p['sheet_top_y_m'])


def feed(t,p):
    period=p['period_s'];cycle=math.floor(t/period+1e-12);phase=(t-cycle*period)*p['omega_rad_s']
    a,b=p['feed_start_rad'],p['feed_end_rad'];duration=(b-a)/p['omega_rad_s'];pitch=p['pitch_m']
    if phase<=a:f=fd=fdd=0.
    elif phase>=b:f=1.;fd=fdd=0.
    else:
        u=(phase-a)/(b-a);f=10*u**3-15*u**4+6*u**5
        fd=30*u*u*(1-u)**2/duration;fdd=(60*u-180*u*u+120*u**3)/duration**2
    x=pitch*(cycle+f);v=pitch*fd;acc=pitch*fdd;radius=p['roller_radius_m']
    return dict(phase_rad=phase,cycle=cycle,advance_m=x,velocity_m_s=v,acceleration_m_s2=acc,
                roller_angle_rad=x/radius,roller_omega_rad_s=v/radius,roller_alpha_rad_s2=acc/radius,feeding=a<phase<b)


def state(t,p):
    return dict(time_s=t,press=press(t,p),feed=feed(t,p))
