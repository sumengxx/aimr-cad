# -*- coding: utf-8 -*-
"""建模指令增量编辑器（Wave 3 / C2）。纯函数、离线可测。

apply_ops(instr, ops) → (新指令, 应用日志)。所有越界/非法 op 抛 InstructionError；
应用后的新指令仍要过 schema.validate_instruction + 国标校验（越界孔位等会被
校验引擎拦下，而不是带病建模）。

ops 目录：
  set            {"op":"set","path":"base_feature.depth","value":10}   白名单字段
  set_profile    {"op":"set_profile","w":130,"h":65,"x":0,"y":0}        rect 尺寸
  set_hole       {"op":"set_hole","index":0,"pos":[20,20],"spec":"M8"}
  add_hole       {"op":"add_hole","spec":"M8","pos":[60,30],"fit":"medium"}
  remove_hole    {"op":"remove_hole","index":1}
  set_fillet     {"op":"set_fillet","index":0,"radius":6,"edges":"vertical_corners"}
  add_fillet     {"op":"add_fillet","radius":3}
  remove_fillet  {"op":"remove_fillet","index":0}
  set_cut        {"op":"set_cut","index":0,"through_all":true,"depth":4,"profile":{...}}
  add_cut        {"op":"add_cut","profile":{...},"through_all":true}
  remove_cut     {"op":"remove_cut","index":0}

Schema v2（version 2.0，按特征 id 定位；也接受 index）：
  set_feature    {"op":"set_feature","id":"F1","values":{"depth":12}}
                 （也可平铺：{"op":"set_feature","id":"H1","positions":[[20,20]]}）
  set_profile    {"op":"set_profile","id":"F2","w":80,"h":50}
  set_hole       {"op":"set_hole","id":"H1","diameter":13,"type":"counterbore",
                  "cb_diameter":32,"cb_depth":3}
  set_chamfer    {"op":"set_chamfer","id":"C1","distance":2,"angle":45}
  set_pattern    {"op":"set_pattern","id":"P1","count":4,"spacing":15}
  set_revolve    {"op":"set_revolve","id":"R1","angle":180,"axis":"y"}
  set_sphere     {"op":"set_sphere","id":"S1","diameter":8,"center":[10,10]}
  add_feature    {"op":"add_feature","feature":{"id":"H9","op":"hole",...}}
  remove_feature {"op":"remove_feature","id":"C2"}

v2 的字段白名单按特征 op 区分（`_V2_FEATURE_FIELDS`）；改完后仍要过
schema + 国标校验，引用不存在/前向引用等由校验器拦下。
"""

from __future__ import annotations

import copy

try:
    from core.errors import InstructionError
except ImportError:                          # 从项目根 import src.core...
    from src.core.errors import InstructionError

# set 允许的点路径（防 LLM 把整个结构改坏）
_SET_OK = {
    "name", "base_feature.depth", "base_feature.plane",
    "base_feature.profile.x", "base_feature.profile.y",
    "base_feature.profile.w", "base_feature.profile.h",
    "drawing.paper", "drawing.material", "drawing.drawing_no",
    "drawing.designer", "drawing.date", "drawing.mode",
}


def _set_path(instr: dict, path: str, value) -> None:
    keys = path.split(".")
    cur = instr
    for k in keys[:-1]:
        if not isinstance(cur, dict) or k not in cur:
            raise InstructionError(f"路径不存在: {path}")
        cur = cur[k]
    last = keys[-1]
    if not isinstance(cur, dict) or last not in cur:
        raise InstructionError(f"字段不存在: {path}")
    cur[last] = value


def _holes(instr: dict) -> list:
    return instr.setdefault("base_feature", {}).setdefault("holes", [])


def _fillets(instr: dict) -> list:
    return instr.setdefault("fillets", [])


def _cuts(instr: dict) -> list:
    return instr.setdefault("cuts", [])


def _check_idx(seq: list, i, what: str) -> None:
    if not isinstance(i, int) or isinstance(i, bool) or i < 0 or i >= len(seq):
        raise InstructionError(f"{what} 下标越界: {i!r}（共 {len(seq)} 项）")


# ------------------------------------------------------------------ Schema v2

# 每个特征 op 允许通过 set_feature 改的字段（防止 LLM 把结构改坏）
_V2_FEATURE_FIELDS = {
    "extrude": {"depth", "start_offset", "draft_angle", "merge", "profile",
                "plane", "tilt_angle", "tilt_axis", "reverse"},
    "cut": {"through", "through_all", "depth", "draft_angle", "profile",
            "plane", "start_offset", "reverse"},
    "hole": {"type", "diameter", "spec", "fit", "positions", "through", "depth",
             "cb_diameter", "cb_depth", "cs_diameter", "cs_angle",
             "cosmetic_thread", "thread_diameter", "thread_standard", "reverse"},
    "fillet": {"radius", "target"},
    "chamfer": {"distance", "angle", "target"},
    "pattern": {"type", "source", "count", "spacing", "direction", "center",
                "angle", "reverse"},
    "revolve": {"profile", "axis", "angle", "merge"},
    "sphere": {"center", "diameter", "merge"},
}

