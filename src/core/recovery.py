# -*- coding: utf-8 -*-
"""Recovery Planner（恢复规划器）。

优化方案的第五层。核心原则：

    AI 可以提出修复计划，但不能在缺乏约束的情况下自由修改**已验证通过**的
    上游特征。

本模块只做判定和规划，不直接改模型：

1. 把失败按四层分类：
       L1 特征树规划错误（依赖/引用目标/顺序）
       L2 COM 引用与选择错误（选面/选边失败）
       L3 几何求解失败（圆角构造不出、切除不相交、零厚度）
       L4 特征成功但结果不符设计（尺寸/实体数/碎面/薄片面）
       ENV SolidWorks 环境/保存问题
2. 给出允许的动作与回退边界：`do_not_modify` 是失败点之前已经验证过的特征；
3. 输出可读的恢复步骤（先试局部重绑，再考虑重排/跳过细节，最后才动上游）。

它和 `error_router` 的分工：`error_router` 决定"是否回喂 LLM"，
`recovery` 决定"这是哪一层、下一步该做什么、哪些特征不能碰"。
"""
from __future__ import annotations

import re

LAYER_PLAN = "L1"
LAYER_REF = "L2"
LAYER_GEOM = "L3"
LAYER_INTENT = "L4"
LAYER_ENV = "ENV"

_ENV_KEYS = ("连接", "SldWorks", "COM", "MemberNotFound", "DISP_E",
             "保存失败", "SaveAs", "打开零件失败", "卡死", "CoInitialize",
             "服务器出现意外情况")
_SCHEMA_KEYS = ("指令校验", "国标校验", "schema", "指令结构")
_PLAN_KEYS = ("依赖", "特征顺序", "不在前面", "缺少特征", "编译", "不存在",
              "面引用目标", "阵列种子")
_REF_KEYS = ("选面失败", "选择基准面失败", "选择失败", "没有找到边",
             "圆边未找到", "SelectByID", "面引用选面", "孔起始面选择失败",
             "两个视角均选面失败", "匹配不完整", "没有几何状态", "无法解析")
_GEOM_KEYS = ("无法创建特征", "零厚度", "自交", "重建失败", "Rebuild 失败",
              "切除失败", "拉伸失败", "回转失败", "圆角无法", "倒角失败",
              "返回空", "几何")
_INTENT_KEYS = ("包围盒", "实体数", "尺寸核验", "薄片面", "碎面", "孔位",
                "不符合", "多实体", "悬空", "未合并")

_ACTION = {
    LAYER_PLAN: "recompile",
    LAYER_REF: "rebind",
    LAYER_GEOM: "adjust_parameter",
    LAYER_INTENT: "rebuild",
    LAYER_ENV: "abort",
}


def _kind(text: str) -> str:
    if "零厚度" in text:
        return "ZERO_THICKNESS"
    if "自交" in text:
        return "SELF_INTERSECTION"
    if "没有找到边" in text or "圆边未找到" in text or "匹配不完整" in text:
        return "EDGE_NOT_FOUND"
    if "选面失败" in text or "选择失败" in text or "SelectByID" in text:
        return "FACE_SELECT_FAILED"
    if "包围盒" in text:
        return "DIM_MISMATCH"
    if "实体数" in text or "多实体" in text or "未合并" in text or "悬空" in text:
        return "BODY_COUNT"
    if "薄片面" in text:
        return "SLIVER_FACE"
    if "碎面" in text:
        return "CYLINDER_FRAGMENTED"
    if "孔位" in text:
        return "HOLE_POSITION"
    return "UNKNOWN"


