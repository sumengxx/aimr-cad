"""One bounded native session: exact host, kernel lock, dual guards and receipts.

Unknown COM failures keep the pending guard. This does not stop a server call or
authorize recovery, simulation, or closing documents owned by somebody else.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shlex
import subprocess
from uuid import uuid4

from . import workflow_runner as w

GUARDS = ('output/assembly_reconstruction/native_call_pending.json',
          'output/m3_bolt_probe/native_call_pending.json')


def pending_guards(root=None):
    root = Path(root or w.ROOT)
    return tuple(name for name in GUARDS if (root / name).exists())


_KNOWN_NON_CAD_PYTHON_MARKERS = (
    '\\.gemini\\config\\sidecars\\chatgpt-bridge\\bridge_server.py',
    '\\.gemini\\config\\sidecars\\chatgpt-bridge\\notify_inbox.py',
    '\\gpt-sovits\\',
    'scripts\\start_feiyu.py',
    'scripts\\selftest_guide.py',
    'scripts\\selftest_dna_guide.py',
    'scripts\\selftest_zzz_guide.py',
    'other-game-guides\\',
)
_CAD_PYTHON_MARKERS = (
    'ai modeling robot',
    'run_build.py',
    'run_web.py',
    'run_reconstruct.py',
    'run_edit.py',
    'sw_session',
    'solidworks',
    'sldworks',
    'part_task_native',
    'declarative_runner',
    'assembly_task',
    'bracket_assembly_task',
    'workbench_assembly',
    'simulation',
    'cosworks',
    'win32com',
    'pywin32',
    'comtypes',
    'mcp_server.py',
)


def _is_known_non_cad_python(row, allowed_pids=()):
    cmd = str(row.get('CommandLine') or '').replace('/', '\\').casefold()
    exe = str(row.get('ExecutablePath') or '').replace('/', '\\').casefold()
    if not cmd:
        return False
    if any(marker in cmd for marker in _CAD_PYTHON_MARKERS):
        return False
    if any(marker in cmd or marker in exe for marker in _KNOWN_NON_CAD_PYTHON_MARKERS):
        return True
    parent_pid = row.get('ParentProcessId')
    if parent_pid in allowed_pids:
        return True
    return False


def _is_stdio_mcp_parent(row):
    if row['Name'].casefold() not in ('python.exe', 'pythonw.exe'):
        return False
    cmd = row.get('CommandLine') or ''
    low_cmd = cmd.casefold()
    if '--_assembly-worker' in low_cmd or '--_edit-worker' in low_cmd:
        return False
    try:
        args = [arg.strip('"') for arg in shlex.split(cmd, posix=False)][1:]
    except ValueError:
        return False
    while args and args[0] in ('-B', '-u', '-X', '-Xutf8'):
        args = args[2:] if args[0] == '-X' and args[1:2] == ['utf8'] else args[1:]
    if not args:
        return False
    script = Path(args[0])
    if not script.is_absolute():
        cwd = row.get('CurrentDirectory')
        if not cwd:
            return False
        script = Path(cwd) / script
    return (script == w.ROOT.resolve() / 'tools/mcp_server.py'
            and not any(arg in ('--list-tools', '--print-config', '--help', '-h') for arg in args[1:]))


def validate_processes(rows, native_pid, own_pid):
    if [row['ProcessId'] for row in rows if row['Name'].lower() == 'sldworks.exe'] != [native_pid]:
        raise RuntimeError('EXACT_SINGLE_NATIVE_PID_REQUIRED')
    # Allow resident stdio MCP dispatchers (`tools/mcp_server.py`, never `--_assembly-worker`)
    # so multiple AI clients (e.g., Antigravity + Codex + Cursor) can coexist safely while
    # actual native COM workers remain strictly blocked and serialized by `.p6_cad.lock`.
    mcp_dispatchers = {row['ProcessId'] for row in rows if _is_stdio_mcp_parent(row)}
    allowed_non_cad = set()
    for _ in range(2):
        for row in rows:
            if row['Name'].lower() in ('python.exe', 'pythonw.exe') and row['ProcessId'] != own_pid:
                if _is_known_non_cad_python(row, allowed_non_cad):
                    allowed_non_cad.add(row['ProcessId'])
    for row in rows:
        name = row['Name'].lower()
        if name in ('star.exe', 'mesh.exe', 'runstudy.exe', 'sldworks_fs.exe',
                    'standard.exe', 'explicit.exe', 'abaqus.exe'):
            raise RuntimeError('SOLVER_PROCESS_ACTIVE')
        if name in ('python.exe', 'pythonw.exe') and row['ProcessId'] != own_pid:
            if row['ProcessId'] in allowed_non_cad or row['ProcessId'] in mcp_dispatchers:
                continue
            cmd_hint = ' '.join(str(row.get('CommandLine') or '').split())[:120]
            suffix = f" ({cmd_hint})" if cmd_hint else ""
            raise RuntimeError(f"OTHER_PYTHON_WORKER_REQUIRES_REVIEW: pid={row.get('ProcessId')}{suffix}")
    return rows


def _process_rows():
    script = ("$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
              "@(Get-CimInstance Win32_Process | Where-Object { "
              "$_.Name -match '^(SLDWORKS|sldworks_fs|star|mesh|runstudy|standard|explicit|abaqus|python|pythonw).*\\.exe$' } "
              "| Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine) | ConvertTo-Json -Compress")
    try:
        output = subprocess.run(['powershell', '-NoProfile', '-Command', script], check=True, capture_output=True,
                                text=True, encoding='utf-8', timeout=30).stdout.strip()
    except subprocess.CalledProcessError:
        # Restricted Windows sessions may deny WMI while still allowing the
        # same process inventory through the OS process APIs.
        try:
            import psutil
        except ImportError:
            raise RuntimeError('NATIVE_PROCESS_INVENTORY_UNAVAILABLE') from None
        rows = []
        for process in psutil.process_iter(['pid', 'ppid', 'name', 'exe', 'cmdline', 'cwd']):
            p = process.info
            if not p['name']:
                continue
            cmd = subprocess.list2cmdline(p['cmdline']) if p['cmdline'] else None
            rows.append(dict(ProcessId=p['pid'], ParentProcessId=p['ppid'], Name=p['name'],
                             ExecutablePath=p['exe'], CommandLine=cmd, CurrentDirectory=p['cwd']))
        return rows
    rows = json.loads(output) if output else []
    if isinstance(rows, dict):
        rows = [rows]
    return rows


def host_check(native_pid):
    rows = _process_rows()
    for candidate in rows:
        if not candidate.get('CurrentDirectory') and 'mcp_server.py' in (candidate.get('CommandLine') or '').casefold():
            try:
                import psutil
                candidate['CurrentDirectory'] = psutil.Process(candidate['ProcessId']).cwd()
            except ImportError:
                break
            except psutil.Error:
                pass
    return validate_processes(rows, native_pid, os.getpid())


def source_bindings(root):
    files = set((root / 'src').rglob('*.py')) | set((root / 'tests').rglob('*.py'))
    files |= set((root / 'tools').glob('*.py')) | set((root / 'tools').glob('*.cs')) | set(root.glob('run_*.py'))
    return {path.relative_to(root).as_posix(): w.sha(path) for path in sorted(files)}


@contextmanager
def session(native_pid, *, visible=False, inputs=(), instruction=None, root=None):
    if type(native_pid) is not int or native_pid <= 0:
        raise ValueError('EXPLICIT_NATIVE_PID_REQUIRED')
    root = Path(root or w.ROOT).resolve()
    with w.lock(root / 'output/.p6_cad.lock'):
        pending_paths = pending_guards(root)
        if pending_paths:
            raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW: ' + pending_paths[0])
        processes = host_check(native_pid)
        sources = source_bindings(root)
        files = {str(Path(path).resolve()): w.sha(path) for path in inputs}
        token = uuid4().hex
        receipt = root / 'output/assembly_execution' / token / 'session.json'
        state = dict(token=token, native_pid=native_pid, stage='before_native', started_at=w.now(),
                     processes=processes, source_bindings=sources, input_bindings=files,
                     instruction_sha256=w.digest(instruction), solver_calls=0)
        w.atomic(receipt, state)
        pending = root / GUARDS[0]
        pending.parent.mkdir(parents=True, exist_ok=True)
        with pending.open('x', encoding='utf-8') as stream:
            json.dump(dict(token=token, native_pid=native_pid, receipt=str(receipt)), stream)

        def clear_owned_guard():
            if w.read(pending).get('token') != token:
                raise RuntimeError('NATIVE_GUARD_OWNERSHIP_CHANGED')
            pending.unlink()

        try:
            from bridge.sw_session import SWSession
            try:
                base = SWSession.attach_existing(native_pid, visible=visible)
            except BaseException:
                clear_owned_guard()
                raise
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:
                # The completed read confirms no operation was started.
                clear_owned_guard()
                raise RuntimeError('IDLE_SESSION_REQUIRED')
            state['stage'] = 'running'
            w.atomic(receipt, state)
            yield base, receipt
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:
                raise RuntimeError('OWNED_DOCUMENTS_NOT_CLOSED')
            if source_bindings(root) != sources:
                raise RuntimeError('BOUND_SOURCES_CHANGED_DURING_NATIVE')
            if any(w.sha(path) != sha for path, sha in files.items()):
                raise RuntimeError('BOUND_INPUTS_CHANGED_DURING_NATIVE')
            state.update(stage='completed', ended_at=w.now(), documents_empty=True)
            w.atomic(receipt, state)
            clear_owned_guard()
        except BaseException as exc:
            state.update(stage='needs_review' if pending.exists() else 'refused_before_operation',
                         ended_at=w.now(), error=type(exc).__name__ + ': ' + str(exc))
            w.atomic(receipt, state)
            raise
