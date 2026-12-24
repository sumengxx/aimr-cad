# -*- coding: utf-8 -*-
"""Normal CLI with the isolated project-local COM dependency, when present."""
import site
import sys
import os
import json
import importlib.util
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(line_buffering=True)
sys.path.insert(0,str(ROOT))
runtime=ROOT/'output/p1_runtime/pywin32'
if runtime.is_dir(): site.addsitedir(str(runtime))
if '--debug-refs' in sys.argv:
    sys.argv.remove('--debug-refs')
    os.environ['AIMR_DEBUG_REFS']='1'
    sys.path.insert(0,str(ROOT/'src'))
    from core import api_functions as api
    original=api.cut_circles_on_ref
    def diagnosed_cut(*args,**kwargs):
        try:
            return original(*args,**kwargs)
        except Exception:
            spec=importlib.util.spec_from_file_location('diagnose_path',ROOT/'tools/diagnose_path_live.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            result=module.snapshot(args[0]);result['requested_face']=args[1]
            path=ROOT/'output/p1_cut_diagnosis.json'
            path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            print('孔草图诊断已写:',path,flush=True)
            raise
    api.cut_circles_on_ref=diagnosed_cut
from run_build import main

if __name__=='__main__':
    raise SystemExit(main())
