"""Rectangular faces, global axes and independent references; fake files are NOT FEA."""
import copy,sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
from core import workflow_runner as w
from mechanics import single_part as joint,face_targets as faces,beam_reference,requirements as r
from simulation import static_part
import test_mechanics as m0

class ExpansionTests(unittest.TestCase):
    def setUp(self):
        self.f=m0.RequirementTests();self.f.setUp();self.addCleanup(self.f.doCleanups);self.root=self.f.directory
        self.config=w.read(ROOT/'examples/m2_rect_beam.json');self.spec=w.read(ROOT/'examples/m2_rect_beam_mechanics.json');self.spec['cases']=self.spec['cases'][:1]
        self.config['mechanical']=str(self.root/'spec.json');self.path=self.root/'config.json';self.prepare()
        for name in ('geometry_audit.json','build_result.json'):w.atomic(self.root/name,{'unit_test_only':True})
        self.f.model.update(m2_context_sha256=self.inputs['fingerprint'])
        self.geometry={'geometry_status':'passed','native':str(self.f.native),'native_sha256':w.sha(self.f.native),'model_binding':self.f.model,'input_fingerprint':self.inputs['fingerprint'],'receipts':[{'path':str(self.root/name),'sha256':w.sha(self.root/name)} for name in ('geometry_audit.json','build_result.json')]}
        row=self.f.row;row['case_id']='tension_x'
        for setup in row['setup_readback']:
            setup.update(force_N=[1000.,0.,0.],fixed_target='end_a',load_target='end_b')
            for role,name in (('fixed','end_a'),('load','end_b')):setup[role+'_proof']={k:copy.deepcopy(v) for k,v in self.config['targets'][name].items() if k not in ('axis','coordinate_m')}
        for level in row['meshes']:
            level.update(max_von_mises_Pa=1000/.000096,max_displacement_m=1000*.08/(200e9*.000096),reaction_force_N=[-1000.,0.,0.],reaction_moment_Nm=[0.,-6.,0.])
            raw=w.read(level['raw_results_path']);raw.update(stress=[1,level['max_von_mises_Pa'],2,level['max_von_mises_Pa']],displacement=[1,0,2,level['max_displacement_m']],support_nodes_m=[1,0,-.004,.006,2,0,.004,.006],coordinate_unit='m',reaction_moment_unit='Nm',reaction_by_node=[1,-500,0,0,500,0,0,0,0,2,-500,0,0,500,0,0,0,0]);self.raw_update(level,raw)
        self.f.evidence['input_sha256']=r.input_hash(self.spec,self.f.model)
    def prepare(self):
        w.atomic(self.config['mechanical'],self.spec);w.atomic(self.path,self.config);self.inputs=joint.prepare(self.path)
    def raw_update(self,level,raw):
        path=Path(level['raw_results_path']);w.atomic(path,raw)
        for item in self.f.artifacts:
            if item['path']==str(path):item['sha256']=w.sha(path)
    def assess(self):return joint.assess(self.inputs,self.geometry,self.f.evidence)
    def test_rectangular_joint_gate_and_reference(self):
        out=self.assess();self.assertEqual(out['mechanical_status'],'passed');self.assertTrue(out['cases'][0]['reference_check']['passed']);self.assertFalse(out['engineering_accepted'])
    def test_translated_proof_same_area_rejected(self):
        self.f.row['setup_readback'][0]['fixed_proof']['bounds_m'][0][1]-=.001
        self.assertIn('ENTITY_PROOF_MISMATCH',self.assess()['cases'][0]['errors'])
    def test_fixed_nodes_outside_rectangle_rejected(self):
        level=self.f.row['meshes'][0];raw=w.read(level['raw_results_path']);raw['support_nodes_m'][2]=-.005;self.raw_update(level,raw)
        self.assertIn('MOMENT_UNVERIFIED',self.assess()['cases'][0]['pending'])
    def test_balanced_but_wrong_stress_rejected_by_independent_reference(self):
        for level in self.f.row['meshes']:
            level['max_von_mises_Pa']*=.5;raw=w.read(level['raw_results_path']);raw['stress'][3]=level['max_von_mises_Pa'];self.raw_update(level,raw)
        out=self.assess();self.assertIn('ANALYTICAL_CROSSCHECK_FAILED',out['cases'][0]['errors'])
    def test_balanced_but_wrong_displacement_rejected_by_reference(self):
        for level in self.f.row['meshes']:
            level['max_displacement_m']*=2;raw=w.read(level['raw_results_path']);raw['displacement'][3]=level['max_displacement_m'];self.raw_update(level,raw)
        self.assertIn('ANALYTICAL_CROSSCHECK_FAILED',self.assess()['cases'][0]['errors'])
    def test_duplicate_geometric_target_under_alias_rejected(self):
        self.config['targets']['end_b']=copy.deepcopy(self.config['targets']['end_a'])
        with self.assertRaises(ValueError):self.prepare()
    def test_nonzero_poisson_cannot_inherit_controlled_reference(self):
        self.spec['material']['nu']=.3
        with self.assertRaises(ValueError):self.prepare()
    def test_missing_material_keeps_pending_without_defaults(self):
        self.spec['material']=None;self.prepare();self.assertEqual(r.validate(self.inputs['mechanical'])['requirements_status'],'pending')
    def test_diagonal_load_not_mislabelled_simple_beam(self):
        self.spec['cases'][0]['force_N']=[1000,10,0]
        with self.assertRaises(ValueError):self.prepare()
    def test_reference_inputs_do_not_follow_build_plan(self):
        ref=copy.deepcopy(self.inputs['catalog']['mechanical_reference']);ref['length_m']=.09
        with self.assertRaises(ValueError):beam_reference.validate(ref,self.inputs['catalog'],self.config,self.spec)
    def test_reference_values_for_both_bending_axes(self):
        reference=self.inputs['catalog']['mechanical_reference'];spec=w.read(ROOT/'examples/m2_rect_beam_mechanics.json')
        for case,stress,disp in zip(spec['cases'][1:],(6.25e6,4.166666666666667e6),(1.666666666666667e-5,7.407407407407408e-6)):
            out=beam_reference.compare(reference,spec,case,{'max_von_mises_Pa':stress,'max_displacement_m':disp});self.assertTrue(out['passed'])

