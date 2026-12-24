"""Compile shared Motion tools or prepare a bound geometry plan; no COM access."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from core.motion_geometry_plan import prepare, CASES
from core.workflow_runner import atomic, sha


def inside_output(path):
    path=Path(path).resolve()
    if not path.is_relative_to(ROOT/'output'):raise ValueError('PROJECT_OUTPUT_REQUIRED')
    return path


def compile_tools(destination):
    destination=inside_output(destination)
    if any((ROOT/p).exists() for p in ['output/assembly_reconstruction/native_call_pending.json','output/m3_bolt_probe/native_call_pending.json']):raise RuntimeError('NATIVE_WORKER_ACTIVE')
    destination.mkdir(parents=True,exist_ok=False)
    libs=ROOT/'output/motion_practice/six_bar_press_20261030'
    for name in ['SolidWorks.Interop.sldworks.dll','SolidWorks.Interop.swmotionstudy.dll']:
        shutil.copyfile(libs/name,destination/name)
    csc=Path('C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe')
    common=ROOT/'tools/native_motion_gate.cs'
    sources=['native_motion_geometry.cs','six_bar_motion.cs','shaper_motion.cs','slider_crank_motion.cs','press_feed_motion.cs']
    for source in sources:
        command=[str(csc),'/nologo','/target:exe','/platform:x64','/r:System.Web.Extensions.dll',
            '/r:'+str(destination/'SolidWorks.Interop.sldworks.dll'),'/r:'+str(destination/'SolidWorks.Interop.swmotionstudy.dll'),
            '/out:'+str(destination/(Path(source).stem+'.exe')),str(ROOT/'tools'/source),str(common)]
        result=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',errors='replace')
        if result.returncode:raise RuntimeError(result.stdout+result.stderr)
    atomic(destination/'compile_receipt.json',dict(compiled_utc=datetime.now(timezone.utc).isoformat(),
        sources={str(ROOT/'tools'/name):sha(ROOT/'tools'/name) for name in sources+['native_motion_gate.cs']},
        artifacts={file.name:sha(file) for file in destination.iterdir() if file.is_file()}))
    print('Compiled 5 tools with shared gate: '+str(destination))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--compile-dir')
    parser.add_argument('--case',choices=CASES)
    parser.add_argument('--binary-dir')
    parser.add_argument('--native-dir')
    parser.add_argument('--output')
    args=parser.parse_args()
    if args.compile_dir:compile_tools(args.compile_dir)
    elif args.case:
        if not args.binary_dir or not args.output:parser.error('--case requires --binary-dir and --output')
        binary=inside_output(args.binary_dir);compile_receipt=json.loads((binary/'compile_receipt.json').read_text())
        if any(sha(file)!=digest for file,digest in compile_receipt['sources'].items()):raise RuntimeError('COMPILED_SOURCE_STALE')
        plan=prepare(ROOT,args.case,args.native_dir)
        for file in binary.iterdir():
            if file.suffix in ('.exe','.dll'):plan['bindings'][str(file)]=sha(file)
        output=inside_output(args.output)
        if output.exists():raise FileExistsError(output)
        atomic(output,plan)
        print(json.dumps(dict(plan=str(output),case=args.case,pose_count=len(plan['poses']),
            command=[str(binary/'native_motion_geometry.exe'),str(ROOT),'<CURRENT_NATIVE_PID>',str(output),'<FRESH_RUN_DIRECTORY>']),ensure_ascii=False,indent=2))
    else:parser.error('choose --compile-dir or --case')


if __name__=='__main__':main()