def classify_failure(step: str = "", message: str = "", *,
                     stage: str = "build", op: str | None = None) -> dict:
    """失败 → 层级 + 动作 + 是否允许局部重试。

    `step` 是建模步骤名（如 "features[3]/H1 孔"），`message` 是异常文本。
    """
    text = f"{step} {message}"
    if stage == "schema" or any(k in text for k in _SCHEMA_KEYS):
        layer, kind = LAYER_PLAN, "SCHEMA"
    elif any(k in text for k in _ENV_KEYS):
        layer, kind = LAYER_ENV, "ENVIRONMENT"
    elif any(k in text for k in _PLAN_KEYS):
        layer, kind = LAYER_PLAN, _kind(text) if _kind(text) != "UNKNOWN" else "PLAN"
    elif any(k in text for k in _REF_KEYS):
        layer, kind = LAYER_REF, _kind(text)
    elif any(k in text for k in _INTENT_KEYS):
        layer, kind = LAYER_INTENT, _kind(text)
    elif any(k in text for k in _GEOM_KEYS):
        layer, kind = LAYER_GEOM, _kind(text)
    elif stage == "check":
        layer, kind = LAYER_INTENT, _kind(text)
    else:
        layer, kind = LAYER_GEOM, _kind(text)

    detail_op = str(op or "").lower() in ("fillet", "chamfer")
    if layer == LAYER_ENV:
        retryable, requires_instruction_change = False, False
    elif layer == LAYER_PLAN:
        retryable, requires_instruction_change = False, True
    elif layer == LAYER_REF:
        retryable, requires_instruction_change = True, False
    elif layer == LAYER_GEOM:
        retryable, requires_instruction_change = detail_op, not detail_op
    else:                                   # L4
        retryable, requires_instruction_change = True, False

    return {
        "layer": layer,
        "kind": kind,
        "action": _ACTION[layer],
        "retryable": retryable,
        "requires_instruction_change": requires_instruction_change,
        "op": op,
        "step": step,
        "hint": _HINTS.get((layer, kind)) or _HINTS.get((layer, None), ""),
    }


_HINTS = {
    (LAYER_ENV, None): "先检查 SolidWorks 是否在运行、有没有模态弹窗、输出文件是否被占用；"
                       "环境问题重试指令没有意义。",
    (LAYER_PLAN, None): "这是特征树/依赖问题：修指令（引用目标、顺序、合并方式），"
                        "不要改几何尺寸。",
    (LAYER_REF, "EDGE_NOT_FOUND"): "按几何语义重新解析边集合；仍找不到时，"
                                   "该细节特征可跳过并标注（不要缩小半径碰运气）。",
    (LAYER_REF, "FACE_SELECT_FAILED"): "换一个面上备用点/视角重新选面；"
                                       "确认目标特征已经生成且没有被完全切掉。",
    (LAYER_REF, None): "重新绑定语义引用：从目标特征参数重新解析面/边，"
                       "不要沿用上一次的拓扑选择。",
    (LAYER_GEOM, None): "几何求解失败：检查半径/距离是否超过相邻厚度、"
                        "切除是否与材料相交；细节特征可降级或跳过，主体特征需人工确认。",
    (LAYER_INTENT, "BODY_COUNT"): "检查 merge:false 是否误用；对平底贴曲面的加料启用"
                                  "先埋后接（embed），再核对实体数。",
    (LAYER_INTENT, "DIM_MISMATCH"): "核对指令尺寸与最终包围盒；确认没有特征被跳过或重排后失效。",
    (LAYER_INTENT, "SLIVER_FACE"): "启用先埋后接、检查近相切交接；必要时调整交接尺寸。",
    (LAYER_INTENT, None): "结果不符合设计意图：先核对关键尺寸/孔位/实体数，"
                          "再决定局部重建，不要盲目改上游已通过的特征。",
}


