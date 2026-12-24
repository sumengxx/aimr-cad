# -*- coding: utf-8 -*-
"""AI Modeling Robot 装配体入口（C3）。

用法：
  python run_assemble.py examples/assembly_demo.json --native-pid PID
  python run_assemble.py examples/assembly_demo.json --native-pid PID --draw
  python run_assemble.py examples/assembly_demo.json --check-only   # 只校验指令
"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
try:
    from core.console import setup_console
    setup_console()
except Exception:
    pass

from assembly.compliance import validate_assembly_instruction   # noqa: E402
from core.errors import InstructionError                        # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="AI Modeling Robot 一键装配")
    ap.add_argument("json_file", help="装配指令 JSON")
    ap.add_argument("--out", default=str(PROJECT_ROOT / "output"))
    ap.add_argument("--no-visible", action="store_true")
    ap.add_argument("--explode", action="store_true",
                    help="生成爆炸视图（本机 CreateExplodedView 有假死风险，失败不阻断）")
    ap.add_argument("--draw", action="store_true", help="装配成功后出装配图+明细栏")
    ap.add_argument("--check-only", action="store_true", help="只校验装配指令（不启动 SW）")
    ap.add_argument("--native-pid", type=int, help="精确的现有SW进程PID；不自动启动实例")
    args = ap.parse_args()

    try:
        instr = json.loads(Path(args.json_file).read_text(encoding="utf-8"))
        norm = validate_assembly_instruction(instr)
    except InstructionError as e:
        print("❌ 装配指令校验失败:")
        print("   -", e)
        return 2
    except json.JSONDecodeError as e:
        print(f"❌ JSON 解析失败: {e}")
        return 2

    print(f"[assemble] 指令校验通过：{norm['name']}（{len(norm['components'])} 零件 / {len(norm['mates'])} 配合）")
    if args.check_only:
        return 0
    if not args.native_pid or args.native_pid <= 0:
        print('❌ 原生装配需要 --native-pid；先完成进程、求解器及共享守卫检查')
        return 2

    from assembly.builder import build_assembly
    try:
        report = build_assembly(instr, out_dir=args.out, visible=not args.no_visible,
                                explode=args.explode, draw=args.draw, native_pid=args.native_pid)
    except InstructionError as e:
        print(f"❌ {e}")
        return 2
    except Exception as e:                       # noqa: BLE001
        print(f"❌ 装配失败: {type(e).__name__}: {e}")
        return 1

    print("\n" + "=" * 56)
    print(f"装配报告：{report['name']}")
    print("=" * 56)
    print(f"  保存: {report.get('saved') or '未保存'}")
    print(f"  零件: {report['component_count']} 个；配合: {report['mates']['applied']}/{report['mates']['requested']}")
    for c in report["components"]:
        print(f"   · {c['role']} ← {Path(c['path']).name}{'（固定）' if c['fixed'] else ''}")
    if report.get("exploded"):
        print("  爆炸视图: 已生成")
    if report.get("drawing"):
        d = report["drawing"]
        print(f"  装配图: {d.get('drawing')}（PDF: {'✅' if d.get('pdf') else '❌'}）")
        b = d.get("bom") or {}
        print(f"  明细栏: {'✅ ' + str(b.get('rows')) + ' 行 / ' + str(b.get('cols')) + ' 列' if b.get('inserted') else '⚠ ' + str(b.get('reason'))}")
    comp = report.get("compliance") or {}
    s = comp.get("summary") or {}
    print(f"  装配合规: {'✅' if comp.get('ok') else '❌'}（通过 {s.get('pass', 0)} / 警告 {s.get('warn', 0)} / 不合格 {s.get('fail', 0)}）")
    for fd in comp.get("findings") or []:
        if fd.get("status") not in ("fail", "warn"):
            continue
        print(f"    {'❌' if fd.get('status') == 'fail' else '⚠'} [{fd.get('rule_id')}] {fd.get('message')}")
    b = (report.get("drawing") or {}).get("bom") or {}
    if b:
        print(f"  明细栏详情: mode={b.get('mode', 'table')} template={b.get('template', '-')}")
    for w in report.get("warnings") or []:
        print(f"  ⚠ {w}")
    print(f"  耗时: {report.get('elapsed_s')}s")
    print("=" * 56)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
