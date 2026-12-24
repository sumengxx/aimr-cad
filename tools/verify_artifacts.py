"""Verify one explicit batch manifest without starting SolidWorks."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core.artifacts import verify_manifest

def main():
    p=argparse.ArgumentParser(description='核对同批产物哈希和指令绑定')
    p.add_argument('manifest',type=Path)
    args=p.parse_args()
    result=verify_manifest(args.manifest)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['ok'] else 1

if __name__=='__main__':raise SystemExit(main())
