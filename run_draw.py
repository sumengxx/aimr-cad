# -*- coding: utf-8 -*-
"""阶段 5 入口：给已有 sldprt 一键出 GB 工程图。

用法：
  python run_draw.py "output/底板-120x60x8-M6x4-R5.SLDPRT"
  python run_draw.py "output/xxx.SLDPRT" --instr examples/baseplate.json --paper A3
可选：
  --paper A4|A3   图幅（默认 A4）
  --out DIR       输出目录（默认 output/）
  --no-visible    隐藏 SolidWorks
  --json-report   同时在输出目录写 .drawing.json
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

ICON = {"fail": "❌", "warn": "⚠", "pass": "✅", "skip": "⏭"}


def _print_result(r: dict) -> None:
    print("\n" + "=" * 56)
    print(f"工程图报告：{r['name']}")
    print("=" * 56)
    print(f"  图纸: {r.get('saved') or '未保存'}")
    print(f"  PDF : {r.get('pdf') or '未导出'}")
    print(f"  图幅/比例: {r.get('paper')} / {r.get('scale')}")
    print(f"  视图: {len(r.get('views') or [])} 个")
    d = r.get("dimensions") or {}
    print(f"  尺寸: 关联 {d.get('associative', 0)} 条，文字 {d.get('notes', 0)} 条"
          f"（{d.get('mode')}）")
    c = r.get("callouts") or {}
    if c.get("items"):
        print(f"  工艺标注: {c.get('count', 0)} 条（{'; '.join(c['items'])}）")
    if r.get("cosmetic_threads_enabled"):
        print("  装饰螺纹: 出图期间已打开显示")
    for w in d.get("warnings") or []:
        print(f"  ⚠ {w}")
    for w in c.get("warnings") or []:
        print(f"  ⚠ {w}")
    comp = r.get("compliance") or {}
    s = comp.get("summary") or {}
    print(f"  国标校验: {'✅ 合规' if comp.get('ok') else '❌ 不合规'}"
          f"（通过 {s.get('pass', 0)} / 警告 {s.get('warn', 0)} / 不合格 {s.get('fail', 0)}）")
    for f in comp.get("findings") or []:
        if f.get("status") not in ("fail", "warn"):
            continue
        print(f"    {ICON.get(f.get('status'), '•')} [{f.get('rule_id')}] {f.get('message')}")
        if f.get("clause"):
            print(f"       依据: {f['clause']}")
        if f.get("suggestion"):
            print(f"       建议: {f['suggestion']}")
    print("=" * 56)


def main() -> int:
    ap = argparse.ArgumentParser(description="给 sldprt 一键出 GB 工程图")
    ap.add_argument("part", help="零件 .sldprt 路径")
    ap.add_argument("--instr", help="建模指令 JSON（可选，用于标题栏/尺寸）")
    ap.add_argument("--paper", default="A4", choices=["A4", "A3"])
    ap.add_argument("--out", default=str(PROJECT_ROOT / "output"))
    ap.add_argument("--no-visible", action="store_true")
    ap.add_argument("--json-report", action="store_true")
    args = ap.parse_args()

    part = Path(args.part)
    if not part.is_file():
        print(f"❌ 零件不存在: {part}")
        return 2
    instr = {}
    if args.instr:
        try:
            instr = json.loads(Path(args.instr).read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"❌ 指令读取失败: {exc}")
            return 2
    else:
        guess = part.with_suffix(".json")
        if guess.is_file():
            try:
                instr = json.loads(guess.read_text(encoding="utf-8"))
                print(f"[draw] 使用同目录指令: {guess.name}")
            except Exception:
                instr = {}

    from drawing.pipeline import draw_from_part
    try:
        result = draw_from_part(part, instr, paper=args.paper, out_dir=args.out,
                                visible=not args.no_visible)
    except Exception as exc:
        print(f"❌ 出图失败: {type(exc).__name__}: {exc}")
        return 1

    _print_result(result)
    if args.json_report and result.get("compliance"):
        out = Path(args.out).resolve()
        out.mkdir(parents=True, exist_ok=True)
        p = out / f"{result['name']}.drawing.json"
        p.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  报告: {p}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
