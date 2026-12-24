"""Run a fresh isolated static benchmark, keeping all failures and solver files."""
import argparse,site,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from simulation.static_benchmark import run
p=argparse.ArgumentParser();p.add_argument('--kind',choices=['axial_bar','cantilever'],default='axial_bar');p.add_argument('--control',choices=['nominal','overload'],default='nominal');a=p.parse_args()
out=ROOT/'output/m1_static'/(a.kind+'_'+a.control)/uuid4().hex[:12];result=run(a.kind,out,control=a.control)
w.atomic(out.parent/'latest.json',{'directory':str(out),'evidence':str(out/'evidence.json')})
print({'directory':str(out),'validation_passed':result['validation_passed'],'benchmark_passed':result['benchmark_passed'],'mechanical_status':result['mechanical_status'],'error':result.get('error')},flush=True)
raise SystemExit(not result['validation_passed'])
