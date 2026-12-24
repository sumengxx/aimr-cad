"""An explicit, operation-bound GUI checkpoint; never calls CAD or a solver."""
import time
from pathlib import Path
from uuid import uuid4
from core import workflow_runner as w
from m3_native_guard import PENDING

REQUEST='global_contact_gui_request.json'
CONFIRMATION='global_contact_gui_confirmation.json'
TREE='global_contact_gui_tree.txt'


def gui_binding(folder,native_pid,document,study,requested_type,sources_digest):
    if type(native_pid) is not int or native_pid<=0:raise ValueError('NATIVE_PID_REQUIRED')
    if type(requested_type) is not int or requested_type not in (0,1):raise ValueError('GLOBAL_CONTACT_TYPE')
    if not isinstance(study,str) or not study:raise ValueError('GUI_STUDY_REQUIRED')
    return {'operation_token':Path(folder).name,'native_pid':native_pid,
            'document':str(Path(document).resolve()),'study':study,
            'requested_type':requested_type,'sources_digest':sources_digest}


def require_owner(root,folder):
    record=w.read(Path(root)/PENDING)
    if record.get('token')!=Path(folder).name or Path(record['review']).resolve()!=Path(folder).resolve():
        raise RuntimeError('GLOBAL_CONTACT_GUI_GUARD_OWNER')


def validate_gui_confirmation(folder,binding,request_sha256):
    folder=Path(folder)
    try:
        if w.sha(folder/REQUEST)!=request_sha256:raise ValueError('request changed')
        request=w.read(folder/REQUEST);confirmation=w.read(folder/CONFIRMATION)
        if request['binding']!=binding or confirmation['binding']!=binding:raise ValueError('binding changed')
        if confirmation['request_sha256']!=request_sha256 or confirmation['nonce']!=request['nonce']:
            raise ValueError('stale confirmation')
        if confirmation['dialog_closed'] is not True or confirmation['setting_committed'] is not True:
            raise ValueError('GUI not committed/closed')
        if w.sha(folder/TREE)!=confirmation['gui_tree_sha256']:raise ValueError('GUI evidence changed')
        label='全局交互 (-空闲-)' if binding['requested_type']==1 else '全局交互 (-接合-'
        if label not in (folder/TREE).read_text(encoding='utf-8'):raise ValueError('GUI label mismatch')
    except (KeyError,TypeError,ValueError,OSError) as exc:
        raise RuntimeError('GLOBAL_CONTACT_GUI_CONFIRMATION: '+str(exc)) from exc
    return {'request_sha256':request_sha256,'confirmation_sha256':w.sha(folder/CONFIRMATION),
            'gui_tree_sha256':confirmation['gui_tree_sha256'],'binding':binding}


def wait_for_global_contact_gui(root,folder,binding,*,timeout_s=1200):
    """Wait for an agent-observed GUI commit, then let the caller read actual COM objects.

    Timeout or rejection leaves the existing native guard for explicit review.
    A file confirmation alone never authorizes mesh/solve: actual readback is mandatory.
    """
    folder=w.inside(Path(root)/'output/m3_bolt_probe',folder)
    require_owner(root,folder)
    if any((folder/name).exists() for name in (REQUEST,CONFIRMATION,TREE)):
        raise RuntimeError('GLOBAL_CONTACT_GUI_CHECKPOINT_ALREADY_USED')
    request={'binding':binding,'nonce':uuid4().hex,'created_at':w.now(),
             'scope':'GUI contact setting only; no mesh, solve or model save'}
    w.atomic(folder/REQUEST,request);request_sha256=w.sha(folder/REQUEST)
    print('GUI_GLOBAL_CONTACT_READY',folder/REQUEST,flush=True)
    deadline=time.monotonic()+timeout_s
    while not (folder/CONFIRMATION).exists():
        if time.monotonic()>=deadline:raise TimeoutError('GLOBAL_CONTACT_GUI_TIMEOUT_REVIEW_REQUIRED')
        time.sleep(.25)
    require_owner(root,folder)
    return validate_gui_confirmation(folder,binding,request_sha256)
