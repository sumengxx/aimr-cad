"""Native profile update must not accept different primitives or delete dependencies."""
import copy,math,pathlib,sys,unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'src'))
from core import native_profile_edit as edit

PROFILE=dict(type='path',start=[0,0],segments=[dict(type='line',to=[10,0]),dict(type='line',to=[10,10]),dict(type='line',to=[0,10]),dict(type='line',to=[0,0])])


class NativeProfileEditTests(unittest.TestCase):
    def test_sketch_identity_uses_com_identity_without_nonexistent_getfeature(self):
        class Ole:
            def __init__(self,identity):self.identity=identity
            def QueryInterface(self,iid):return self.identity
        with patch.dict(sys.modules,{'pythoncom':NS(IID_IUnknown='IUnknown')}):
            self.assertTrue(edit.same_sketch(NS(_oleobj_=Ole('A')),NS(_oleobj_=Ole('A'))))
            self.assertFalse(edit.same_sketch(NS(_oleobj_=Ole('A')),NS(_oleobj_=Ole('B'))))
            self.assertFalse(edit.same_sketch(None,NS(_oleobj_=Ole('A'))))

    def test_reversed_native_segment_order_is_allowed(self):
        rows=edit.expected_records(PROFILE);actual=copy.deepcopy(list(reversed(rows)))
        for row in actual:row['start'],row['end']=row['end'],row['start']
        edit.require_same_geometry(actual,rows)

    def test_wrong_type_position_length_and_count_are_rejected(self):
        rows=edit.expected_records(PROFILE)
        for mutation in ('type','position','length','count'):
            bad=copy.deepcopy(rows)
            if mutation=='type':bad[0].update(type='arc',center=[5,0,0])
            if mutation=='position':bad[0]['start'][0]=1
            if mutation=='length':bad[0]['length']+=.1
            if mutation=='count':bad.pop()
            with self.subTest(mutation=mutation),self.assertRaises(RuntimeError):edit.require_same_geometry(bad,rows)

    def test_arc_center_and_sweep_length_are_checked(self):
        path=dict(type='path',start=[10,0],segments=[dict(type='arc',to=[0,10],center=[0,0],clockwise=False),dict(type='line',to=[0,0]),dict(type='line',to=[10,0])])
        rows=edit.expected_records(path)
        for key,value in [('center',[1,0,0]),('length',15*math.pi)]:
            bad=copy.deepcopy(rows);bad[0][key]=value
            with self.assertRaises(RuntimeError):edit.require_same_geometry(bad,rows)

    @patch.object(edit,'cast',side_effect=lambda obj,_:obj)
    def test_extra_child_refuses_before_any_selection_or_deletion(self,_):
        cut=NS(GetTypeName2=lambda:'ICE',GetChildren=lambda:[NS(GetID=lambda:3),NS(GetID=lambda:4)])
        sketch=NS(GetTypeName2=lambda:'ProfileFeature',GetChildren=lambda:[NS(GetID=lambda:1)])
        fillet=NS(GetTypeName2=lambda:'Fillet',GetChildren=lambda:[],Select2=Mock())
        guard=Mock()
        with patch.object(edit.health,'by_id',side_effect=lambda m,i:{1:cut,2:sketch,3:fillet}[i]):
            with self.assertRaisesRegex(RuntimeError,'DEPENDENCIES'):edit.replace(None,1,2,3,PROFILE,PROFILE,guard=guard)
        guard.assert_not_called();fillet.Select2.assert_not_called()

    def guarded_setup(self):
        cut=NS(GetTypeName2=lambda:'ICE',GetChildren=lambda:[NS(GetID=lambda:3)])
        sketch=NS(GetTypeName2=lambda:'ProfileFeature',GetChildren=lambda:[NS(GetID=lambda:1)],GetSpecificFeature2=lambda:NS(Is3D=lambda:False))
        fillet=NS(GetTypeName2=lambda:'Fillet',GetChildren=lambda:[],Select2=Mock())
        return {1:cut,2:sketch,3:fillet},fillet

    @patch.object(edit,'cast',side_effect=lambda obj,_:obj)
    def test_target_guard_rejection_precedes_selection(self,_):
        objects,fillet=self.guarded_setup();guard=Mock(side_effect=RuntimeError('WRONG_TARGET'))
        with patch.object(edit.health,'by_id',side_effect=lambda m,i:objects[i]),patch.object(edit.api,'_sketch_xform',return_value=[1]),patch.object(edit.references,'sketch_normal',return_value=(0,0,1)),patch.object(edit.api,'_sketch_pt',side_effect=lambda xf,p:[v/1000 for v in p]),patch.object(edit,'sketch_records',return_value=(edit.expected_records(PROFILE),[])):
            with self.assertRaisesRegex(RuntimeError,'WRONG_TARGET'):edit.replace(None,1,2,3,PROFILE,PROFILE,guard=guard)
        fillet.Select2.assert_not_called()

    @patch.object(edit,'cast',side_effect=lambda obj,_:obj)
    def test_changed_source_profile_refuses_before_removing_fillet(self,_):
        objects,fillet=self.guarded_setup();guard=Mock();bad=edit.expected_records(PROFILE);bad[0]['length']=3
        with patch.object(edit.health,'by_id',side_effect=lambda m,i:objects[i]),patch.object(edit.api,'_sketch_xform',return_value=[1]),patch.object(edit.references,'sketch_normal',return_value=(0,0,1)),patch.object(edit.api,'_sketch_pt',side_effect=lambda xf,p:[v/1000 for v in p]),patch.object(edit,'sketch_records',return_value=(bad,[])):
            with self.assertRaisesRegex(RuntimeError,'GEOMETRY'):edit.replace(None,1,2,3,PROFILE,PROFILE,guard=guard)
        guard.assert_not_called();fillet.Select2.assert_not_called()


if __name__=='__main__':unittest.main()
