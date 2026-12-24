# -*- coding: utf-8 -*-
"""Design Intent IR（设计意图中间表示）。

优化方案（`优化方案/优化1.txt`）的第一层：在 Schema 和 SolidWorks 之间放一份
**可序列化、可审查的建模计划**。它不参与几何计算，只回答：

    每个特征要建什么、依赖谁、建之前必须满足什么、建完怎么验收。

与拓扑引用的关系
----------------
IR 里**不保存 SolidWorks 的持久 ID / 面序号 / 边序号**。引用写成
`{"type": "face", "target": "F2", "kind": "top", "semantic_role": "boss.top"}`，
执行时由 `references.resolve_face` 根据目标特征参数（轮廓包围盒 + z 范围）
重新解析成当前模型里的具体面。特征重建后引用自动重绑，不会因为面序号变化
选错对象——这就是方案里“特征语义与拓扑引用分离”。

字段
----
每个 feature 节点：

    id / op / layer / role          身份与在特征树中的层
    depends_on                      必须先建的特征 id
    refs                            面/边集合/阵列种子的语义引用
    params                          规范化后的全部几何参数
    preconditions / postconditions  静态前置条件与建后断言（字符串代码）
    acceptance                      可机器核对的验收项

整份 IR 还会带模型级验收：实体数、包围盒、体积、特征数。
"""
from __future__ import annotations

import json
from pathlib import Path

try:                                    # sys.path 指向 src/
    from core import feature_layering as layering
except ImportError:                     # 从项目根 import src...
    from . import feature_layering as layering

IR_VERSION = "1.0"

# op → 设计意图角色（可被 feature.intent.role 覆盖）
_DEFAULT_ROLE = {
    "extrude": "body",
    "revolve": "body",
    "sphere": "body",
    "sweep": "body",
    "loft": "body",
    "helix": "body",
    "angled": "body",
    "sheet_metal_base": "body",
    "shaft_undercut": "cut",
    "rib": "rib",
    "cut": "cut",
    "shell": "shell",
    "mirror": "mirror",
    "hole": "hole",
    "fillet": "fillet",
    "chamfer": "chamfer",
    "pattern": "pattern",
}

_BODY_OPS = ("extrude", "revolve", "sphere", "sweep", "loft", "helix", "angled", "sheet_metal_base")
_DETAIL_OPS = ("fillet", "chamfer")


def _intent(f: dict) -> dict:
    it = f.get("intent")
    return it if isinstance(it, dict) else {}


def default_role(f: dict) -> str:
    """按 op + 面引用/合并方式推导语义角色。"""
    op = str(f.get("op") or "")
    if op == "extrude":
        if f.get("on"):
            return "boss"
        if f.get("merge") is False:
            return "base_body"
        return "body"
    if op in ("helix", "angled") and str(f.get("mode") or "").lower() == "cut":
        return "cut"
    return _DEFAULT_ROLE.get(op, op or "unknown")


def feature_role(f: dict) -> str:
    """显式 intent.role 优先，其次按 op 推导。"""
    it = _intent(f)
    return str(it.get("role") or f.get("role") or default_role(f))


def feature_layer(f: dict, by_id: dict | None = None) -> int:
    return layering.feature_layer(f, by_id or {})


