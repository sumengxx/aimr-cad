import sys,unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import bound_edge_finishes as finish


class BoundEdgeTests(unittest.TestCase):
    @patch.object(finish,'cast',side_effect=lambda x,_:x)
    def test_planar_source_face_requires_unique_clipped_face_and_edge_count(self,_):
        edge=NS(GetCurveParams3=lambda:NS(UMinValue=0,UMaxValue=1),Evaluate2=lambda t,n:[t,0,.008])
        face=NS(GetSurface=lambda:NS(IsPlane=lambda:True),GetClosestPointOn=lambda *p:p,GetEdges=lambda:[edge])
        body=NS(GetFaces=lambda:[face]);model=NS(GetBodies2=lambda *a:[body])
        self.assertEqual(len(finish.face_targets(model,[20,0,8],1)),1)
        with self.assertRaises(finish.FinishRefused):finish.face_targets(model,[20,0,8],2)
        body.GetFaces=lambda:[face,face]
        with self.assertRaises(finish.FinishRefused):finish.face_targets(model,[20,0,8],1)
        with self.assertRaises(ValueError):finish.face_targets(model,[True,0,8],1)

    @patch.object(finish,'cast',side_effect=lambda x,_:x)
    def test_cylinder_face_is_bound_to_source_radius(self,_):
        edge=NS(GetCurveParams3=lambda:NS(UMinValue=0,UMaxValue=1),Evaluate2=lambda t,n:[t,0,0])
        face=NS(GetSurface=lambda:NS(IsCylinder=lambda:True,CylinderParams=[0,0,0,0,0,1,.033]),
                GetClosestPointOn=lambda *p:p,GetEdges=lambda:[edge])
        model=NS(GetBodies2=lambda *a:[NS(GetFaces=lambda:[face])])
        self.assertEqual(len(finish.face_targets(model,[0,57,-10],surface_kind='cylinder',radius_mm=33)),1)
        with self.assertRaises(finish.FinishRefused):finish.face_targets(model,[0,57,-10],surface_kind='cylinder',radius_mm=35)

    @patch.object(finish,'cast',side_effect=lambda x,_:x)
    def test_all_three_points_required_and_ambiguous_edges_refused(self,_):
        target=dict(points_mm=[[0,0,0],[1,0,0],[2,0,0]])
        correct=NS(GetClosestPointOn=lambda *p:p)
        wrong=NS(GetClosestPointOn=lambda *p:[p[0],.001,0])
        self.assertEqual(finish.match_targets([wrong,correct],[target]),[correct])
        for edges in ([wrong],[correct,correct]):
            with self.assertRaises(finish.FinishRefused):finish.match_targets(edges,[target])
        midpoint_only=NS(GetClosestPointOn=lambda *p:p if p[0]==.001 else [p[0],.001,0])
        with self.assertRaises(finish.FinishRefused):finish.match_targets([midpoint_only],[target])

    @patch.object(finish,'cast',side_effect=lambda x,_:x)
    def test_partial_or_wrong_radius_face_cannot_qualify(self,_):
        target=dict(points_mm=[[0,0,0],[1,0,0],[2,0,0]])
        data=NS(DefaultRadius=.002,GetEdgeCount=lambda:1)
        face=NS(GetClosestPointOn=lambda *p:[p[0],.0005,.0005],
                GetSurface=lambda:NS(EvaluateAtPoint=lambda *p:[1,0,0]+[0]*6+[500,0]))
        feature=NS(GetDefinition=lambda:data,GetFaces=lambda:[face])
        self.assertTrue(finish.fillet_coverage(feature,[target],2)['ok'])
        face.GetSurface=lambda:NS(EvaluateAtPoint=lambda *p:[1,0,0]+[0]*6+[400,0])
        self.assertFalse(finish.fillet_coverage(feature,[target],2)['ok'])
        face.GetClosestPointOn=lambda *p:p
        self.assertFalse(finish.fillet_coverage(feature,[target],2)['ok'])


if __name__=='__main__':unittest.main()
