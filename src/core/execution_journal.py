"""Persistent, exclusive phase timing and evidence-bound trial budgets; no CAD."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from .workflow_runner import atomic, lock

PHASES = ('read_drawing', 'plan', 'develop', 'native', 'verify', 'repair', 'package', 'wait')


def clock():
    return datetime.now(timezone.utc).isoformat(), time.monotonic()


def evidence(path):
    path = Path(path).resolve()
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())


class ExecutionJournal:
    def __init__(self, path, now=clock):
        self.path = Path(path)
        self.now = now

    def _read(self):
        state = json.loads(self.path.read_text(encoding='utf-8'))
        if state['schema_version'] != 1:
            raise ValueError('UNSUPPORTED_JOURNAL_SCHEMA')
        return state

    def _locked(self):
        return lock(self.path.with_suffix('.lock'))

    def create(self, objective, phase='plan', workstream='assistant', unmeasured_prefix=None):
        if phase not in PHASES or not objective.strip():
            raise ValueError('OBJECTIVE_AND_VALID_PHASE_REQUIRED')
        with self._locked():
            if self.path.exists():
                raise FileExistsError(self.path)
            utc, tick = self.now()
            atomic(self.path, dict(schema_version=1, objective=objective, status='active',
                started_at_utc=utc, last_started_at_utc=utc, last_tick_s=tick,
                active_phase=phase, workstream=workstream, intervals=[], trials=[],
                unmeasured_prefix=unmeasured_prefix))

    def _interval(self, state):
        utc, tick = self.now()
        wall = (datetime.fromisoformat(utc)-datetime.fromisoformat(state['last_started_at_utc'])).total_seconds()
        elapsed = tick-state['last_tick_s']
        measured = elapsed >= 0 and abs(wall-elapsed) <= 2
        return dict(phase=state['active_phase'], workstream=state['workstream'],
                    started_at_utc=state['last_started_at_utc'], finished_at_utc=utc,
                    elapsed_s=elapsed if measured else None,
                    timing_status='measured' if measured else 'clock_discontinuity'), utc, tick

    def transition(self, phase, workstream=None):
        if phase not in PHASES:
            raise ValueError('VALID_PHASE_REQUIRED')
        with self._locked():
            state = self._read()
            if state['status'] != 'active':
                raise ValueError('JOURNAL_NOT_ACTIVE')
            interval, utc, tick = self._interval(state)
            state['intervals'].append(interval)
            state.update(active_phase=phase, workstream=workstream or state['workstream'],
                         last_started_at_utc=utc, last_tick_s=tick)
            atomic(self.path, state)

    def begin_trial(self, issue, hypothesis, expected, input_path, priority='required'):
        if not all(s.strip() for s in (issue, hypothesis, expected)) or priority not in ('required', 'cosmetic'):
            raise ValueError('EXPLICIT_TRIAL_CONTRACT_REQUIRED')
        bound = evidence(input_path)
        with self._locked():
            state = self._read()
            if state['status'] != 'active':
                raise ValueError('JOURNAL_NOT_ACTIVE')
            previous = [t for t in state['trials'] if t['issue'] == issue]
            if previous and previous[-1]['outcome'] is None:
                raise ValueError('PREVIOUS_TRIAL_OUTCOME_REQUIRED')
            if previous and previous[-1]['outcome']['resolved']:
                raise ValueError('ISSUE_ALREADY_RESOLVED')
            if previous and previous[-1]['priority'] != priority:
                raise ValueError('ISSUE_PRIORITY_CHANGED')
            if len(previous) >= 2:
                raise ValueError('PARK_COSMETIC_ISSUE' if priority == 'cosmetic' else 'ESCALATE_WITH_EVIDENCE')
            if any(t['hypothesis'] == hypothesis and t['input']['sha256'] == bound['sha256'] for t in previous):
                raise ValueError('UNCHANGED_TRIAL_REFUSED')
            trial = dict(id=len(state['trials'])+1, issue=issue, hypothesis=hypothesis,
                         expected=expected, input=bound, priority=priority,
                         started_at_utc=self.now()[0], outcome=None)
            state['trials'].append(trial)
            atomic(self.path, state)
            return trial

    def end_trial(self, trial_id, result_path, observation, resolved=False):
        if type(resolved) is not bool or not observation.strip():
            raise ValueError('EXPLICIT_TRIAL_OBSERVATION_REQUIRED')
        bound = evidence(result_path)
        with self._locked():
            state = self._read()
            if state['status'] != 'active':
                raise ValueError('JOURNAL_NOT_ACTIVE')
            trial = next(t for t in state['trials'] if t['id'] == trial_id)
            if trial['outcome'] is not None:
                raise ValueError('TRIAL_ALREADY_CLOSED')
            trial['outcome'] = dict(result=bound, observation=observation, resolved=resolved,
                                    finished_at_utc=self.now()[0])
            atomic(self.path, state)

    def finish(self):
        with self._locked():
            state = self._read()
            if state['status'] != 'active' or any(t['outcome'] is None for t in state['trials']):
                raise ValueError('ACTIVE_JOURNAL_WITH_CLOSED_TRIALS_REQUIRED')
            interval, utc, _ = self._interval(state)
            state['intervals'].append(interval)
            state.update(status='complete', active_phase=None, finished_at_utc=utc)
            atomic(self.path, state)

    def summary(self):
        with self._locked():
            state = self._read()
            intervals = list(state['intervals'])
            if state['status'] == 'active':
                intervals.append(self._interval(state)[0])
            by_phase = {}
            for row in intervals:
                if row['elapsed_s'] is not None:
                    key = row['workstream']+'/'+row['phase']
                    by_phase[key] = by_phase.get(key, 0)+row['elapsed_s']
            unknown = sum(r['elapsed_s'] is None for r in intervals)
            return dict(status=state['status'], active_phase=state['active_phase'],
                by_phase_s=by_phase, measured_total_s=sum(by_phase.values()),
                unmeasured_intervals=unknown, unmeasured_prefix=state['unmeasured_prefix'],
                complete_timing=unknown == 0 and not state['unmeasured_prefix'],
                trials=len(state['trials']))
