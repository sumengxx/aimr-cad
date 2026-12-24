"""Fault-injection tests with explicitly artificial files; never live FEA evidence."""
import copy,math,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,Mock
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from mechanics import assembly_contract as c,assembly_workflow as flow

def snapshot():
    rows=[]
    for name,z in [('lower',0.),('upper',.02)]:
        box=[-.005,-.005,0.,.005,.005,.02];proofs={}
        for axis in range(3):
            for sign in [-1,1]:
                key='xyz'[axis]+('+' if sign>0 else '-');n=[0.,0.,0.];n[axis]=float(sign);b=box.copy();b[axis]=b[axis+3]=box[axis+(3 if sign>0 else 0)];proofs[key]={'normal':n,'box_m':b,'area_m2':.0001 if axis==2 else .0002}
        rows.append({'id':name,'transform':c.transform([0,0,z]),'body_count':1,'faces':6,'planar_faces':6,'edge_count':12,'local_bounds_m':box,'volume_m3':2e-6,'suppressed':False,'fixed':True,'face_proofs':proofs})
    return {'components':rows}

def synthetic_raw(case,config):
    ref=c.reference(case,config);u=case['drive_m'];raw={'units':{'stress':'Pa','displacement':'m','force':'N','moment':'Nm','coordinate':'m'},'stress':[1,ref['stress_Pa'],1,ref['stress_Pa']],'displacement':[1,0,3,abs(u)],'reaction_by_node':[],'boundaries':{}}
    for key,z,start in [('bottom',0.,1),('top',.04,3),('interface_lower',.02,5),('interface_upper',.02,7)]:
        if key=='interface_upper' and case['connection']=='bonded':start=5
        uz={'bottom':0.,'top':u,'interface_lower':ref['lower_u_m'],'interface_upper':ref['upper_u_m']}[key];nodes=[start,-.005,-.005,z,start+1,.005,.005,z];force=ref['bottom_Fz_N'] if key=='bottom' else ref['top_Fz_N'] if key=='top' else 0.
        if not (key=='interface_upper' and case['connection']=='bonded'):
            for node in [start,start+1]:raw['reaction_by_node'] += [node,0.,0.,force/2,abs(force)/2,0.,0.,0.,0.]
        row={'nodes':nodes,'u_z':[start,uz,start+1,uz]}
        if key.startswith('interface'):
            f=ref['top_Fz_N']*(1 if key=='interface_lower' else -1);row['freebody']=[0,0,f,abs(f),0,0,0,0]
            if case['connection']=='no_penetration':row['contact_force_N']=[0,0,f,abs(f)]
        raw['boundaries'][key]=row
    raw['boundaries']['guides']={'nodes':raw['boundaries']['bottom']['nodes']+raw['boundaries']['top']['nodes']}
    return raw

