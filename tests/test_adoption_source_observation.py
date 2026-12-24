import copy
from pathlib import Path
import sys
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'tools')]
from adopt_checkpoint_live import qualified_source_observation


class SourceObservationTests(unittest.TestCase):
    def fixture(self, legacy=False):
        model=Path(__file__).resolve().parents[1]/'output'/'fixture.sldprt'
        health=dict(path=str(model),healthy=True,features=[dict(id=73,type='ProfileFeature'),dict(id=80,type='ProfileFeature')])
        sketches=[dict(id=73,status=3),dict(id=80,status=3)]
        state=(dict(qualified=True,saved_sha256='native',reopened_health=health,reopened_sketches=sketches) if legacy
               else dict(qualified=True,health=health,sketches=sketches,input_bindings={str(model):'native'}))
        return model,state

    def test_complete_legacy_and_complete_inspection_formats_are_supported(self):
        for legacy in [False,True]:
            model,state=self.fixture(legacy)
            self.assertEqual(len(qualified_source_observation(state,model,'native')[1]),2)

    def test_partial_or_duplicate_sketch_inventory_is_refused(self):
        for mode in ['partial','duplicate','underdefined']:
            model,state=self.fixture();rows=state['sketches']
            if mode=='partial':rows.pop()
            elif mode=='duplicate':rows[1]=copy.deepcopy(rows[0])
            else:rows[1]['status']=2
            with self.assertRaises(ValueError):qualified_source_observation(state,model,'native')

    def test_wrong_native_hash_path_or_unhealthy_source_is_refused(self):
        for mode in ['sha','path','health']:
            model,state=self.fixture()
            if mode=='sha':state['input_bindings'][str(model)]='changed'
            elif mode=='path':state['health']['path']=str(model.with_name('other.sldprt'))
            else:state['health']['healthy']=False
            with self.assertRaises(ValueError):qualified_source_observation(state,model,'native')


if __name__=='__main__':unittest.main()
