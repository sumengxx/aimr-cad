"""Joint gate and reaction-moment controls; artificial files are not FEA proof."""
import copy,math,os,sys,unittest
from pathlib import Path
from unittest.mock import patch,Mock
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
from core import workflow_runner as w
from mechanics import single_part as joint,part_workflow as flow,requirements as r
import test_mechanics as m0

class M2Tests(unittest.TestCase):
    def setUp(self):
        self.f=m0.RequirementTests();self.f.setUp();self.addCleanup(self.f.doCleanups);self.root=self.f.directory
        self.config=w.read(ROOT/'examples/m2_sleeve.json');self.spec=self.f.spec
        self.spec['cases'][0].update(fixed_target='end_a',load_target='end_b')
        self.config['mechanical']=str(self.root/'mechanical.json');w.atomic(self.config['mechanical'],self.spec)
        self.config_path=self.root/'config.json';w.atomic(self.config_path,self.config);self.inputs=joint.prepare(self.config_path)
        for name in ('geometry_audit.json','build_result.json'):w.atomic(self.root/name,{'artificial_unit_fixture':True})
        self.f.model.update(m2_context_sha256=self.inputs['fingerprint'])
        self.geometry={'geometry_status':'passed','native':str(self.f.native),'native_sha256':w.sha(self.f.native),'model_binding':self.f.model,'input_fingerprint':self.inputs['fingerprint'],
                       'receipts':[{'path':str(self.root/name),'sha256':w.sha(self.root/name)} for name in ('geometry_audit.json','build_result.json')]}
        for setup in self.f.row['setup_readback']:
            setup.update(fixed_target='end_a',load_target='end_b')
            for role,name in (('fixed','end_a'),('load','end_b')):
                target=self.config['targets'][name];setup[role+'_proof']={k:copy.deepcopy(target[k]) for k in ('normal','center_m','area_m2','radii_m')}
        for level in self.f.row['meshes']:
            path=Path(level['raw_results_path']);raw=w.read(path)
            raw.update(support_nodes_m=[1,0,.005,0,2,0,-.005,0],coordinate_unit='m',reaction_moment_unit='Nm',reaction_by_node=[1,0,0,500,500,0,0,0,0,2,0,0,500,500,0,0,0,0]);w.atomic(path,raw)
            level['reaction_moment_Nm']=[0,0,0];self.rehash_artifact(path)
        self.f.evidence['input_sha256']=r.input_hash(self.spec,self.f.model)
    def rehash_artifact(self,path):
        for item in self.f.artifacts:
            if item['path']==str(path):item['sha256']=w.sha(path)
    def assess(self):return joint.assess(self.inputs,self.geometry,self.f.evidence)
    def reject(self):self.assertNotEqual(self.assess()['mechanical_status'],'passed')
    def prepare_config(self):w.atomic(self.config_path,self.config);return joint.prepare(self.config_path)
    def test_joint_contract_pass_is_only_pilot(self):
        out=self.assess();self.assertEqual(out['mechanical_status'],'passed');self.assertFalse(out['engineering_accepted'])
    @unittest.skipUnless(os.name=='nt','Windows file identity')
    def test_windows_native_extension_case_does_not_change_file_identity(self):
        self.geometry['native']=str(self.f.native.with_suffix('.SLDPRT'));self.assertEqual(self.assess()['mechanical_status'],'passed')
    def test_config_change_invalidates_even_unchanged_native(self):
        old=w.sha(self.f.native);self.config['moment_balance_abs_Nm']=.002;w.atomic(self.config_path,self.config)
        out=self.assess();self.assertIn('DRAWING_OR_REQUIREMENTS_CHANGED',out['findings']);self.assertEqual(w.sha(self.f.native),old)
    def test_load_revision_invalidates(self):
        self.spec['cases'][0]['force_N']=[0,0,-2000];w.atomic(self.config['mechanical'],self.spec);self.reject()
    def test_drawing_source_change_and_source_inventory_are_rejected(self):
        with patch.object(w,'sources',return_value={}):self.assertIn('SOURCE_INVENTORY_CHANGED',joint.verify_inputs(self.inputs))
    def test_missing_input_and_receipt_changes(self):
        (self.root/'geometry_audit.json').write_text('changed');self.reject()
    def test_native_model_change(self):self.f.native.write_bytes(b'GEOMETRY REVISION');self.reject()
    def test_geometry_status_cannot_be_independently_promoted(self):
        self.geometry['geometry_status']='failed';self.assertIn('MODEL_BINDING_MISMATCH',self.assess()['findings'])
    def test_missing_geometry_receipts(self):self.geometry['receipts']=[];self.reject()
    def test_joint_fingerprint_mismatch(self):self.geometry['input_fingerprint']='old';self.reject()
    def test_inputs_payload_tamper(self):self.inputs['mechanical']['material']['E_Pa']=100e9;self.assertIn('INPUT_RECEIPT_CHANGED',self.assess()['findings'])
    def test_stale_evidence_not_accepted_on_new_joint_version(self):
        self.f.model['m2_context_sha256']='another';self.reject()
    def test_pending_mechanical_inputs_cannot_start_solver(self):
        spec=copy.deepcopy(self.spec);spec['material']=None;w.atomic(self.config['mechanical'],spec)
        inputs=joint.prepare(self.config_path);self.assertEqual(r.validate(inputs['mechanical'])['requirements_status'],'pending')
        from simulation.static_part import solve
        session=Mock()
        with self.assertRaises(RuntimeError):solve(session,inputs,self.geometry,self.root/'blocked_analysis')
        session.app.OpenDoc6.assert_not_called()
    def test_geometry_failure_cannot_start_solver(self):
        from simulation.static_part import solve
        session=Mock();self.geometry['geometry_status']='failed'
        with self.assertRaises(RuntimeError):solve(session,self.inputs,self.geometry,self.root/'blocked_analysis')
        session.app.OpenDoc6.assert_not_called()
    def test_case_path_escape_or_unknown_target_rejected(self):
        for updates in ({'id':'../escape'},{'load_target':'missing'}):
            spec=copy.deepcopy(self.spec);spec['cases'][0].update(updates);w.atomic(self.config['mechanical'],spec)
            with self.assertRaises(ValueError):joint.prepare(self.config_path)
    def test_invalid_mesh_refinement_and_scope(self):
        for key,value in (('mesh_sizes_mm',[3,2]),('mesh_sizes_mm',[3,2,4]),('scope','engineering'),('moment_balance_abs_Nm',True)):
            self.config=w.read(ROOT/'examples/m2_sleeve.json');self.config['mechanical']=str(self.root/'mechanical.json');self.config[key]=value
            with self.assertRaises(ValueError):self.prepare_config()
    def test_non_annular_or_wrong_area_target_rejected(self):
        for key,value in (('axis','x'),('normal',[False,0,1]),('radii_m',[.01,.005]),('area_m2',.01)):
            self.config=w.read(ROOT/'examples/m2_sleeve.json');self.config['mechanical']=str(self.root/'mechanical.json');self.config['targets']['end_b'][key]=value
            with self.assertRaises(ValueError):self.prepare_config()
    def test_entity_proof_is_checked_beyond_boolean_flag(self):
        self.f.row['setup_readback'][0]['load_proof']['center_m']=[0,0,.03];self.assertIn('ENTITY_PROOF_MISMATCH',self.assess()['cases'][0]['errors'])
    def test_unbalanced_moment_not_hidden_by_balanced_force(self):
        level=self.f.row['meshes'][0];path=Path(level['raw_results_path']);raw=w.read(path);raw['reaction_by_node'][3]=600;raw['reaction_by_node'][12]=400;w.atomic(path,raw);self.rehash_artifact(path)
        level['reaction_moment_Nm']=[1.,0,0]
        out=self.assess();self.assertIn('MOMENT_IMBALANCE',out['cases'][0]['errors'])
    def test_bad_node_units_and_coordinates_unverified(self):
        level=self.f.row['meshes'][0];path=Path(level['raw_results_path']);raw=w.read(path);raw['support_nodes_m'][2]=5.;w.atomic(path,raw);self.rehash_artifact(path);self.reject()
    def test_moment_summary_tamper(self):self.f.row['meshes'][0]['reaction_moment_Nm']=[1,0,0];self.reject()
    def test_partial_solver_failure_stays_failed(self):self.f.row['solver_error']=1;self.f.row.pop('setup_readback');self.reject()
    def test_reaction_nodal_moment_and_force_arm(self):
        raw={'support_nodes_m':[1,0,.005,0,2,0,-.005,0],'reaction_by_node':[1,0,-5,60,60,0,0,0,0,2,0,-5,-60,60,0,0,0,0]}
        moment,outside=joint.reaction_moment(raw,[0,10,0]);self.assertAlmostEqual(moment[0],.6);self.assertEqual(outside,0)
    def test_bad_reaction_layout_nodes_and_free_node_force(self):
        cases=[{'support_nodes_m':[1,0,0,0,1,1,0,0],'reaction_by_node':[1,0,0,1,1,0,0,0,0]},
               {'support_nodes_m':[1,0,0,0],'reaction_by_node':[2,0,0,1,1,0,0,0,0]},
               {'support_nodes_m':[1,0,0,0],'reaction_by_node':[1,0,0,1,1,0,0,0,0,2,0,1,0,1,0,0,0,0]}]
        for raw in cases:
            with self.assertRaises(ValueError):joint.reaction_moment(raw,[0,0,-1])
    def test_workflow_create_preserves_inputs_and_rejects_existing_directory(self):
        directory=self.root/'workflow';flow.create(self.config_path,directory);inputs,state=flow.load(directory);self.assertEqual(state['status'],'prepared')
        with self.assertRaises(FileExistsError):flow.create(self.config_path,directory)
        (directory/'inputs.json').write_text('{}')
        with self.assertRaises(w.IntegrityError):flow.load(directory)
    def test_cross_run_geometry_receipt_is_rejected(self):
        directory=self.root/'workflow';flow.create(self.config_path,directory);state=w.read(directory/'state.json');p=self.root/'outside_geometry.json';w.atomic(p,self.geometry);state['geometry']={'path':str(p),'sha256':w.sha(p)};w.atomic(directory/'state.json',state)
        with self.assertRaises(w.IntegrityError):flow.load(directory)

if __name__=='__main__':unittest.main()
