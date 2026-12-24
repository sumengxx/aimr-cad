import math,unittest
from core.slider_crank import position,motion

class SliderCrankTests(unittest.TestCase):
    def test_stroke_and_geometric_closure(self):
        self.assertAlmostEqual(position(0)[1][0],.125,12)
        self.assertAlmostEqual(position(math.pi)[1][0],.075,12)
        for i in range(73):
            b,c,_=position(i*math.pi/36)
            self.assertAlmostEqual(math.dist(b,c),.1,12)

    def test_derivatives_against_positions(self):
        h=1e-4;w=math.pi
        for t in [.07,.23,.51,.87,1.13,1.71]:
            theta=math.pi/4+w*t;row=motion(theta,w)
            p0=position(theta)[1][0];pp=position(theta+w*h)[1][0];pm=position(theta-w*h)[1][0]
            self.assertLess(abs((pp-pm)/(2*h)-row['velocity_m_s']),1e-7)
            self.assertLess(abs((pp-2*p0+pm)/(h*h)-row['acceleration_m_s2']),1e-6)

    def test_both_branches_against_differentiated_loop_constraints(self):
        # Independent dot-product constraints, not the explicit sqrt derivative.
        for branch in (-1,1):
            for w in (-math.pi,math.pi):
                for i in range(145):
                    theta=i*math.pi/72
                    b,c,beta=position(theta,branch=branch)
                    dx,dy=c[0]-b[0],c[1]-b[1]
                    self.assertEqual(1 if dx>0 else -1,branch)
                    self.assertAlmostEqual(math.hypot(dx,dy),.1,12)
                    self.assertAlmostEqual(math.cos(beta)*.1,dx,12)
                    self.assertAlmostEqual(math.sin(beta)*.1,dy,12)
                    vb=(-w*b[1],w*b[0]);ab=(-w*w*b[0],-w*w*b[1])
                    vx=vb[0]+dy*vb[1]/dx
                    relative_v2=(vx-vb[0])**2+vb[1]**2
                    ax=ab[0]+dy*ab[1]/dx-relative_v2/dx
                    actual=motion(theta,w,branch=branch)
                    self.assertAlmostEqual(actual['velocity_m_s'],vx,12)
                    self.assertAlmostEqual(actual['acceleration_m_s2'],ax,12)

    def test_branch_and_invalid_inputs(self):
        self.assertAlmostEqual(position(0,branch=-1)[1][0],-.075,12)
        self.assertAlmostEqual(position(math.pi,branch=-1)[1][0],-.125,12)
        for theta,r,l in [(float('nan'),.025,.1),(0,float('inf'),.1),(0,.1,.1),(0,.2,.1),(0,0,.1)]:
            with self.assertRaises(ValueError):position(theta,r,l)
        for branch in (0,2,True):
            with self.assertRaises(ValueError):position(0,branch=branch)
        with self.assertRaises(ValueError):motion(0,float('nan'))

    def test_crank_dead_centres_are_not_rrp_position_singularities(self):
        for theta in (0,math.pi):
            b,c,_=position(theta)
            self.assertAlmostEqual(motion(theta,math.pi)['velocity_m_s'],0,12)
            self.assertAlmostEqual(abs(c[0]-b[0]),.1,12)
