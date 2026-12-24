"""Read-only comparison of CWR streams with files extracted by SolidWorks GUI.

This does not implement a CWR extractor or claim a general CWR format. A
four-byte framing hypothesis is tested against actual independently extracted
files, and missing/locked streams remain unknown.
"""
import argparse
import hashlib
from pathlib import Path
import shutil
import site
import struct
import sys

ROOT=Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w


def inspect(folder):
    import pythoncom
    from win32com import storagecon as sc
    folder=w.inside(ROOT/'output/m3_bolt_probe/association_review',folder)
    plan=w.read(folder/'plan.json');cwr=folder/'input_copy/bolt-M3_bolt_probe.CWR'
    if w.sha(cwr)!=plan['copy_initial_hashes'][cwr.name]:raise ValueError('CWR_CHANGED')
    storage=pythoncom.StgOpenStorage(str(cwr),None,sc.STGM_READ|sc.STGM_SHARE_DENY_WRITE,None,0)
    rows=[]
    for entry in storage.EnumElements():
        name,kind,size=entry[:3]
        if kind!=2 or not 4<=size<=512*1024*1024:raise ValueError('UNEXPECTED_STREAM')
        raw=storage.OpenStream(name,None,sc.STGM_READ|sc.STGM_SHARE_EXCLUSIVE,0).Read(size)
        path=cwr.with_suffix('.'+name)
        row={'stream':name,'stream_bytes':len(raw),'framing_u32_le':struct.unpack('<I',raw[:4])[0],
             'raw_sha256':hashlib.sha256(raw).hexdigest(),'payload_bytes':len(raw)-4,
             'payload_sha256':hashlib.sha256(raw[4:]).hexdigest()}
        try:
            row.update(gui_bytes=path.stat().st_size,gui_sha256=w.sha(path))
            row['payload_matches_gui']=row['payload_sha256']==row['gui_sha256']
            row['raw_stream_matches_gui']=row['raw_sha256']==row['gui_sha256']
        except OSError as exc:row['gui_file_unavailable']=str(exc)
        rows.append(row)
    cnt=next(row for row in rows if row['stream']=='CNT')
    data={'recorded_at':w.now(),'read_only':True,'cwr_sha256':w.sha(cwr),'streams':rows,
          'cnt_payload_matches_gui':cnt.get('payload_matches_gui'),
          'checked_streams':sum('gui_sha256' in row for row in rows),
          'matched_payload_streams':sum(row.get('payload_matches_gui') is True for row in rows),
          'engineering_accepted':False,'native_extraction_or_write_performed':False,
          'scope':'Observed streams only; missing files and the general format remain unverified'}
    shutil.copy2(__file__,folder/'stream_framing_tool_source.py')
    w.atomic(folder/'stream_framing_verification.json',data)
    return data


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('association');args=parser.parse_args()
    result=inspect((ROOT/args.association).resolve())
    print({key:result[key] for key in ('cnt_payload_matches_gui','checked_streams','matched_payload_streams')})
