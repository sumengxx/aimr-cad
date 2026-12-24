import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import api_functions as api,schema,thread_checks,builder
from core.retry import _fix_or_stop
from core.errors import BuildFailed


class ThreadChecks(unittest.TestCase):
    def test_normalized_thread_metadata_survives_repeated_validation(self):
        instruction=dict(version='2.0',unit='mm',name='M6 normalization',features=[
            dict(id='BODY',op='extrude',profile=dict(type='rect',x=0,y=0,w=20,h=20),depth=10),
            dict(id='TAP',op='hole',type='threaded',spec='M6',on='BODY.top',positions=[[10,10]],
                 depth=5,thread_depth=3,through=False,thread_callout='M6-6H')])
        first=schema.validate_instruction(instruction);second=schema.validate_instruction(first)
        self.assertEqual(first['features'],second['features'])
        self.assertEqual(second['features'][1]['nominal_diameter'],6)
        self.assertEqual(second['features'][1]['pitch'],1)
        self.assertEqual(second['features'][1]['thread_callout'],'M6-6H')

    def test_explicit_thread_metadata_is_validated(self):
        instruction=dict(version='2.0',unit='mm',name='explicit thread metadata',features=[
            dict(id='BODY',op='extrude',profile=dict(type='rect',x=0,y=0,w=20,h=20),depth=10),
            dict(id='TAP',op='hole',type='threaded',diameter=5,nominal_diameter=6,pitch=1,
                 on='BODY.top',positions=[[10,10]],depth=5,through=False)])
        self.assertEqual(schema.validate_instruction(instruction)['features'][1]['pitch'],1)
        for field in ('nominal_diameter','pitch'):
            for value in (True,float('nan'),0,-1):
                bad=copy.deepcopy(instruction);bad['features'][1][field]=value
                with self.subTest(field=field,value=value),self.assertRaises(schema.SchemaError):
                    schema.validate_instruction(bad)

    def test_fixer_cannot_remove_edge_scope_or_change_explicit_thread_depth(self):
        instruction={'version':'2.0','features':[
            {'id':'F','op':'fillet','radius':2,'target':'BASE.top_edges','edge_kind':'line','expected_edges':4},
            {'id':'H','op':'hole','thread_depth':13}]}
        for key,value in [('expected_edges',3),('edge_kind','all'),('target','OTHER.top_edges')]:
            changed=copy.deepcopy(instruction);changed['features'][0][key]=value
            with self.assertRaises(BuildFailed):_fix_or_stop(lambda *_:changed,instruction,{'stage':'geometry'},[])
        changed=copy.deepcopy(instruction);changed['features'][1]['thread_depth']=16
        with self.assertRaises(BuildFailed):_fix_or_stop(lambda *_:changed,instruction,{'stage':'geometry'},[])
    def test_three_dimensional_entry_axis_and_drill_radius_are_all_required(self):
        def edge(center,axis,radius):
            return SimpleNamespace(GetCurve=lambda:SimpleNamespace(IsCircle=lambda:True,
                CircleParams=[v/1000 for v in center]+axis+[radius/1000]))
        top=edge([28,0,37.5],[0,0,1],8.75)
        wrong_axis=edge([28,0,-37.5],[1,0,0],8.75)
        outer=edge([28,0,-37.5],[0,0,1],14)
        bottom=edge([28,0,-37.5],[0,0,-1],8.75)
        with patch.object(api,'cast',side_effect=lambda value,_:value),patch.object(api,'_body_edges',return_value=[top,wrong_axis,outer,bottom]):
            self.assertIs(api.find_circular_edge_at(None,[28,0,-37.5],axis=[0,0,1],radius_mm=8.75),bottom)

    def test_annotation_depth_is_independent_from_drill_depth_and_cannot_exceed_it(self):
        instr={'version':'2.0','unit':'mm','name':'thread depth','features':[
            {'id':'F1','op':'extrude','profile':{'type':'rect','x':0,'y':0,'w':30,'h':30},'depth':25},
            {'id':'H1','op':'hole','type':'threaded','spec':'M20','on':'F1.top',
             'positions':[[15,15]],'depth':16,'thread_depth':13,'through':False}]}
        hole=schema.validate_instruction(instr)['features'][1]
        self.assertEqual((hole['depth'],hole['thread_depth'],hole['diameter']),(16,13,17.5))
        instr['features'][1]['thread_depth']=17
        with self.assertRaises(schema.SchemaError):schema.validate_instruction(instr)

    def test_annotation_on_opposite_entry_or_wrong_depth_never_matches(self):
        expected={'spec':'M20','diameter_mm':20,'depth_mm':13,'apply_thread':0,
                  'center_mm':[28,0,-37.5],'axis':[0,0,1],'edge_radius_mm':8.75}
        check={'threads':[expected],'tolerance_mm':.01}
        observation={'complete':True,'threads':[expected],'scope':'cosmetic only'}
        self.assertEqual(thread_checks.evaluate(check,observation)['status'],'passed')
        for key,value in [('depth_mm',16),('center_mm',[28,0,37.5]),('edge_radius_mm',14),('apply_thread',1)]:
            wrong=copy.deepcopy(observation);wrong['threads'][0][key]=value
            self.assertEqual(thread_checks.evaluate(check,wrong)['status'],'failed')
        self.assertEqual(thread_checks.evaluate(check,{'complete':False})['status'],'unverified')
        self.assertEqual(thread_checks.evaluate({**check,'threads':[expected,expected]},observation)['status'],'failed')

    def test_path_finishing_covers_native_arcs_and_excludes_interior_chords(self):
        profile={'type':'path','start':[10,0],'segments':[
            {'type':'arc','center':[0,0],'to':[-10,0],'clockwise':False},
            {'type':'line','to':[10,0]}]}
        items=[('arc','circle',(0,0,5,10)),('wrong_hole','circle',(0,0,5,5)),
               ('diameter','line',([-10,0,5],[10,0,5])),('interior','line',([0,10,5],[0,0,5]))]
        self.assertEqual(builder._edges_on_profile_at_z(items,profile),['arc','diameter'])


if __name__=='__main__':unittest.main()
