import math,unittest
import numpy as np
from core.six_bar_press import geometry,complete_design,state,unit_output_statics,e,n

C=dict(a_m=.240,b_m=.090,c_m=.260,d_m=.240,k_m=.063,rod_m=.160,slider_x_m=.115,handle_extension_m=.18,input_start_deg=15.75,deadcentre_approx_deg=80.75)
P=complete_design(C)

class SixBarTests(unittest.TestCase):
    def test_independent_cartesian_closure_derivatives(self):
        # Unknowns Px,Py,Cx,Cy,Ey; five Cartesian constraints, no angle Jacobian.
        for q in np.linspace(P['alpha0_rad'],P['alpha_dead_rad'],181):
            g=geometry(q,P);points=g['points_m'];A=np.array(points['P']);B=np.array(points['C']);D=np.array(points['D']);v=np.array(points['E'])-np.array(points['Q']);r=P['k_m']/P['b_m']
            J=np.zeros((5,5));J[0,:2]=2*A;J[1,2:4]=2*(B-D);J[2,:4]=[-1,0,1,0];J[3,:4]=[0,-1,0,1];J[4,:2]=-2*(1-r)*v;J[4,2:4]=-2*r*v;J[4,4]=2*v[1]
            first=np.linalg.solve(J,np.r_[0,0,P['b_m']*n(q),0])
            vp=np.array([0,first[4]])-(1-r)*first[:2]-r*first[2:4]
            second=np.linalg.solve(J,np.r_[-2*np.dot(first[:2],first[:2]),-2*np.dot(first[2:4],first[2:4]),-P['b_m']*e(q),-2*np.dot(vp,vp)])
            self.assertAlmostEqual(first[4],g['y_dalpha'],places=11);self.assertAlmostEqual(second[4],g['y_dalpha2'],places=10)
            self.assertLess(abs(np.linalg.norm(A)-P['a_m']),1e-12);self.assertLess(abs(np.linalg.norm(B-D)-P['c_m']),1e-12)
    def test_finite_differences(self):
        for q in np.linspace(P['alpha0_rad']+.001,P['alpha_dead_rad']-.001,71):
            h=1e-4;g=geometry(q,P);plus=geometry(q+h,P);minus=geometry(q-h,P)
            self.assertAlmostEqual((plus['y_m']-minus['y_m'])/(2*h),g['y_dalpha'],delta=2e-8)
            self.assertAlmostEqual((plus['y_m']-2*g['y_m']+minus['y_m'])/h**2,g['y_dalpha2'],delta=1e-7)
    def test_static_newton_vs_virtual_work(self):
        for q in np.linspace(P['alpha0_rad'],P['alpha_dead_rad'],101):
            s=unit_output_statics(q,P)
            self.assertAlmostEqual(s['hand_force_per_output'],s['virtual_work_hand_force_per_output'],places=11)
            self.assertLess(s['max_force_residual_N'],1e-11);self.assertLess(s['max_moment_residual_Nm'],1e-11)
    def test_deadcentre_is_regular_configuration(self):
        q=P['alpha_dead_rad'];g=geometry(q,P)
        self.assertLess(abs(g['y_dalpha']),1e-12)
        self.assertLess(geometry(q-.001,P)['y_dalpha'],0);self.assertGreater(geometry(q+.001,P)['y_dalpha'],0)
        self.assertGreater(abs(g['normalized_jacobian_det']),.1)
        self.assertLess(abs(unit_output_statics(q,P)['hand_force_per_output']),1e-11)
    def test_cycle_and_invalid_branch(self):
        self.assertAlmostEqual(state(0,P)['y_m'],state(2,P)['y_m'],places=12)
        self.assertAlmostEqual(state(1,P)['y_m'],P['y_bottom_m'],places=12)
        self.assertLess(state(.5,P)['ram_velocity_m_s'],0);self.assertGreater(state(1.5,P)['ram_velocity_m_s'],0)
        with self.assertRaises(ValueError):geometry(.5,dict(P,rod_m=.001,slider_x_m=3))

if __name__=='__main__':unittest.main()
