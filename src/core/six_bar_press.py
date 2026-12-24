"""Source-topology six-bar hand press. SI; angle derivatives use handle alpha."""
import math
import numpy as np

def e(q):return np.array([math.cos(q),math.sin(q)])
def n(q):return np.array([-math.sin(q),math.cos(q)])

def geometry(alpha,p):
    a,b,c,d,k,L=(p[x] for x in ('a_m','b_m','c_m','d_m','k_m','rod_m'))
    direction=e(alpha);M=np.array([d,0])-b*direction;h=np.linalg.norm(M)
    if not abs(a-c)<h<a+c:raise ValueError('Four-bar branch not reachable')
    foot=(a*a-c*c+h*h)/(2*h);height=math.sqrt(a*a-foot*foot);unit=M/h
    P=foot*unit+height*np.array([-unit[1],unit[0]]);C=P+b*direction;Q=P+k*direction;H=P-p['handle_extension_m']*direction
    dx=p['slider_x_m']-Q[0]
    if abs(dx)>=L:raise ValueError('Output branch not reachable or singular')
    E=np.array([p['slider_x_m'],Q[1]+math.sqrt(L*L-dx*dx)])
    beta=math.atan2(P[1],P[0]);gamma=math.atan2(C[1],C[0]-d);v=E-Q
    J=np.array([[-a*math.sin(beta),c*math.sin(gamma),0],[a*math.cos(beta),-c*math.cos(gamma),0],[-np.dot(v,a*n(beta))/L,0,v[1]/L]])
    first=np.linalg.solve(J,-np.array([-b*math.sin(alpha),b*math.cos(alpha),-np.dot(v,k*n(alpha))/L]))
    bp,gp,yp=first;Pp=a*n(beta)*bp;Qp=Pp+k*n(alpha);Hp=Pp-p['handle_extension_m']*n(alpha);vp=np.array([0,yp])-Qp
    second=np.linalg.solve(J,np.r_[a*e(beta)*bp*bp+b*direction-c*e(gamma)*gp*gp,-(np.dot(vp,vp)+np.dot(v,a*e(beta)*bp*bp+k*direction))/L])
    bpp,gpp,ypp=second;Ppp=a*n(beta)*bpp-a*e(beta)*bp*bp;Hpp=Ppp+p['handle_extension_m']*direction
    normalized=J@np.diag([1,1,a])/a
    points={key:list(value) for key,value in dict(A=np.zeros(2),D=np.array([d,0]),P=P,C=C,Q=Q,E=E,H=H).items()}
    return dict(alpha_rad=alpha,beta_rad=beta,gamma_rad=gamma,rod_angle_rad=math.atan2(v[1],v[0]),points_m=points,
                y_m=E[1],y_dalpha=yp,y_dalpha2=ypp,hand_y_m=H[1],hand_dalpha=Hp[1],hand_dalpha2=Hpp[1],
                beta_dalpha=bp,gamma_dalpha=gp,beta_dalpha2=bpp,gamma_dalpha2=gpp,
                normalized_jacobian_condition=float(np.linalg.cond(normalized)),normalized_jacobian_det=float(np.linalg.det(normalized)),
                rocker_angle_deg=math.degrees(math.asin(abs(math.sin(gamma-beta)))),
                output_pressure_deg=math.degrees(math.acos(v[1]/L)),
                force_gain=None if abs(yp)<1e-10 else Hp[1]/yp)

def root(func,left,right):
    fl=func(left);fr=func(right)
    if fl*fr>0:raise ValueError('Root not bracketed')
    for _ in range(65):
        mid=(left+right)/2;fm=func(mid)
        if fl*fm<=0:right=mid
        else:left=mid;fl=fm
    return (left+right)/2

def complete_design(candidate,period=2):
    p={k:float(candidate[k]) for k in ('a_m','b_m','c_m','d_m','k_m','rod_m','slider_x_m','handle_extension_m')}
    if min(p.values())<=0 or not 0<p['k_m']<p['b_m']:raise ValueError('Invalid positive dimensions')
    p['alpha0_rad']=math.radians(candidate['input_start_deg'])
    approximate=math.radians(candidate['deadcentre_approx_deg'])
    p['alpha_dead_rad']=root(lambda q:geometry(q,p)['y_dalpha'],approximate-.02,approximate+.02)
    p['period_s']=period;p['tool_length_m']=.170
    p['y_bottom_m']=geometry(p['alpha_dead_rad'],p)['y_m']
    p['stroke_m']=geometry(p['alpha0_rad'],p)['y_m']-p['y_bottom_m']
    return p

def state(t,p):
    w=2*math.pi/p['period_s'];delta=p['alpha_dead_rad']-p['alpha0_rad']
    alpha=p['alpha0_rad']+.5*delta*(1-math.cos(w*t));ad=.5*delta*w*math.sin(w*t);add=.5*delta*w*w*math.cos(w*t)
    g=geometry(alpha,p);g.update(time_s=t,handle_omega_rad_s=ad,handle_acceleration_rad_s2=add,
        ram_velocity_m_s=g['y_dalpha']*ad,ram_acceleration_m_s2=g['y_dalpha2']*ad*ad+g['y_dalpha']*add,
        hand_velocity_m_s=g['hand_dalpha']*ad,hand_acceleration_m_s2=g['hand_dalpha2']*ad*ad+g['hand_dalpha']*add,
        left_omega_rad_s=g['beta_dalpha']*ad,right_omega_rad_s=g['gamma_dalpha']*ad)
    return g

def unit_output_statics(alpha,p):
    """15 independent rigid-body equilibrium equations; output resistance +1N Y."""
    g=geometry(alpha,p);pts={k:np.array(v) for k,v in g['points_m'].items()}
    bodies=['left','handle','right','rod','ram'];refs={'left':'A','handle':'H','right':'D','rod':'Q','ram':'E'}
    M=np.zeros((15,15));rhs=np.zeros(15)
    def force(body,point,col,fx,fy):
        row=3*bodies.index(body);r=np.array(point)-pts[refs[body]]
        M[row,col]+=fx;M[row+1,col]+=fy;M[row+2,col]+=r[0]*fy-r[1]*fx
    joints=[('A',[('left',1)]),('P',[('left',1),('handle',-1)]),('C',[('handle',1),('right',-1)]),
            ('D',[('right',1)]),('Q',[('handle',1),('rod',-1)]),('E',[('rod',1),('ram',-1)])]
    for i,(point,actions) in enumerate(joints):
        for body,sign in actions:force(body,pts[point],2*i,sign,0);force(body,pts[point],2*i+1,0,sign)
    guide=pts['E']+np.array([0,-.1]);force('ram',guide,12,1,0);M[14,13]=1
    force('handle',pts['H'],14,0,-1);rhs[13]=-1
    values=np.linalg.solve(M,rhs);residual=M@values-rhs
    return dict(hand_force_per_output=float(values[14]),joint_forces_per_output={name:list(values[2*i:2*i+2]) for i,(name,_) in enumerate(joints)},
                guide_normal_per_output=float(values[12]),guide_moment_m_per_output=float(values[13]),
                max_force_residual_N=float(max(abs(residual[i]) for i in range(15) if i%3!=2)),
                max_moment_residual_Nm=float(max(abs(residual[i]) for i in range(2,15,3))),
                virtual_work_hand_force_per_output=g['y_dalpha']/g['hand_dalpha'])
