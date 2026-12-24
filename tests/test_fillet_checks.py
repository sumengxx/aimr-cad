"""Analytic radius, axis and trimmed-face negative controls; no CAD dependency."""
import math,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import fillet_checks as checks

class FilletChecks(unittest.TestCase):
    def setUp(self):
        self.item=checks.target([[0,0,0],[20,0,0]],[[0,-1,0],[0,0,-1]],2)
        self.item['edge_index']=1
        self.face={'radius_mm':2,'axis':[1,0,0],'origin_mm':[0,2,2]}
    def evaluate(self,faces=None,closest=None,items=None):
        return checks.evaluate(items or [self.item],[self.face] if faces is None else faces,closest or (lambda f,p:p))
    def test_orthogonal_analytic_quarter_cylinder(self):
        result=self.evaluate();self.assertTrue(result['ok']);self.assertEqual(len(result['edges'][0]['samples']),9)
        for s in self.item['samples']:
            x,y,z=s['point_mm'];self.assertAlmostEqual((y-2)**2+(z-2)**2,4)
            self.assertGreaterEqual(y,0);self.assertGreaterEqual(z,0)
    def test_sloping_59_degree_face_pair(self):
        n=[0,math.sin(math.radians(59)),math.cos(math.radians(59))]
        item=checks.target([[0,30,41],[6,30,41]],[[0,0,1],n],2);item['edge_index']=1
        face={'radius_mm':2,'axis':[-1,0,0],'origin_mm':item['axis_origin_mm']}
        self.assertTrue(self.evaluate(faces=[face],items=[item])['ok'])
    def test_wrong_radius_axis_and_position_are_rejected(self):
        for changed in ({'radius_mm':0},{'radius_mm':1.8},{'radius_mm':float('nan')},{'axis':[0,0,1]},{'origin_mm':[0,2.1,2]}):
            self.assertFalse(self.evaluate([{**self.face,**changed}])['ok'])
    def test_trimmed_surface_must_contain_samples(self):
        self.assertFalse(self.evaluate(closest=lambda f,p:[p[0]+.1,*p[1:]])['ok'])
    def test_partial_axial_and_arc_coverage_fails(self):
        for closest in (lambda f,p:p if p[0]<10 else [p[0]+1,*p[1:]],lambda f,p:p if p[1]<.5 else [p[0],p[1]+1,p[2]]):
            self.assertFalse(self.evaluate(closest=closest)['ok'])
    def test_missing_or_unreadable_faces_fail(self):
        self.assertFalse(self.evaluate([])['ok'])
        self.assertFalse(self.evaluate(closest=lambda f,p:None)['ok'])
    def test_each_original_edge_is_required(self):
        second=checks.target([[0,10,0],[20,10,0]],[[0,-1,0],[0,0,-1]],2);second['edge_index']=2
        result=self.evaluate(items=[self.item,second]);self.assertEqual(result['covered_edges'],1);self.assertFalse(result['ok'])
    def test_degenerate_and_nonfinite_targets_rejected(self):
        for ends,normals,r in (([[0,0,0],[0,0,0]],[[0,-1,0],[0,0,-1]],2),([[0,0,0],[1,0,0]],[[0,1,0],[0,1,0]],2),([[0,0,0],[1,0,0]],[[1,0,0],[0,1,0]],2),([[0,0,0],[1,0,0]],[[0,-1,0],[0,0,-1]],float('nan'))):
            with self.assertRaises(ValueError):checks.target(ends,normals,r)
    def test_tolerance_cannot_be_loosened(self):
        with self.assertRaises(ValueError):checks.evaluate([self.item],[self.face],lambda f,p:p,tolerance_mm=.1)
    def test_preserved_failure_does_not_become_design_success(self):
        source={'id':'group',**self.evaluate([])}
        result=checks.compare_observations([source],[source])
        self.assertTrue(result['ok']);self.assertFalse(result['design_coverage_ok'])
        self.assertFalse(checks.compare_observations([source],[{'id':'group',**self.evaluate()}])['ok'])
    def test_export_may_not_lose_previously_measured_edges(self):
        source={'id':'group',**self.evaluate()};lost={'id':'group',**self.evaluate([])}
        self.assertFalse(checks.compare_observations([source],[lost])['ok'])
        self.assertFalse(checks.compare_observations([],[])['ok'])

if __name__=='__main__':unittest.main(verbosity=2)
