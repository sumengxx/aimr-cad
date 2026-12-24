"""Six-link crank/slotted-lever shaper; SI, rigid kinematics only."""
import math


def design(stroke=.300, quick_return=1.5, centres=.150, rod=.150, rpm=60.):
    if not all(math.isfinite(v) and v>0 for v in (stroke,quick_return,centres,rod,rpm)) or quick_return<=1:
        raise ValueError('positive finite inputs and quick_return > 1 required')
    alpha=math.pi/2*(quick_return-1)/(quick_return+1)
    r=centres*math.sin(alpha);lever=stroke/(2*math.sin(alpha));height=lever*math.cos(alpha)
    if rod<=lever-height:raise ValueError('connecting rod cannot reach the selected ram line')
    # Monotonic Px->Rx is needed for the tangent limits to be the ram limits.
    if lever*math.cos(alpha)-lever*math.sin(alpha)*(lever-height)/math.sqrt(rod*rod-(lever-height)**2)<=0:
        raise ValueError('possible additional ram reversal; choose a longer connecting rod')
    period=60/rpm
    return dict(stroke_m=stroke,quick_return=quick_return,d_m=centres,r_m=r,lever_m=lever,rod_m=rod,
                height_m=height,alpha_rad=alpha,rpm=rpm,omega_rad_s=-rpm*2*math.pi/60,
                theta0_rad=math.pi+alpha,period_s=period,
                cutting_time_s=period*quick_return/(1+quick_return),return_time_s=period/(1+quick_return))


def state(t,p):
    r,d,L,l,h=(p[k] for k in ('r_m','d_m','lever_m','rod_m','height_m'))
    omega=p['omega_rad_s'];theta=p['theta0_rad']+omega*t
    bx=r*math.cos(theta);by=d+r*math.sin(theta)
    vb=(-r*omega*math.sin(theta),r*omega*math.cos(theta))
    ab=(-r*omega*omega*math.cos(theta),-r*omega*omega*math.sin(theta))
    rho=math.hypot(bx,by);q=rho*rho;beta=math.atan2(by,bx)
    bd=(bx*vb[1]-by*vb[0])/q
    bdd=(bx*ab[1]-by*ab[0])/q-2*bd*(bx*vb[0]+by*vb[1])/q
    rd=(bx*vb[0]+by*vb[1])/rho
    rdd=(vb[0]**2+vb[1]**2+bx*ab[0]+by*ab[1]-rd*rd)/rho
    px=L*bx/rho;py=L*by/rho
    vp=(-bd*py,bd*px);ap=(-bdd*py-bd*bd*px,bdd*px-bd*bd*py)
    dy=h-py;dx=math.sqrt(l*l-dy*dy)
    x=px+dx;v=vp[0]+dy*vp[1]/dx;a=ap[0]+dy*ap[1]/dx-l*l*vp[1]**2/dx**3
    delta=math.atan2(dy,dx);dd=-vp[1]/dx;ddd=-ap[1]/dx+dy*vp[1]**2/dx**3
    u=(bx/rho,by/rho);ju=(-u[1],u[0]);coriolis=tuple(2*rd*bd*e for e in ju)
    return dict(time_s=t,theta_rad=theta,B_m=(bx,by),P_m=(px,py),R_m=(x,h),
                B_velocity_m_s=vb,B_acceleration_m_s2=ab,P_velocity_m_s=vp,P_acceleration_m_s2=ap,
                ram_velocity_m_s=v,ram_acceleration_m_s2=a,lever_angle_rad=beta,
                lever_omega_rad_s=bd,lever_alpha_rad_s2=bdd,slot_coordinate_m=rho,
                slot_velocity_m_s=rd,slot_acceleration_m_s2=rdd,coriolis_m_s2=coriolis,
                rod_angle_rad=delta,rod_omega_rad_s=dd,rod_alpha_rad_s2=ddd)