def _recovery_steps(layer: str, kind: str, op: str | None) -> list:
    detail = str(op or "").lower() in ("fillet", "chamfer")
    if layer == LAYER_ENV:
        return ["确认 SolidWorks 进程与文档状态", "关闭模态弹窗/释放输出文件后重跑"]
    if layer == LAYER_PLAN:
        return ["重新编译特征图并定位缺失/前向依赖",
                "必要时调整指令中的引用目标或特征顺序"]
    if layer == LAYER_REF:
        if kind == "EDGE_NOT_FOUND":
            return ["按目标特征的几何语义重新枚举边（find_edges_at_z / find_vertical_edges）",
                    "检查目标特征是否被后续切除改变拓扑",
                    "仍失败则跳过该细节特征并在报告标注"]
        return ["换面上备用点/正对视角重新选面",
                "确认目标面仍属于当前实体且未被完全切除",
                "必要时改用具名/参数化基准面引用"]
    if layer == LAYER_GEOM:
        if detail:
            return ["检查半径/倒角距离与相邻厚度、相邻特征的关系",
                    "确认边集合完整且没有相切退化",
                    "降级为跳过该细节特征（需在报告中标注）"]
        return ["检查轮廓是否自交/零厚度",
                "检查切除方向与材料是否相交",
                "必要时重排该特征到更合适的层"]
    if layer == LAYER_INTENT:
        if kind == "BODY_COUNT":
            return ["核对 merge:false 声明与实体数",
                    "对部分接触的加料启用 embed 先埋后接",
                    "整树重编译并复验"]
        if kind == "DIM_MISMATCH":
            return ["核对指令尺寸与期望包围盒",
                    "检查是否有特征被跳过/失败后仅告警",
                    "复验关键尺寸"]
        return ["核对孔位/半径与圆柱面",
                "检查薄片面与圆柱碎面",
                "局部重建受影响的特征分支"]
    return ["人工确认设计意图"]


def plan_recovery(failure, *, plan: dict | None = None) -> dict:
    """给一次失败生成恢复计划。

    `failure` 可以是 `classify_failure` 的结果或 BuildError/Exception。
    """
    if isinstance(failure, dict):
        if "layer" in failure and "kind" in failure:
            info = dict(failure)             # 已经是 classify_failure 的结果
        else:                                 # retry 的原始错误记录
            info = classify_failure(
                failure.get("step", "") or "",
                failure.get("message", "") or "",
                stage=failure.get("stage", "build"),
                op=failure.get("op"))
            if failure.get("feature"):
                info["feature"] = failure["feature"]
    else:
        info = classify_failure(
            getattr(failure, "step", "") or "",
            str(failure),
            stage="build")

    plan = plan or {}
    fid = info.get("feature") or None
    if not fid and isinstance(failure, dict):
        fid = failure.get("feature") or None
    seq = plan.get("seq") or {}
    if not fid and info.get("step"):
        # 从 "features[3]/H1 ..." 之类步骤名里尽力提取特征 id
        step = str(info["step"])
        m = re.search(r"/([A-Za-z0-9_.\-]+)", step)
        if m and m.group(1) in seq:
            fid = m.group(1)
        if not fid:
            for known in seq:
                if known and known in step:
                    fid = known
                    break
    do_not_modify = []
    if fid in seq and info["layer"] in (LAYER_REF, LAYER_GEOM):
        idx = seq[fid]
        do_not_modify = [k for k, v in seq.items() if v < idx]

    out = dict(info)
    out.update({
        "feature": fid,
        "do_not_modify": do_not_modify,
        "steps": _recovery_steps(info["layer"], info["kind"], info.get("op")),
    })
    return out


def hints_for_warnings(warnings: list) -> list:
    """把可行动的执行期 warning 变成恢复提示（纯告警不产生噪声）。"""
    actionable = ("没有找到边", "选面失败", "部分接触", "薄片面", "实体数",
                  "跳过", "失败", "未找到", "不相交", "楔形缝")
    out = []
    for w in warnings or []:
        text = str(w)
        if not any(k in text for k in actionable):
            continue
        info = classify_failure("", text, stage="build")
        out.append({
            "warning": text,
            "layer": info["layer"],
            "kind": info["kind"],
            "action": info["action"],
            "hint": info["hint"],
        })
    return out
