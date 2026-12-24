import sys
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import section_checks as s


class SectionTests(unittest.TestCase):
    def hit(self,x,enter):return [0.,0.,17. if enter else 33.,x/1000,0.,0.,-1. if enter else 1.,0.,0.]
    def test_real_c1_seam_capture_and_nearby_rays_match_independent_sections(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/box_cover_seam_rays_v1.json').read_text(encoding='utf-8'))
        for ray in fixture['rays']:
            with self.subTest(origin=ray['origin_mm']):
                actual=s.decode(ray['count'],ray['raw'],ray['origin_mm'],ray['direction'],ray['body_count'])
                self.assertTrue(s.compare_intervals(actual,ray['expected_material_mm'],1e-8))

    def test_coincident_c1_face_entry_and_edge_reports_are_one_crossing(self):
        entry=self.hit(2,True); edge=entry.copy();edge[2]=20.;edge[6:9]=[0.,0.,0.]
        raw=entry+edge+entry+self.hit(10,False)
        self.assertEqual(s.decode(4,raw,[0,0,0],[1,0,0],1),[[2,10]])

    def test_ambiguous_or_sharp_coincident_hits_remain_unknown(self):
        entry=self.hit(2,True);exit=self.hit(10,False)
        edge=exit.copy();edge[2]=36.;edge[6:9]=[0.,0.,0.]
        sharp=exit.copy();sharp[6:9]=[.8,.6,0.]
        backwards=exit.copy();backwards[6]=-1.
        opposite=self.hit(10,True)
        vertex=exit.copy();vertex[2]=40.
        for extra in (edge,sharp,backwards,opposite,vertex):
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                raw=entry+exit+extra
                s.decode(3,raw,[0,0,0],[1,0,0],1)

    def test_nearby_distinct_events_are_not_deduplicated(self):
        raw=self.hit(2,True)+self.hit(10,False)+self.hit(10.00001,False)
        with self.assertRaises(ValueError):s.decode(3,raw,[0,0,0],[1,0,0],1)
        raw=self.hit(2,True)+self.hit(3,False)+self.hit(3.00001,True)+self.hit(4,False)
        self.assertEqual(len(s.decode(4,raw,[0,0,0],[1,0,0],1)),2)

    def test_decode_sorts_real_crossings_and_preserves_separate_material_walls(self):
        hits=self.hit(10,False)+self.hit(2,True)+self.hit(15,True)+self.hit(20,False)
        self.assertEqual(s.decode(4,hits,[0,0,0],[1,0,0],1),[[2,10],[15,20]])
        self.assertEqual(s.decode(0,None,[0,0,0],[1,0,0],1),[])

    def test_truncation_unpaired_duplicate_grazing_and_off_axis_are_unknown(self):
        for count,hits in [(1,[]),(1,self.hit(10,False)),(1,self.hit(2,True)),
                           (2,self.hit(2,True)+self.hit(3,True)),(1,[0,0,2,0,0,0,0,0,0]),
                           (2,self.hit(-1,True)+self.hit(2,False))]:
            with self.assertRaises(ValueError):s.decode(count,hits,[0,0,0],[1,0,0],1)
        bad=self.hit(2,True);bad[4]=.001
        with self.assertRaises(ValueError):s.decode(1,bad,[0,0,0],[1,0,0],1)

    def test_depth_and_blind_or_through_changes_fail_even_with_same_radius(self):
        check={'tolerance_mm':.01,'probes':[{'origin_mm':[0,0,0],'direction':[1,0,0],
                                             'expected_material_mm':[[10,20]]}]}
        observe=lambda intervals:lambda *_:{'material_intervals_mm':intervals}
        self.assertEqual(s.evaluate_group(check,observe([[10,20]]))['status'],'passed')
        for intervals in ([],[[11,20]],[[10,11],[12,20]]):
            self.assertEqual(s.evaluate_group(check,observe(intervals))['status'],'failed')
        def unavailable(*_):raise RuntimeError('COM failed')
        self.assertEqual(s.evaluate_group(check,unavailable)['status'],'unverified')

    def test_void_connectivity_is_limited_to_the_specified_segment(self):
        check={'tolerance_mm':.01,'probes':[{'origin_mm':[0,0,0],'direction':[1,0,0],
            'window_mm':[10,20],'expected_material_mm':[]}]}
        self.assertEqual(s.evaluate_group(check,lambda *_:{'material_intervals_mm':[[0,5],[25,30]]})['status'],'passed')
        self.assertEqual(s.evaluate_group(check,lambda *_:{'material_intervals_mm':[[15,16]]})['status'],'failed')

    def fake_native(self):
        fault=SimpleNamespace(Count=0)
        bodies=[SimpleNamespace(Check3=fault,GetBodyBox=Mock(return_value=box)) for box in
                ([0,0,0,.01,.01,.01],[.02,0,0,.03,.01,.01])]
        model=SimpleNamespace(GetBodies2=Mock(return_value=bodies),
            Extension=SimpleNamespace(RayIntersections=Mock(return_value=0)),
            GetRayIntersectionsPoints=Mock(return_value=None))
        modules={'pythoncom':SimpleNamespace(VT_ARRAY=1,VT_R8=2,VT_DISPATCH=4),
                 'win32com':SimpleNamespace(),
                 'win32com.client':SimpleNamespace(VARIANT=lambda kind,values:values)}
        return model,bodies,fault,modules

    def test_observer_reuses_bodies_but_checks_every_origin_against_every_body(self):
        model,bodies,_,modules=self.fake_native()
        with patch.dict(sys.modules,modules),patch.object(s,'cast',side_effect=lambda obj,_:obj):
            observe=s.observer(model)
            model.GetBodies2.assert_not_called()
            self.assertEqual(observe([-1,5,5],[1,0,0])['material_intervals_mm'],[])
            self.assertEqual(observe([-2,5,5],[2,0,0])['direction'],[1,0,0])
            for origin in [[5,5,5],[25,5,5]]:
                with self.subTest(origin=origin),self.assertRaisesRegex(ValueError,'outside each solid envelope'):
                    observe(origin,[1,0,0])
        model.GetBodies2.assert_called_once()
        self.assertTrue(all(body.GetBodyBox.call_count==1 for body in bodies))
        self.assertEqual(model.Extension.RayIntersections.call_count,2)

    def test_new_observation_revalidates_and_never_reuses_across_model_changes(self):
        model,_,fault,modules=self.fake_native()
        with patch.dict(sys.modules,modules),patch.object(s,'cast',side_effect=lambda obj,_:obj):
            s.observer(model)([-1,5,5],[1,0,0])
            fault.Count=1
            with self.assertRaisesRegex(ValueError,'Solid validity unavailable'):
                s.observer(model)([-1,5,5],[1,0,0])
        self.assertEqual(model.GetBodies2.call_count,2)
        self.assertEqual(model.Extension.RayIntersections.call_count,1)

    def test_trace_remains_fresh_and_bad_input_does_not_start_native_access(self):
        model,_,_,modules=self.fake_native()
        with patch.dict(sys.modules,modules),patch.object(s,'cast',side_effect=lambda obj,_:obj):
            observe=s.observer(model)
            for origin,direction in [([0,0,0],[0,0,0]),([float('nan'),0,0],[1,0,0])]:
                with self.assertRaises(ValueError):observe(origin,direction)
            model.GetBodies2.assert_not_called()
            s.trace(model,[-1,5,5],[1,0,0],include_hits=True)
            s.trace(model,[-1,5,5],[1,0,0])
        self.assertEqual(model.GetBodies2.call_count,2)


if __name__=='__main__':unittest.main()
