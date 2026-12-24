from pathlib import Path
import copy,sys,unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from drawing import associative_plan as p

class PlanTests(unittest.TestCase):
    def test_actual_localized_back_name_is_required(self):
        self.assertEqual(p.back_view_name(['*Front','*Back']),'*Back')
        self.assertEqual(p.back_view_name(['*前视','*后视']),'*后视')
        for names in [[],['*Front'],['*Back','*后视']]:
            with self.assertRaises(ValueError):p.back_view_name(names)
    def test_optional_back_dimensions_require_an_explicit_back_view(self):
        plan=self.fixture();plan['dimensions'][0]['view']='back'
        with self.assertRaises(ValueError):p.validate(plan)
        plan['extra_views']=[dict(role='back',orientation='*Back',position_m=[.30,.08])]
        self.assertIsNotNone(p.validate(plan))
        plan['extra_views'][0]['orientation']='*Front'
        with self.assertRaises(ValueError):p.validate(plan)
    def fixture(self):
        return dict(version=1,unit='mm',paper='A3',view_positions_m=dict(front=[.1,.2],top=[.1,.1],side=[.25,.2]),dimensions=[dict(label='width',source='independent drawing dimension',view='front',method='AddHorizontalDimension2',value_mm=60,position_m=[.1,.15],entities=[dict(vertex=[0,0,0]),dict(vertex=[60,0,0])])])
    def test_explicit_plan_and_invalid_api_coordinates_or_duplicates(self):
        self.assertIsNotNone(p.validate(self.fixture()))
        for mutate in [lambda d:d['dimensions'][0].update(method='SaveAs4'),lambda d:d['dimensions'][0].update(value_mm=float('nan')),lambda d:d['dimensions'][0].update(position_m=[1,1]),lambda d:d['dimensions'].append(copy.deepcopy(d['dimensions'][0]))]:
            d=self.fixture();mutate(d)
            with self.assertRaises(ValueError):p.validate(d)
    def test_bad_saved_value_dangling_or_missing_dimension_rejected(self):
        plan=self.fixture();model=str(ROOT/'fixture.sldprt');created=[dict(label='width',name='D1@front')]
        obs=dict(views=[dict(model=model)]*3,dimensions=[dict(name='D1@front',view='front',value_mm=60,dangling=False,attached_entities=2)])
        self.assertTrue(p.evaluate(plan,created,obs,model)['ok'])
        for change in [dict(value_mm=61),dict(value_mm=float('nan')),dict(view='side'),dict(dangling=True),dict(attached_entities=1)]:
            wrong=copy.deepcopy(obs);wrong['dimensions'][0].update(change);self.assertFalse(p.evaluate(plan,created,wrong,model)['ok'])
        obs['dimensions']=[];self.assertFalse(p.evaluate(plan,created,obs,model)['ok'])

if __name__=='__main__':unittest.main()
