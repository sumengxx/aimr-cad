import copy,math,sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import sweep_geometry as g,schema,compiler,reconstruction,validator,api_functions as api

def curve_path():
    return dict(start=[20,20,0],segments=[dict(type='line',to=[20,20,20]),
        dict(type='arc',to=[30,20,30],mid=[30-10/math.sqrt(2),20,20+10/math.sqrt(2)]),dict(type='line',to=[50,20,30])])

def instruction():
    return dict(version='2.0',unit='mm',name='sweep',features=[
        dict(id='BASE',op='extrude',profile=dict(type='rect',x=0,y=0,w=60,h=60),depth=60),
        dict(id='FLOW',op='cut_sweep',profile=dict(type='circle',cx=20,cy=20,r=3),path=curve_path(),verification_checks=['SECTION'])])

class SweepGeometryTests(unittest.TestCase):
    def test_preflight_requires_a_linked_critical_section_not_just_volume(self):
        batch=reconstruction.w.read('examples/reconstruction_sweep_benchmarks.json')
        batch['items']=batch['items'][:1]
        for links in [['MISSING'],['VOLUME'],['BODY']]:
            candidate=copy.deepcopy(batch)
            candidate['items'][0]['instruction']['features'][1]['verification_checks']=links
            with self.subTest(links=links),patch.object(reconstruction.w,'read',return_value=candidate):
                with self.assertRaisesRegex(ValueError,'INDEPENDENT_CRITICAL_SECTION'):
                    reconstruction.load_batch('examples/reconstruction_sweep_benchmarks.json')
        loaded=reconstruction.load_batch('examples/reconstruction_sweep_benchmarks.json')
        self.assertTrue(all(i['preflight_status']=='ready_for_native' for i in loaded['items']))

    def test_noncritical_section_cannot_clear_native_sweep_preflight(self):
        spec=reconstruction.dr.load_path('requirements/reconstruction/sweep_benchmarks/circle.json')
        for c in spec['checks']:
            if c['metric']=='ray_group':c['critical']=False
        with patch.object(reconstruction.dr,'load_path',return_value=spec):
            with self.assertRaisesRegex(ValueError,'INDEPENDENT_CRITICAL_SECTION'):
                reconstruction.load_batch('examples/reconstruction_sweep_benchmarks.json')

    def test_three_point_arc_has_exact_radius_center_and_tangents(self):
        path=g.normalize_path(curve_path());s=list(g.segments(path))[1]
        self.assertLess(math.dist(s['center'],[30,20,20]),1e-9);self.assertAlmostEqual(s['radius'],10)
        self.assertAlmostEqual(s['sweep'],math.pi/2);self.assertLess(math.dist(s['tangent_start'],[0,0,1]),1e-9)
        self.assertLess(math.dist(s['tangent_end'],[1,0,0]),1e-9);self.assertAlmostEqual(g.path_length(path),40+5*math.pi)
    def test_major_arc_is_not_replaced_by_short_arc(self):
        a=g.arc_geometry([1,0,0],[-1,0,0],[0,1,0]);self.assertAlmostEqual(a['sweep'],3*math.pi/2)
    def test_degenerate_and_nontangent_paths_reject(self):
        for p in [dict(start=[0,0,0],segments=[dict(type='line',to=[0,0,0])]),
                  dict(start=[0,0,0],segments=[dict(type='arc',to=[2,0,0],mid=[1,0,0])]),
                  dict(start=[0,0,0],segments=[dict(type='line',to=[0,0,1]),dict(type='line',to=[1,0,1])]),
                  dict(start=[True,0,0],segments=[dict(type='line',to=[0,0,1])])]:
            with self.subTest(p=p),self.assertRaises(ValueError):g.normalize_path(p)
    def test_datum_start_must_be_unoffset_and_normal(self):
        for plane in ['top','right']:
            with self.assertRaises(ValueError):g.validate_start(plane,g.normalize_path(curve_path()))
        self.assertEqual(g.profile_uv('top',[10,0,20]),[10,-20])
    def test_schema_and_compiler_preserve_proof_links_and_cut_layer(self):
        plan=compiler.compile_plan(schema.validate_instruction(instruction()))
        self.assertEqual(plan['layers']['FLOW'],2);self.assertEqual(plan['expected_dims_mm'],[60,60,60])
        self.assertEqual(plan['expected_sweep_checks'],{'FLOW':['SECTION']})
        self.assertFalse(plan['unverified_curve_features'])
    def test_missing_links_bad_profile_and_bad_offsets_reject(self):
        for change in [dict(verification_checks=[]),dict(verification_checks=['A','A']),dict(start_offset=1),dict(profile=dict(type='circle',cx=0,cy=0,r=3))]:
            d=instruction();d['features'][1].update(change)
            with self.subTest(change=change),self.assertRaises(schema.SchemaError):schema.validate_instruction(d)
    def test_sweep_cannot_pass_without_its_independent_sections(self):
        scan=dict(available=True,complete=True,bodies=1,cylinders=[],sliver_faces=0)
        with patch.object(validator,'scan_surfaces',return_value=scan),patch.object(api,'read_part_box_m',return_value=((.06,.06,.06),None)):
            v=validator.validate_model(None,{},dict(expected_sweep_checks={'FLOW':['SECTION']}),tree=[])
        self.assertFalse(v['verified']);self.assertFalse(v['ok'])
        self.assertIn('SWEEP_GEOMETRY_UNVERIFIED',[r['code'] for r in v['findings']])

