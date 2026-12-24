# -*- coding: utf-8 -*-
"""Read-only reopen check for the mated core/joint rig."""
import argparse
import json
import site
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]

from bridge.sw_session import SWSession, cast  # noqa: E402
from assembly.session import AssemblySession  # noqa: E402
from core import api_functions as api  # noqa: E402
from assemble_gripper_core_mated import snapshot  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--native-pid', type=int, required=True)
    ap.add_argument('--assembly', default=str(
        ROOT / 'output/gripper_parts/mated/GRIPPER_CORE_MATED_full.SLDASM'))
    ap.add_argument('--report', default=str(
        ROOT / 'output/gripper_parts/mated/core_report.json'))
    args = ap.parse_args()
    path = Path(args.assembly).resolve()
    report_path = Path(args.report).resolve()
    expected = json.loads(report_path.read_text(encoding='utf-8'))['before']
    session = SWSession.attach_existing(args.native_pid, visible=True)
    if session.documents():
        raise RuntimeError('OTHER_DOCUMENTS_OPEN')
    s = AssemblySession(visible=True, base_session=session)
    result = {'assembly': str(path), 'ok': False, 'checks': {}}
    try:
        raw = s.app.OpenDoc6(str(path), 2, 1, '', 0, 0)
        s.model = cast(raw, 'IModelDoc2')
        s.assembly = cast(raw, 'IAssemblyDoc')
        s._owned.append(s.model)
        api.rebuild(s.model)
        after = snapshot(s, expected.get('analytical_dof'))
        # guards: the reported open duplicate component documents are not
        # counted here; snapshot walks the assembly tree only.
        t_before = {c['name']: c['transform'] for c in expected['components']}
        t_after = {c['name']: c['transform'] for c in after['components']}
        transforms_ok = set(t_before) == set(t_after) and all(
            max(abs(a - b) for a, b in zip(t_before[k], t_after[k])) < 1e-7
            for k in t_before)
        mates_ok = (
            len(expected['mates']) == len(after['mates']) and
            [m['type'] for m in expected['mates']] == [m['type'] for m in after['mates']] and
            all(m['entities'] == 2 for m in after['mates']))
        fixed_ok = bool(next(c for c in after['components']
                             if c['name'].startswith('P1_BRACKET'))['fixed'])
        result['checks'] = {
            'component_count': after['component_count'] == expected['component_count'],
            'fixed_bracket': fixed_ok,
            'mate_count_and_types': mates_ok,
            'transforms_unchanged': transforms_ok,
            'interference_zero': after['interference']['count'] == 0,
        }
        result['after'] = after
        result['ok'] = all(result['checks'].values())
    finally:
        try:
            s.close()
        except Exception:
            pass
        for doc in session.documents():
            try:
                d = cast(doc, 'IModelDoc2')
                session.app.CloseDoc(d.GetTitle())
            except Exception:
                pass
        (path.parent / 'reopen_report.json').write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'ok': result['ok'], 'checks': result['checks']},
                         ensure_ascii=False, indent=2))
    return 0 if result['ok'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
