"""Independent balanced free-body fixtures and deliberate evidence corruption."""
import copy,math,unittest
from mechanics.bolted_probe import (audit,convergence,POLICY,
    MONITOR_POSITION_TOL_M,_monitor_positions_match)

def fixture():
    e={'arguments':{'ux':1e-5,'mu':.3,'preload':1000.},'stage':'completed','solver_error':0,
       'connector_forces':[100.,0,0,100.,0,0,1000.,1000.,0,0,0,0,0,0,0,0],
       'stress':[1,1e7,1,1e7],'displacement':[1,0,2,1e-5],'mesh':{'worst_jacobian':2.}}
    raw={'boundaries':{},'reaction':[]};number=0
    for name,z in [('bottom',0.),('top',.01),('lower',.005),('upper',.005)]:
        row={'nodes':[],'displacements':{a:[] for a in 'xyz'}}
        for x,y in [(-.01,-.01),(-.01,.01),(.01,-.01),(.01,.01)]:
            number+=1;row['nodes'] += [number,x,y,z]
            for a in 'xyz':row['displacements'][a] += [number,1e-5 if a=='x' and name in ('top','upper') else 0.]
            fx={'bottom':-75.,'top':75.}.get(name,0.);my=-.75 if name=='bottom' else 0.
            raw['reaction'] += [number,fx,0.,0.,abs(fx),0.,my,0.,abs(my)]
        if name in ('lower','upper'):
            direction=-1 if name=='lower' else 1
            row['forces']={'normal':[0.,0.,direction*1000.,1000.], 'friction':[-direction*200.,0.,0.,200.]}
        raw['boundaries'][name]=row
    return e,raw

class BoltedProbeTests(unittest.TestCase):
    def setUp(self):self.e,self.raw=fixture()
    def errors(self):return audit(self.e,self.raw)['errors']
    def test_balanced_free_body_and_bolt_stress(self):
        a=audit(self.e,self.raw);self.assertEqual(a['numerical_status'],'passed');self.assertFalse(a['engineering_accepted']);self.assertEqual(a['mechanical_status'],'unverified')
        self.assertEqual(a['metrics']['reaction_N'],[0.,0.,0.]);self.assertLess(math.hypot(*a['metrics']['moment_Nm']),1e-12)
        self.assertEqual(a['metrics']['corner_signed_slip_range_m'],[1e-5,1e-5])
    def test_force_imbalance(self):
        self.raw['reaction'][1]+=10;self.assertIn('GLOBAL_FORCE_IMBALANCE',self.errors())
    def test_moment_imbalance(self):
        self.raw['reaction'][6]+=.01;self.assertIn('GLOBAL_MOMENT_IMBALANCE',self.errors())
    def test_missing_friction_is_unknown(self):
        self.raw['boundaries']['upper']['forces'].pop('friction');a=audit(self.e,self.raw);self.assertEqual(a['numerical_status'],'unverified');self.assertIn('FRICTION_RESULT_MISSING',a['pending'])
    def test_not_treating_zero_mu_missing_force_as_zero(self):
        self.e['arguments']['mu']=0.;self.raw['boundaries']['upper']['forces'].pop('friction');self.assertIn('ZERO_FRICTION_PATH',self.errors())
    def test_excess_friction(self):
        self.raw['boundaries']['upper']['forces']['friction']=[-400.,0,0,400.];self.assertIn('COULOMB_BOUND',self.errors())
    def test_contact_action_reaction(self):
        self.raw['boundaries']['lower']['forces']['normal']=[0,0,-900,900];self.assertIn('CONTACT_ACTION_REACTION',self.errors())
    def test_wrong_displacement_direction(self):
        self.e['arguments']['ux']=-1e-5;self.assertIn('RELATIVE_SLIP_NOT_DEMONSTRATED',self.errors());self.assertIn('FRICTION_DIRECTION',self.errors())
    def test_connector_resultant_corruption(self):
        self.e['connector_forces'][3]=200.;self.assertEqual(audit(self.e,self.raw)['numerical_status'],'unverified')
    def test_missing_displacement_node(self):
        self.raw['boundaries']['upper']['displacements']['x']=[];self.assertEqual(audit(self.e,self.raw)['numerical_status'],'unverified')
    def test_strength_limit(self):
        self.e['connector_forces'][10]=2.;self.e['connector_forces'][11]=2.;p=dict(POLICY,bolt_stress_limit_Pa=100e6)
        self.assertIn('STRESS_LIMIT',audit(self.e,self.raw,p)['errors'])
    def test_convergence_requires_finer_distinct_meshes_and_valid_results(self):
        a=audit(self.e,self.raw);rows=[{'mesh_mm':s,'audit':copy.deepcopy(a)} for s in (2.5,1.8,1.2)];self.assertEqual(convergence(rows),[])
        rows[-1]['audit']['metrics']['solid_stress_Pa']*=1.1;self.assertIn('NOT_CONVERGED_SOLID_PEAK_STRESS',convergence(rows))
        rows[-1]['audit']['numerical_status']='failed';self.assertEqual(convergence(rows),['THREE_VALID_LEVELS_REQUIRED'])

    def test_convergence_uses_three_finest_levels_of_a_longer_series(self):
        a=audit(self.e,self.raw);rows=[{'mesh_mm':s,'audit':copy.deepcopy(a)} for s in (2.5,1.8,1.2,.9)]
        self.assertEqual(convergence(rows),[])
        rows[-1]['audit']['metrics']['solid_stress_Pa']*=1.1
        self.assertIn('NOT_CONVERGED_SOLID_PEAK_STRESS',convergence(rows))

    def test_monitor_position_tolerance_is_precision_not_physics(self):
        self.assertEqual(MONITOR_POSITION_TOL_M,1e-8)
        self.assertTrue(_monitor_positions_match([0.,0.,0.],[8.66e-9,0.,0.]))
        self.assertFalse(_monitor_positions_match([0.,0.,0.],[1.1e-8,0.,0.]))

if __name__=='__main__':unittest.main()
