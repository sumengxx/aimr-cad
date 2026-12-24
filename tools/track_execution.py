"""Record assistant execution phases and bounded diagnostic trials across calls."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from core.execution_journal import ExecutionJournal, PHASES


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--journal', required=True)
    sub = parser.add_subparsers(dest='action', required=True)
    init = sub.add_parser('init')
    init.add_argument('--objective', required=True)
    init.add_argument('--workstream', default='assistant')
    phase = sub.add_parser('phase')
    phase.add_argument('name', choices=PHASES)
    phase.add_argument('--workstream')
    trial = sub.add_parser('trial')
    for name in ('issue', 'hypothesis', 'expected', 'input'):
        trial.add_argument('--'+name, required=True)
    trial.add_argument('--priority', choices=('required', 'cosmetic'), default='required')
    outcome = sub.add_parser('outcome')
    outcome.add_argument('--id', type=int, required=True)
    outcome.add_argument('--result', required=True)
    outcome.add_argument('--observation', required=True)
    outcome.add_argument('--resolved', action='store_true')
    sub.add_parser('summary')
    sub.add_parser('finish')
    args = parser.parse_args()
    path = Path(args.journal).resolve()
    if not path.is_relative_to(ROOT/'output'):
        raise ValueError('JOURNAL_MUST_STAY_IN_PROJECT_OUTPUT')
    journal = ExecutionJournal(path)
    if args.action == 'init':
        journal.create(args.objective, workstream=args.workstream)
    elif args.action == 'phase':
        journal.transition(args.name, args.workstream)
    elif args.action == 'trial':
        print(json.dumps(journal.begin_trial(args.issue, args.hypothesis, args.expected,
                                             args.input, args.priority), ensure_ascii=False))
    elif args.action == 'outcome':
        journal.end_trial(args.id, args.result, args.observation, args.resolved)
    elif args.action == 'finish':
        journal.finish()
    print(json.dumps(journal.summary(), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
