"""M0 policy fault controls. Artificial unit fixtures are NOT solver evidence."""
import copy,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from mechanics import requirements as r,benchmarks as b
from simulation import runtime

class RequirementTests(unittest.TestCase):
    def setUp(self):
        base=ROOT/'output/mechanics_test_tmp';base.mkdir(parents=True,exist_ok=True)
        tmp=tempfile.TemporaryDirectory(dir=base);self.addCleanup(tmp.cleanup);self.directory=Path(tmp.name)
        self.spec=b.spec();self.native=self.directory/'input.sldprt';self.native.write_bytes(b'UNIT TEST ONLY')
        self.model=r.binding(self.native,'passed',build_id='unit_test');self.artifacts=[]
        self.row={'case_id':'nominal','solver_status':'success','solver_error':0,'setup_verified':True,'meshes':[],'setup_readback':[],'artifacts':self.artifacts}
        analysis=self.directory/'analysis.sldprt';analysis.write_bytes(b'ARTIFICIAL UNIT TEST FILE');self.add_artifact(analysis)
        for i,size in enumerate((.005,.0035,.0025)):
            raw=self.directory/f'raw_{i}.json';w.atomic(raw,{'stress':[1,1e7,2,1e7],'displacement':[1,0,2,5e-6],'reaction_by_node':[1,0,0,1000,1000,0,0,0,0],'reaction_stride':9,'stress_unit':'Pa','displacement_unit':'m','reaction_force_unit':'N'})
            solver=self.directory/f'mesh_{i}.cwr';solver.write_bytes(b'UNIT TEST PLACEHOLDER, NOT A SIMULATION');self.add_artifact(solver);self.add_artifact(raw)
            self.row['meshes'].append({'size_m':size,'mesh_error':0,'solver_error':0,'nodes':100*(i+1),'elements':50*(i+1),'worst_jacobian':1.01,'max_von_mises_Pa':1e7,'max_displacement_m':5e-6,'reaction_force_N':[0,0,1000],'raw_results_path':str(raw)})
            self.row['setup_readback'].append({'material':{'EX':200e9,'NUXY':0.,'DENS':7800.,'SIGYLD':250e6},'force_N':[0.,0.,-1000.],'fixed_type':0,'force_unit':0,'analysis_type':0,'mesh_type':0,'material_units':0,'material_model':0,'fixed_target':'z_min','load_target':'z_max','targets_verified':True,'options':{'solver_type':7,'soft_spring':False,'inertial_relief':False,'large_displacement':False,'mesh_quality':1}})
        self.evidence={'backend':'solidworks_simulation','kind':'finite_element','input_sha256':r.input_hash(self.spec,self.model),'cases':[self.row]}
    def add_artifact(self,path):self.artifacts.append({'path':str(path),'sha256':w.sha(path)})
    def assess(self):return r.assess(self.spec,self.model,self.evidence)
    def reject(self):self.assertNotEqual(self.assess()['mechanical_status'],'passed')
    def test_complete_contract_and_benchmark_cannot_be_engineering_acceptance(self):
        self.assertEqual(r.validate(self.spec)['requirements_status'],'complete');out=self.assess();self.assertEqual(out['mechanical_status'],'passed');self.assertFalse(out['engineering_accepted'])
    def test_pending_material_does_not_invent_defaults(self):
        self.spec['material']=None;out=self.assess();self.assertEqual(out['requirements_status'],'pending');self.assertEqual(out['mechanical_status'],'unverified')
    def test_pending_case_fields_preserved(self):
        c=self.spec['cases'][0];c.update(force_N=None,fixed_target=None,load_target=None,limits=None,confirmed=False)
        self.assertEqual(len(r.validate(self.spec)['missing']),5);self.reject()
    def test_unconfirmed_material_rejected(self):self.spec['material']['confirmed']=False;self.reject()
    def test_empty_cases_pending(self):self.spec['cases']=[];self.reject()
    def test_invalid_numeric_inputs(self):
        for bad in (True,float('nan'),float('inf'),0,-1,10**1000):
            with self.subTest(bad=str(bad)[:20]):
                spec=copy.deepcopy(self.spec);spec['material']['E_Pa']=bad
                with self.assertRaises(r.RequirementError):r.validate(spec)
    def test_bad_force_vectors(self):
        for force in ([0,0,0],[False,0,10],[0,float('nan'),1],[1.7e308,1.7e308,1.7e308],[0,1], '1000N'):
            with self.subTest(force=str(force)):
                spec=copy.deepcopy(self.spec);spec['cases'][0]['force_N']=force
                with self.assertRaises(r.RequirementError):r.validate(spec)
    def test_units_versions_unknown_fields_and_sources(self):
        for key,value in [('units','mm'),('schema_version',True),('scope','production'),('source',''),('unexpected',1)]:
            spec=copy.deepcopy(self.spec);spec[key]=value
            with self.assertRaises(r.RequirementError):r.validate(spec)
        self.spec['material']['source']={'not':'a citation'}
        with self.assertRaises(r.RequirementError):r.validate(self.spec)
    def test_duplicate_case_or_same_targets(self):
        self.spec['cases'].append(copy.deepcopy(self.spec['cases'][0]))
        with self.assertRaises(r.RequirementError):r.validate(self.spec)
        self.spec=b.spec();self.spec['cases'][0]['load_target']='z_min'
        with self.assertRaises(r.RequirementError):r.validate(self.spec)
    def test_material_and_analysis_scope_are_explicit(self):
        self.spec['material']['model']='plastic'
        with self.assertRaises(r.RequirementError):r.validate(self.spec)
        self.spec=b.spec();self.spec['cases'][0]['analysis']='fatigue'
        with self.assertRaises(r.RequirementError):r.validate(self.spec)
    def test_missing_solver_evidence_is_not_run(self):self.assertEqual(r.assess(self.spec,self.model)['mechanical_status'],'not_run')
    def test_model_changed(self):self.native.write_bytes(b'NEW GEOMETRY');self.reject()
    def test_invalid_model_binding(self):self.model['native_sha256']='not_a_hash';self.reject()
    def test_input_changes_invalidate_prior_results(self):
        for mutate in (lambda s:s['material'].update(E_Pa=100e9),lambda s:s['cases'][0].update(force_N=[0,0,-2000]),lambda s:s['cases'][0]['limits'].update(max_von_mises_Pa=30e6),lambda s:s['cases'][0].update(fixed_target='other_face')):
            self.spec=b.spec();mutate(self.spec);out=self.assess();self.assertEqual(out['findings'][0]['code'],'STALE_ANALYSIS');self.reject()
    def test_geometry_failed_or_assembly_cannot_pass(self):
        self.model['geometry_status']='failed';self.reject();self.model['geometry_status']='passed';self.model['model_kind']='assembly';self.reject()
    def test_analytic_reference_or_fake_backend_cannot_pass(self):
        self.evidence['kind']='analytical_reference';self.reject();self.evidence['kind']='finite_element';self.evidence['backend']='mock';self.reject()
    def test_missing_or_extra_cases(self):
        self.evidence['cases']=[];self.reject();self.evidence['cases']=[self.row,self.row];self.reject()
    def test_solver_failure_and_boolean_zero(self):
        for code in (1,False,None):
            self.row['solver_error']=code;self.assertEqual(self.assess()['mechanical_status'],'failed')
    def test_mesh_failure(self):self.row['meshes'][1]['mesh_error']=1;self.reject()
    def test_setup_flag_does_not_replace_readback(self):self.row['setup_readback']=[];self.reject()
    def test_wrong_material_load_target_or_options(self):
        setup=self.row['setup_readback'][1];original=copy.deepcopy(setup)
        for field,value in [('material',{}),('force_N',[0,0,-1]),('fixed_type',False),('fixed_target','other'),('options',{'soft_spring':True})]:
            setup.clear();setup.update(copy.deepcopy(original));setup[field]=value;self.reject()
    def test_fewer_or_non_refined_meshes(self):
        self.row['meshes'][1]['size_m']=.006;self.reject();self.row['meshes']=self.row['meshes'][:2];self.reject()
    def test_not_converged(self):self.row['meshes'][2]['max_displacement_m']=1e-5;self.reject()
    def test_force_imbalance(self):self.row['meshes'][1]['reaction_force_N']=[0,0,800];self.reject()
    def test_bad_mesh_quality(self):self.row['meshes'][0]['worst_jacobian']=11;self.reject()
    def test_unavailable_result(self):self.row['meshes'][0]['max_displacement_m']=float('nan');self.reject()
    def test_physical_limits_all_levels(self):
        self.spec['cases'][0]['limits']['max_von_mises_Pa']=9e6;self.evidence['input_sha256']=r.input_hash(self.spec,self.model)
        self.assertIn('STRESS_LIMIT',self.assess()['cases'][0]['errors'])
        self.spec['cases'][0]['limits']['max_displacement_m']=4e-6;self.spec['cases'][0]['limits']['min_yield_factor']=30;self.evidence['input_sha256']=r.input_hash(self.spec,self.model)
        self.assertTrue({'DISPLACEMENT_LIMIT','YIELD_FACTOR_LIMIT'}<=set(self.assess()['cases'][0]['errors']))
    def test_tampered_or_missing_artifact(self):
        p=Path(self.artifacts[0]['path']);p.write_bytes(b'TAMPER');self.reject();p.unlink();self.reject()
    def test_malformed_artifacts_do_not_crash_or_pass(self):
        for artifacts in ([None],{},'abc',[],[{'path':True}]):
            self.row['artifacts']=artifacts;self.reject()
    def test_raw_summary_and_units_must_match(self):
        p=Path(self.row['meshes'][0]['raw_results_path']);raw=w.read(p);raw['stress_unit']='MPa';w.atomic(p,raw)
        for item in self.artifacts:
            if item['path']==str(p):item['sha256']=w.sha(p)
        self.assertIn('RAW_RESULT_INCONSISTENT',self.assess()['cases'][0]['pending'])
    def test_overload_changes_force_keeps_material_limits_and_analytic(self):
        overload=b.spec(control='overload');self.assertEqual(overload['cases'][0]['limits'],self.spec['cases'][0]['limits']);self.assertEqual(overload['material'],self.spec['material']);self.assertEqual(b.reference('axial_bar',overload)['stress_Pa'],30e6)
    def test_independent_references(self):
        a=b.reference('axial_bar',self.spec);beam=b.reference('cantilever',b.spec('cantilever'))
        self.assertAlmostEqual(a['stress_Pa'],1e7);self.assertAlmostEqual(a['displacement_m'],5e-6);self.assertAlmostEqual(beam['displacement_m'],2e-5)

