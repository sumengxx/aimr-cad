# -*- coding: utf-8 -*-
"""已有零件的 AI 增量编辑入口（Wave 3 / C2）。

用法：
  python run_edit.py output/底板-xxx.sldprt --ops examples/edit_ops.json        # 离线 ops
  python run_edit.py output/底板-xxx.sldprt --text "厚度改成10，第一个孔移到(20,20)"   # LLM（需 .env 密钥）
  python run_edit.py output/底板-xxx.sldprt --text "..." --check-only           # 只预览会变成什么（不启动 SW）
可选：--instruction JSON 覆盖模型定义来源；--out DIR；--no-visible。

流程：读模型定义 → LLM/文件出 ops → 纯函数应用 → 国标校验 → 整树重建（复用 builder，
自动写版本快照 output/history/<零件>/vN/）。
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

from core.errors import InstructionError        # noqa: E402
from core.schema import SchemaError             # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="AI Modeling Robot 已有零件增量编辑")
    ap.add_argument("part", help="已有 .sldprt 路径")
    ap.add_argument("--ops", help="编辑 ops JSON 文件（数组或 {\"ops\":[...]}）")
    ap.add_argument("--text", help="自然语言修改要求（需 .env 配置 LLM 密钥）")
    ap.add_argument("--instruction", help="显式指定模型定义 JSON（默认自动查找）")
    ap.add_argument("--out", default=str(PROJECT_ROOT / "output"))
    ap.add_argument("--no-visible", action="store_true")
    ap.add_argument("--check-only", action="store_true",
                    help="只应用 ops 并跑国标校验，不启动 SolidWorks")
    args = ap.parse_args()
    if not args.ops and not args.text:
        ap.error("请用 --ops 或 --text 给出修改内容")

    from core.model_reader import load_instruction_for

    try:
        instr0 = (json.loads(Path(args.instruction).read_text(encoding="utf-8"))
                  if args.instruction else load_instruction_for(args.part))
    except FileNotFoundError as e:
        print(f"❌ {e}")
        return 2
    print(f"[edit] 模型定义: {instr0.get('name')}")

    # ① 得到 ops
    if args.ops:
        try:
            ops = json.loads(Path(args.ops).read_text(encoding="utf-8"))
            if isinstance(ops, dict):
                ops = ops.get("ops") or []
        except Exception as e:                   # noqa: BLE001
            print(f"❌ ops 文件解析失败: {e}")
            return 2
        src = f"ops 文件 {args.ops}"
    else:
        from core.llm_client import edit_instruction
        print(f"[edit] LLM 解析修改要求: {args.text}")
        try:
            data = edit_instruction(instr0, args.text)
        except Exception as e:                   # noqa: BLE001
            print(f"❌ LLM 编辑失败: {e}")
            return 2
        ops = data.get("ops") or []
        src = "LLM"
    print(f"[edit] 编辑操作（来自{src}，共 {len(ops)} 条）:")
    for i, op in enumerate(ops):
        print(f"   {i + 1}. {json.dumps(op, ensure_ascii=False)}")

    # ② 纯函数应用
    from core.editor import apply_ops
    try:
        instr1, log = apply_ops(instr0, ops)
    except InstructionError as e:
        print(f"❌ 编辑操作不合法: {e}")
        return 2
    if not log:
        print("⚠ 没有任何生效的编辑操作")
        return 2
    for line in log:
        print(f"   · {line}")

    # ③ 国标校验
    from validation.engine import validate_compliance
    comp = validate_compliance(instr1)
    print(comp.format_text())
    if not comp.ok:
        print("❌ 编辑后的指令违反国标，已取消建模（原零件未动）")
        return 1

    if args.check_only:
        print("\n（--check-only：到此为止，不启动 SolidWorks）")
        return 0

    # ④ 整树重建（复用 builder：校验→建模→尺寸核验→保存→版本快照）
    try:
        from core.builder import build
        report = build(instr1, out_dir=args.out, visible=not args.no_visible)
    except SchemaError as e:
        print("❌ 编辑后指令未通过 Schema 校验:")
        for msg in e.errors:
            print("   -", msg)
        return 2
    except Exception as e:                       # noqa: BLE001
        print(f"❌ 重建失败: {e}")
        return 1

    print("\n===== 编辑结果 =====")
    print(f"  新零件: {report.get('saved')}")
    dims = report.get("dims_mm") or ()
    if dims:
        print(f"  尺寸: {' x '.join(f'{d:g}' for d in dims)} mm"
              f"{'✅' if report.get('dims_ok') else ' ❌'}")
    if report.get("history"):
        print(f"  版本快照: {report['history']}")
    for w in report.get("warnings") or []:
        print(f"  ⚠ {w}")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
