# -*- coding: utf-8 -*-
"""Generate the same drawing-constrained native features as the main valve entry point."""
import argparse
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from parts.valve2 import diagnostic_instruction


def build_instruction():
    return diagnostic_instruction()


def main(argv=None):
    parser = argparse.ArgumentParser(description='生成共享图纸约束的阀体2诊断指令')
    parser.add_argument('--out', type=Path, default=ROOT/'output/instructions/阀体2指令v2分层.json')
    args = parser.parse_args(argv)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(build_instruction(), ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print('诊断指令已写:', args.out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
