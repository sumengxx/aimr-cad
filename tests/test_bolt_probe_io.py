"""Protect boundary aggregation used by the remote fixture probe."""
import math,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from probe_m3_bolt_live import unique_nodes,classify_planar_group,set_contact_accuracy,verify_global_contact_readback
from types import SimpleNamespace

class ContactAccuracyTests(unittest.TestCase):
    def test_default_keeps_existing_formulation(self):
        options=SimpleNamespace(NoPenetration2=False)
        self.assertEqual(set_contact_accuracy(options),{'requested':'mortar','NoPenetration2':True})

    def test_standard_requires_disabled_accuracy_readback(self):
        options=SimpleNamespace(NoPenetration2=True)
        self.assertEqual(set_contact_accuracy(options,'standard'),{'requested':'standard','NoPenetration2':False})

    def test_ignored_native_setter_is_rejected(self):
        class Ignored:
            @property
            def NoPenetration2(self):return True
            @NoPenetration2.setter
            def NoPenetration2(self,value):pass
        with self.assertRaisesRegex(RuntimeError,'READBACK_MISMATCH'):
            set_contact_accuracy(Ignored(),'standard')

    def test_unknown_mode_never_changes_native_option(self):
        options=SimpleNamespace(NoPenetration2=True)
        with self.assertRaisesRegex(ValueError,'CONTACT_ACCURACY_MODE'):
            set_contact_accuracy(options,'approximate')
        self.assertTrue(options.NoPenetration2)

class GlobalContactReadbackTests(unittest.TestCase):
    def test_matching_actual_global_types_pass(self):
        for requested in (0,1):
            with self.subTest(requested=requested):
                row={'GlobalContact2':True,'ContactComponentType':requested}
                self.assertEqual(verify_global_contact_readback([row],requested),
                                 {'requested_type':requested,'observed_types':[requested],'verified':True})

    def test_legacy_free_echo_cannot_mask_actual_bonded(self):
        actual=[{'GlobalContact2':True,'ContactComponentType':0}]
        with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_READBACK_MISMATCH'):
            verify_global_contact_readback(actual,1)
        self.assertEqual(actual,[{'GlobalContact2':True,'ContactComponentType':0}])

    def test_missing_actual_global_object_is_not_success(self):
        with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_READBACK_MISSING'):
            verify_global_contact_readback([],1)

    def test_component_contact_cannot_substitute_for_global(self):
        rows=[{'GlobalContact2':False,'ContactComponentType':1},
              {'GlobalContact2':True,'ContactComponentType':0}]
        with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_READBACK_MISMATCH'):
            verify_global_contact_readback(rows,1)

    def test_every_global_object_must_agree(self):
        rows=[{'GlobalContact2':True,'ContactComponentType':v} for v in (1,0)]
        with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_READBACK_MISMATCH'):
            verify_global_contact_readback(rows,1)

    def test_boolean_is_not_an_integer_contact_enum(self):
        with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_READBACK_MISMATCH'):
            verify_global_contact_readback([{'GlobalContact2':True,'ContactComponentType':True}],1)
        with self.assertRaisesRegex(ValueError,'GLOBAL_CONTACT_TYPE'):
            verify_global_contact_readback([],True)

class BoundaryAggregationTests(unittest.TestCase):
    def test_shared_face_corner_keeps_one_node(self):
        self.assertEqual(unique_nodes([2.,1.,2.,3.,1.,4.,5.,6.,2.,1.,2.,3.],4),[1,4.,5.,6.,2,1.,2.,3.])
    def test_conflicting_shared_node_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'DUPLICATE_NODE_CONFLICT'):unique_nodes([1.,1e-6,1.,2e-6],2)
    def test_truncated_record_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'NODE_RESULT_LAYOUT'):unique_nodes([1.,0.,0.],4)
    def test_fractional_node_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'NODE_RESULT_INVALID'):unique_nodes([1.5,0.],2)
    def test_nonfinite_value_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'NODE_RESULT_INVALID'):unique_nodes([1.,math.nan],2)

class FiniteClampFaceTests(unittest.TestCase):
    def pair(self):
        inner={'face':'bolt','hole_edge':'hole','proof':{'area_m2':math.pi*(.0075**2-.003**2),'circles_m':[[0.,0.,0.,0.,0.,1.,.0075]]}}
        outer={'face':'clamp','hole_edge':None,'proof':{'area_m2':.02**2-math.pi*.0075**2,'circles_m':[[0.,0.,0.,0.,0.,1.,.0075]]}}
        return inner,outer
    def test_partition_requires_explicit_variant(self):
        with self.assertRaisesRegex(RuntimeError,'DUPLICATE_FACE'):classify_planar_group(self.pair())
    def test_identifies_hole_face_without_order_assumption(self):
        inner,outer=self.pair();self.assertEqual(classify_planar_group([outer,inner],True),(inner,outer))
    def test_wrong_clamp_area_rejected(self):
        inner,outer=self.pair();outer['proof']['area_m2']+=1e-7
        with self.assertRaisesRegex(RuntimeError,'SPLIT_FACE_AREA'):classify_planar_group([inner,outer],True)
    def test_off_centre_partition_rejected(self):
        inner,outer=self.pair();outer['proof']['circles_m'][0][0]=.001
        with self.assertRaisesRegex(RuntimeError,'SPLIT_FACE_CIRCLE'):classify_planar_group([inner,outer],True)
    def test_missing_hole_face_rejected(self):
        inner,outer=self.pair();inner['hole_edge']=None
        with self.assertRaisesRegex(RuntimeError,'SPLIT_HOLE_FACE_AMBIGUOUS'):classify_planar_group([inner,outer],True)
    def test_two_hole_faces_rejected(self):
        inner,outer=self.pair();outer['hole_edge']='other'
        with self.assertRaisesRegex(RuntimeError,'SPLIT_HOLE_FACE_AMBIGUOUS'):classify_planar_group([inner,outer],True)
    def test_extra_partition_face_rejected(self):
        inner,outer=self.pair()
        with self.assertRaisesRegex(RuntimeError,'DUPLICATE_FACE'):classify_planar_group([inner,outer,outer],True)

if __name__=='__main__':unittest.main()
