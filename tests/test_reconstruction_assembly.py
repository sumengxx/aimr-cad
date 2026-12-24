import copy,importlib.util,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('assembly_worker',Path(__file__).resolve().parents[1]/'tools/assemble_reconstruction_live.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class AssemblyPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        (self.root/'part.sldprt').write_bytes(b'fixture');self.plan=dict(part_run='state.json',components=[dict(id='Base',part_id='P',rotation=[1,0,0,0,1,0,0,0,1],at_mm=[0,0,0],fixed=True)],mates=[])
        self.row=dict(id='P',status='nominal_geometry_passed',read_only_reopen_verified=True,native='part.sldprt',sha256=m.w.sha(self.root/'part.sldprt'))
    def load(self):
        (self.root/'state.json').write_text(json.dumps(dict(stage='completed_with_rejections',items=[self.row])),encoding='utf8')
        (self.root/'plan.json').write_text(json.dumps(self.plan),encoding='utf8')
        with patch.object(m,'ROOT',self.root):return m.load_plan('plan.json')
    def test_accepted_native_hash_and_pose(self):
        self.assertEqual(set(self.load()[1]),{'P'})
        (self.root/'part.sldprt').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'SOURCE_CHANGED'):self.load()
    def test_invalid_rotation_and_duplicate_instance(self):
        self.plan['components'][0]['rotation'][0]=-1
        with self.assertRaisesRegex(ValueError,'ROTATION'):self.load()
        self.plan['components'][0]['rotation'][0]=1
        self.plan['components'].append(copy.deepcopy(self.plan['components'][0]))
        with self.assertRaisesRegex(ValueError,'COMPONENT_ID'):self.load()
    def test_pending_part_requires_explicit_and_narrow_reference_scope(self):
        self.row.update(status='needs_review',report='report.json',observed={'drawing_requirements':dict(ok=True,verified=True)})
        warning=dict(code='DRAWING_REQUIREMENT_UNVERIFIED',severity='warning',requirement=dict(critical=False,expected=dict(metric='manual')))
        report=dict(validation=dict(ok=True,verified=True,findings=[warning]))
        (self.root/'report.json').write_text(json.dumps(report),encoding='utf8')
        with self.assertRaises(KeyError):self.load()
        self.plan['reference_review_parts']=['P'];self.assertEqual(set(self.load()[1]),{'P'})
        warning['requirement']['critical']=True
        (self.root/'report.json').write_text(json.dumps(report),encoding='utf8')
        with self.assertRaisesRegex(ValueError,'NONCRITICAL_MANUAL'):self.load()
    def test_outside_workspace_is_rejected(self):
        self.plan['part_run']='../state.json'
        with self.assertRaisesRegex(ValueError,'BOUNDARY'):self.load()

    def test_multiple_part_runs_bind_all_sources_and_reject_duplicate_ids(self):
        self.plan.pop('part_run');self.plan['part_runs']=['state.json','second.json']
        second=copy.deepcopy(self.row);second['id']='Q'
        (self.root/'second.json').write_text(json.dumps(dict(stage='completed',items=[second])),encoding='utf8')
        self.assertEqual(len(self.load()[2]),3)
        second['id']='P';(self.root/'second.json').write_text(json.dumps(dict(stage='completed',items=[second])),encoding='utf8')
        with self.assertRaisesRegex(ValueError,'DUPLICATE_PART_ID'):self.load()

    def test_overlap_requires_exact_pair_volume_and_real_intersection(self):
        expected=[dict(components=['Bolt','Base'],volume_mm3=10)]
        row=dict(components=['Base','Bolt'],volume_mm3=10,possible_only=False)
        result=m.classify_interferences([row],expected);self.assertEqual(result['thread_envelope_count'],1)
        for bad in ({**row,'components':['Bolt','Other']},{**row,'volume_mm3':11},{**row,'possible_only':True}):
            result=m.classify_interferences([bad],expected);self.assertEqual(result['unresolved_count'],1);self.assertTrue(result['missing_expected_pairs'])
        self.assertEqual(m.classify_interferences([row,row],expected)['unresolved_count'],1)
        self.assertEqual(m.classify_interferences([row],[])['unresolved_count'],1)

if __name__=='__main__':unittest.main()