# v2 独有 op（v1 指令里出现即报错）
_V2_ONLY_OPS = {"set_feature", "set_chamfer", "set_pattern", "set_revolve",
                "set_sphere", "add_feature", "remove_feature"}
# v1/v2 同名但语义按版本分派
_V2_SHARED_OPS = {"set_profile", "set_hole"}

_V1_ONLY_OPS = {"add_hole", "remove_hole", "set_fillet", "add_fillet",
                "remove_fillet", "set_cut", "add_cut", "remove_cut"}


def _features(instr: dict) -> list:
    feats = instr.get("features")
    if not isinstance(feats, list):
        raise InstructionError("v2 指令缺少 features 数组")
    return feats


def _find_feature(feats: list, op: dict) -> tuple[int, dict]:
    """按 id（优先）或 index 定位特征。"""
    fid = op.get("id", op.get("feature_id"))
    if fid is not None:
        for i, f in enumerate(feats):
            if isinstance(f, dict) and f.get("id") == fid:
                return i, f
        raise InstructionError(f"找不到特征 id={fid!r}（现有: "
                               f"{[f.get('id') for f in feats if isinstance(f, dict)]}）")
    idx = op.get("index")
    if idx is None:
        raise InstructionError("v2 编辑 op 需要 id 或 index")
    _check_idx(feats, idx, "feature")
    if not isinstance(feats[idx], dict):
        raise InstructionError(f"features[{idx}] 不是对象")
    return idx, feats[idx]


def _apply_v2_op(instr: dict, kind: str, op: dict) -> str:
    """应用一条 v2 编辑 op，返回日志行。"""
    feats = _features(instr)

    if kind == "add_feature":
        feat = op.get("feature")
        if not isinstance(feat, dict):
            raise InstructionError("add_feature 需要 feature 对象")
        if not feat.get("id") or not feat.get("op"):
            raise InstructionError("add_feature 的 feature 必须有 id 与 op")
        if any(isinstance(f, dict) and f.get("id") == feat["id"] for f in feats):
            raise InstructionError(f"特征 id 重复: {feat['id']!r}")
        feats.append(feat)
        return f"add feature {feat['id']}({feat['op']})"

    if kind == "remove_feature":
        idx, feat = _find_feature(feats, op)
        feats.pop(idx)
        return f"remove feature[{idx}] {feat.get('id')}"

    idx, feat = _find_feature(feats, op)
    op_type = str(feat.get("op", "")).lower()

    if kind == "set_profile":
        prof = feat.get("profile")
        if not isinstance(prof, dict) or prof.get("type") != "rect":
            raise InstructionError(
                f"set_profile 仅支持 id={feat.get('id')} 的 rect 轮廓"
                "（polygon/circle/path 請整體替換 profile）")
        changed = []
        for k in ("x", "y", "w", "h"):
            if k in op:
                prof[k] = float(op[k])
                changed.append(f"{k}={prof[k]:g}")
        if not changed:
            raise InstructionError("set_profile 没有给 x/y/w/h")
        return f"{feat.get('id')}.profile " + " ".join(changed)

    if kind == "set_hole":
        if op_type != "hole":
            raise InstructionError(f"set_hole 只能用于 hole 特征（{feat.get('id')} 是 {op_type}）")
        return _set_feature_fields(feat, op, "hole")

    if kind == "set_chamfer":
        if op_type != "chamfer":
            raise InstructionError(
                f"set_chamfer 只能用于 chamfer 特征（{feat.get('id')} 是 {op_type}）")
        return _set_feature_fields(feat, op, "chamfer")

    if kind == "set_pattern":
        if op_type != "pattern":
            raise InstructionError(
                f"set_pattern 只能用于 pattern 特征（{feat.get('id')} 是 {op_type}）")
        return _set_feature_fields(feat, op, "pattern")

    if kind == "set_revolve":
        if op_type != "revolve":
            raise InstructionError(
                f"set_revolve 只能用于 revolve 特征（{feat.get('id')} 是 {op_type}）")
        return _set_feature_fields(feat, op, "revolve")

    if kind == "set_sphere":
        if op_type != "sphere":
            raise InstructionError(
                f"set_sphere 只能用于 sphere 特征（{feat.get('id')} 是 {op_type}）")
        return _set_feature_fields(feat, op, "sphere")

    # set_feature
    return _set_feature_fields(feat, op, op_type)


def _set_feature_fields(feat: dict, op: dict, op_type: str) -> str:
    allowed = _V2_FEATURE_FIELDS.get(op_type)
    if allowed is None:
        raise InstructionError(f"不支持的 v2 特征 op: {op_type!r}")
    values = op.get("values")
    if values is None:
        values = {k: v for k, v in op.items()
                  if k not in ("op", "id", "index", "feature_id", "values")}
    if not isinstance(values, dict) or not values:
        raise InstructionError("set_feature 没有给要修改的字段")
    bad = [k for k in values if k not in allowed]
    if bad:
        raise InstructionError(
            f"{op_type} 特征不允许改 {bad}（允许: {sorted(allowed)}）")
    for k, v in values.items():
        feat[k] = v
    return f"{feat.get('id')}.{op_type} 更新 " + " ".join(
        f"{k}={v!r}" for k, v in values.items())