class NativeSweepSelectionTests(unittest.TestCase):
    def test_failed_path_closes_its_owned_sketch_and_restores_inference(self):
        class Active:
            def Is3D(self):return True
        class Sketch:
            AddToDB=False
            def __init__(self):self.toggles=0
            def Insert3DSketch(self,value):self.toggles+=1
            def CreateLine(self,*args):return None
        class Model:
            def __init__(self):self.SketchManager=Sketch()
            def GetActiveSketch2(self):return Active()
        m=Model()
        with patch.object(api,'cast',side_effect=lambda obj,kind:obj),patch.object(api,'clear_selection'):
            with self.assertRaisesRegex(RuntimeError,'primitive'):api.sweep_cut(m,'front',instruction()['features'][1]['profile'],curve_path(),'FLOW')
        self.assertEqual(m.SketchManager.toggles,2);self.assertFalse(m.SketchManager.AddToDB)

    def test_closed_sketch_is_selected_by_verified_native_feature_type(self):
        class Sketch:
            def Is3D(self):return True
            def GetSketchSegments(self):return [1,2,3]
        class Feature:
            def GetTypeName2(self):return '3DProfileFeature'
            def GetSpecificFeature2(self):return Sketch()
        class Model:
            def FeatureByPositionReverse(self,index):self.index=index;return Feature()
        m=Model()
        with patch.object(api,'cast',side_effect=lambda obj,kind:obj):
            self.assertIsInstance(api._closed_sketch_feature(m,True,3),Feature)
            with self.assertRaisesRegex(RuntimeError,'last'):api._closed_sketch_feature(m,False,3)
            with self.assertRaisesRegex(RuntimeError,'count'):api._closed_sketch_feature(m,True,4)
        self.assertEqual(m.index,0)

    def test_sweep_disables_approximating_smoothing_and_face_merging(self):
        class Segment:
            def __init__(self,kind):self.kind=kind
            def GetType(self):return self.kind
        class Sketch:
            AddToDB=False
            def Insert3DSketch(self,value):pass
            def InsertSketch(self,value):pass
            def CreateLine(self,*v):return Segment(0)
            def Create3PointArc(self,*v):return Segment(1)
        class Active:
            def __init__(self,is3d):self.is3d=is3d
            def Is3D(self):return self.is3d
        class Feature:
            def Select2(self,append,mark):return True
        class Manager:
            def InsertCutSwept4(self,*args):self.args=args;return 'sweep'
        class Model:
            SketchManager=Sketch();FeatureManager=Manager()
            def __init__(self):self.active=iter([Active(True),Active(False)])
            def GetActiveSketch2(self):return next(self.active)
        m=Model()
        with patch.object(api,'cast',side_effect=lambda obj,kind:obj),patch.object(api,'clear_selection'),patch.object(api,'select_plane'),patch.object(api,'set_feature_name'),patch.object(api,'_draw_profile'),patch.object(api,'_closed_sketch_feature',side_effect=[Feature(),Feature()]):
            self.assertEqual(api.sweep_cut(m,'front',instruction()['features'][1]['profile'],curve_path(),'FLOW'),'sweep')
        self.assertIs(m.FeatureManager.args[3],False);self.assertIs(m.FeatureManager.args[4],False);self.assertIs(m.FeatureManager.args[15],False)

if __name__=='__main__':unittest.main()
