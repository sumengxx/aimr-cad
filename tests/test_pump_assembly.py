import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from parts.pump_assembly import load_catalog, instruction, expected_geometry, review_geometry


class PumpDrawingTests(unittest.TestCase):
    def setUp(self):
        self.parts = {p['id']:p for p in load_catalog()['parts']}

    def observation(self, number):
        part=self.parts[number];e=expected_geometry(part)
        return dict(bodies=1, dims_mm=e['dims_mm'], volume_mm3=e['volume_mm3'],
                    surfaces=dict(complete=True, conical=e['conical'], spherical=e['spherical'],
                                  cylinders=[dict(radius_mm=r,axis=[0,0,1],origin_mm=[0,0,0]) for r in e['radii_mm']]))

    def test_old_wrong_washer_13_does_not_pass_drawing(self):
        actual=self.observation(13);actual['dims_mm']=[26,26,2]
        self.assertIn('DRAWING_ENVELOPE',review_geometry(self.parts[13],actual)['errors'])

    def test_wrong_inner_hole_is_rejected_with_same_outer_size(self):
        actual=self.observation(13);actual['volume_mm3']*=1.1
        actual['surfaces']['cylinders'][1]['radius_mm']=7.5
        result=review_geometry(self.parts[13],actual)
        self.assertIn('ANALYTIC_VOLUME',result['errors']);self.assertIn('DRAWING_CYLINDER',result['errors'])

    def test_missing_chamfers_are_rejected(self):
        actual=self.observation(7);actual['surfaces']['conical']=0
        self.assertIn('SURFACE_CONICAL',review_geometry(self.parts[7],actual)['errors'])

    def test_box_with_sphere_envelope_is_rejected(self):
        actual=self.observation(15);actual['volume_mm3']=343;actual['surfaces']['spherical']=0
        result=review_geometry(self.parts[15],actual)
        self.assertIn('ANALYTIC_VOLUME',result['errors']);self.assertIn('SURFACE_SPHERICAL',result['errors'])

    def test_disconnected_solids_are_rejected(self):
        actual=self.observation(16);actual['bodies']=2
        self.assertIn('BODY_COUNT',review_geometry(self.parts[16],actual)['errors'])

    def test_incomplete_parts_cannot_be_silently_built(self):
        with self.assertRaisesRegex(ValueError,'PART_NOT_READY'):instruction(self.parts[3])

    def test_all_five_instructions_pass_existing_schema(self):
        from core.schema import validate_instruction
        for number in (5,7,13,15,16):validate_instruction(instruction(self.parts[number]))

    def test_source_change_is_rejected_before_cad(self):
        import json
        temporary_root=Path(__file__).resolve().parents[1]/'output/test_pump_assembly_tmp'
        temporary_root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temporary_root) as directory:
            root=Path(directory);(root/'drawing.pdf').write_bytes(b'changed source')
            data=copy.deepcopy(load_catalog());data['sources']=[dict(path='drawing.pdf',sha256='0'*64)]
            path=root/'catalog.json';path.write_text(json.dumps(data),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'DRAWING_SOURCE_CHANGED'):load_catalog(path,root)


if __name__ == '__main__':unittest.main()