def apply_ops(instr: dict, ops) -> tuple[dict, list[str]]:
    """返回 (深拷贝并应用 ops 后的新指令, 人类可读的应用日志)。"""
    if isinstance(ops, dict):
        ops = ops.get("ops") or []
    if not isinstance(ops, list):
        raise InstructionError('ops 必须是数组，或 {"ops": [...]}')

    out = copy.deepcopy(instr)
    log: list[str] = []
    is_v2 = str(instr.get("version")) == "2.0"

    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            raise InstructionError(f"ops[{i}] 必须是对象")
        kind = str(op.get("op", "")).lower()

        if is_v2:
            if kind in _V2_ONLY_OPS or kind in _V2_SHARED_OPS:
                log.append(_apply_v2_op(out, kind, op))
                continue
            if kind in _V1_ONLY_OPS:
                raise InstructionError(
                    f"{kind} 是 v1 编辑 op；version 2.0 请用 set_feature / "
                    "add_feature / remove_feature")
        elif kind in _V2_ONLY_OPS:
            raise InstructionError(
                f"{kind} 只适用于 version 2.0 指令（当前 version="
                f"{instr.get('version')!r}）")

        if kind == "set":
            path = str(op.get("path", ""))
            if path not in _SET_OK:
                raise InstructionError(f"set 不允许改 {path!r}（白名单: {sorted(_SET_OK)}）")
            if "value" not in op:
                raise InstructionError("set 缺少 value")
            _set_path(out, path, op["value"])
            log.append(f"set {path} = {op['value']!r}")

        elif kind == "set_profile":
            prof = out.setdefault("base_feature", {}).setdefault("profile", {})
            if prof.get("type") != "rect":
                raise InstructionError("set_profile 仅支持 rect 轮廓（polygon 请整体重建）")
            for k in ("x", "y", "w", "h"):
                if k in op:
                    prof[k] = float(op[k])
                    log.append(f"profile.{k} = {prof[k]:g}")

        elif kind == "set_hole":
            holes = _holes(out)
            idx = op.get("index")
            _check_idx(holes, idx, "hole")
            for k in ("pos", "spec", "fit", "declared_diameter_mm"):
                if k in op:
                    holes[idx][k] = op[k]
                    log.append(f"holes[{idx}].{k} = {op[k]!r}")

        elif kind == "add_hole":
            if "spec" not in op or "pos" not in op:
                raise InstructionError("add_hole 需要 spec 与 pos")
            _holes(out).append({"spec": op["spec"], "pos": list(op["pos"]),
                                **({"fit": op["fit"]} if "fit" in op else {})})
            log.append(f"add hole {op['spec']} @({op['pos'][0]:g},{op['pos'][1]:g})")

        elif kind == "remove_hole":
            holes = _holes(out)
            idx = op.get("index")
            _check_idx(holes, idx, "hole")
            log.append(f"remove hole[{idx}] {holes.pop(idx).get('spec')}")

        elif kind == "set_fillet":
            fs = _fillets(out)
            idx = op.get("index")
            _check_idx(fs, idx, "fillet")
            if "radius" in op:
                fs[idx]["radius"] = float(op["radius"])
                log.append(f"fillets[{idx}].radius = {float(op['radius']):g}")
            if "edges" in op:
                fs[idx]["edges"] = op["edges"]

        elif kind == "add_fillet":
            if "radius" not in op:
                raise InstructionError("add_fillet 需要 radius")
            _fillets(out).append({"edges": op.get("edges", "vertical_corners"),
                                  "radius": float(op["radius"])})
            log.append(f"add fillet R{float(op['radius']):g}")

        elif kind == "remove_fillet":
            fs = _fillets(out)
            idx = op.get("index")
            _check_idx(fs, idx, "fillet")
            fs.pop(idx)
            log.append(f"remove fillet[{idx}]")

        elif kind == "set_cut":
            cs = _cuts(out)
            idx = op.get("index")
            _check_idx(cs, idx, "cut")
            for k in ("through_all", "depth", "profile"):
                if k in op:
                    cs[idx][k] = op[k]
                    log.append(f"cuts[{idx}].{k} 已更新")

        elif kind == "add_cut":
            if "profile" not in op:
                raise InstructionError("add_cut 需要 profile")
            c = {"profile": op["profile"], "through_all": bool(op.get("through_all", False))}
            if not c["through_all"]:
                if "depth" not in op:
                    raise InstructionError("非贯穿 add_cut 需要 depth")
                c["depth"] = op["depth"]
            _cuts(out).append(c)
            log.append("add cut")

        elif kind == "remove_cut":
            cs = _cuts(out)
            idx = op.get("index")
            _check_idx(cs, idx, "cut")
            cs.pop(idx)
            log.append(f"remove cut[{idx}]")

        else:
            raise InstructionError(f"未知 op: {kind!r}")

    return out, log
