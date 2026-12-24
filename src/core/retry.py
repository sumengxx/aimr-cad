# -*- coding: utf-8 -*-
"""错误回读重试：建模失败 → 把「哪一步、什么错」回喂 LLM → 拿修正指令 → 重试。

为什么需要（阶段 2 计划里的第 4 条）：LLM 生成的指令不可能一次就对，
但它的错误大多是**可修正的语义错误**（孔位越界、圆角半径不在推荐系列、
把矩形写成 polygon 等）。把结构化错误回喂一次，往往就能自愈；
而"报错就停"会让人以为系统坏了。

设计取舍：
- **只重试可修正的错误**：schema 校验失败、建模步骤失败、尺寸核验不符。
  连不上 SolidWorks / 保存失败这类环境问题**不重试**（重试也没用，还白花钱）。
- **每次尝试的记录都留下**（`history`），失败时一并抛出，便于人看。
- `build_fn` / `fixer` 可注入 —— 离线测试因此不需要 SolidWorks，也不需要 LLM。
"""
from __future__ import annotations

import json

from .errors import BuildError, BuildFailed
from .error_router import ACTION_FIX, classify_and_route
from .recovery import plan_recovery
from .schema import SchemaError, validate_instruction


def _enrich_recovery(err: dict, instr: dict) -> dict:
    """把失败层级、恢复步骤和"不可随意改的上游特征"附到回喂信息里。

    这里不硬性阻止 LLM 改上游特征（有时确实是上游尺寸错），但把边界写进
    错误对象，让修正器和人都能看到：失败点之前已经验证过的特征清单。
    """
    plan = {}
    try:
        from .compiler import compile_plan
        plan = compile_plan(validate_instruction(instr, strict=False))
    except Exception:
        plan = {}
    rec = plan_recovery(err, plan=plan)
    err.update(layer=rec["layer"], recovery=rec,
               protected_features=rec.get("do_not_modify") or [])
    return err


def _default_build(*args, **kwargs):
    """惰性导入：不让 retry 模块在 import 期就拉起 COM 依赖。"""
    from .builder import build
    return build(*args, **kwargs)


def _default_fixer(*args, **kwargs):
    from .llm_client import fix_instruction
    return fix_instruction(*args, **kwargs)

# 这几种异常重试没有意义（环境问题，不是指令问题）
_NO_RETRY = ("连接", "Connect", "SldWorks", "保存", "SaveAs")


def _is_retryable(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}"
    return not any(k in text for k in _NO_RETRY)


def _fix_or_stop(fixer, instruction, err, history):
    """调用修正器；**修正结果与原来完全一样就止损** —— 再试只会白烧钱。"""
    fixed = fixer(instruction, err)
    if instruction.get("requirements_id"):
        fixed = {**fixed, "requirements_id": instruction["requirements_id"]}
    # A fixer may repair geometry, but cannot erase recorded acceptance gaps.
    if instruction.get("review_reasons"):
        fixed = {**fixed, "review_reasons": list(dict.fromkeys(
            instruction["review_reasons"] + list(fixed.get("review_reasons") or [])))}
    if err.get("stage") != "schema":
        def details(instr):
            if instr.get("version") == "2.0":
                return {f["id"]: (f["op"], f.get("radius"), f.get("distance"), f.get("angle"),
                                  f.get('target') or 'base.vertical_corners',
                                  f.get('edge_kind','all'),f.get('expected_edges'))
                        for f in instr.get("features", [])
                        if f.get("op") in ("fillet", "chamfer")}
            return {str(i): ("fillet", f.get("radius"))
                    for i, f in enumerate(instr.get("fillets", []))}
        requested, proposed = details(instruction), details(fixed)
        if any(proposed.get(key) != value for key, value in requested.items()):
            raise BuildFailed(history + [{**err, "message":
                "修正器更改或刪除了指定圓角／倒角尺寸，已停止自動降級；請保留原要求修復建模策略"}])
        fixed_by_id={f.get('id'):f for f in fixed.get('features',[])}
        if any(f.get('thread_depth') is not None and
               fixed_by_id.get(f.get('id'),{}).get('thread_depth')!=f['thread_depth']
               for f in instruction.get('features',[]) if f.get('op')=='hole'):
            raise BuildFailed(history+[{**err,'message':'修正器更改或删除了指定螺纹深度，已停止自动降级'}])
    if json.dumps(fixed, sort_keys=True, ensure_ascii=False) ==             json.dumps(instruction, sort_keys=True, ensure_ascii=False):
        raise BuildFailed(history + [{**err, "message": err.get("message", "") +
                                      "（修正器返回了完全相同的指令，停止重试）"}])
    return fixed


