import math,unittest
from core.shaper_kinematics import design,state


def solve(matrix,rhs):
    a=[list(row)+[v] for row,v in zip(matrix,rhs)]
    for k in range(len(a)):
        pivot=max(range(k,len(a)),key=lambda i:abs(a[i][k]));a[k],a[pivot]=a[pivot],a[k]
        scale=a[k][k]
        if abs(scale)<1e-12:raise ValueError('singular closure Jacobian')
        a[k]=[v/scale for v in a[k]]
        for i in range(len(a)):
            if i!=k:
                scale=a[i][k];a[i]=[v-scale*w for v,w in zip(a[i],a[k])]
    return [r[-1] for r in a]


class ShaperTests(unittest.TestCase):
    def test_synthesis_and_reversals(self):
        p=design();self.assertAlmostEqual(math.degrees(p['alpha_rad']),18)
        self.assertAlmostEqual(p['cutting_time_s'],.6);self.assertAlmostEqual(p['return_time_s'],.4)
        for t,x in ((0,0),(.6,.3),(1,0)):
            s=state(t,p);self.assertAlmostEqual(s['R_m'][0],x,places=12);self.assertAlmostEqual(s['ram_velocity_m_s'],0,places=12)
        for i in range(1,100):
            self.assertGreater(state(.6*i/100,p)['ram_velocity_m_s'],0)
            self.assertLess(state(.6+.4*i/100,p)['ram_velocity_m_s'],0)

    def test_independent_constraint_jacobian_and_coriolis(self):
        p=design();L=p['lever_m'];l=p['rod_m']
        for i in range(361):
            s=state(i/360,p);rho=s['slot_coordinate_m'];beta=s['lever_angle_rad'];delta=s['rod_angle_rad']
            co,si=math.cos(beta),math.sin(beta);cd,sd=math.cos(delta),math.sin(delta)
            j=[[co,-rho*si,0,0],[si,rho*co,0,0],[0,-L*si,-l*sd,-1],[0,L*co,l*cd,0]]
            rd,bd,dd,xd=solve(j,[*s['B_velocity_m_s'],0,0])
            rhs=[s['B_acceleration_m_s2'][0]+2*rd*bd*si+rho*bd*bd*co,
                 s['B_acceleration_m_s2'][1]-2*rd*bd*co+rho*bd*bd*si,
                 L*co*bd*bd+l*cd*dd*dd,L*si*bd*bd+l*sd*dd*dd]
            rdd,bdd,ddd,xdd=solve(j,rhs)
            for a,b in ((rd,s['slot_velocity_m_s']),(bd,s['lever_omega_rad_s']),(dd,s['rod_omega_rad_s']),(xd,s['ram_velocity_m_s']),
                        (rdd,s['slot_acceleration_m_s2']),(bdd,s['lever_alpha_rad_s2']),(ddd,s['rod_alpha_rad_s2']),(xdd,s['ram_acceleration_m_s2'])):
                self.assertAlmostEqual(a,b,places=10)
            for k,(u,ju) in enumerate(((co,-si),(si,co))):
                self.assertAlmostEqual((rdd-rho*bd*bd)*u+rho*bdd*ju+s['coriolis_m_s2'][k],s['B_acceleration_m_s2'][k],places=10)

    def test_position_finite_difference(self):
        p=design();dt=1e-5
        for i in range(101):
            t=i/100;s=state(t,p);lo=state(t-dt,p)['R_m'][0];hi=state(t+dt,p)['R_m'][0]
            self.assertAlmostEqual((hi-lo)/(2*dt),s['ram_velocity_m_s'],places=6)
            self.assertLess(abs((hi-2*s['R_m'][0]+lo)/dt**2-s['ram_acceleration_m_s2']),2e-5)

    def test_invalid_geometry(self):
        for kwargs in (dict(quick_return=1),dict(rpm=0),dict(rod=.001),dict(stroke=float('nan'))):
            with self.assertRaises(ValueError):design(**kwargs)


if __name__=='__main__':unittest.main()