def feature_refs(f: dict, roles: dict | None = None) -> list:
    """把特征里的各种目标改写成**语义引用**（不含 SW 拓扑编号）。"""
    roles = roles or {}
    refs = []
    for tid in f.get("after", []):
        refs.append({"type": "execution_dependency", "target": tid,
                     "semantic_role": f"build_after:{tid}"})
    on = f.get("on")
    if isinstance(on, dict):
        tid = str(on.get("target"))
        kind = str(on.get("kind"))
        it = _intent(f)
        refs.append({
            "type": "face",
            "target": tid,
            "kind": kind,
            "semantic_role": str(it.get("semantic_role")
                                 or f"{roles.get(tid, 'feature')}.{kind}"),
        })
    if f.get("op") in _DETAIL_OPS:
        target = str(f.get("target") or "")
        tid, _, selector = target.partition(".")
        refs.append({
            "type": "edge_set",
            "target": tid or None,
            "selector": selector or "vertical_corners",
            "semantic_role": f"{roles.get(tid, 'feature')}.{selector or 'edges'}",
        })
    if f.get("op") == "pattern":
        for sid in f.get("source") or []:
            refs.append({
                "type": "source_feature",
                "target": str(sid),
                "semantic_role": f"pattern_seed:{sid}",
            })
    if f.get("op") == "shell":
        for rf in f.get("open_faces") or []:
            if isinstance(rf, dict) and rf.get("target"):
                refs.append({
                    "type": "face",
                    "target": str(rf["target"]),
                    "kind": str(rf["kind"]),
                    "semantic_role": f"shell_open:{rf['target']}.{rf['kind']}",
                })
    if f.get("op") == "mirror":
        mp = f.get("mirror_plane")
        if isinstance(mp, dict) and mp.get("target"):
            refs.append({
                "type": "face",
                "target": str(mp["target"]),
                "kind": str(mp["kind"]),
                "semantic_role": f"mirror_plane:{mp['target']}.{mp['kind']}",
            })
        for sid in f.get("source") or []:
            refs.append({
                "type": "source_feature",
                "target": str(sid),
                "semantic_role": f"mirror_source:{sid}",
            })
    return refs


def feature_dependencies(f: dict, by_id: dict | None = None) -> list:
    """必须先执行的特征 id（去重、保持顺序、排除自己）。

    `by_id` 提供时只保留真实存在的特征：`fillet.target` 允许写
    `base.vertical_corners` 这类"第一个实体"的缺省目标，它不是特征 id。
    """
    deps = []
    for r in feature_refs(f):
        tid = r.get("target")
        if not tid or tid == f.get("id") or tid in deps:
            continue
        if by_id is not None and tid not in by_id:
            continue
        deps.append(tid)
    return deps


def _preconditions(f: dict) -> list:
    pres = []
    op = f.get("op")
    if op in _BODY_OPS:
        pres += ["profile_closed", "profile_area_positive"]
        if op == "revolve":
            pres.append("profile_not_crossing_axis")
    if f.get("on"):
        pres += ["target_feature_exists", "target_is_extrude", "face_resolvable"]
    if op == "hole":
        pres += ["target_face_resolvable", "positions_within_face"]
        if f.get("type") == "counterbore":
            pres.append("counterbore_diameter_gt_hole")
        if f.get("type") == "threaded":
            pres.append("tap_drill_available")
    if op == "fillet":
        pres += ["target_feature_exists", "edge_set_resolvable", "radius_feasible"]
    if op == "chamfer":
        pres += ["target_feature_exists", "edge_set_resolvable", "distance_feasible"]
    if op == "pattern":
        pres += ["source_feature_exists", "source_before_pattern"]
    if op == "cut":
        pres.append("cut_intersects_material")
    return pres


def _postconditions(f: dict) -> list:
    posts = ["feature_created", "no_feature_error"]
    if f.get("op") in _BODY_OPS:
        posts.append("body_count_unchanged_or_declared")
    if f.get("op") in _DETAIL_OPS:
        posts.append("critical_dimensions_unchanged")
    if (f.get("profile") or {}).get("type") == "path":
        posts.append("native_profile_segments_match")
    return posts


