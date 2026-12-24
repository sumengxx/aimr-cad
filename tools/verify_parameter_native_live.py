import json,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from core.parameter_native import build_branch
from core.parameter_checks import measure
from bridge.sw_session import SWSession,cast
case=next(c for c in json.loads((ROOT/'examples/p4_batch.json').read_text(encoding='utf-8'))['cases'] if c['id']=='pump_variant')
trace=json.loads((ROOT/'output/p4_parameter_batch/final_full/pump_variant/parameter_trace.json').read_text(encoding='utf-8'))
out=ROOT/'output/p4_native_reference'/uuid4().hex[:10];out.mkdir(parents=True)
s=SWSession(visible=True);active=cast(s.app.ActiveDoc,'IModelDoc2');original=active.GetTitle() if active else None
try:
 report=build_branch(ROOT/case['native_seed_report'],case['native_seed_sha256'],trace,s,out)
 result=measure(s.model,trace);print(result['ok'],out)
 (out/'measurements.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
finally:
 s.close_current()
 if original:s.app.ActivateDoc2(original,False,0)
