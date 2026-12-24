"""Six bounded orthogonal datums, not generic rotated-face recognition."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from assembly import compliance,geom


class AssemblyDatumTests(unittest.TestCase):
    def setUp(self):
        self.faces=[([0,0,0,0,.04,.012],'left'),([.06,0,0,.06,.04,.012],'right'),
            ([0,0,0,.06,0,.012],'front'),([0,.04,0,.06,.04,.012],'back'),
            ([0,0,0,.06,.04,0],'bottom'),([0,0,.012,.06,.04,.012],'top'),
            ([.024,.014,.007,.036,.026,.007],'floor')]

    def test_all_six_extreme_planes_are_distinct_and_floor_is_not_top(self):
        for kind in geom.PLANAR_FACE_DIRECTIONS:
            with self.subTest(kind=kind):self.assertEqual(geom.find_planar_face(self.faces,kind),kind)

    def test_largest_coplanar_face_wins_without_changing_extreme_datum(self):
        faces=[([0,0,.012,.001,.001,.012],'small_top'),*self.faces]
        self.assertEqual(geom.find_planar_face(faces,'top'),'top')

    def test_absent_or_unknown_datum_does_not_fall_back_to_bottom(self):
        self.assertIsNone(geom.find_planar_face([self.faces[-1]],'left'))
        with self.assertRaises(ValueError):geom.find_planar_face(self.faces,'angled')

    def test_schema_declares_exactly_the_selector_faces(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tests') as directory:
            part=Path(directory)/'fixture.sldprt';part.write_bytes(b'fixture only')
            for kind in geom.PLANAR_FACE_DIRECTIONS:
                instruction=dict(version='1.0',unit='mm',name='fixture',components=[dict(part=str(part)),dict(part=str(part))],
                    mates=[dict(type='coincident',a=dict(component=0,face=kind),b=dict(component=1,face=kind))])
                self.assertEqual(compliance.validate_assembly_instruction(instruction)['mates'][0]['a']['face'],kind)


if __name__=='__main__':unittest.main()