def _acceptance(f: dict) -> list:
    """每个特征的可核对验收项（validator 会用其中的一部分）。"""
    op = f.get("op")
    out = []
    profile = f.get("profile") or {}
    if profile.get("type") == "path":
        out.append({"metric": "native_arc_count", "op": "eq",
                    "value": sum(s["type"] == "arc" for s in profile["segments"])})
    if op == "hole":
        out.append({"metric": "hole_count", "op": "eq",
                    "value": len(f.get("positions") or []),
                    "positions": f.get("positions") or []})
        out.append({"metric": "hole_diameter_mm", "op": "eq",
                    "value": float(f.get("diameter") or 0.0)})
    elif op == "extrude":
        out.append({"metric": "bbox_depth_mm", "op": "eq",
                    "value": float(f.get("depth") or 0.0)})
    elif op in ("fillet", "chamfer"):
        out.append({"metric": "detail_feature_count", "op": "eq", "value": 1,
                    "target": f.get("target")})
    elif op == "pattern":
        out.append({"metric": "pattern_instance_count", "op": "eq",
                    "value": int(f.get("count") or 0)})
    elif op == "revolve":
        out.append({"metric": "revolve_angle_deg", "op": "eq",
                    "value": float(f.get("angle") or 360.0)})
    elif op == "sphere":
        out.append({"metric": "sphere_diameter_mm", "op": "eq",
                    "value": float(f.get("diameter") or 0.0)})
    return out


def expected_body_count(features: list) -> int:
    """按 merge 语义估算实体数。

    - merge:false 的实体特征各自成一个**独立实体**；
    - mirror_body=true 且 merge=false 时会多出一个镜像独立实体；
    - 没有任何 merge:false 时，整个零件就是 1 个实体。
    """
    separate = sum(1 for f in features
                   if f.get("op") in _BODY_OPS and str(f.get("mode") or "add").lower() != "cut"
                   and f.get("merge") is False)
    count = max(1, separate)
    for f in features:
        if f.get("op") == "mirror" and f.get("mirror_body") and f.get("merge") is False:
            count += 1
    return count


def build_intent(norm: dict, *, comp=None, plan=None) -> dict:
    """规范化指令 → Design Intent IR。

    `comp` 是可选的国标校验结果；只取摘要，避免把大报告塞进 IR。
    `plan` 是 `compiler.compile_plan` 的结果；提供时补上执行顺序与包围盒。
    """
    features = list(norm.get("features") or [])
    by_id = {str(f.get("id")): f for f in features}
    roles = {fid: feature_role(f) for fid, f in by_id.items()}

    nodes = []
    for i, f in enumerate(features):
        fid = str(f.get("id"))
        params = {k: v for k, v in f.items()
                  if k not in ("id", "op", "role", "intent", "on")}
        nodes.append({
            "id": fid,
            "op": f.get("op"),
            "index": i,
            "layer": feature_layer(f, by_id),
            "role": roles[fid],
            "depends_on": feature_dependencies(f, by_id),
            "refs": feature_refs(f, roles),
            "params": params,
            "preconditions": _preconditions(f),
            "postconditions": _postconditions(f),
            "acceptance": _acceptance(f),
            "critical": bool(_intent(f).get("critical", False)),
        })

    acceptance = {
        "bodies": expected_body_count(features),
        "feature_count": len(features),
        "volume_mm3": {"op": "gt", "value": 0.0},
    }
    if plan:
        if plan.get("expected_dims_mm"):
            acceptance["dims_mm"] = list(plan["expected_dims_mm"])
        if plan.get("checkpoints"):
            acceptance["checkpoints"] = [c.get("label") for c in plan["checkpoints"]]
    if comp is not None:
        s = getattr(comp, "summary", None)
        if callable(s):
            try:
                acceptance["gb"] = s()
            except Exception:
                pass
        acceptance["gb_ok"] = bool(getattr(comp, "ok", True))

    return {
        "ir_version": IR_VERSION,
        "name": norm.get("name") or "AI模型",
        "unit": "mm",
        "source_schema": str(norm.get("version") or ""),
        "features": nodes,
        "acceptance": acceptance,
        "review_reasons": list(norm.get("review_reasons") or []),
        "requirements_id": norm.get("requirements_id"),
    }


def save_intent(intent: dict, path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(intent, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
