"""Pressure/pure-torque integrity controls; these fake files are NOT solver proof."""
import copy,math,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
from core import workflow_runner as w
from mechanics import requirements as r,single_part as joint,load_cases,annular_reference
import test_mechanics as m0
from unittest.mock import Mock
from simulation.static_surface import reset_when_empty

class LoadTests(unittest.TestCase):
    def setUp(self):
        self.f=m0.RequirementTests();self.f.setUp();self.addCleanup(self.f.doCleanups);self.root=self.f.directory
        self.config=w.read(ROOT/'examples/m2_loads.json');self.config['mechanical']=str(self.root/'spec.json');self.path=self.root/'config.json'
        for name in ('geometry_audit.json','build_result.json'):w.atomic(self.root/name,{'unit_test_only':True})
        self.geometry={'geometry_status':'passed','native':str(self.f.native),'native_sha256':w.sha(self.f.native),'model_binding':self.f.model,'receipts':[{'path':str(self.root/name),'sha256':w.sha(self.root/name)} for name in ('geometry_audit.json','build_result.json')]}
        self.configure(0)
    def configure(self,index):
        self.spec=w.read(ROOT/'examples/m2_loads_mechanics.json');self.spec['cases']=[self.spec['cases'][index]];self.prepare()
        self.geometry['input_fingerprint']=self.inputs['fingerprint'];self.f.model['m2_context_sha256']=self.inputs['fingerprint'];case=self.spec['cases'][0];row=self.f.row;row['case_id']=case['id']
        target=self.config['targets']['end_b'];expected=load_cases.wrench(case,target);load=case['load'];force=expected['force_N'];torque=expected['torque_Nm'];ref=self.inputs['catalog']['mechanical_reference']
        reference=annular_reference.compare(ref,self.spec,case,{'max_von_mises_Pa':1,'max_displacement_m':1});stress,disp=[x['reference'] for x in reference['checks']]
        for setup in row['setup_readback']:
            setup.update(**expected,load_readback=copy.deepcopy(load),fixed_target='end_a',load_target='end_b',nonuniform=False)
            for role,name in (('fixed','end_a'),('load','end_b')):setup[role+'_proof']={k:copy.deepcopy(v) for k,v in self.config['targets'][name].items() if k not in ('axis','coordinate_m')}
            if index==0:setup.update(load_api='ICWPressure',pressure_type=0,reverse_direction=False)
            else:setup.update(load_api='ICWRemoteLoad',force_type=2,torque_axis_proof={'point_m':[0,0,0],'axis':[0,0,1],'radius_m':.01},distributed_coupling=True,remote_type=0,moment_unit=0,location_unit=2,remote_location_m=[0,0,.06],remote_force_components=[False,False,0.,False,0.,False,0.],remote_moment_components=[True,False,0.,False,0.,True,torque[2]])
        for level in row['meshes']:
            level.update(max_von_mises_Pa=stress,max_displacement_m=disp,reaction_force_N=[-f for f in force],reaction_moment_Nm=[-v for v in torque])
            raw=w.read(level['raw_results_path']);fz=-force[2]/2;fx=torque[2]/.01
            raw.update(stress=[1,stress,2,stress],displacement=[1,0,2,disp],support_nodes_m=[1,0,.005,0,2,0,-.005,0],coordinate_unit='m',reaction_moment_unit='Nm',reaction_by_node=[1,fx,0,fz,math.hypot(fx,fz),0,0,0,0,2,-fx,0,fz,math.hypot(fx,fz),0,0,0,0]);self.raw_update(level,raw)
        self.f.evidence['input_sha256']=r.input_hash(self.spec,self.f.model)
    def prepare(self):
        w.atomic(self.config['mechanical'],self.spec);w.atomic(self.path,self.config);self.inputs=joint.prepare(self.path)
    def raw_update(self,level,raw):
        path=Path(level['raw_results_path']);w.atomic(path,raw)
        for item in self.f.artifacts:
            if item['path']==str(path):item['sha256']=w.sha(path)
    def assess(self):return joint.assess(self.inputs,self.geometry,self.f.evidence)
    def test_pressure_contract_pass_stays_benchmark(self):
        out=self.assess();self.assertEqual(out['mechanical_status'],'passed');self.assertFalse(out['engineering_accepted'])
    def test_positive_pure_torque_needs_no_fictitious_force(self):
        self.configure(1);self.assertEqual(self.assess()['mechanical_status'],'passed');self.assertNotIn('force_N',self.spec['cases'][0]);self.assertEqual(self.f.row['meshes'][0]['reaction_force_N'],[0,0,0])
    def test_negative_pure_torque_sign_is_preserved(self):self.configure(2);self.assertEqual(self.assess()['mechanical_status'],'passed')
    def test_v2_without_geometry_resolved_wrench_is_unverified(self):
        out=r.assess(self.spec,self.f.model,self.f.evidence);self.assertEqual(out['mechanical_status'],'unverified');self.assertIn('WRENCH_UNVERIFIED',[x['code'] for x in out['findings']])
    def test_pressure_direction_readback_cannot_be_overwritten(self):
        self.f.row['setup_readback'][0]['reverse_direction']=True;self.assertIn('SURFACE_LOAD_MISMATCH',self.assess()['cases'][0]['errors'])
    def test_pressure_units_and_scalar_are_checked(self):
        self.f.row['setup_readback'][0]['load_readback']['pressure_Pa']=2.;self.assertIn('SURFACE_LOAD_MISMATCH',self.assess()['cases'][0]['errors'])
    def test_force_substitution_cannot_claim_pressure_api(self):
        self.f.row['setup_readback'][0]['load_api']='ICWForce';self.assertIn('SURFACE_LOAD_MISMATCH',self.assess()['cases'][0]['errors'])
    def test_nonuniform_pressure_not_inherited(self):
        self.f.row['setup_readback'][0]['nonuniform']=True;self.assertIn('SURFACE_LOAD_MISMATCH',self.assess()['cases'][0]['errors'])
    def test_wrong_torque_axis_radius_or_location_rejected(self):
        self.configure(1)
        for key,value in (('radius_m',.005),('axis',[1,0,0]),('point_m',[.001,0,0])):
            with self.subTest(key=key):
                original=copy.deepcopy(self.f.row['setup_readback'][0]);self.f.row['setup_readback'][0]['torque_axis_proof'][key]=value
                self.assertIn('SURFACE_LOAD_MISMATCH',self.assess()['cases'][0]['errors']);self.f.row['setup_readback'][0]=original
    def test_wrong_torque_readback_sign_rejected(self):
        self.configure(1);self.f.row['setup_readback'][0]['load_readback']['torque_Nm'][2]=-5
        self.assertIn('SURFACE_LOAD_MISMATCH',self.assess()['cases'][0]['errors'])
    def test_remote_rigid_coupling_and_wrong_units_rejected(self):
        self.configure(1)
        for key,value in (('distributed_coupling',False),('moment_unit',1),('location_unit',0),('remote_location_m',[0,0,0])):
            setup=self.f.row['setup_readback'][0];old=copy.deepcopy(setup[key]);setup[key]=value
            self.assertIn('SURFACE_LOAD_MISMATCH',self.assess()['cases'][0]['errors']);setup[key]=old
    def test_remote_force_cannot_be_enabled_to_hide_torque_error(self):
        self.configure(1);self.f.row['setup_readback'][0]['remote_force_components'][0]=True
        self.assertIn('SURFACE_LOAD_MISMATCH',self.assess()['cases'][0]['errors'])
    def test_remote_raw_moment_components_must_match_summary(self):
        self.configure(1);self.f.row['setup_readback'][0]['remote_moment_components'][6]=-5.
        self.assertIn('SURFACE_LOAD_MISMATCH',self.assess()['cases'][0]['errors'])
    def test_zero_net_force_does_not_hide_wrong_reaction_torque(self):
        self.configure(1)
        for level in self.f.row['meshes']:
            raw=w.read(level['raw_results_path']);raw['reaction_by_node'][1]*=-1;raw['reaction_by_node'][10]*=-1;self.raw_update(level,raw);level['reaction_moment_Nm']=[0,0,5]
        self.assertIn('MOMENT_IMBALANCE',self.assess()['cases'][0]['errors'])
    def test_pure_torque_uses_explicit_absolute_force_residual(self):
        self.configure(1);level=self.f.row['meshes'][0];raw=w.read(level['raw_results_path']);raw['reaction_by_node'][1]+=.01;self.raw_update(level,raw);level['reaction_force_N'][0]=.01;level['reaction_moment_Nm'][2]-=.00005
        self.assertIn('FORCE_IMBALANCE',self.assess()['cases'][0]['errors'])
    def test_zero_force_reaction_moment_requires_absolute_policy(self):
        self.configure(1);raw=w.read(self.f.row['meshes'][0]['raw_results_path'])
        with self.assertRaises(ValueError):joint.reaction_moment(raw,[0,0,0])
        self.assertEqual(joint.reaction_moment(raw,[0,0,0],zero_force_abs_N=.001)[0],[0,0,-5])
    def test_independent_torsion_values(self):
        self.configure(1);ref=self.inputs['catalog']['mechanical_reference'];case=self.spec['cases'][0];ro=.01;J=math.pi*(.01**4-.005**4)/2
        out=annular_reference.compare(ref,self.spec,case,{'max_von_mises_Pa':math.sqrt(3)*5*ro/J,'max_displacement_m':5*ro*.06/(100e9*J)});self.assertTrue(out['passed'])
    def test_balanced_but_wrong_stiffness_still_rejected(self):
        self.configure(1)
        for level in self.f.row['meshes']:
            level['max_displacement_m']*=2;raw=w.read(level['raw_results_path']);raw['displacement'][3]=level['max_displacement_m'];self.raw_update(level,raw)
        self.assertIn('ANALYTICAL_CROSSCHECK_FAILED',self.assess()['cases'][0]['errors'])
    def test_v1_and_v2_cannot_mix_load_fields(self):
        self.spec['cases'][0]['force_N']=[0,0,-1]
        with self.assertRaises(ValueError):r.validate(self.spec)
    def test_missing_or_unconfirmed_load_keeps_pending(self):
        self.spec['cases'][0]['load']=None;self.prepare();self.assertEqual(r.validate(self.inputs['mechanical'])['requirements_status'],'pending')
    def test_missing_zero_force_policy_rejected(self):
        self.spec['policy'].pop('zero_force_balance_abs_N')
        with self.assertRaises(ValueError):r.validate(self.spec)
    def test_nonpositive_or_boolean_zero_force_policy_rejected(self):
        for value in (True,0,-1,float('nan')):
            self.spec['policy']['zero_force_balance_abs_N']=value
            with self.assertRaises(ValueError):r.validate(self.spec)
    def test_bad_pressure_and_torque_inputs_rejected(self):
        for load in ({'type':'pressure','pressure_Pa':True,'distribution':'uniform_normal_inward'},{'type':'pressure','pressure_Pa':1e6,'distribution':'internal_vessel'},{'type':'torque','torque_Nm':[0,0,0],'distribution':'circular_torsion'},{'type':'torque','torque_Nm':[0,0,float('inf')],'distribution':'circular_torsion'}):
            with self.assertRaises(ValueError):load_cases.validate(load)
    def test_off_axis_torque_and_wrong_reference_geometry_rejected(self):
        self.configure(1);self.spec['cases'][0]['load']['torque_Nm']=[1,0,5]
        with self.assertRaises(ValueError):self.prepare()
    def test_pressure_poisson_clamp_baseline_is_bounded(self):
        self.spec['material']['nu']=.3
        with self.assertRaises(ValueError):self.prepare()
    def test_surface_load_revision_invalidates_result(self):
        self.spec['cases'][0]['load']['pressure_Pa']*=2;w.atomic(self.config['mechanical'],self.spec)
        self.assertIn('DRAWING_OR_REQUIREMENTS_CHANGED',self.assess()['findings'])
    def test_isolation_never_closes_or_unloads_other_documents(self):
        session=Mock();session.documents.return_value=[object()]
        with self.assertRaises(RuntimeError):reset_when_empty(session)
        session.app.UnloadAddIn.assert_not_called();session.close_current.assert_not_called()
    def test_empty_session_reload_is_read_back(self):
        session=Mock();session.documents.return_value=[];session.app.UnloadAddIn.return_value=0;session.app.LoadAddIn.return_value=0
        self.assertEqual(reset_when_empty(session)['load_status'],0)
    def test_failed_reload_attempts_restore_without_solving(self):
        session=Mock();session.documents.return_value=[];session.app.UnloadAddIn.return_value=0;session.app.LoadAddIn.side_effect=[4,0]
        with self.assertRaises(RuntimeError):reset_when_empty(session)
        self.assertEqual(session.app.LoadAddIn.call_count,2)

if __name__=='__main__':unittest.main()
