"""Create new documents to verify signed start offsets independently of model union."""
import json
import site
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from bridge.sw_session import SWSession, cast
from core import api_functions as api
from diagnose_path_live import snapshot

session=SWSession(visible=True)
results=[]
for start,depth in [(-37.5,75),(0,37.5),(37.5,75)]:
    model=session.new_part()
    item={'start':start,'depth':depth}
    try:
        api.extrude_profile_at(model,'front',{'type':'circle','cx':28,'cy':0,'r':14},depth,start,False)
        api.rebuild(model)
        item.update(dims_mm=[v*1000 for v in api.read_part_box_m(model)[0]],box=api.read_part_box_m(model)[1])
    except Exception as exc:
        item.update(error=str(exc),sketches=snapshot(model))
    results.append(item)
out=ROOT/'output/p1_signed_offset_live.json'
out.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(results,ensure_ascii=False,indent=2))