class AssemblyContractTests(unittest.TestCase):
    def setUp(self):
        base=ROOT/'output/m3_test_tmp';base.mkdir(exist_ok=True);self.tmp=tempfile.TemporaryDirectory(dir=base);self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);config=w.read(ROOT/'examples/m3_assembly.json');self.config_path=self.root/'config.json';w.atomic(self.config_path,config);self.inputs=c.prepare(self.config_path);self.config=config
        self.snap=snapshot()
        for row in self.snap['components']:
            p=self.root/(row['id']+'.sldprt');p.write_text('ARTIFICIAL UNIT FIXTURE '+row['id']);row.update(path=str(p),sha256=w.sha(p))
        native=self.root/'assembly.sldasm';native.write_text('ARTIFICIAL ASSEMBLY UNIT FIXTURE')
        self.geometry={'geometry_status':'passed','input_fingerprint':self.inputs['fingerprint'],'snapshot':self.snap,'artifacts':[{'path':str(p),'sha256':w.sha(p)} for p in [native,*[Path(x['path']) for x in self.snap['components']]]]}
        self.evidence={'backend':'solidworks_simulation','kind':'finite_element','input_fingerprint':self.inputs['fingerprint'],'geometry_sha256':w.digest(self.geometry),'cases':[]}
        for case in config['cases']:
            row={'case_id':case['id'],'solver_status':'success','solver_error':0,'meshes':[]};self.evidence['cases'].append(row)
            for index,size in enumerate(config['mesh_sizes_mm']):
                folder=self.root/case['id']/str(index);folder.mkdir(parents=True);raw=synthetic_raw(case,config);path=folder/'raw.json';w.atomic(path,raw);asm=folder/'analysis.sldasm';asm.write_text('ARTIFICIAL STUDY');cwr=folder/'analysis.cwr';cwr.write_text('ARTIFICIAL RESULT');snap=copy.deepcopy(self.snap);deps=[]
                for component in snap['components']:
                    p=folder/(component['id']+'.sldprt');p.write_bytes(Path(component['path']).read_bytes());component['path']=str(p);deps.append({'path':str(p),'sha256':w.sha(p),'geometry_sha256':w.sha(p)})
                props={'EX':2e11,'NUXY':0.,'DENS':7800.,'SIGYLD':2.5e8};setup={'assembly':snap,'options':c.OPTIONS,'analysis_type':0,'mesh_type':0,'global_contact':[1,0],'component_contact_count':0,'contact_set_count':1,'materials':{n:{'unit':0,'model':0,'properties':props} for n in ['lower','upper']},'bottom_type':0,'guide_types':[3]*4,'top_type':5,'top_unit':2,'top_translation':[False,False,True,0.,0.,case['drive_m']],'top_reverse':[False]*6,'contact':{'type':1 if case['connection']=='bonded' else 0,'options':2,'friction':False,'coefficient':0.,'state':0,'source_count':1,'target_count':1,'source_component':'lower','source_face':'z+','target_component':'upper','target_face':'z-'},'targets_verified':True,'isolation':{'policy':'reload_when_no_documents','unload_status':0,'load_status':0}}
                setup['top_reverse']=[False,False,case['drive_m']<0,False,False,False]
                setup.update(global_contact=[0,0],component_contact_count=1,component_contacts=[{'type':0,'option':0,'global':True,'state':0}]);setup['contact']['options']=2 if case['connection']=='bonded' else 0;setup['node_pairing']=c.pair_interface_nodes(raw['boundaries']['interface_lower']['nodes'],raw['boundaries']['interface_upper']['nodes'],case['connection'])
                setup['contact_entities']={role:{'selection_type_raw':0,'actual_reference':[i],'expected_reference':[i],'component':name,'normal':normal} for role,i,name,normal in [('source',1,'lower',[0,0,1]),('target',2,'upper',[0,0,-1])]}
                level={'size_mm':size,'nodes':100*(index+1),'elements':50*(index+1),'worst_jacobian':1.5,'solver_error':0,'setup':setup,'metrics':c.raw_metrics(raw),'raw_results_path':str(path),'analysis_native':str(asm),'dependencies':deps,'artifacts':[{'path':str(p),'sha256':w.sha(p)} for p in [path,asm,cwr,*[Path(d['path']) for d in deps]]]};row['meshes'].append(level)
    def assess(self):return c.assess(self.inputs,self.geometry,self.evidence)
    def level(self):return self.evidence['cases'][2]['meshes'][0]
    def codes(self):
        result=self.assess();return set(result['findings'])|{e for row in result['cases'] for e in row['errors']+row['pending']}
    def alter_raw(self,fn):
        level=self.level();path=level['raw_results_path'];raw=w.read(path);fn(raw);w.atomic(path,raw);level['metrics']=c.raw_metrics(raw)
        for f in level['artifacts']:
            if f['path']==path:f['sha256']=w.sha(path)
    def test_nominal_and_zero_opening_pass(self):
        self.assertEqual(self.assess()['mechanical_status'],'passed');self.assertFalse(self.assess()['engineering_accepted'])
    def test_mutated_component_file_invalidates_geometry(self):
        Path(self.snap['components'][0]['path']).write_text('changed');self.assertIn('GEOMETRY_FILE_CHANGED',self.codes())
    def test_changed_input_is_stale(self):
        self.config_path.write_text('{}');self.assertIn('INPUT_CHANGED',self.codes())
    def test_source_inventory_change_is_stale(self):
        with patch.object(c,'source_files',return_value={}):self.assertIn('SOURCE_CHANGED',self.codes())
    def test_fused_part_cannot_be_assembly(self):
        self.geometry['snapshot']['components'].pop();self.assertIn('GEOMETRY_NOT_PASSED',self.codes())
    def test_rotated_or_shifted_component_rejected(self):
        for index in [0,11]:
            s=copy.deepcopy(self.snap);s['components'][1]['transform'][index]+=.001;self.assertIn('COMPONENT_TRANSFORM_MISMATCH',c.geometry_errors(s,self.inputs))
    def test_wrong_contact_type_rejected(self):
        self.level()['setup']['contact']['type']=1;self.assertIn('CONTACT_TYPE_MISMATCH',self.codes())
    def test_wrong_global_contact_readback_rejected(self):
        self.level()['setup']['global_contact']=[1,0];self.assertIn('GLOBAL_CONTACT_MISMATCH',self.codes())
    def test_node_contact_requires_matching_distinct_interface_nodes(self):
        self.alter_raw(lambda raw:raw['boundaries']['interface_upper']['nodes'].__setitem__(1,-.004));self.assertIn('CONTACT_NODE_PAIRING_MISMATCH',self.codes())
    def test_bonded_node_merge_cannot_be_used_for_opening_contact(self):
        raw=w.read(self.level()['raw_results_path']);raw['boundaries']['interface_upper']['nodes'][0]=5
        with self.assertRaises(ValueError):c.pair_interface_nodes(raw['boundaries']['interface_lower']['nodes'],raw['boundaries']['interface_upper']['nodes'],'no_penetration')
    def test_actual_global_compatibility_must_match_legacy_readback(self):
        self.level()['setup']['component_contacts'][0]['option']=1;self.assertIn('GLOBAL_CONTACT_MISMATCH',self.codes())
    def test_wrong_contact_component_rejected(self):
        self.level()['setup']['contact']['target_component']='lower';self.assertIn('CONTACT_TYPE_MISMATCH',self.codes())
    def test_exact_reference_proof_needed_even_with_matching_label(self):
        self.level()['setup']['contact_entities']['target']['actual_reference']=[1];self.assertIn('CONTACT_ENTITIES_UNVERIFIED',self.codes())
    def test_missing_material_on_one_component(self):
        del self.level()['setup']['materials']['upper'];self.assertIn('COMPONENT_MATERIAL_MISMATCH',self.codes())
    def test_wrong_unit_or_drive_direction_rejected(self):
        self.level()['setup']['top_unit']=0;self.assertIn('BOUNDARY_SETUP_MISMATCH',self.codes())
    def test_nominal_readback_does_not_hide_wrong_nodal_direction(self):
        self.alter_raw(lambda raw:raw['boundaries']['top']['u_z'].__setitem__(1,2e-6));self.assertIn('INTERFACE_DISPLACEMENT_MISMATCH',self.codes())
    def test_zero_contact_force_cannot_claim_compression_transfer(self):
        self.alter_raw(lambda raw:raw['boundaries']['interface_upper'].__setitem__('contact_force_N',[0,0,0,0]));self.assertIn('CONTACT_FORCE_MISMATCH',self.codes())
    def test_tensile_contact_cannot_claim_opening(self):
        l=self.evidence['cases'][3]['meshes'][0];l['setup']['contact']['type']=1;self.assertIn('CONTACT_TYPE_MISMATCH',self.codes())
    def test_nonzero_contact_traction_in_opening_rejected(self):
        case=self.config['cases'][3];raw=synthetic_raw(case,self.config);raw['boundaries']['interface_upper']['contact_force_N']=[0,0,1,1];level=copy.deepcopy(self.level());level['metrics']=c.raw_metrics(raw);self.assertIn('CONTACT_FORCE_MISMATCH',c.level_errors(level,raw,case,self.inputs))
    def test_missing_saved_dependency_rejected(self):
        self.level()['dependencies'].pop();self.assertIn('ASSEMBLY_DEPENDENCY_MISMATCH',self.codes())
    def test_analysis_using_original_component_path_rejected(self):
        self.level()['setup']['assembly']['components'][0]['path']=self.snap['components'][0]['path'];self.assertIn('ANALYSIS_REFERENCE_MISMATCH',self.codes())
    def test_replaced_result_file_rejected(self):
        Path(self.level()['raw_results_path']).write_text('{}');self.assertIn('RESULT_FILE_CHANGED',self.codes())
    def test_raw_units_cannot_be_relabelled(self):
        raw=w.read(self.level()['raw_results_path']);raw['units']['displacement']='mm'
        with self.assertRaises(ValueError):c.raw_metrics(raw)
    def test_duplicate_node_ids_rejected(self):
        raw=w.read(self.level()['raw_results_path']);raw['reaction_by_node']+=raw['reaction_by_node'][:9]
        with self.assertRaises(ValueError):c.raw_metrics(raw)
    def test_missing_mesh_or_case_rejected(self):
        self.evidence['cases'].pop();self.assertIn('CASE_SET_MISMATCH',self.codes())
    def test_analytic_and_configured_limits_are_separate(self):
        self.inputs['config']['limits']['max_von_mises_Pa']=5e6;case=self.config['cases'][0];raw=synthetic_raw(case,self.config);level=copy.deepcopy(self.level());level['metrics']=c.raw_metrics(raw);self.assertIn('STRESS_LIMIT',c.level_errors(level,raw,case,self.inputs))
    def test_invalid_material_and_nonfinite_inputs_rejected(self):
        for key,value in [('nu',.3),('nu',False),('E_Pa',True),('E_Pa',float('nan'))]:
            cfg=copy.deepcopy(self.config);cfg['material'][key]=value;w.atomic(self.config_path,cfg) if math.isfinite(value) else self.config_path.write_text('{"schema_version":NaN}')
            with self.assertRaises(ValueError):c.prepare(self.config_path)
    def test_cannot_relax_zero_force_threshold(self):
        cfg=copy.deepcopy(self.config);cfg['policy']['zero_force_abs_N']=1.;w.atomic(self.config_path,cfg)
        with self.assertRaises(ValueError):c.prepare(self.config_path)
    def test_zero_nodes_cannot_pass_solver_success(self):
        self.level()['nodes']=0;self.assertIn('MESH_QUALITY_FAILED',self.codes())
    def test_soft_springs_cannot_hide_unconnected_component(self):
        self.level()['setup']['options']=dict(c.OPTIONS,soft_spring=True);self.assertIn('SOLVER_OPTIONS_UNVERIFIED',self.codes())
    def test_no_reload_with_user_documents(self):
        from simulation.static_surface import reset_when_empty
        session=Mock();session.documents.return_value=[object()]
        with self.assertRaisesRegex(RuntimeError,'OTHER_DOCUMENTS_OPEN'):reset_when_empty(session)
        session.app.UnloadAddIn.assert_not_called()

if __name__=='__main__':unittest.main(verbosity=2)
