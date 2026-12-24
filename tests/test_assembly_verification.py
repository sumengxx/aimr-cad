import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from assembly.verification import evaluate_alignment
class AlignmentTests(unittest.TestCase):
    def test_same_origins_axes_pass(self):self.assertTrue(evaluate_alignment([0,0,0],[0,0,0],[0,0,.001],[0,0,.001])['ok'])
    def test_radial_and_axial_translation_are_detected(self):
        for origin in ([.00001,0,0],[0,0,.003]):self.assertFalse(evaluate_alignment([0,0,0],origin,[0,0,.001],[origin[0],0,origin[2]+.001])['ok'])
    def test_reversed_and_tilted_axis_are_detected(self):
        for tip in ([0,0,-.001],[.00001,0,.001]):self.assertFalse(evaluate_alignment([0,0,0],[0,0,0],[0,0,.001],tip)['ok'])
    def test_unknown_axis_never_passes(self):
        with self.assertRaises(ValueError):evaluate_alignment([0,0,0],[0,0,0],[0,0,.001],[0,0,0])
if __name__=='__main__':unittest.main(verbosity=2)
