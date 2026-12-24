import copy,json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import parameters as p

class ParametersTests(unittest.TestCase):
    def template(self,name='mounting_plate_v1'):
        return json.loads((ROOT/'requirements/parameters'/(name+'.json')).read_text(encoding='utf-8'))
    def test_width_and_thickness_propagate_with_parent_provenance(self):
        t=self.template();base=p.resolve(t);wide=p.resolve(t,{'width':100,'thickness':10},base)
        self.assertEqual(wide['values']['spacing_x'],76)
        self.assertEqual(wide['instruction']['features'][1]['positions'][1],[88,12])
        self.assertEqual(wide['affected_features'],['BASE','HOLES'])
        self.assertEqual(wide['parent_trace_sha256'],p.digest(base))
        self.assertEqual(base['values']['width'],80)
    def test_pending_dimensions_cannot_be_assigned_or_used(self):
        t=self.template('pump_body_ports_v1')
        with self.assertRaisesRegex(ValueError,'locked'):p.resolve(t,{'g14_effective_depth':8})
        value=p.resolve(t,{'drill_depth':18,'thread_depth':16})
        self.assertIsNone(value['values']['g14_effective_depth'])
        self.assertNotIn('requirements_id',value['instruction'])
        self.assertEqual(value['source_requirements_id'],'pump_body_drawing2')
        self.assertTrue(value['instruction']['review_reasons'])
    def test_invalid_bounds_names_and_cross_constraints(self):
        for overrides in ({'width':float('nan')},{'width':True},{'width':150},{'unknown':4}):
            with self.assertRaises(ValueError):p.resolve(self.template(),overrides)
        with self.assertRaisesRegex(ValueError,'Constraint'):p.resolve(self.template('pump_body_ports_v1'),{'drill_depth':18,'thread_depth':19})
    def test_expression_cannot_run_code_and_cycles_fail(self):
        for expr in ('__import__("os").getcwd()','x[0]','2**100','1/0'):
            with self.assertRaises(ValueError):p.evaluate(expr,{'x':3})
        t=self.template();t['derived']={'a':'b+1','b':'a+1'}
        with self.assertRaisesRegex(ValueError,'Cyclic'):p.resolve(t)
    def test_source_is_mandatory_and_noop_change_affects_nothing(self):
        t=self.template();base=p.resolve(t);same=p.resolve(t,{},base)
        self.assertEqual(same['affected_features'],[])
        del t['parameters']['width']['source']
        with self.assertRaisesRegex(ValueError,'source'):p.resolve(t)
    def test_parent_cannot_cross_template_or_revision(self):
        t=self.template();parent=p.resolve(t);t['scope']='new revision'
        with self.assertRaisesRegex(ValueError,'different template'):p.resolve(t,{},parent)
    def test_native_seed_rejects_geometry_changes_outside_depth_whitelist(self):
        from core.parameter_native import validate_source
        from parts.pump_body import diagnostic_instruction
        t=self.template('pump_body_ports_v1');trace=p.resolve(t,{'drill_depth':18,'thread_depth':16})
        source=diagnostic_instruction();self.assertTrue(validate_source(trace,source))
        from core.schema import validate_instruction
        normalized=validate_instruction(source);m6=next(f for f in normalized['features'] if f['id']=='P_M6')
        m6['nominal_diameter']=None;m6['pitch']=None
        self.assertTrue(validate_source(trace,normalized))
        source['features'][0]['depth']=9
        with self.assertRaisesRegex(ValueError,'beyond'):validate_source(trace,source)
if __name__=='__main__':unittest.main()
