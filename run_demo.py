# -*- coding: utf-8 -*-
"""阶段1+2 最小 Demo：JSON / 一句话 → SolidWorks 参数化模型。

用法（在项目根目录）：
  python run_demo.py --demo                # 内置底板：120×60×8，4×M6 通孔，R5 圆角
  python run_demo.py --json 指令文件.json   # 指令文件模式（不依赖 LLM）
  python run_demo.py --text "生成一块底板…" # 一句话模式（需 .env 配置 LLM 密钥）

生成的模型保存在 output/，并在 SolidWorks 中保持打开供检查。

⚠ 2026-10-19 修：本文件原先用**旧版** `bridge.instruction_executor`（吃
`base_feature.sketch` / `features[]` 的老结构），而 `core.schema` 早已改成
`base_feature.profile` / `holes[]` / `cuts[]` / `fillets[]` —— 新 schema 喂旧执行器，
`--demo` 必然过不了校验。现在统一走 `core.builder.build`（与 run_build.py 同一条链路）。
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

from core.schema import SchemaError, validate_instruction  # noqa: E402

DEMO_INSTRUCTION = {
    "version": "1.0",
    "unit": "mm",
    "name": "底板-120x60x8-M6x4-R5",
    "base_feature": {
        "plane": "front",
        "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
        "holes": [
            {"spec": "M6", "pos": [15, 15]},
            {"spec": "M6", "pos": [105, 15]},
            {"spec": "M6", "pos": [15, 45]},
            {"spec": "M6", "pos": [105, 45]},
        ],
        "feature": "boss_extrude",
        "depth": 8,
    },
    "fillets": [{"edges": "vertical_corners", "radius": 5}],
}


def get_instruction(args) -> dict:
    """返回**已校验**的指令 dict（失败抛 SchemaError）。"""
    if args.demo:
        return validate_instruction(DEMO_INSTRUCTION)
    if args.json:
        data = json.loads(Path(args.json).read_text(encoding="utf-8"))
        return validate_instruction(data)
    from core.llm_client import text_to_instruction   # 只有一句话模式才需要 LLM
    return validate_instruction(text_to_instruction(args.text))


def main() -> int:
    ap = argparse.ArgumentParser(description="AI Modeling Robot 阶段1+2 最小 Demo")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--demo", action="store_true", help="内置底板案例")
    g.add_argument("--json", help="建模指令 JSON 文件路径")
    g.add_argument("--text", help="自然语言描述（需 .env 配置 LLM 密钥）")
    ap.add_argument("--out", help="输出 sldprt 文件名（默认取 name）")
    ap.add_argument("--no-visible", action="store_true", help="不显示 SolidWorks 窗口")
    args = ap.parse_args()

    try:
        instr = get_instruction(args)
    except SchemaError as exc:
        print("❌ 建模指令未通过 Schema/国标校验：")
        for e in exc.errors:
            print(f"  - {e}")
        return 2
    except Exception as exc:                       # noqa: BLE001 - LLM/JSON 失败统一报
        print(f"❌ 指令获取失败: {exc}")
        return 2

    print("✅ 建模指令校验通过：")
    print(json.dumps(instr, ensure_ascii=False, indent=2))

    from core.builder import build

    out_dir = PROJECT_ROOT / "output"
    try:
        report = build(instr, out_dir=out_dir, visible=not args.no_visible)
    except Exception as exc:                       # noqa: BLE001
        print(f"❌ 建模失败: {exc}")
        return 1

    print("\n" + "=" * 56)
    print(f"建模报告：{report.get('name', 'AI模型')}")
    print("=" * 56)
    print(f"  保存: {report.get('saved') or '未保存（被国标校验拦截）'}")
    dims = report.get("dims_mm") or ()
    if dims:
        print(f"  尺寸核验: {'✅ ' if report.get('dims_ok') else '❌ '}"
              + " x ".join(f"{d:g}" for d in dims) + " mm")
    if report.get("holes"):
        print(f"  通孔: {'; '.join(report['holes'])}")
    if report.get("fillets"):
        print(f"  圆角: {', '.join(report['fillets'])}（调用形式 {report.get('fillet_call')}）")
    for w in report.get("warnings") or []:
        print(f"  ⚠ {w}")
    comp = report.get("compliance")
    if comp:
        s = comp.get("summary") or {}
        print(f"  国标校验: {'✅ 合规' if comp.get('ok') else '❌ 不合规'}"
              f"（通过 {s.get('pass', 0)} / 警告 {s.get('warn', 0)} / 不合格 {s.get('fail', 0)}）")
    if report.get("features"):
        print(f"  特征树: {' → '.join(report['features'][-6:])}")
    print(f"  耗时: {report.get('elapsed_s', 0)}s")
    print("=" * 56)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
