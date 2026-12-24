import copy
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from drawing import assembly_coverage as coverage, bomtable
from assembly import drawing as assembly_drawing


def fixture():
    a=str(ROOT/'fixture_a.sldprt');b=str(ROOT/'fixture_b.sldprt');assembly=str(ROOT/'fixture.sldasm')
    components=[dict(instance=n,model=p,configuration='Default') for n,p in [('A',a),('B1',b),('B2',b)]]
    contract=dict(version=1,mode='parts_only',assembly=assembly,configuration='Default',components=components,
                  pending_items=['材料、公差、工艺标注待审'])
    observed=dict(assembly=assembly,configuration='Default',components=copy.deepcopy(components),
        views=[dict(name='front',model=assembly,configuration='Default',linked_bom='BOM1',visible_components=['A','B1','B2'])],
        tables=[dict(name='BOM1',type=1,rows=[dict(item='1',components=['A'],quantity=1,native_count=1),
                    dict(item='2',components=['B1','B2'],quantity=2,native_count=2)])],
        balloons=[dict(name='N1',view='front',item='1',components=['A'],dangling=False,is_bom=True,item_text_style=2),
                  dict(name='N2',view='front',item='2',components=['B1'],dangling=False,is_bom=True,item_text_style=2)])
    return contract,observed


