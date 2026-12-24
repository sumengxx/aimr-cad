import json
from pathlib import Path
import tempfile
import unittest
from core.execution_journal import ExecutionJournal


class Clock:
    def __init__(self):
        self.seconds = 0
        self.tick = 1000

    def __call__(self):
        return '2026-10-30T00:%02d:%02d+00:00' % divmod(self.seconds, 60), self.tick

    def advance(self, seconds):
        self.seconds += seconds
        self.tick += seconds


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'journal.json'
        self.input = Path(self.temp.name)/'input.txt'
        self.result = Path(self.temp.name)/'result.txt'
        self.input.write_text('source')
        self.result.write_text('observed unchanged')
        self.clock = Clock()
        self.j = ExecutionJournal(self.path, self.clock)
        self.j.create('test execution', phase='plan')

    def trial(self, hypothesis='h1', priority='cosmetic'):
        return self.j.begin_trial('display', hypothesis, 'visible result changes', self.input, priority)

    def close(self, trial, resolved=False):
        self.j.end_trial(trial['id'], self.result, 'result inspected', resolved)

    def test_persistent_exclusive_phases(self):
        self.clock.advance(5)
        ExecutionJournal(self.path, self.clock).transition('develop')
        self.clock.advance(7)
        self.j.transition('verify', 'project')
        self.clock.advance(3)
        self.j.finish()
        summary = self.j.summary()
        self.assertEqual(summary['measured_total_s'], 15)
        self.assertEqual(summary['by_phase_s'], {'assistant/plan': 5, 'assistant/develop': 7, 'project/verify': 3})
        self.assertTrue(summary['complete_timing'])

    def test_clock_discontinuity_is_unmeasured(self):
        self.clock.advance(5)
        self.clock.tick += 500
        self.j.transition('verify')
        summary = self.j.summary()
        self.assertEqual(summary['unmeasured_intervals'], 1)
        self.assertFalse(summary['complete_timing'])

    def test_summary_does_not_rewrite_or_double_count(self):
        self.clock.advance(5)
        before = self.path.read_bytes()
        self.assertEqual(self.j.summary()['measured_total_s'], 5)
        self.assertEqual(self.j.summary()['measured_total_s'], 5)
        self.assertEqual(self.path.read_bytes(), before)

    def test_unchanged_retry_refused(self):
        self.close(self.trial())
        with self.assertRaisesRegex(ValueError, 'UNCHANGED_TRIAL_REFUSED'):
            self.trial()

    def test_cosmetic_limit_is_park(self):
        self.close(self.trial('h1'))
        self.close(self.trial('h2'))
        with self.assertRaisesRegex(ValueError, 'PARK_COSMETIC_ISSUE'):
            self.trial('h3')

    def test_required_limit_escalates(self):
        self.close(self.trial('h1', 'required'))
        self.close(self.trial('h2', 'required'))
        with self.assertRaisesRegex(ValueError, 'ESCALATE_WITH_EVIDENCE'):
            self.trial('h3', 'required')

    def test_open_or_resolved_trial_cannot_repeat(self):
        trial = self.trial()
        with self.assertRaisesRegex(ValueError, 'OUTCOME_REQUIRED'):
            self.trial('h2')
        self.close(trial, True)
        with self.assertRaisesRegex(ValueError, 'ISSUE_ALREADY_RESOLVED'):
            self.trial('h2')

    def test_completed_journal_is_immutable(self):
        self.j.finish()
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.j.transition('develop')
        with self.assertRaises(ValueError):
            self.trial()
        self.assertEqual(self.path.read_bytes(), before)

    def test_missing_evidence_does_not_add_trial(self):
        with self.assertRaises(FileNotFoundError):
            self.j.begin_trial('x', 'h', 'expected', self.input.with_name('missing'))
        self.assertEqual(json.loads(self.path.read_text())['trials'], [])


if __name__ == '__main__':
    unittest.main()
