"""Create portable reports from explicit, intact P2 batch reports; no CAD session needed."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from core.acceptance_pack import create_pack


def main():
    parser = argparse.ArgumentParser(description='生成同批离线验收报告及诊断 ZIP；待确认项不升级')
    parser.add_argument('reports', nargs='+', type=Path)
    parser.add_argument('--wall-report', action='append', default=[], type=Path,
                        help='可重复传入与各模型批次绑定的材料弦长报告')
    args = parser.parse_args()
    scans = {}
    for path in args.wall_report:
        build_id = json.loads(path.read_text(encoding='utf-8'))['source']['build_id']
        if build_id in scans: parser.error('同批只能绑定一份壁厚采样报告')
        scans[build_id] = path
    ids = [json.loads(path.read_text(encoding='utf-8'))['build_id'] for path in args.reports]
    if set(scans)-set(ids): parser.error('壁厚报告不属于本次指定批次')
    results = [create_pack(path, wall_report=scans.get(build_id)) for path, build_id in zip(args.reports, ids)]
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
