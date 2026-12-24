"""Declared-design, zero-offset slider-crank kinematics, SI units."""
import math

def position(theta,r=.025,l=.100,*,branch=1):
    """Zero-offset geometry; branch is sign(Cx-Bx), never chosen by time step."""
    if not all(math.isfinite(v) for v in (theta,r,l)) or not (0<r<l):
        raise ValueError('require finite inputs and 0 < crank radius < rod length')
    if isinstance(branch,bool) or branch not in (-1,1):
        raise ValueError('branch must be +1 or -1')
    b=(r*math.cos(theta),r*math.sin(theta));d=branch*math.sqrt(l*l-b[1]*b[1])
    return b,(b[0]+d,0.),math.atan2(-b[1],d)

def motion(theta,omega,r=.025,l=.100,*,branch=1):
    """Constant crank speed only, SI units; no crank angular acceleration term."""
    if not math.isfinite(omega):raise ValueError('omega must be finite')
    b,c,beta=position(theta,r,l,branch=branch);s=math.sin(theta);co=math.cos(theta);d=math.sqrt(l*l-r*r*s*s)
    v=omega*(-r*s-branch*r*r*s*co/d)
    a=omega*omega*(-r*co-branch*(r*r*(co*co-s*s)/d+r**4*s*s*co*co/d**3))
    return {'theta_rad':theta,'crank_pin_m':b,'slider_m':c,'rod_angle_rad':beta,'velocity_m_s':v,'acceleration_m_s2':a}

def capsule(length,radius):
    return {'type':'path','start':[0,-radius],'segments':[
        {'type':'line','to':[length,-radius]},
        {'type':'arc','to':[length,radius],'center':[length,0],'clockwise':False},
        {'type':'line','to':[0,radius]},
        {'type':'arc','to':[0,-radius],'center':[0,0],'clockwise':False}]}
