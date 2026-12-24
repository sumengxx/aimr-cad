import math,unittest
from core.press_feed_kinematics import design,press,feed


class PressFeedTests(unittest.TestCase):
    def test_offset_dead_centres(self):
        p=design();lo=press(0,p);hi=press(p['top_phase_rad']/p['omega_rad_s'],p)
        self.assertAlmostEqual(-lo['B_m'][1],p['pin_bottom_m'],places=12)
        self.assertAlmostEqual(-hi['B_m'][1],p['pin_top_m'],places=12)
        self.assertAlmostEqual(lo['pin_velocity_m_s'],0,places=12);self.assertAlmostEqual(hi['pin_velocity_m_s'],0,places=12)
        self.assertNotAlmostEqual(p['top_phase_rad'],math.pi,places=3)

    def test_independent_two_equation_derivatives(self):
        p=design();l=p['l_m']
        for i in range(361):
            s=press(i/360,p);d=s['rod_angle_rad'];avx,avy=s['A_velocity_m_s'];aax,aay=s['A_acceleration_m_s2']
            dd=avx/(l*math.sin(d));vy=avy+l*math.cos(d)*dd
            ddd=(-aax+l*math.cos(d)*dd*dd)/(-l*math.sin(d))
            ay=aay+l*math.cos(d)*ddd-l*math.sin(d)*dd*dd
            self.assertAlmostEqual(vy,s['pin_velocity_m_s'],places=11)
            self.assertAlmostEqual(ay,s['pin_acceleration_m_s2'],places=10)
            self.assertAlmostEqual(ddd,s['rod_alpha_rad_s2'],places=10)
            self.assertAlmostEqual(math.dist(s['A_m'],s['B_m']),l,places=12)

    def test_differences_and_roll_no_slip(self):
        p=design();dt=1e-5
        for i in range(1,300):
            t=i/100;s=press(t,p);a=press(t-dt,p)['B_m'][1];b=press(t+dt,p)['B_m'][1]
            self.assertLess(abs((b-a)/(2*dt)-s['pin_velocity_m_s']),1e-7)
            self.assertLess(abs((b-2*s['B_m'][1]+a)/dt**2-s['pin_acceleration_m_s2']),2e-5)
            f=feed(t,p);self.assertAlmostEqual(f['advance_m'],p['roller_radius_m']*f['roller_angle_rad'],places=12)

    def test_three_cycles_and_zero_boundary_derivatives(self):
        p=design()
        for cycle in range(4):
            f=feed(cycle,p);self.assertAlmostEqual(f['advance_m'],cycle*.03,places=12)
        for cycle in range(3):
            for local,advance in ((.25,cycle*.03),(.75,(cycle+1)*.03)):
                f=feed(cycle+local,p);self.assertAlmostEqual(f['advance_m'],advance,places=12)
                self.assertAlmostEqual(f['velocity_m_s'],0,places=12);self.assertAlmostEqual(f['acceleration_m_s2'],0,places=12)
        self.assertGreater(p['min_feed_clearance_m'],p['clearance_required_m'])

    def test_invalid_timing_rejected(self):
        with self.assertRaises(ValueError):design(feed_start_deg=0,feed_end_deg=180)
        with self.assertRaises(ValueError):design(l=.035)
        with self.assertRaises(ValueError):design(pitch=-.03)


if __name__=='__main__':unittest.main()