class RuntimeTests(unittest.TestCase):
    def test_named_bindings_cover_method_and_property_setter(self):
        raw=Mock();raw.GetIDsOfNames.side_effect=lambda name:{'Method':45,'Property':91}[name]
        with patch.object(runtime,'names',return_value={1:'Method',2:'Property'}):obj=runtime.NamedOle(raw,'Test')
        obj.InvokeTypes(1,0,1,(3,0),());obj.Invoke(2,0,4,0,1000);obj.Invoke(2,0,4,0,2000)
        self.assertEqual(raw.InvokeTypes.call_args.args[0],45);self.assertEqual(raw.Invoke.call_args.args,(91,0,4,0,2000));self.assertEqual(raw.GetIDsOfNames.call_count,2)
    def test_errors_cannot_be_unwrapped_as_success(self):
        for value in ((object(),False),(object(),1),(None,0),object(),(object(),)):
            with self.assertRaises(RuntimeError):runtime.object_and_error(value)
    def test_existing_plugin_is_never_owned(self):
        app=Mock();app.GetAddInObject.return_value=object()
        with patch.object(runtime,'cast',side_effect=[SimpleNamespace(CosmosWorks=object()),SimpleNamespace(VersionNumber='actual')]):_,_,e=runtime.connect(app)
        self.assertFalse(e['loaded_by_us']);app.LoadAddIn.assert_not_called()
    def test_load_success_ownership_survives_interface_failure(self):
        app=Mock();app.GetAddInObject.side_effect=[None,object()];app.LoadAddIn.return_value=0
        with patch.object(runtime,'cast',side_effect=RuntimeError('interface unavailable')):_,cosmos,e=runtime.connect(app)
        self.assertIsNone(cosmos);self.assertTrue(e['loaded_by_us']);self.assertIn('error',e)
    def test_license_error_is_not_success(self):
        app=Mock();app.GetAddInObject.return_value=None;app.LoadAddIn.return_value=7
        _,cosmos,e=runtime.connect(app);self.assertIsNone(cosmos);self.assertFalse(e['loaded_by_us']);self.assertEqual(e['mechanical_status'],'not_run')

if __name__=='__main__':unittest.main()
