import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import schema,compiler


def instruction():
    return dict(version='2.0',unit='mm',name='Inclined drill',features=[
        dict(id='BODY',op='extrude',plane='front',profile=dict(type='rect',x=-10,y=-10,w=20,h=20),depth=20),
        dict(id='DRILL',op='cut',plane='front',tilt_angle=30,tilt_axis='x',reverse=True,through=True,
             profile=dict(type='circle',cx=0,cy=-2,r=1.5),verification_checks=['AXIAL_SECTIONS'])])


class TiltedCutTests(unittest.TestCase):
    def test_tilted_drill_is_subtractive_and_requires_its_independent_sections(self):
        norm=schema.validate_instruction(instruction());again=schema.validate_instruction(norm)
        self.assertEqual(norm['features'],again['features'])
        plan=compiler.compile_plan(norm)
        self.assertEqual(plan['layers']['DRILL'],2)
        self.assertEqual(plan['expected_dims_mm'],[20,20,20])
        self.assertEqual(plan['expected_tilted_cut_checks'],{'DRILL':['AXIAL_SECTIONS']})

    def test_unsupported_datum_or_missing_proof_never_reaches_native(self):
        for fields in [dict(verification_checks=[]),dict(verification_checks=['X','X']),dict(plane='right'),
                       dict(start_offset=1),dict(on='BODY.top'),dict(from_plane=True),dict(tilt_angle=90),
                       dict(tilt_axis='z'),dict(draft_angle=1),dict(profile=dict(type='rect',w=3,h=3))]:
            data=instruction();data['features'][1].update(fields)
            with self.assertRaises(schema.SchemaError):schema.validate_instruction(data)


if __name__=='__main__':unittest.main()
