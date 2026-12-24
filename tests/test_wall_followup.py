import copy,math,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import section_checks as section,wall_followup as follow


def layer(normal,thickness):
    def observe(origin,direction):
        origin_distance=sum(a*b for a,b in zip(origin,normal));slope=sum(a*b for a,b in zip(direction,normal))
        ends=sorted([(-thickness-origin_distance)/slope,-origin_distance/slope])
        return {'material_intervals_mm':[ends],'face_hits':[]}
    return observe


class NormalTests(unittest.TestCase):
    def test_oblique_normal_is_not_axis_chord(self):
        normal=[2**-.5,0,2**-.5];seed={'point_mm':[0,0,0],'outward_normal':normal}
        measured=follow.normal_thickness(seed,layer(normal,4),[-10,-10,-10,10,10,10])
        self.assertEqual(measured['measurement_status'],'measured');self.assertAlmostEqual(measured['thickness_mm'],4)
        self.assertEqual(measured['status'],'unverified')

    def test_displaced_seed_cannot_select_an_arbitrary_material_interval(self):
        seed={'point_mm':[0,0,.05],'outward_normal':[0,0,1]}
        self.assertEqual(follow.normal_thickness(seed,layer([0,0,1],4),[-10,-10,-10,10,10,10])['measurement_status'],'unavailable')

    def test_reverse_disagreement_and_missing_normals_remain_unknown(self):
        seed={'point_mm':[0,0,0],'outward_normal':[0,0,1]};base=layer([0,0,1],4)
        def altered(o,d):
            result=base(o,d)
            if d[2]>0:result['material_intervals_mm'][0][1]+=.1
            return result
        self.assertEqual(follow.normal_thickness(seed,altered,[-10,-10,-10,10,10,10])['measurement_status'],'unavailable')
        seed['outward_normal']=[0,0,0]
        self.assertEqual(follow.normal_thickness(seed,base,[-10,-10,-10,10,10,10])['measurement_status'],'unavailable')

    def test_cad_face_hit_normal_orientation_excludes_edges_and_grazing(self):
        values=[0,0,17,0,0,.01,0,0,-1, 0,0,20,0,0,0,0,0,1]
        hits=section.face_hits(2,values,[0,0,-1])
        self.assertEqual(len(hits),1);self.assertEqual(hits[0]['outward_normal'],[0,0,1])

    def test_neighborhood_preserves_original_unknown_and_all_explicit_offsets(self):
        row={'group':'G','axis':'z','u_mm':0,'v_mm':0,'origin_mm':[0,0,-10],
             'measurement_status':'unavailable','status':'unverified','error':'grazing','chords':[]}
        parent={'observation':{'requirements_id':'fixture','samples':[row]}}
        def observe(o,d):
            if o[0]==0 and o[1]==0:raise ValueError('grazing')
            # A finite ten-mm layer at z=0..10, with origins placed outside it.
            ends=sorted([(0-o[2])/d[2],(10-o[2])/d[2]])
            return {'material_intervals_mm':[ends],'face_hits':[]}
        before=copy.deepcopy(parent)
        result=follow.followup(parent,observe,[0,0,0,20,20,10],offset_mm=.05,normal_limit=5)
        self.assertEqual(parent,before);self.assertEqual(result['summary']['neighbor_ray_count'],8)
        self.assertEqual(result['summary']['neighbor_measurements'],{'measured':8})
        self.assertEqual(result['neighborhoods'][0]['original'],row)
        self.assertEqual(result['summary']['acceptance_status'],'unverified')


if __name__=='__main__':unittest.main()