class CoverageTests(unittest.TestCase):
    def test_three_instances_two_items_need_one_balloon_per_item_and_exact_quantity(self):
        c,o=fixture();r=coverage.evaluate(c,o)
        self.assertTrue(r['ok']);self.assertFalse(r['manufacturing_accepted'])
        self.assertEqual(r['pending_items'],c['pending_items'])

    def test_known_bad_native_facts_are_rejected(self):
        changes=[('BOM_QUANTITY_MISMATCH',lambda o:o['tables'][0]['rows'][1].update(quantity=1)),
          ('BOM_ITEM_WITHOUT_BALLOON',lambda o:o['balloons'].pop()),
          ('UNKNOWN_BALLOON_ITEM',lambda o:o['balloons'][1].update(item='9')),
          ('BALLOON_COMPONENT_ATTACHMENT_MISMATCH',lambda o:o['balloons'][1].update(components=['A'])),
          ('BALLOON_COMPONENT_NOT_VISIBLE',lambda o:o['views'][0].update(visible_components=['A'])),
          ('BALLOON_DANGLING_OR_NOT_NATIVE_BOM',lambda o:o['balloons'][1].update(dangling=True)),
          ('BALLOON_NOT_LINKED_ITEM_NUMBER',lambda o:o['balloons'][1].update(item_text_style=1)),
          ('BALLOON_VIEW_CONFIGURATION_OR_BOM_LINK_MISMATCH',lambda o:o['views'][0].update(linked_bom='OTHER')),
          ('BOM_INSTANCE_COVERAGE_MISMATCH',lambda o:o['tables'][0]['rows'][1].update(components=['B1'])),
          ('ASSEMBLY_COMPONENT_MODEL_OR_CONFIGURATION_MISMATCH',lambda o:o['components'][0].update(configuration='Other'))]
        changes.append(('ASSEMBLY_MODEL_OR_CONFIGURATION_MISMATCH',lambda o:o.update(configuration='Other')))
        for code,change in changes:
            c,o=fixture();change(o)
            with self.subTest(code=code):self.assertIn(code,coverage.evaluate(c,o)['issues'])

    def test_bom_cannot_merge_two_different_native_models(self):
        c,o=fixture();o['tables'][0]['rows'][0].update(components=['A','B1'],quantity=2,native_count=2)
        self.assertIn('BOM_COMPONENT_MODEL_GROUP_MISMATCH',coverage.evaluate(c,o)['issues'])

    def test_ambiguous_level_or_duplicate_instances_fail_contract(self):
        c,o=fixture();c['components'].append(c['components'][0])
        with self.assertRaises(ValueError):coverage.evaluate(c,o)
        c,o=fixture();c['mode']='top_level'
        with self.assertRaises(ValueError):coverage.evaluate(c,o)
        c,o=fixture();c['components'][0]['instance']='sub/A'
        with self.assertRaises(ValueError):coverage.evaluate(c,o)

    def test_drawing_root_mapping_preserves_nested_instance_identity(self):
        model=str(ROOT/'fixture.sldasm')
        source=dict(instance='sub-2/shaft-1',model=str(ROOT/'shaft.sldprt'),configuration='Default')
        visible=dict(source,instance='root-1/sub-2/shaft-1')
        def resolve(row, sources=None, view_model=model, source_config='Default', view_config='Default'):
            return coverage.drawing_instance_name(row,[source] if sources is None else sources,model,view_model,source_config,view_config)
        self.assertEqual(resolve(visible),'sub-2/shaft-1')
        empty=dict(visible,configuration='')
        self.assertEqual(resolve(empty),'sub-2/shaft-1')
        bad=dict(visible,model=str(ROOT/'another/shaft.sldprt'))
        self.assertEqual(resolve(bad),bad['instance'])
        self.assertEqual(resolve(visible,view_model=str(ROOT/'other.sldasm')),visible['instance'])
        self.assertEqual(resolve(empty,view_config='Other'),empty['instance'])
        self.assertEqual(resolve(dict(visible,configuration='Other')),visible['instance'])
        self.assertEqual(resolve(empty,sources=[source,dict(source,configuration='Other')]),empty['instance'])
        self.assertEqual(coverage.plain_table_text('<FONT size=3.5>数量'),'数量')

    def test_real_template_extension_and_standard_preference(self):
        base=ROOT/'output/reconstruction/test_tmp';base.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            p=Path(tmp);(p/'bom-fake.sldbomtatb').touch();self.assertIsNone(bomtable.find_bom_template([p]))
            (p/'bom-all.sldbomtbt').touch();(p/'bom-standard.sldbomtbt').touch()
            self.assertEqual(Path(bomtable.find_bom_template([p])).name,'bom-standard.sldbomtbt')

    def test_native_bom_uses_drawing_view_configuration_not_model_extension(self):
        calls=[]
        table=SimpleNamespace(RowCount=3,ColumnCount=2,GetColumnTitle=lambda i:['项目号','数量'][i],
                              BomFeature=SimpleNamespace(GetFeature=lambda:SimpleNamespace(Name='BOM1')))
        view=SimpleNamespace(Type=4,GetReferencedModelName=lambda:'fixture.sldasm',ReferencedConfiguration='CaseCfg',
                             GetName2=lambda:'front',InsertBomTable4=lambda *a:calls.append(a) or table)
        session=SimpleNamespace(views=lambda:[view])
        with patch.object(bomtable,'cast',side_effect=lambda o,_:o),patch.object(bomtable,'find_bom_template',return_value='standard.sldbomtbt'):
            result=bomtable.insert_bom(session)
        self.assertEqual(result['mode'],'native');self.assertEqual(calls[0][5],'CaseCfg')
        self.assertEqual(calls[0][4],1);self.assertEqual(len(calls[0]),10)

    def test_unknown_bom_mutation_error_does_not_issue_text_writes(self):
        def error(*args):raise RuntimeError('native call failed')
        view=SimpleNamespace(Type=4,GetReferencedModelName=lambda:'fixture.sldasm',ReferencedConfiguration='Default',InsertBomTable4=error)
        with patch.object(bomtable,'cast',side_effect=lambda o,_:o),patch.object(bomtable,'find_bom_template',return_value='standard.sldbomtbt'),patch.object(bomtable,'_text_bom') as fallback:
            with self.assertRaisesRegex(RuntimeError,'native call failed'):bomtable.insert_bom(SimpleNamespace(views=lambda:[view]))
            fallback.assert_not_called()

    def test_production_drawing_gate_blocks_export_on_bad_quantity(self):
        contract,observed=fixture();observed['tables'][0]['rows'][0]['quantity']=99
        session=Mock();session.solid_views.return_value=[];session.scale.return_value=(1,1)
        with patch.object(assembly_drawing,'DrawingSession',return_value=session), \
                patch.object(assembly_drawing,'template_for',return_value=('template',0,0,0)), \
                patch.object(assembly_drawing,'build_fields',return_value={}), \
                patch.object(assembly_drawing,'fill_title_block',return_value={}), \
                patch.object(assembly_drawing,'insert_bom',return_value={'mode':'native'}), \
                patch.object(assembly_drawing,'cast',side_effect=lambda o,_:o), \
                patch.object(coverage,'observe',return_value=observed):
            result=assembly_drawing.make_drawing(contract['assembly'],{},out_dir=ROOT/'output/reconstruction/test_tmp',
                base_session=object(),coverage_contract=contract)
        self.assertFalse(result['ok']);self.assertIn('BOM_QUANTITY_MISMATCH',result['coverage']['issues'])
        session.save.assert_not_called();session.export_pdf.assert_not_called();session.close.assert_called_once()

    def test_production_drawing_gate_returns_declared_coverage_after_good_facts(self):
        contract,observed=fixture();session=Mock();session.solid_views.return_value=[];session.scale.return_value=(1,1)
        session.save.return_value=(True,'fixture.slddrw');session.export_pdf.return_value=(True,'fixture.pdf')
        with patch.object(assembly_drawing,'DrawingSession',return_value=session), \
                patch.object(assembly_drawing,'template_for',return_value=('template',0,0,0)), \
                patch.object(assembly_drawing,'build_fields',return_value={}), \
                patch.object(assembly_drawing,'fill_title_block',return_value={}), \
                patch.object(assembly_drawing,'insert_bom',return_value={'mode':'native'}), \
                patch.object(assembly_drawing,'cast',side_effect=lambda o,_:o), \
                patch.object(coverage,'observe',return_value=observed):
            result=assembly_drawing.make_drawing(contract['assembly'],{},out_dir=ROOT/'output/reconstruction/test_tmp',
                base_session=object(),coverage_contract=contract)
        self.assertTrue(result['ok']);self.assertTrue(result['coverage']['ok']);self.assertFalse(result['manufacturing_accepted'])
        session.save.assert_called_once();session.export_pdf.assert_called_once()


if __name__=='__main__':unittest.main()
