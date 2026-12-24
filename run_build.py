# -*- coding: utf-8 -*-
"""AI Modeling Robot 一键建模入口。

用法：
  python run_build.py examples/baseplate.json            # 离线指令路径
  python run_build.py --text "生成L型安装底座，长120，宽60，厚度8，底面两个M8通孔"   # LLM 路径（需 .env 密钥）
可选：
  --out DIR        输出目录（默认 output/）
  --no-visible     不显示 SolidWorks 窗口
  --check-only     只跑 Schema + 国标校验，不启动 SolidWorks
  --json-report    把国标合规报告写成 output/<name>.compliance.json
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

_ICON = {"fail": "❌", "warn": "⚠", "pass": "✅", "skip": "⏭"}


def _print_compliance(comp) -> None:
    """comp 是 report["compliance"] 的 dict（阶段 4）。"""
    if not comp:
        return
    s = comp.get("summary") or {}
    state = "✅ 合规" if comp.get("ok") else "❌ 不合规"
    print(f"  国标校验: {state}（通过 {s.get('pass', 0)} / 警告 {s.get('warn', 0)}"
          f" / 不合格 {s.get('fail', 0)}）")
    for f in comp.get("findings") or []:
        if f.get("status") not in ("fail", "warn"):
            continue
        path = f" {f['path']}:" if f.get("path") else ""
        print(f"    {_ICON.get(f.get('status'), '•')} [{f.get('rule_id')}]{path} {f.get('message')}")
        if f.get("clause"):
            print(f"       依据: {f['clause']}")
        if f.get("suggestion"):
            print(f"       建议: {f['suggestion']}")


def _print_report(r: dict) -> None:
    print("\n" + "=" * 56)
    print(f"建模报告：{r.get('name', 'AI模型')}")
    print("=" * 56)
    saved = r.get("saved")
    print(f"  保存: {saved if saved else '未保存'}")
    if r.get("delivery_status"):
        labels = {"accepted": "已通過目前驗收項目", "needs_review": "待複核（僅保存診斷件）",
                  "failed": "未通過驗收"}
        print(f"  驗收狀態: {labels.get(r['delivery_status'], r['delivery_status'])}")
    dims = r.get("dims_mm") or ()
    if dims:
        dims_txt = " x ".join(f"{d:g}" for d in dims)
        print(f"  尺寸核验: {'✅ ' + dims_txt + ' mm' if r.get('dims_ok') else '❌ ' + dims_txt + ' mm'}")
    if r.get("bodies") is not None:
        b = r["bodies"]
        print(f"  实体数: {b}" + ("  ⚠ 多实体，可能有未合并/悬空特征" if b and b > 1 else ""))
    if r.get("holes"):
        print(f"  通孔: {'; '.join(r['holes'])}")
    if r.get("fillets"):
        print(f"  圆角: {', '.join(r['fillets'])}（调用形式 {r.get('fillet_call')}）")
    if r.get("chamfers"):
        print(f"  倒角: {', '.join(r['chamfers'])}")
    if r.get("patterns"):
        print(f"  阵列: {', '.join(r['patterns'])}")
    if r.get("revolves"):
        print(f"  回转/球: {', '.join(r['revolves'])}")
    if r.get("hole_methods"):
        print(f"  孔工艺: {', '.join(r['hole_methods'])}")
    val = r.get("validation") or {}
    _val_msgs = {f"[{f.get('code')}] {f.get('message')}"
                 for f in val.get("findings") or []
                 if f.get("severity") in ("error", "warning")}
    for w in r.get("warnings") or []:
        if w in _val_msgs:          # 已经在“设计意图验证”里逐条打印
            continue
        print(f"  ⚠ {w}")
    if val.get("findings"):
        s = val.get("summary") or {}
        print(f"  设计意图验证: {'✅ 通过' if val.get('ok') else '❌ 未通过'}"
              f"（error {s.get('error', 0)} / warning {s.get('warning', 0)}"
              f" / info {s.get('info', 0)}）")
        for f in val["findings"]:
            if f.get("severity") in ("error", "warning"):
                mark = "❌" if f["severity"] == "error" else "⚠"
                print(f"    {mark} [{f['code']}] {f['message']}")
    hints = r.get("recovery_hints") or []
    if hints:
        print(f"  恢复建议: {len(hints)} 条")
        for h in hints[:5]:
            print(f"    [{h['layer']}] {h['action']}: {h['hint']}")
    _print_compliance(r.get("compliance"))
    if r.get("features"):
        print(f"  特征树: {' → '.join(r['features'])}")
    print(f"  耗时: {r.get('elapsed_s', 0)}s")
    print("=" * 56)


def _write_json_report(report: dict) -> None:
    comp = report.get("compliance")
    if not comp:
        return
    out_dir = Path(report.get("_out_dir") or (PROJECT_ROOT / "output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    name = str(report.get("name") or "model").replace("/", "_").replace("\\", "_")
    path = out_dir / f"{name}.compliance.json"
    path.write_text(json.dumps(comp, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  合规报告: {path}")


def main() -> int:
    ap = argparse.ArgumentParser(description="AI Modeling Robot 一键建模")
    ap.add_argument("json_file", nargs="?", help="建模指令 JSON 文件")
    ap.add_argument("--text", help="自然语言需求（需在 .env 配置 LLM 密钥）")
    ap.add_argument("--schema-version", default="2.0", choices=["1.0", "2.0"],
                    help="--text 生成的指令版本（默认 2.0 特征树）")
    ap.add_argument("--out", default=str(PROJECT_ROOT / "output"))
    ap.add_argument("--no-visible", action="store_true")
    ap.add_argument("--retry", type=int, default=None,
                    help="失败后把错误回喂 LLM 自动修正，最多重试几次（默认：--text 模式 3，JSON 模式 0）")
    ap.add_argument("--check-only", action="store_true",
                    help="只跑 Schema + 国标校验，不启动 SolidWorks")
    ap.add_argument("--json-report", action="store_true", help="输出国标合规 JSON 报告")
    ap.add_argument("--draw", action="store_true",
                    help="建模成功后自动出 GB 工程图（slddrw + PDF）")
    ap.add_argument("--paper", default="A4", choices=["A4", "A3"],
                    help="工程图幅面（默认 A4）")
    ap.add_argument("--drawing-out", default=None,
                    help="工程图输出目录（默认与 --out 相同）")
    ap.add_argument("--preview", action="store_true",
                    help="建模成功后导出 STL 并生成单文件 3D 预览页（output/preview/<零件>/preview.html）")
    ap.add_argument("--resume-checkpoint", help="从 checkpoint.json 的原生副本继续；仅允许修改未完成后缀")
    args = ap.parse_args()
    if not args.json_file and not args.text:
        ap.error("请提供建模指令 JSON 文件，或用 --text 传自然语言需求")
    if args.resume_checkpoint and (args.text or (args.retry or 0) > 0 or args.check_only):
        ap.error("检查点恢复需要 JSON 指令且 --retry 0；不支持 --text/--check-only")

    from core.errors import BuildFailed
    from core.schema import SchemaError

    try:
        if args.text:
            from core.llm_client import text_to_instruction
            print(f"[LLM] 解析需求: {args.text}")
            instr = text_to_instruction(args.text,
                                        schema_version=args.schema_version)
            print("[LLM] 建模指令:")
            print(json.dumps(instr, ensure_ascii=False, indent=2))
        else:
            instr = json.loads(Path(args.json_file).read_text(encoding="utf-8"))
    except SchemaError as e:
        print("❌ 建模指令未通过校验（国标/Schema）:")
        for msg in e.errors:
            print("   -", msg)
        return 2
    except json.JSONDecodeError as e:
        print(f"❌ JSON 解析失败: {e}")
        return 2

    # 只校验：不需要 SolidWorks / pywin32
    if args.check_only:
        from validation.engine import validate_compliance
        comp = validate_compliance(instr)
        print(comp.format_text())
        if args.json_report:
            _write_json_report({"name": instr.get("name") or "model", "compliance": comp.to_dict(),
                                "_out_dir": args.out})
        return 0 if comp.ok else 1

    retries = args.retry if args.retry is not None else (3 if args.text else 0)
    try:
        if retries > 0:
            from core.retry import build_with_retry
            build_fn = None
            if args.preview:
                from core.builder import build as _build
                build_fn = lambda instr, **kw: _build(instr, preview=True, **kw)  # noqa: E731
            report = build_with_retry(instr, max_attempts=retries + 1, build_fn=build_fn,
                                      out_dir=args.out, visible=not args.no_visible)
        else:
            from core.builder import build
            report = build(instr, out_dir=args.out, visible=not args.no_visible,
                           preview=args.preview, resume_from=args.resume_checkpoint)
    except BuildFailed as e:
        print("❌ 重试后仍失败：")
        for h in e.history:
            print(f"   第 {h['attempt']} 次 [{h['stage']}/{h['step']}] {h['message']}")
        return 1
    except SchemaError as e:
        print("❌ 建模指令未通过校验（国标/Schema）:")
        for msg in e.errors:
            print("   -", msg)
        return 2
    except Exception as e:
        print(f"❌ 建模失败: {e}")
        return 1

    _print_report(report)
    if args.json_report:
        report["_out_dir"] = args.out
        _write_json_report(report)

    if args.preview and report.get("ok") and report.get("stl"):
        try:
            sys.path.insert(0, str(PROJECT_ROOT))
            from tools.make_preview import make_preview
            html = make_preview(report["stl"])
            print(f"  3D 预览: {html}")
        except Exception as exc:
            print(f"  ⚠ 3D 预览生成失败: {type(exc).__name__}: {exc}")

    if args.draw:
        if not (report.get("ok") and report.get("saved")):
            print("⚠ 零件未成功保存，跳过出图")
            return 1
        try:
            from drawing.pipeline import draw_from_build_report
            from run_draw import _print_result
            dres = draw_from_build_report(
                report, instr, paper=args.paper,
                out_dir=args.drawing_out or args.out,
                visible=not args.no_visible)
            _print_result(dres)
            if args.json_report:
                dout = Path(args.drawing_out or args.out).resolve()
                dout.mkdir(parents=True, exist_ok=True)
                (dout / f"{dres['name']}.drawing.json").write_text(
                    json.dumps(dres, ensure_ascii=False, indent=2), encoding="utf-8")
            return 0 if dres.get("ok") else 1
        except Exception as exc:
            print(f"❌ 出图失败: {type(exc).__name__}: {exc}")
            return 1

    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
