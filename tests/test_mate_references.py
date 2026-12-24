"""Component-local matching remains exact while repeated COM scans are removed."""
from pathlib import Path
import sys,unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from assembly import mate_references as m


class MateReferenceTests(unittest.TestCase):
    def setUp(self):
        self.cast=patch.object(m,'cast',side_effect=lambda x,_:x);self.cast.start();self.addCleanup(self.cast.stop)

    def face(self,kind='cylinder',radius=.008,area=1,origin=(0,0,0),direction=(0,0,1),box=None):
        surface=SimpleNamespace(IsCylinder=lambda:kind=='cylinder',IsPlane=lambda:kind=='plane',CylinderParams=[*origin,*direction,radius])
        return SimpleNamespace(GetSurface=lambda:surface,GetBox=lambda:box,GetArea=Mock(return_value=area))

    def component(self,faces):
        part=SimpleNamespace(GetBodies2=Mock(return_value=[SimpleNamespace(GetFaces=lambda:faces)]))
        return SimpleNamespace(GetModelDoc2=lambda:part,GetCorresponding=Mock(side_effect=lambda f:f)),part

    def spec(self):return dict(kind='cylinder',axis=2,point=[0,0,900],radius=8)

    def test_many_lookups_scan_bodies_only_once_and_keep_component_context(self):
        f=self.face();c,p=self.component([f]);index=m.ComponentFaceIndex(c)
        for _ in range(8):self.assertIs(index.entity(self.spec()),f)
        self.assertEqual(p.GetBodies2.call_count,1);self.assertEqual(c.GetCorresponding.call_count,8)
        self.assertEqual(f.GetArea.call_count,1)

    def test_axis_origin_and_radius_reject_other_cylinders(self):
        right=self.face(direction=(0,0,-1));c,_=self.component([self.face(radius=.004),self.face(origin=(.001,0,0)),self.face(direction=(1,0,0)),right])
        self.assertIs(m.ComponentFaceIndex(c).entity(self.spec()),right)

    def test_plane_requires_both_box_ends_at_requested_coordinate(self):
        right=self.face(kind='plane',box=[0,0,.02,1,1,.02]);c,_=self.component([self.face(kind='plane',box=[0,0,.02,1,1,.03]),right])
        self.assertIs(m.ComponentFaceIndex(c).entity(dict(kind='plane',axis=2,coordinate=20)),right)

    def test_largest_matching_face_and_stable_tie_order_are_preserved(self):
        faces=[self.face(area=1),self.face(area=3),self.face(area=3)];c,_=self.component(faces)
        self.assertIs(m.ComponentFaceIndex(c).entity(self.spec()),faces[1])

    def test_missing_geometry_is_not_substituted(self):
        c,_=self.component([self.face(radius=.004)])
        with self.assertRaisesRegex(RuntimeError,'MATE_REFERENCE_NOT_FOUND'):m.ComponentFaceIndex(c).entity(self.spec())

    def test_missing_corresponding_entity_is_rejected(self):
        c,_=self.component([self.face()]);c.GetCorresponding=Mock(return_value=None)
        with self.assertRaisesRegex(RuntimeError,'COMPONENT_CONTEXT_ENTITY_UNAVAILABLE'):m.ComponentFaceIndex(c).entity(self.spec())

    def test_indices_are_separate_per_component_and_new_geometry_lifetime(self):
        a,b=self.face(),self.face();c,p=self.component([a]);d,q=self.component([b])
        self.assertIs(m.ComponentFaceIndex(c).entity(self.spec()),a)
        self.assertIs(m.ComponentFaceIndex(d).entity(self.spec()),b)
        p.GetBodies2.return_value=[SimpleNamespace(GetFaces=lambda:[b])]
        self.assertIs(m.ComponentFaceIndex(c).entity(self.spec()),b)
        self.assertEqual(p.GetBodies2.call_count,2);self.assertEqual(q.GetBodies2.call_count,1)


if __name__=='__main__':unittest.main(verbosity=2)