class FaceTests(unittest.TestCase):
    def setUp(self):self.target=w.read(ROOT/'examples/m2_rect_beam.json')['targets']['end_b']
    def test_rectangles_and_annuli_on_all_global_axes(self):
        for axis in range(3):
            order=[axis]+[i for i in range(3) if i!=axis]
            def vec(v):return [v[order.index(i)] for i in range(3)]
            target=copy.deepcopy(self.target);target.update(axis='xyz'[axis],normal=vec(target['normal']),center_m=vec(target['center_m']),bounds_m=[vec(v) for v in target['bounds_m']]);faces.validate(target);self.assertTrue(faces.contains(target,target['center_m']))
            ring={k:v for k,v in target.items() if k not in ('shape','bounds_m')};ring.update(radii_m=[.005,.01],area_m2=3.141592653589793*.000075);faces.validate(ring);self.assertFalse(faces.contains(ring,ring['center_m']))
    def test_bad_rectangles_not_accepted_by_area_alone(self):
        for key,value in (('normal',[True,0,0]),('axis','z'),('area_m2',.001),('center_m',[.08,0,.007]),('bounds_m',[[.08,-.004,0],[.08,-.004,.012]]),('radii_m',[1,2])):
            with self.subTest(key=key):
                t=copy.deepcopy(self.target);t[key]=value
                with self.assertRaises(ValueError):faces.validate(t)
    def face(self,shift=0):
        t=self.target;lo,hi=t['bounds_m'];corners=[[.08+shift,lo[1],lo[2]],[.08+shift,hi[1],lo[2]],[.08+shift,hi[1],hi[2]],[.08+shift,lo[1],hi[2]]];edges=[]
        for a,b in zip(corners,corners[1:]+corners[:1]):
            curve=SimpleNamespace(IsLine=lambda:True);edges.append(SimpleNamespace(GetCurve=lambda c=curve:c,GetStartVertex=lambda p=a:SimpleNamespace(GetPoint=lambda:p),GetEndVertex=lambda p=b:SimpleNamespace(GetPoint=lambda:p)))
        return SimpleNamespace(Normal=t['normal'],GetSurface=lambda:SimpleNamespace(IsPlane=lambda:True),GetBox=lambda:[lo[0]+shift,lo[1],lo[2],hi[0]+shift,hi[1],hi[2]],GetArea=lambda:t['area_m2'],GetEdges=lambda:edges)
    def model(self,faces):return SimpleNamespace(GetBodies2=lambda *a:[SimpleNamespace(GetFaces=lambda:faces)])
    def test_resolver_requires_unique_geometric_face(self):
        face=self.face()
        with patch.object(static_part,'cast',side_effect=lambda obj,interface:obj):
            actual,proof=static_part.resolve_end(self.model([face]),self.target);self.assertIs(actual,face);self.assertTrue(faces.proof_matches(proof,self.target))
            for candidates in ([],[self.face(.001)],[face,self.face()]):
                with self.assertRaises(RuntimeError):static_part.resolve_end(self.model(candidates),self.target)
    def test_non_rectangle_and_duplicate_edges_rejected(self):
        for points in (([[0,0,0],[0,1,1]],)*4, ([[0,0,0],[0,1,0]],)*4):self.assertIsNone(faces.rectangle_proof([1,0,0],points,1))
    def test_missing_or_wrong_shape_proof_rejected(self):
        self.assertFalse(faces.proof_matches({},self.target));proof=copy.deepcopy(self.target);proof['shape']='annulus';self.assertFalse(faces.proof_matches(proof,self.target))

if __name__=='__main__':unittest.main()
