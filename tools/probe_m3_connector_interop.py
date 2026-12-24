"""Compare installed, strongly typed .NET COM interop with Python dispatch."""
import argparse,shutil,site,subprocess,sys
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w
from probe_m3_saved_connector_init import close_owned

def quote(value):return "'"+str(value).replace("'","''")+"'"
def main():
    p=argparse.ArgumentParser();p.add_argument('evidence');p.add_argument('--timeout',type=int,default=40);p.add_argument('--skip-forces',action='store_true');a=p.parse_args();ep=Path(a.evidence).resolve()
    if not ep.is_relative_to(ROOT/'output/m3_bolt_probe'):raise ValueError('Only own probes')
    e=w.read(ep);folder=ep.parent;out=ROOT/'output/m3_bolt_probe/interop_review'/uuid4().hex[:12];out.mkdir(parents=True)
    cs=ROOT/'tools/m3_connector_interop.cs';shutil.copy2(cs,out/cs.name);shutil.copy2(__file__,out/'tool_source.py')
    redist=Path(r'D:\solidworks\SOLIDWORKS (2)\api\redist');dlls=[redist/n for n in ['SolidWorks.Interop.sldworks.dll','SolidWorks.Interop.cosworks.dll']]
    receipt={'accepted':False,'evidence':str(ep),'evidence_sha256':w.sha(ep),'source_sha256':w.sha(cs),'interop':{str(p):w.sha(p) for p in dlls},'solver_run':False,'saved':False,'started_at':w.now()}
    preload='; '.join('$null=[Reflection.Assembly]::LoadFrom('+quote(p)+')' for p in dlls)
    command="[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false); $ErrorActionPreference='Stop'; "+preload+"; Add-Type -Path "+quote(cs)+" -ReferencedAssemblies @("+','.join(quote(p) for p in dlls)+"); $probeResult=[M3ConnectorInterop]::Read("+','.join(quote(v) for v in [folder/'bolt.sldasm',e['bolt_name'],out])+(','+('$false' if a.skip_forces else '$true'))+"); $probeResult | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath "+quote(out/'result.json')+" -Encoding UTF8"
    with w.lock(ROOT/'output/.p6_cad.lock'):
        print('REVIEW',out,flush=True)
        with (out/'worker.log').open('w',encoding='utf-8') as log:
            child=subprocess.Popen(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            receipt['worker_pid']=child.pid
            try:receipt['exit_code']=child.wait(timeout=a.timeout)
            except subprocess.TimeoutExpired:child.terminate();child.wait(timeout=10);receipt['timed_out']=True
        progress=(out/'progress.txt').read_text() if (out/'progress.txt').is_file() else ''
        if ' open' in progress:close_owned(folder)
    receipt['hashes_unchanged']=all(w.sha(folder/n)==h for n,h in e['artifacts'].items());receipt['finished_at']=w.now()
    if (out/'result.json').is_file():
        import json
        receipt['result']=json.loads((out/'result.json').read_text(encoding='utf-8-sig'))
        receipt['forces_equal']=receipt['result'].get('connector_forces')==e['connector_forces']
    w.atomic(out/'review.json',receipt)
    result=receipt.get('result',{});reaction=result.get('reaction',[])
    print({'path':str(out),'timed_out':receipt.get('timed_out',False),'exit_code':receipt.get('exit_code'),'error':result.get('error'),'forces_equal':receipt.get('forces_equal'),'head':result.get('head_diameter'),'nut':result.get('nut_diameter'),'reaction_sum_N':[sum(reaction[j+i] for j in range(0,len(reaction),9)) for i in (1,2,3)] if reaction else None,'hashes_unchanged':receipt['hashes_unchanged']},flush=True)
if __name__=='__main__':main()
