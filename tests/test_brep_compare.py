import copy
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import brep_compare as b


class WholeSolidTests(unittest.TestCase):
    def evidence(self):
        zero={'error':0,'bodies':0,'volumes_m3':[]}
        return {'native_faults':0,'import_faults':0,
                'identical_control':dict(zero),'native_minus_import':dict(zero),'import_minus_native':dict(zero),
                'shifted_control':{'error':0,'bodies':1,'volumes_m3':[1e-9]},'measured_shift_m':[.001,0,0]}

    def test_both_differences_and_verified_negative_control_are_required(self):
        good=self.evidence();self.assertTrue(b.valid_certificate(good))
        for key in ('identical_control','native_minus_import','import_minus_native'):
            changed=copy.deepcopy(good);changed[key]['error']=6
            self.assertFalse(b.valid_certificate(changed))
            changed=copy.deepcopy(good);changed[key].update(bodies=1,volumes_m3=[1e-25])
            self.assertFalse(b.valid_certificate(changed))
        for shift in ([0,0,0],[.001,0,float('nan')]):
            changed=copy.deepcopy(good);changed['measured_shift_m']=shift
            self.assertFalse(b.valid_certificate(changed))
        changed=copy.deepcopy(good);changed['shifted_control'].update(bodies=0,volumes_m3=[])
        self.assertFalse(b.valid_certificate(changed))
        self.assertFalse(b.valid_certificate({}))

    def test_numeric_failure_is_retained_and_only_volume_can_use_certificate(self):
        numeric={'ok':False,'status':'failed','errors':['volume changed'],'volume_relative_tolerance':1e-6}
        cert={'ok':True,'status':'passed','method':'bidirectional_whole_solid_boolean','evidence':self.evidence()}
        result=b.resolve_step_check(numeric,cert)
        self.assertTrue(result['ok']);self.assertIs(result['numeric_volume_check'],numeric)
        self.assertFalse(result['numeric_volume_check']['ok'])
        for error in ('body count changed','envelope changed','analytical cylinder missing or changed'):
            changed={**numeric,'errors':['volume changed',error]}
            self.assertFalse(b.resolve_step_check(changed,cert)['ok'])
        self.assertFalse(b.resolve_step_check(numeric,{'ok':True,'evidence':{}})['ok'])
        self.assertFalse(b.resolve_step_check({**numeric,'status':'unverified'},cert)['ok'])


if __name__=='__main__':unittest.main()
