import copy
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from core import api_functions as api, drawing_requirements as dr


class VolumeAccuracyTests(unittest.TestCase):
    def setUp(self):
        self.spec=dr.load_path('requirements/reconstruction/washer13.json')
        self.spec['volume_accuracy']='maximum'

    def test_explicit_mode_uses_maximum_and_cannot_fall_back(self):
        expected=next(c['value_mm3'] for c in self.spec['checks'] if c['metric']=='volume')
        legacy=Mock(return_value=expected+100)
        with patch.object(dr,'load_catalog',return_value=self.spec):
            row=dr.evaluate('test',volume_observer=legacy,maximum_volume_observer=lambda:expected)
            self.assertTrue(all(c['status']=='passed' for c in row['checks'] if c['expected']['metric']=='volume'))
            missing=dr.evaluate('test',volume_observer=legacy)
            self.assertTrue(all(c['status']=='unverified' for c in missing['checks'] if c['expected']['metric']=='volume'))
        legacy.assert_not_called()
        old=copy.deepcopy(self.spec);old.pop('volume_accuracy')
        maximum=Mock(return_value=expected)
        with patch.object(dr,'load_catalog',return_value=old):
            row=dr.evaluate('test',volume_observer=legacy,maximum_volume_observer=maximum)
            self.assertTrue(all(c['status']=='failed' for c in row['checks'] if c['expected']['metric']=='volume'))
        maximum.assert_not_called()

    def test_maximum_api_requires_successful_finite_measurement(self):
        ext=Mock();model=SimpleNamespace(Extension=ext)
        with patch.object(api,'cast',side_effect=lambda value,_:value):
            ext.GetMassProperties2.return_value=([0,0,0,1.25e-4],0)
            self.assertEqual(api.volume_m3(model,accuracy=2),1.25e-4)
            ext.GetMassProperties2.assert_called_once_with(2,0,False)
            for raw in (([0,0,0,1.25e-4],1),([0,0,0,math.nan],0),([0,0,0,0],0),[0,0,0,1.25e-4]):
                ext.GetMassProperties2.return_value=raw
                self.assertIsNone(api.volume_m3(model,accuracy=2))
            ext.GetMassProperties2.side_effect=RuntimeError('native read failed')
            self.assertIsNone(api.volume_m3(model,accuracy=2))
            ext.CreateMassProperty.assert_not_called()
        for bad in (True,0,1,3,'2'):
            with self.assertRaises(ValueError):api.volume_m3(model,accuracy=bad)

    def test_unknown_requirement_mode_is_rejected(self):
        for mode in ('default','best',2,None):
            spec=copy.deepcopy(self.spec);spec['volume_accuracy']=mode
            with self.assertRaises(ValueError):dr.validate_spec(spec,spec['id'])


if __name__=='__main__':unittest.main()