def build_with_retry(instr: dict, *, max_attempts: int = 3,
                     build_fn=None, fixer=None,
                     out_dir=None, visible: bool = True) -> dict:
    """执行建模；失败就把错误回喂 LLM 再试，最多 max_attempts 次。

    返回的 report 会多两个字段：`attempts`（实际尝试次数）、
    `fix_history`（每次失败的结构化记录，成功时也会有前几次）。
    全部失败抛 `BuildFailed`（带 history）。
    """
    build_fn = build_fn or _default_build
    fixer = fixer or _default_fixer
    max_attempts = max(1, int(max_attempts))

    history: list[dict] = []
    current = instr
    previous = None            # 上一轮喂进去的指令（JSON 文本），用于"没变化就止损"

    for attempt in range(1, max_attempts + 1):
        # ① 先过 schema/国标校验
        try:
            norm = validate_instruction(current, strict=False)
        except SchemaError as exc:
            err = {"stage": "schema", "step": "指令校验",
                   "message": "；".join(exc.errors), "sw_detail": {}}
            err.update(classify_and_route(err))
            _enrich_recovery(err, current)
            history.append({"attempt": attempt, **err})
            if attempt >= max_attempts or err["route"] != ACTION_FIX:
                raise BuildFailed(history) from exc
            current = _fix_or_stop(fixer, current, err, history)
            continue

        # ② 再建模
        try:
            report = build_fn(norm, out_dir=out_dir, visible=visible)
        except BuildError as exc:
            err = {"stage": "build", "step": exc.step,
                   "message": str(exc), "sw_detail": exc.sw_detail}
            err.update(classify_and_route(err))
            _enrich_recovery(err, current)
            history.append({"attempt": attempt, **err})
            if attempt >= max_attempts or err["route"] != ACTION_FIX:
                raise BuildFailed(history) from exc
            current = _fix_or_stop(fixer, norm, err, history)
            continue
        except Exception as exc:                    # noqa: BLE001
            err = {"stage": "unknown", "step": "未知",
                   "message": f"{type(exc).__name__}: {exc}", "sw_detail": {}}
            err.update(classify_and_route(err))
            _enrich_recovery(err, current)
            history.append({"attempt": attempt, **err})
            if attempt >= max_attempts or err["route"] != ACTION_FIX:
                raise BuildFailed(history) from exc
            current = _fix_or_stop(fixer, norm, err, history)
            continue

        # ③ 国标校验不合格，或建出来了但尺寸核验不符 —— 都算失败，可修正
        if not report.get("ok"):
            validation = report.get("validation") or {}
            if (report.get("delivery_status") == "needs_review"
                    or validation.get("status") == "unverified"):
                # Missing observations/known simplifications are not permission to change dimensions.
                report["attempts"] = attempt
                report["fix_history"] = history
                return report
            comp = report.get("compliance") or {}
            if report.get("blocked_by") == "compliance":
                step = "国标校验"
                fails = [f"[{f.get('rule_id')}] {(f.get('clause') or '')} {f.get('message')}"
                         for f in comp.get("findings", []) if f.get("status") == "fail"]
                message = "；".join(fails or ["国标校验不合格"])
            else:
                step = "尺寸核验"
                message = "；".join(report.get("warnings") or ["尺寸不符"])
            err = {"stage": "check", "step": step, "message": message,
                   "sw_detail": {"dims_mm": report.get("dims_mm"),
                                 **({"compliance": comp} if comp else {})}}
            err.update(classify_and_route(err))
            _enrich_recovery(err, current)
            history.append({"attempt": attempt, **err})
            if attempt >= max_attempts or err["route"] != ACTION_FIX:
                report["attempts"] = attempt
                report["fix_history"] = history
                return report          # 交回报告让人看，不抛
            current = _fix_or_stop(fixer, norm, err, history)
            continue

        report["attempts"] = attempt
        report["fix_history"] = history
        return report

    raise BuildFailed(history)
