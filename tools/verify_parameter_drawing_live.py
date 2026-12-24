import json,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(line_buffering=True)
from drawing.parameter_drawing import draw
case=ROOT/'output/p4_parameter_batch/first_full/plate_base'
record=json.loads((case/'case_result.json').read_text(encoding='utf-8'));report=json.loads(Path(record['report']).read_text(encoding='utf-8'));trace=json.loads((case/'parameter_trace.json').read_text(encoding='utf-8'))
print(json.dumps(draw(report,trace,case/('drawing_probe_'+uuid4().hex[:8])),ensure_ascii=False,indent=2))
