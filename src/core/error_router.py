# -*- coding: utf-8 -*-
"""错误分级路由（Wave 1 / 优化项 A3）。

把建模/校验失败分成六类，再决定「谁来处理」：

  SCHEMA         指令结构错                → LLM_FIX（回喂修正器）
  GB_RULE        国标合规/尺寸核验不合格    → LLM_FIX（按 findings 定点改）
  API_ARG        SolidWorks API 参数错     → LLM_FIX
  FEATURE_ORDER  特征顺序/依赖错           → LLM_FIX（调整顺序）
  GEOMETRY       几何冲突（自交、零厚度…）  → USER_CONFIRM（提示用户改需求，不烧钱重试）
  ENV_SW         SW 环境/连接/保存问题      → ENV_GUIDE（固定指引，不重试）

core.retry 在每轮失败时调用 classify_and_route()，把 error_kind / route / hint
写进 fix_history，并按 action 决定是否继续 LLM 修正。
"""

from __future__ import annotations

from enum import Enum

ACTION_FIX = "LLM_FIX"
ACTION_CONFIRM = "USER_CONFIRM"
ACTION_ENV = "ENV_GUIDE"

_ENV_KEYS = ("连接", "Connect", "SldWorks", "保存", "SaveAs", "打开零件失败",
             "COM", "CoInitialize", "MemberNotFound", "DISP_E", "卡死")
_GEO_KEYS = ("自交", "零厚度", "轮廓不闭合", "无法创建特征", "Rebuild 失败", "重建失败")
_ORDER_KEYS = ("特征顺序", "先于", "依赖的特征")


class ErrorKind(str, Enum):
    SCHEMA = "SCHEMA"
    GB_RULE = "GB_RULE"
    API_ARG = "API_ARG"
    FEATURE_ORDER = "FEATURE_ORDER"
    GEOMETRY = "GEOMETRY"
    ENV_SW = "ENV_SW"


_ROUTE = {
    ErrorKind.SCHEMA: ACTION_FIX,
    ErrorKind.GB_RULE: ACTION_FIX,
    ErrorKind.API_ARG: ACTION_FIX,
    ErrorKind.FEATURE_ORDER: ACTION_FIX,
    ErrorKind.GEOMETRY: ACTION_CONFIRM,
    ErrorKind.ENV_SW: ACTION_ENV,
}

_HINTS = {
    ErrorKind.GEOMETRY: "几何/工艺冲突：请调整需求中的形状参数（孔位、圆角、槽宽等）；"
                        "这类问题交给 LLM 盲改容易反复，需人工确认。",
    ErrorKind.ENV_SW: "SolidWorks 环境/保存问题：请确认 SW 已启动、无弹窗占用、"
                      "输出路径可写后重跑；重试指令没有意义。",
    ErrorKind.FEATURE_ORDER: "特征顺序问题：修改指令中特征的出现顺序后重试。",
}


def classify(err: dict) -> ErrorKind:
    """把 retry 的一轮失败 {stage, step, message, sw_detail} 分类。"""
    stage = str(err.get("stage", ""))
    step = str(err.get("step", ""))
    text = f"{step} {err.get('message', '')}"
    if stage == "schema":
        return ErrorKind.SCHEMA
    if stage == "check" and "国标" in step:
        return ErrorKind.GB_RULE
    if any(k in text for k in _ENV_KEYS):
        return ErrorKind.ENV_SW
    if any(k in text for k in _ORDER_KEYS):
        return ErrorKind.FEATURE_ORDER
    if any(k in text for k in _GEO_KEYS):
        return ErrorKind.GEOMETRY
    if stage == "check":
        return ErrorKind.GB_RULE        # 尺寸核验不符等，仍走指令修正
    return ErrorKind.API_ARG            # build / unknown 默认按 API 参数错


def route(kind: ErrorKind) -> dict:
    action = _ROUTE[kind]
    return {"action": action, "hint": _HINTS.get(kind, "")}


def classify_and_route(err: dict) -> dict:
    """返回可并入 history 的路由信息 dict。"""
    kind = classify(err)
    r = route(kind)
    return {"error_kind": kind.value, "route": r["action"]}
