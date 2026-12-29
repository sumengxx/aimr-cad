# -*- coding: utf-8 -*-
"""建模执行器：校验后的 JSON 指令 → SolidWorks 特征序列 → sldprt 文件。"""

import json
import math
import os
import re
import shutil
import time
from pathlib import Path

from bridge.sw_session import SWSession, cast
from core import api_functions as api
from core import references as refmod
from core import schema
from core import profile_geometry as paths
from core import artifacts, checkpoints, compiler, delivery, execution, intent_ir, manufacturing_primitives as mfg_prim, recovery, validator, fillet_operations
try:                                    # sys.path 指向 src/
    from core import feature_layering as layering
    from core import quality_scan
except ImportError:                     # 从项目根 import src.core...
    from src.core import feature_layering as layering
    from src.core import quality_scan
from core.errors import BuildError
from core.schema import SchemaError
from core.session_log import SessionLog

try:                                    # sys.path 指向 src/
    from validation.engine import validate_compliance
except ImportError:                     # 从项目根 import src.core...
    from src.validation.engine import validate_compliance

PROJECT_ROOT = Path(__file__).resolve().parents[2]


_ACTIVE_EXEC = None      # 当前 v2 执行的 ExecutionLog（单线程 CLI；v1 为 None）


def _step(model, name: str, fn):
    """执行一步；失败时抛 BuildError（带步骤名 + SW 侧能拿到的错误码）。"""
    try:
        result = fn()
        if _ACTIVE_EXEC is not None:
            _ACTIVE_EXEC.note_success()
        return result
    except BuildError as exc:
        if _ACTIVE_EXEC is not None:
            _ACTIVE_EXEC.note_error(model, name, exc)
        raise
    except Exception as exc:                       # noqa: BLE001 - 统一包装成带步骤的错
        err = BuildError(name, f"{type(exc).__name__}: {exc}",
                         sw_detail=api.collect_sw_errors(model))
        if _ACTIVE_EXEC is not None:
            _ACTIVE_EXEC.note_error(model, name, err)
        raise err from exc


def _corner_points_mm(profile: dict):
    """轮廓竖直棱所在的角点（矩形=4 角；多边形=顶点去重）。"""
    if profile["type"] == "path":
        return paths.corner_points(profile)
    if profile["type"] == "rect":
        x, y, w, h = profile["x"], profile["y"], profile["w"], profile["h"]
        return [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]
    seen = []
    for p in profile["points"]:
        key = (float(p[0]), float(p[1]))
        if key not in seen:
            seen.append(key)
    return seen


def _synthetic_top_info(states: dict, z_mm: float) -> dict:
    """没有 `on` 引用时，按 z 高度合成一个顶面引用（HoleWizard 放置用）。"""
    xs0, ys0, xs1, ys1 = [], [], [], []
    for st in states.values():
        x0, y0, x1, y1 = st["bounds"]
        xs0.append(x0); ys0.append(y0); xs1.append(x1); ys1.append(y1)
    if not xs0:
        raise RuntimeError("合成面引用失败：还没有任何 extrude")
    x0, y0, x1, y1 = min(xs0), min(ys0), max(xs1), max(ys1)
    z = float(z_mm)
    return {
        "target": "", "kind": "top", "point": ((x0 + x1) / 2.0, (y0 + y1) / 2.0, z),
        "normal": (0.0, 0.0, 1.0), "bounds": (x0, y0, x1, y1),
        "z0": z, "z1": z, "is_z_normal": True,
    }


def _pattern_center(source_id: str, holes_by_id: dict, states: dict):
    """圆周阵列默认圆心：孔特征取孔位均值，其它特征取轮廓中心。"""
    h = holes_by_id.get(source_id)
    if h and h.get("positions"):
        pts = h["positions"]
        return [sum(float(p[0]) for p in pts) / len(pts),
                sum(float(p[1]) for p in pts) / len(pts)]
    st = states.get(source_id)
    if st is not None:
        x0, y0, x1, y1 = st["bounds"]
        return [(x0 + x1) / 2.0, (y0 + y1) / 2.0]
    raise RuntimeError(f"圆周阵列：无法从 {source_id!r} 推导圆心，请显式给 center")


def _blocked_report(instr: dict, comp) -> dict:
    """国标校验不合格：不启动 SolidWorks，直接返回可打印的报告。"""
    return {
        "ok": False,
        "blocked_by": "compliance",
        "name": str(instr.get("name") or "AI模型"),
        "saved": None,
        "dims_mm": (),
        "dims_ok": False,
        "holes": [],
        "fillets": [],
        "fillet_call": None,
        "features": [],
        "warnings": comp.fail_messages(),
        "compliance": comp.to_dict(),
        "compliance_ok": False,
        "elapsed_s": 0.0,
    }


def _edge_endpoints_mm(edge):
    """返回边的两个端点 (x,y,z) mm（必须 typed cast，动态包装取不到点）。"""
    p1 = cast(edge.GetStartVertex(), "IVertex").GetPoint()
    p2 = cast(edge.GetEndVertex(), "IVertex").GetPoint()
    return (tuple(float(v) * 1000.0 for v in p1),
            tuple(float(v) * 1000.0 for v in p2))


def _point_on_profile_boundary(profile: dict, x: float, y: float,
                               tol: float = 0.08) -> bool:
    """点是否落在轮廓边界上（矩形/多边形，mm）。"""
    if profile["type"] == "path":
        return paths.distance_to_path(profile, x, y) <= tol
    if profile["type"] == "circle":
        r = ((x - profile["cx"]) ** 2 + (y - profile["cy"]) ** 2) ** 0.5
        return abs(r - profile["r"]) <= tol
    if profile["type"] == "rect":
        x0, y0 = profile["x"], profile["y"]
        x1, y1 = x0 + profile["w"], y0 + profile["h"]
        on_x = (abs(x - x0) <= tol or abs(x - x1) <= tol) and (y0 - tol <= y <= y1 + tol)
        on_y = (abs(y - y0) <= tol or abs(y - y1) <= tol) and (x0 - tol <= x <= x1 + tol)
        return bool(on_x or on_y)
    pts = profile["points"]
    n = len(pts)
    for i in range(n):
        ax, ay = float(pts[i][0]), float(pts[i][1])
        bx, by = float(pts[(i + 1) % n][0]), float(pts[(i + 1) % n][1])
        dx, dy = bx - ax, by - ay
        ln2 = dx * dx + dy * dy
        if ln2 < 1e-12:
            d = ((x - ax) ** 2 + (y - ay) ** 2) ** 0.5
        else:
            t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / ln2))
            px, py = ax + t * dx, ay + t * dy
            d = ((x - px) ** 2 + (y - py) ** 2) ** 0.5
        if d <= tol:
            return True
    return False


def _edges_on_profile(edges, profile: dict):
    """只保留轮廓边界上的直线边（避免把同高度其它特征的边一起倒角）。"""
    out = []
    for e in edges:
        try:
            p1, p2 = _edge_endpoints_mm(e)
            if (_point_on_profile_boundary(profile, p1[0], p1[1])
                    or _point_on_profile_boundary(profile, p2[0], p2[1])):
                out.append(e)
        except Exception:
            continue
    return out


def _edges_on_profile_at_z(items, profile: dict):
    """从 `find_edges_at_z` 的结果里挑出属于该轮廓的边。

    - 圆轮廓：只认圆心/半径匹配的**圆边**（圆柱顶面倒角就是这种边）；
    - 矩形/多边形：只认端点落在轮廓边界上的直线边。
    """
    out = []
    if profile.get("type") == "circle":
        cx, cy = float(profile["cx"]), float(profile["cy"])
        r = float(profile["r"])
        for edge, kind, params in items:
            if kind != "circle":
                continue
            ex, ey, _ez, er = params
            if abs(ex - cx) <= 0.1 and abs(ey - cy) <= 0.1 and abs(er - r) <= 0.1:
                out.append(edge)
        return out
    for edge, kind, params in items:
        if kind == 'circle' and profile.get('type') == 'path':
            cx,cy,_z,radius=params
            if any(segment['type']=='arc'
                   and math.dist(segment['center'],[cx,cy])<=.08
                   and abs(segment['radius']-radius)<=.08
                   for segment in paths.segments(profile)):
                out.append(edge)
        elif kind == 'line':
            p1,p2=params
            points=[p1,p2,[(a+b)/2 for a,b in zip(p1,p2)]]
            if all(_point_on_profile_boundary(profile,p[0],p[1]) for p in points):
                out.append(edge)
    return out


def _offset_face_info(info: dict, dz_mm: float) -> dict:
    """沿 Z 平移面引用（沉孔台阶面用）。"""
    out = dict(info)
    x, y, z = info["point"]
    out["point"] = (x, y, z + dz_mm)
    out["z0"] = info["z0"] + dz_mm
    out["z1"] = info["z1"] + dz_mm
    return out


def _post_body_check(model, fid: str, prev_vol, *, mode: str = "add",
                     burial: bool = False, already_rebuilt: bool = False):
    """实体特征后的实时检查：实体数守恒 + 体积单调性（建模中自检）。

    mode："add"（merge 加料：实体数必须不变、体积必须增加）、
         "new"（merge=false 新体：体积必须增加，多体是有意的）、
         "cut"（切除：体积必须减少）。
    burial=True 跳过体积检查（埋入段完全内包 ΔV≈0 是正常的）。
    already_rebuilt=True 仅用于调用方刚完成严格重建、之后尚未改变模型时。
    读取失败（离线、COM 异常）时静默跳过，不拦建模。

    返回 (新体积, 问题列表)。
    """
    if not already_rebuilt:
        try:
            api.rebuild(model)
        except Exception:
            pass
    vol = api.volume_m3(model)
    bodies = api.body_count(model)
    issues: list = []
    if mode == "add" and bodies is not None and bodies > 1:
        issues.append(f"{fid}: 实体数={bodies}（特征未合并/悬空）")
    if vol is not None and prev_vol is not None:
        dv = vol - prev_vol
        if mode in ("add", "new") and not burial and dv <= 0.0:
            issues.append(f"{fid}: 加料后体积未增加"
                          f"（ΔV={dv * 1e9:+.1f} mm³，可能悬空/完全内埋）")
        if mode == "cut" and dv >= 0.0:
            issues.append(f"{fid}: 切除后体积未减少"
                          f"（ΔV={dv * 1e9:+.1f} mm³，可能切空）")
    return vol, issues


def _build_v2(norm: dict, session=None, out_dir=None, visible=True,
              preview=False, comp=None, junction_boost=False, resume_from=None,
              control=None, export_step: bool = False) -> dict:
    """Schema v2 特征树执行器（Phase B：+面引用/沉孔/螺纹/倒角/阵列）。

    建模思路优化（2026-10-21）：
    - 执行前按「主体 → 切除 → 孔 → 圆角/倒角」分层重排（feature_layering）；
    - 加料拉伸起步截面与既有实体部分接触（楔形缝风险）时自动"先埋后接"；
    - 每个实体特征后实时检查实体数守恒与体积单调性；
    - 收尾仍有未合并实体且存在部分接触时，加大埋入预算整树重建一次。
    """
    global _ACTIVE_EXEC
    t0 = time.time()
    source_provenance = artifacts.code_provenance(PROJECT_ROOT)
    warnings = []

    # 编译层（优化方案 L1）：依赖图 + 分层 + 静态前置检查
    # 这一步在启动 SolidWorks 之前完成，规划错误不会被误判成几何失败。
    plan = compiler.compile_plan(norm)
    intent = intent_ir.build_intent(norm, comp=comp, plan=plan)
    for issue in plan.get("issues") or []:
        msg = f"[{issue['code']}] {issue['message']}"
        if issue["severity"] == "error":
            raise BuildError("特征树编译", msg,
                             sw_detail={"plan_issues": plan.get("issues")})
        if issue["severity"] == "warning":
            warnings.append(msg)

    out_dir = Path(out_dir or PROJECT_ROOT / "output").resolve()
    bundle = (checkpoints.load_checkpoint(resume_from, norm, plan, source_provenance)
              if resume_from is not None else None)
    session = session or SWSession(visible=visible)
    resume_info = None
    if bundle is None:
        model = session.new_part() if control is None else session.new_owned_part()
    else:
        model, resume_info = checkpoints.open_checkpoint(bundle, session, out_dir)
    if control is not None:
        control.bind(model)
    states = {}          # fid -> 面引用/交接所需几何状态（extrude/revolve/sphere）
    bounds_list = []     # 每个实体特征的包围盒 (x0,y0,z0,x1,y1,z1) mm
    holes_by_id = {}     # fid -> 孔特征（供阵列取圆心）
    chamfer_done = []
    pattern_done = []
    hole_methods = []
    junctions_done = []  # 两段式埋入交接记录
    deferred_fillets = []  # 延后圆角（top/bottom 圆边）：主体完成后在最终几何上重找边再倒
    prev_vol = None      # 逐特征体积（体积单调性检查）
    partial_contacts = 0  # 部分接触但未拆埋入段的特征数（自愈重试依据）

    # 执行层（优化方案第三层）：逐特征记录状态/耗时/错误
    run = execution.ExecutionLog(norm.get("name"), intent=intent, plan=plan)
    resume_count = 0
    if bundle is None:
        run.begin_model(model)
    else:
        context = bundle['context']
        states = context['states']
        bounds_list = context['bounds_list']
        holes_by_id = context['holes_by_id']
        chamfer_done = context['chamfer_done']
        pattern_done = context['pattern_done']
        hole_methods = context['hole_methods']
        junctions_done = context['junctions_done']
        prev_vol = context['prev_vol']
        partial_contacts = context['partial_contacts']
        warnings.extend(context['warnings'])
        run.records = context['records']
        run.initial = context['initial']
        resume_count = len(run.records)
        for record in run.records:
            record['index'] = next(m['orig_index'] for m in plan['meta'] if m['id'] == record['id'])
        print(f"[build-v2] 已恢复检查点 {bundle['manifest']['after']}，保留 {resume_count} 个特征")
    checkpoint_store = checkpoints.CheckpointStore(out_dir, norm, plan, source_provenance)

    def save_checkpoint(cp, after):
        checkpoint_start = time.perf_counter()
        entry = run.checkpoint(cp['label'], after, model)
        context = dict(states=states, bounds_list=bounds_list, holes_by_id=holes_by_id,
                       chamfer_done=chamfer_done, pattern_done=pattern_done,
                       hole_methods=hole_methods, junctions_done=junctions_done,
                       prev_vol=prev_vol, partial_contacts=partial_contacts, warnings=warnings)
        try:
            entry['native_snapshot'] = checkpoint_store.save(
                cp, model, run, context,
                deferred=any(rec.get('ok') is not True for *_, rec in deferred_fillets))
        except Exception as exc:
            entry['native_snapshot'] = {'status': 'failed', 'reason': f'{type(exc).__name__}: {exc}'}
            warnings.append(f"检查点保存失败 {cp['label']}: {exc}")
        entry['elapsed_checkpoint_s'] = time.perf_counter() - checkpoint_start
        saved = entry['native_snapshot']
        print(f"[build-v2] 检查点 {cp['label']} @ {after}: "
              f"{saved.get('manifest') or saved['status']}")

    _ACTIVE_EXEC = run
    pending = None
    pending_warn_at = 0

    # 主体先行：依赖优先、其次层序的稳定拓扑排序（特征 id 与内容不变）
    ordered_feats, exec_meta = plan["ordered_features"], plan["meta"]
    by_id_ops = {str(x.get("id")): x.get("op") for x in ordered_feats}
    if [m["orig_index"] for m in exec_meta] != list(range(len(exec_meta))):
        print("[build-v2] 分层重排:",
              " → ".join(f"{m['id']}(L{m['layer']})" for m in exec_meta))

    for i, f in zip([m["orig_index"] for m in exec_meta][resume_count:], ordered_feats[resume_count:]):
        if control is not None:
            control.check(model)
        if pending is not None:
            run.complete(pending, model, warnings[pending_warn_at:])
            if control is not None:
                control.step(None, run.summary())
            cp = plan["checkpoint_by_id"].get(pending["id"])
            if cp:
                save_checkpoint(cp, pending["id"])
            pending = None
        fid, op = f["id"], f["op"]
        path = f"features[{i}]/{fid}"
        pending = run.begin(fid, op, i, model)
        if control is not None:
            control.step(fid, run.summary())
        pending_warn_at = len(warnings)
        info = None
        if f.get("on"):
            try:
                info = refmod.resolve_face(f["on"], states)
            except Exception as exc:               # noqa: BLE001
                err = BuildError(f"{path} 面引用", str(exc),
                                 sw_detail=api.collect_sw_errors(model))
                run.note_error(model, f"{path} 面引用", err)
                raise err from exc

        if op == "extrude":
            if f.get("tilt_angle"):
                feat, tb = _step(model, f"{path} 斜向拉伸",
                                 lambda f=f: api.extrude_tilted(
                                     model, f["plane"], f["tilt_axis"],
                                     f["tilt_angle"], f["profile"], f["depth"],
                                     f.get("merge", True)))
                if tb is not None:
                    bounds_list.append(tb)
                print(f"[build-v2] {fid} 斜向拉伸 {f['tilt_axis']} "
                      f"{f['tilt_angle']:g}° depth={f['depth']:g}")
                prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                                  mode="add" if f.get("merge", True) else "new")
                warnings.extend(_iss)
            elif info is not None:
                # 显式 embed：顶/底面平面埋入（默认 0；侧面引用不支持，提示后忽略）
                emb = 0.0
                if f.get("embed") and str(f.get("junction") or "") != "butt":
                    if info["kind"] in ("top", "bottom") and not f.get("reverse"):
                        emb = float(f["embed"])
                    else:
                        warnings.append(
                            f"{path}: embed 仅支持 top/bottom 面引用，本次忽略")
                eff_info = info
                eff_depth = float(f["depth"])
                if emb > 0:
                    eff_info = _offset_face_info(
                        info, -emb if info["kind"] == "top" else emb)
                    eff_depth = float(f["depth"]) + emb
                feat = _step(model, f"{path} 拉伸",
                             lambda f=f, info=eff_info, d=eff_depth: api.extrude_on_ref(
                                 model, info, f["profile"], d,
                                 f.get("merge", True), f.get("draft_angle", 0.0),
                                 f.get("reverse", False)))
                states[fid] = refmod.extrude_state_from_face(
                    eff_info, f["profile"], eff_depth)
                states[fid].update(op="extrude",
                                   circle=layering.profile_circle(f["profile"]))
                _st = states[fid]
                bounds_list.append((_st["bounds"][0], _st["bounds"][1], _st["z0"],
                                    _st["bounds"][2], _st["bounds"][3], _st["z1"]))
                print(f"[build-v2] {fid} 拉伸@{info['target']}.{info['kind']} "
                      f"depth={f['depth']:g}")
            else:
                start_off = float(f.get("start_offset", 0.0))
                jun = layering.plan_junction(
                    f, states, max_burial=40.0 if junction_boost else 20.0)
                if jun.get("kind") == "split":
                    # 先埋后接：同截面埋入段（burial_z..start 完全在既有实体内），
                    # 原特征外形不变 —— 消除"平底贴曲面"的楔形缝
                    feat_b = _step(model, f"{path} 埋入段",
                                   lambda f=f, bz=jun["burial_z"], bd=jun["embed_depth"]:
                                   api.extrude_profile_at(
                                       model, f["plane"], f["profile"], bd, bz,
                                       True, 0.0))
                    api.set_feature_name(feat_b, f"{fid}_embed")
                    api.rebuild(model)
                    prev_vol, _iss = _post_body_check(
                        model, f"{fid}_embed", prev_vol, burial=True, already_rebuilt=True)
                    warnings.extend(_iss)
                    junctions_done.append(
                        f"{fid}: 埋入段 z{jun['burial_z']:g}..{start_off:g}")
                    print(f"[build-v2] {fid} 埋入段 z{jun['burial_z']:g}..{start_off:g}"
                          f"（先埋后接，消除楔形缝）")
                elif jun.get("partial"):
                    partial_contacts += 1
                    warnings.append(
                        f"{path}: 起步截面与既有实体部分接触且扫不到可埋入高度"
                        "（楔形缝/悬空风险；建议显式 embed 或改用面引用）")
                feat = _step(model, f"{path} 拉伸",
                             lambda f=f: api.extrude_profile_at(
                                 model, f["plane"], f["profile"], f["depth"],
                                 f.get("start_offset", 0.0), f.get("merge", True),
                                 f.get("draft_angle", 0.0)))
                plane = f.get("plane", "front")
                states[fid] = refmod.datum_feature_state(
                    f["profile"], plane, f.get("start_offset", 0.0), f["depth"])
                if plane == "front":
                    states[fid]["circle"] = layering.profile_circle(f["profile"])
                _st = states[fid]
                bounds_list.append((_st["bounds"][0], _st["bounds"][1], _st["z0"],
                                    _st["bounds"][2], _st["bounds"][3], _st["z1"]))
                print(f"[build-v2] {fid} 拉伸 {f['profile']['type']} "
                      f"start={f.get('start_offset', 0):g} depth={f['depth']:g}")
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                              mode="add" if f.get("merge", True) else "new", already_rebuilt=True)
            warnings.extend(_iss)
            if os.environ.get("AIMR_DEBUG_REFS"):
                print(f"[ref-dbg] after {fid} box="
                      f"{tuple(round(v * 1000, 2) for v in api.read_part_box_m(model)[0])}mm")

        elif op == "sheet_metal_base":
            if f.get("bend_points"):
                feat = _step(
                    model, f"{path} 原生钣金折弯基体法兰",
                    lambda f=f: mfg_prim.create_sheet_metal_open_profile_flange(
                        model,
                        plane=f["plane"],
                        points_mm=f["bend_points"],
                        width_mm=f["width"],
                        thickness_mm=f["thickness"],
                        bend_radius_mm=f["bend_radius"],
                        k_factor=f["k_factor"],
                        relief_ratio=f["relief_ratio"],
                    ),
                )
            else:
                feat = _step(
                    model, f"{path} 原生钣金基体法兰",
                    lambda f=f: mfg_prim.create_sheet_metal_base_flange(
                        model,
                        plane=f["plane"],
                        profile=f["profile"],
                        thickness_mm=f["thickness"],
                        bend_radius_mm=f["bend_radius"],
                        k_factor=f["k_factor"],
                        relief_ratio=f["relief_ratio"],
                        reverse_thickness=bool(f.get("reverse_thickness", False)),
                    ),
                )
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            if f.get("profile"):
                t_eff = -float(f["thickness"]) if f.get("reverse_thickness") else float(f["thickness"])
                _st = refmod.datum_feature_state(f["profile"], f["plane"], 0.0, t_eff)
                _st["op"] = "sheet_metal_base"
                states[fid] = _st
                bounds_list.append((
                    _st["bounds"][0], _st["bounds"][1], min(_st["z0"], _st["z1"]),
                    _st["bounds"][2], _st["bounds"][3], max(_st["z0"], _st["z1"]),
                ))
            else:
                try:
                    _, _bm = api.read_part_box_m(model)
                    x0, y0, z0, x1, y1, z1 = (float(v) * 1000.0 for v in _bm)
                    states[fid] = {
                        "op": "sheet_metal_base",
                        "plane": f["plane"],
                        "bounds": (x0, y0, x1, y1),
                        "z0": z0,
                        "z1": z1,
                    }
                except Exception:
                    pass
            prev_vol, _iss = _post_body_check(
                model, fid, prev_vol,
                mode="new" if prev_vol is None else "add",
                already_rebuilt=True,
            )
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 原生钣金基体法兰 t={f['thickness']:g} R={f['bend_radius']:g} K={f['k_factor']:g}")

        elif op == "shaft_undercut":
            uc = mfg_prim.skf_shaft_shoulder_spec(
                shaft_d_mm=f["shaft_diameter"],
                bearing_code=f.get("bearing_code"),
                z_shoulder_mm=f["z_shoulder"],
                journal_side=f["journal_side"],
                shoulder_d_mm=f.get("shoulder_diameter"),
                undercut_form=f["form"],
            )
            s_axis = f.get("shaft_axis", "z")
            zs_mm = float(f["z_shoulder"])
            rz_pts = uc["revolve_profile_rz_mm"]
            if s_axis == "z":
                # SolidWorks Right Plane sketch (u, v) = (-Z, +Y): revolve around v=0 (world Z-axis)
                uc_plane = "right"
                sk_pts = [[round(-z_v, 4), round(r_v, 4)] for r_v, z_v in rz_pts]
                ax_from, ax_to = (-(zs_mm - 20.0), 0.0), (-(zs_mm + 20.0), 0.0)
            elif s_axis == "x":
                # Front Plane sketch (u, v) = (+X, +Y): revolve around v=0 (world X-axis)
                uc_plane = "front"
                sk_pts = [[round(z_v, 4), round(r_v, 4)] for r_v, z_v in rz_pts]
                ax_from, ax_to = (zs_mm - 20.0, 0.0), (zs_mm + 20.0, 0.0)
            else:
                # Front Plane sketch (u, v) = (+X, +Y): revolve around u=0 (world Y-axis)
                uc_plane = "front"
                sk_pts = rz_pts
                ax_from, ax_to = (0.0, zs_mm - 20.0), (0.0, zs_mm + 20.0)
            uc_prof = {"type": "polygon", "points": sk_pts}
            feat = _step(
                model, f"{path} GB/T 6403.5 磨削越程槽",
                lambda pl=uc_plane, p=uc_prof, a0=ax_from, a1=ax_to: api.cut_revolve_at(
                    model, pl, p, a0, a1,
                ),
            )
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            prev_vol, _iss = _post_body_check(model, fid, prev_vol, mode="cut", already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} GB/T 6403.5 Form {uc['undercut_form']} 越程槽 axis={s_axis} b={uc['groove_width_b_mm']} t={uc['groove_depth_t_mm']}")

        elif op == "cut_revolve":
            axis_from, axis_to = compiler._revolve_axis_points(f)
            feat = _step(model, f"{path} 原生回转切除",
                         lambda f=f: api.cut_revolve_at(model,f['plane'],f['profile'],axis_from,axis_to))
            api.set_feature_name(feat,fid); api.rebuild(model)
            prev_vol,_iss = _post_body_check(model,fid,prev_vol,mode='cut',already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 原生回转切除，绑定独立检查 {f['verification_checks']}")

        elif op == "revolve":
            ax = f["axis"]
            pts = refmod.profile_points_mm(f["profile"])
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            if "kind" in ax:
                if ax["kind"] == "x":       # 轴 = y=0
                    a_from = (min(xs) - 10.0, 0.0)
                    a_to = (max(xs) + 10.0, 0.0)
                else:                        # 轴 = x=0
                    a_from = (0.0, min(ys) - 10.0)
                    a_to = (0.0, max(ys) + 10.0)
            else:
                a_from, a_to = ax["from"], ax["to"]
            feat = _step(model, f"{path} 回转 {f['angle']:g}°",
                         lambda f=f, a_from=a_from, a_to=a_to: api.revolve_profile_at(
                             model, f["plane"], f["profile"], a_from, a_to,
                             f["angle"], f["merge"]))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            _rb = refmod.datum_revolve_bounds_mm(f["profile"], a_from, a_to, f["angle"], f["plane"])
            bounds_list.append(_rb)
            states[fid] = {"op": "revolve", "profile": f["profile"],
                           "profile_points": pts, "revolve_axis": ax,
                           "revolve_angle": float(f["angle"]),
                           "side_plane": f["plane"] if f["plane"] != "front" else None,
                           "bounds": (_rb[0], _rb[1], _rb[3], _rb[4]),
                           "z0": _rb[2], "z1": _rb[5]}
            prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                              mode="add" if f.get("merge", True) else "new", already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 回转 {f['profile']['type']} "
                  f"{f['angle']:g}° 轴={ax}")

        elif op == "sphere":
            r = f["diameter"] / 2.0
            cx, cy = f["center"]
            w_off = float(f.get("start_offset", 0.0) or 0.0)
            feat = _step(model, f"{path} 球 Ø{f['diameter']:g}",
                         lambda f=f, r=r, cx=cx, cy=cy, w_off=w_off: api.revolve_sphere_at(
                             model, f["plane"], cx, cy, r, f["merge"], start_offset_mm=w_off))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            pl = str(f.get("plane") or "front").lower()
            if pl == "right":
                wx, wy, wz = w_off, float(cy), -float(cx)
            elif pl == "top":
                wx, wy, wz = float(cx), w_off, -float(cy)
            else:
                wx, wy, wz = float(cx), float(cy), w_off
            bounds_list.append((wx - r, wy - r, wz - r, wx + r, wy + r, wz + r))
            states[fid] = {"op": "sphere", "center_x": wx,
                           "center_y": wy, "center_z": wz,
                           "radius": float(r),
                           "bounds": (wx - r, wy - r, wx + r, wy + r),
                           "z0": wz - r, "z1": wz + r}
            prev_vol, _iss = _post_body_check(model, fid, prev_vol,
                                              mode="add" if f.get("merge", True) else "new", already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 球 Ø{f['diameter']:g} @({wx:g},{wy:g},{wz:g})")

        elif op == "cut_sweep":
            feat = _step(model, f"{path} 原生扫掠切除",
                         lambda f=f: api.sweep_cut(
                             model, f['plane'], f['profile'], f['path'], fid,
                             start_offset_mm=f.get('start_offset', 0.0)))
            api.set_feature_name(feat,fid);api.rebuild(model)
            prev_vol,_iss=_post_body_check(model,fid,prev_vol,mode='cut',already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 原生扫掠切除，绑定独立检查 {f['verification_checks']}")

        elif op == "sweep":
            feat = _step(model, f"{path} 原生实体扫描",
                         lambda f=f: api.sweep_boss(
                             model, f["plane"], f["profile"], f["path"], fid,
                             merge=f.get("merge", True),
                             wall_thickness_mm=f.get("wall_thickness"),
                             start_offset_mm=f.get("start_offset", 0.0)))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            st = compiler._static_sweep_state(f)
            if st is not None:
                b = st["bounds"]
                bounds_list.append((b[0], b[1], st["z0"], b[2], b[3], st["z1"]))
                states[fid] = st
            prev_vol, _iss = _post_body_check(
                model, fid, prev_vol,
                mode="add" if f.get("merge", True) else "new", already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 实体扫描 {f['profile']['type']} (wall={f.get('wall_thickness')})")

        elif op == "loft":
            feat = _step(model, f"{path} 原生放样 ({len(f['sections'])} 截面)",
                         lambda f=f: api.loft_boss(
                             model, f["plane"], f["sections"], fid,
                             merge=f.get("merge", True),
                             closed=f.get("closed", False),
                             wall_thickness_mm=f.get("wall_thickness")))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            st = compiler._static_loft_state(f)
            if st is not None:
                b = st["bounds"]
                bounds_list.append((b[0], b[1], st["z0"], b[2], b[3], st["z1"]))
                states[fid] = st
            prev_vol, _iss = _post_body_check(
                model, fid, prev_vol,
                mode="add" if f.get("merge", True) else "new", already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 放样 {len(f['sections'])} 截面 (wall={f.get('wall_thickness')})")

        elif op == "shell":
            open_infos = [refmod.resolve_face(rf, states) for rf in (f.get("open_faces") or [])]
            feat = _step(model, f"{path} 抽壳 t={f['thickness']:g}mm",
                         lambda f=f, infos=open_infos: api.shell_solid(
                             model, f["thickness"], infos, outward=f.get("outward", False)))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            prev_vol, _iss = _post_body_check(
                model, fid, prev_vol,
                mode="add" if f.get("outward", False) else "cut", already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 抽壳 t={f['thickness']:g}mm 开口面={len(open_infos)}")

        elif op == "mirror":
            mp = f.get("mirror_plane", "right")
            face_info = refmod.resolve_face(mp, states) if isinstance(mp, dict) else None
            feat = _step(model, f"{path} 镜像",
                         lambda f=f, mp=mp, fi=face_info: api.mirror_feature(
                             model, mp, f.get("plane_offset", 0.0), f.get("source") or [],
                             mirror_body=f.get("mirror_body", False),
                             merge=f.get("merge", True),
                             geometry_pattern=f.get("geometry_pattern", False),
                             face_info=fi))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            st = compiler._static_mirror_state(f, states)
            if st is not None:
                b = st["bounds"]
                bounds_list.append((b[0], b[1], st["z0"], b[2], b[3], st["z1"]))
                states[fid] = st
            src_ops = [by_id_ops.get(s) for s in (f.get("source") or [])]
            if not f.get("mirror_body") and src_ops and all(so in ("cut", "hole", "cut_sweep", "cut_revolve") for so in src_ops):
                m_mode = "cut"
            else:
                m_mode = "add" if f.get("merge", True) else "new"
            prev_vol, _iss = _post_body_check(model, fid, prev_vol, mode=m_mode, already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 镜像 plane={mp} body={f.get('mirror_body', False)} src={f.get('source')}")

        elif op == "rib":
            feat = _step(model, f"{path} 加强筋 t={f['thickness']:g}mm",
                         lambda f=f, info=info: api.rib_feature(
                             model, f["plane"], f.get("start_offset", 0.0), f["points"],
                             f["thickness"], fid,
                             side=f.get("side", "both"),
                             direction=f.get("direction", "parallel"),
                             flip_material=f.get("flip_material"),
                             draft_angle=f.get("draft_angle", 0.0),
                             face_info=info))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            prev_vol, _iss = _post_body_check(model, fid, prev_vol, mode="add", already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 加强筋 t={f['thickness']:g}mm dir={f.get('direction', 'parallel')}")

        elif op == "helix":
            h_mode = f.get("mode", "add")
            feat = _step(model, f"{path} 螺旋扫描 ({h_mode})",
                         lambda f=f, h_mode=h_mode: api.helix_sweep(
                             model, f["plane"], f.get("start_offset", 0.0),
                             f.get("cx", 0.0), f.get("cy", 0.0),
                             f["diameter"], f["pitch"], f["revolutions"], f["section"], fid,
                             mode=h_mode,
                             clockwise=f.get("clockwise", True),
                             reverse=f.get("reverse", False),
                             start_angle_deg=f.get("start_angle", 0.0),
                             taper_angle_deg=f.get("taper_angle", 0.0),
                             merge=f.get("merge", True)))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            if h_mode != "cut":
                st = compiler._static_helix_state(f)
                if st is not None:
                    b = st["bounds"]
                    bounds_list.append((b[0], b[1], st["z0"], b[2], b[3], st["z1"]))
                    states[fid] = st
            post_mode = "cut" if h_mode == "cut" else ("add" if f.get("merge", True) else "new")
            prev_vol, _iss = _post_body_check(model, fid, prev_vol, mode=post_mode, already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 螺旋扫描 mode={h_mode} D={f['diameter']:g} P={f['pitch']:g} N={f['revolutions']:g}")

        elif op == "angled":
            a_mode = f.get("mode", "extrude")
            depth = None if (a_mode == "cut" and f.get("through")) else f.get("depth")
            feat, a_bounds = _step(model, f"{path} 斜基准面 ({a_mode} {f['tilt_angle']:g}°)",
                                   lambda f=f, a_mode=a_mode, depth=depth: api.angled_feature(
                                       model, f["base_plane"], f.get("plane_offset", 0.0),
                                       f["tilt_axis"], f["tilt_angle"], f["profile"], depth,
                                       mode=a_mode,
                                       reverse=f.get("reverse", False),
                                       merge=f.get("merge", True),
                                       draft_angle=f.get("draft_angle", 0.0),
                                       origin=f.get("origin")))
            api.set_feature_name(feat, fid)
            if a_mode != "cut" and a_bounds is not None:
                bounds_list.append(a_bounds)
                states[fid] = {
                    "op": "angled", "plane": f["base_plane"],
                    "bounds": (a_bounds[0], a_bounds[1], a_bounds[3], a_bounds[4]),
                    "z0": a_bounds[2], "z1": a_bounds[5],
                }
            post_mode = "cut" if a_mode == "cut" else ("add" if f.get("merge", True) else "new")
            prev_vol, _iss = _post_body_check(model, fid, prev_vol, mode=post_mode, already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 斜基准面 {a_mode} {f['base_plane']}+{f.get('plane_offset', 0):g}mm {f['tilt_axis']}={f['tilt_angle']:g}°")

        elif op == "cut" and f.get('tilt_angle'):
            feat=_step(model,f"{path} 原生斜孔切除",lambda f=f:api.cut_tilted(
                model,f['plane'],f['tilt_axis'],f['tilt_angle'],f['profile'],
                None if f.get('through') else f['depth'],f.get('reverse',False)))
            api.set_feature_name(feat,fid);api.rebuild(model)
            prev_vol,_iss=_post_body_check(model,fid,prev_vol,mode='cut',already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 原生斜孔，绑定独立检查 {f['verification_checks']}")

        elif op == "cut":
            depth = None if f.get("through") else f.get("depth")
            if f.get("from_plane"):
                feat = _step(model, f"{path} 基准面偏置切除",
                             lambda f=f: api.cut_profile_from_plane(
                                 model, f["plane"], f["profile"], depth,
                                 f["start_offset"], f.get("reverse", False),
                                 f.get("draft_angle", 0.0)))
            side_circle = None
            if not f.get("from_plane") and info is None and f.get("plane") == "right" and not f.get("reverse"):
                # 侧平面（右视）切除：合成面引用。选面点默认轮廓中心，
                # 同轴逐段切除时中心可能已是空腔 —— 用 pick 显式指定（如 [0,11]）
                start = float(f.get("start_offset", 0.0))
                prof = f["profile"]
                if prof.get("type") == "circle":
                    cxx, cyy, rr = (float(prof["cx"]), float(prof["cy"]),
                                    float(prof["r"]))
                else:
                    _b = layering.profile_bounds(prof)
                    cxx, cyy = (_b[0] + _b[2]) / 2.0, (_b[1] + _b[3]) / 2.0
                    rr = max(_b[2] - _b[0], _b[3] - _b[1]) / 2.0
                u_pick, v_pick = (f.get("pick") or [cxx, cyy])
                kind = "left" if start <= 1e-9 else "right"
                info = {"target": fid, "kind": kind,
                        "point": (start, u_pick, v_pick),
                        "pick": (u_pick, v_pick),
                        "normal": (-1.0, 0.0, 0.0) if kind == "left" else (1.0, 0.0, 0.0),
                        "bounds": (0.0, cyy - rr - 5.0, 0.0, cyy + rr + 5.0),
                        "z0": cxx - rr - 5.0, "z1": cxx + rr + 5.0,
                        "is_z_normal": False}
                if prof.get("type") == "circle":
                    side_circle = (cxx, cyy, rr)
                print(f"[build-v2] {fid} 侧平面切除 @{kind}面 x={start:g} "
                      f"pick=({u_pick:g},{v_pick:g})")
            if f.get("from_plane"):
                pass  # Datum cut already executed; retain the common logging/checkpoint path.
            elif info is not None:
                if side_circle is not None:
                    # SelectByID2 点选面依赖当前视角（相机射线拾取）：
                    # 先转到目标面正对视角，失败换另一侧重试（native 教训收编）
                    _views = (("*Left", 3), ("*Right", 4)) if kind == "left" \
                        else (("*Right", 4), ("*Left", 3))
                    feat = None
                    _last_exc = None
                    for _vn, _sid in _views:
                        model.ShowNamedView2(_vn, _sid)
                        model.ViewZoomtofit2()
                        try:
                            _scx, _scy, _srr = side_circle
                            feat = _step(model, f"{path} 切除",
                                         lambda: api.cut_circles_on_ref(
                                             model, info, [[_scx, _scy]],
                                             _srr * 2.0, depth,
                                             reverse=f.get("reverse", False)))
                            break
                        except BuildError as _be:
                            _last_exc = _be
                            feat = None
                    if feat is None:
                        raise _last_exc
                else:
                    feat = _step(model, f"{path} 切除",
                                 lambda f=f, d=depth, info=info: api.cut_on_ref(
                                     model, info, f["profile"], d,
                                     f.get("draft_angle", 0.0), f.get("reverse", False)))
            else:
                # ISO 视角选面（SelectByID2 点选依赖相机射线；TOP 视角下
                # InsertSketch 会静默失败，ISO 实测可靠）
                model.ShowNamedView2("*Isometric", 7)
                model.ViewZoomtofit2()
                feat = _step(model, f"{path} 切除",
                             lambda f=f, d=depth: api.cut_profile_at(
                                 model, f["plane"], f["profile"], d,
                                 f.get("start_offset", 0.0), f.get("draft_angle", 0.0)))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            prev_vol, _iss = _post_body_check(model, fid, prev_vol, mode="cut", already_rebuilt=True)
            warnings.extend(_iss)
            print(f"[build-v2] {fid} 切除")

        elif op == "hole":
            depth = None if f.get("through") else f.get("depth")
            htype = f.get("type", "simple")
            positions = f["positions"]
            method = None
            feat = None

            # ① 显式要求 HoleWizard5 时先试标准孔
            if f.get("hole_wizard"):
                hw = f["hole_wizard"]
                hw_end = 1 if f.get("through") else 0
                try:
                    hw_info = info if info is not None else _synthetic_top_info(
                        states, f.get("start_offset") or max(
                            (st["z1"] for st in states.values()), default=0.0))
                    feats = _step(model, f"{path} HoleWizard5",
                                  lambda: api.hole_wizard_on_ref(
                                      model, hw_info, positions, hw["hole_type"],
                                      hw["standard_index"], hw["fastener_type_index"],
                                      hw["size"], hw_end, f["diameter"], depth,
                                      hw.get("thread_class", "")))
                    if feats:
                        for k, ft in enumerate(feats):
                            api.set_feature_name(ft, fid if k == 0 else f"{fid}_{k}")
                        method = "hole_wizard"
                    else:
                        warnings.append(f"{path}: HoleWizard5 返回空，回退几何切除")
                except Exception as exc:
                    warnings.append(f"{path}: HoleWizard5 失败（{exc}），回退几何切除")

            if method is None and f.get("plane", "front") != "front" and info is None:
                # 侧平面/顶基准面孔：优先支持 right（先精确选面，曲面失败则退至基准面直切）与 top（基准面直切）。
                hplane = f.get("plane")
                if hplane not in ("right", "top"):
                    warnings.append(f"{path}: 侧平面孔暂只支持 plane:right/top，跳过")
                elif htype in ("counterbore", "countersink"):
                    warnings.append(f"{path}: 侧平面沉孔暂不支持，跳过")
                elif hplane == "top":
                    start = float(f.get("start_offset", 0.0))
                    d_eff = None if f.get("through") else depth
                    rev = bool(f.get("reverse", False))
                    rad = float(f["diameter"]) / 2.0
                    ft = None
                    for k, (u, v) in enumerate(positions, 1):
                        prof = {"type": "circle", "cx": float(u), "cy": float(v), "r": rad}
                        ft = _step(
                            model, f"{path} top面钻孔",
                            lambda prof=prof: api.cut_profile_from_plane(
                                model, "top", prof, d_eff, start_mm=start, reverse=rev
                            ),
                        )
                        api.set_feature_name(
                            ft, f"{fid}_{k}" if len(positions) > 1 else fid)
                    method = "datum_plane_cut"
                    feat = ft
                else:
                    start = float(f.get("start_offset", 0.0))
                    d_eff = depth if depth is not None else 60.0
                    rev = bool(f.get("reverse", False))
                    rad = float(f["diameter"]) / 2.0
                    ft = None
                    for k, (u, v) in enumerate(positions, 1):
                        pt = (start, float(u), float(v))
                        ft = None
                        for _vn, _sid in (("*Left", 3), ("*Right", 4)):
                            # 选面前转视角（相机射线拾取），失败换侧重试
                            model.ShowNamedView2(_vn, _sid)
                            model.ViewZoomtofit2()
                            try:
                                ft = _step(model, f"{path} 精确侧孔",
                                           lambda pt=pt: api.cut_right_hole_at(
                                               model, pt, f["diameter"], d_eff))
                                break
                            except BuildError:
                                ft = None
                        if ft is None:
                            # 曲面/回转体侧面无法直接选面时，回退至 right 基准面偏移直切
                            prof = {"type": "circle", "cx": float(u), "cy": float(v), "r": rad}
                            ft = _step(
                                model, f"{path} right基准面钻孔",
                                lambda prof=prof: api.cut_profile_from_plane(
                                    model, "right", prof,
                                    None if f.get("through") else d_eff,
                                    start_mm=start, reverse=rev,
                                ),
                            )
                        api.set_feature_name(
                            ft, f"{fid}_{k}" if len(positions) > 1 else fid)
                    method = "side_sketch_cut"
                    feat = ft

            if method is None:
                if htype == "counterbore":
                    cb_d, cb_depth = f["cb_diameter"], f["cb_depth"]
                    # 内孔深度从“起始面”量；沉孔已先吃掉 cb_depth，所以台阶面下
                    # 还要切 depth - cb_depth；through 时为贯穿。
                    if f.get("through"):
                        inner_depth = None
                    else:
                        inner_depth = float(depth) - float(cb_depth)
                        if inner_depth <= 0:
                            warnings.append(
                                f"{path}: 沉孔深度 {cb_depth:g} ≥ 孔深 {depth:g}，"
                                "内孔按贯穿处理")
                            inner_depth = None
                    if info is not None:
                        cb_feat = _step(model, f"{path} 沉孔",
                                        lambda: api.cut_circles_on_ref(
                                            model, info, positions, cb_d, cb_depth,
                                            reverse=f.get("reverse", False)))
                        step_info = _offset_face_info(
                            info, -cb_depth if info["kind"] == "top" else cb_depth)
                        feat = _step(model, f"{path} 内孔",
                                     lambda: api.cut_circles_on_ref(
                                         model, step_info, positions, f["diameter"],
                                         inner_depth, reverse=f.get("reverse", False)))
                    else:
                        z1 = float(f.get("start_offset", 0.0))
                        cb_feat = _step(model, f"{path} 沉孔",
                                        lambda: api.cut_circles_at(
                                            model, f["plane"], positions, cb_d, cb_depth, z1))
                        feat = _step(model, f"{path} 内孔",
                                     lambda: api.cut_circles_at(
                                         model, f["plane"], positions, f["diameter"],
                                         inner_depth, z1 - cb_depth))
                    api.set_feature_name(cb_feat, f"{fid}_cb")
                    method = "stepped_cut_blind" if inner_depth is not None else "stepped_cut"
                elif htype == "countersink":
                    import math
                    fall = math.tan(math.radians(f["cs_angle"] / 2.0))
                    cone_depth = (f["cs_diameter"] - f["diameter"]) / 2.0 / fall
                    draft = f["cs_angle"] / 2.0 - 90.0
                    if info is not None:
                        feat = _step(model, f"{path} 锥沉孔",
                                     lambda: api.cut_circles_on_ref(
                                         model, info, positions, f["cs_diameter"],
                                         cone_depth, reverse=f.get("reverse", False),
                                         draft_angle=draft))
                    else:
                        feat = _step(model, f"{path} 锥沉孔",
                                     lambda: api.cut_profile_at(
                                         model, f["plane"],
                                         {"type": "circle", "cx": positions[0][0],
                                          "cy": positions[0][1],
                                          "r": f["cs_diameter"] / 2.0},
                                         cone_depth, f.get("start_offset", 0.0), draft))
                    method = "draft_cut"
                else:
                    if info is not None:
                        feat = _step(model, f"{path} 孔",
                                     lambda: api.cut_circles_on_ref(
                                         model, info, positions, f["diameter"], depth,
                                         reverse=f.get("reverse", False)))
                    else:
                        # ISO 视角选面（SelectByID2 点选依赖相机射线；TOP 视角下
                        # 该面 InsertSketch 会静默失败，ISO 实测可靠）
                        try:
                            model.ShowNamedView2("*Isometric", 7)
                            model.ViewZoomtofit2()
                        except Exception:
                            pass
                        _rev = f.get("reverse", False)

                        def _circle_cut(_rev=_rev):
                            # reverse 传递修复（此前反向孔被忽略）+ 切向翻转重试
                            try:
                                return api.cut_circles_at(
                                    model, f["plane"], positions, f["diameter"],
                                    depth, f.get("start_offset", 0.0), _rev)
                            except RuntimeError:
                                return api.cut_circles_at(
                                    model, f["plane"], positions, f["diameter"],
                                    depth, f.get("start_offset", 0.0), not _rev)
                        feat = _step(model, f"{path} 孔", _circle_cut)
                    method = "tap_drill" if htype == "threaded" else "plain_cut"
                if feat is not None:
                    api.set_feature_name(feat, fid)

            if htype == 'threaded' and method != 'hole_wizard':
                td=f.get('thread_diameter');thread_depth=f.get('thread_depth',depth)
                if f.get('cosmetic_thread',True) and td is not None:
                    made=0
                    for k,(u,v) in enumerate(positions,1):
                        if info is not None:
                            point=refmod.local_uv_to_model(info,u,v);axis=info['normal']
                        elif f.get('plane')=='right':
                            point=(f.get('start_offset',0),float(u),float(v));axis=(1,0,0)
                        else:
                            point=(float(u),float(v),f.get('start_offset',0));axis=(0,0,1)
                        annotation=api.insert_cosmetic_thread(
                            model,point,td,f.get('spec') or f'M{td:g}',f.get('thread_standard',4),
                            through=bool(f.get('through',True)) and thread_depth is None,
                            depth_mm=thread_depth,axis=axis,edge_diameter_mm=f['diameter'],
                            callout=f.get('thread_callout'))
                        if annotation is not None:
                            api.set_feature_name(annotation,f'{fid}_thread_{k}');made+=1
                    if made==len(positions):method+='+cosmetic'
                    else:warnings.append(f'{path}: 装饰螺纹仅完成{made}/{len(positions)}，入口圆边或标注失败')
                else:
                    warnings.append(f'{path}: 螺纹按底孔建模，未生成装饰螺纹')

            holes_by_id[fid] = f
            hole_methods.append(f"{fid}:{htype}→{method}")
            print(f"[build-v2] {fid} 孔 {htype} Ø{f['diameter']:g} "
                  f"x{len(positions)} ({method})")

        elif op == "fillet":
            target = str(f.get("target", "base.vertical_corners"))
            tid, _, face = target.partition(".")
            face = face or "vertical_corners"
            src = states.get(tid) or next(iter(states.values()), None)
            if src is None:
                warnings.append(f"{path}: 圆角目标 {tid} 没有几何状态，跳过")
                continue
            try:
                if face in ("top_edges", "top", "bottom_edges", "bottom"):
                    # 圆边圆角延后到主体完成后执行：建模中段在该交接边上创建
                    # 圆角特征偶发不生效（ΔV=0），完成态重找边实测可靠
                    deferred_fillets.append((path, fid, f, src, face, pending))
                    run.defer(pending)
                    pending = None
                    print(f"[build-v2] {fid} 圆角 R{f['radius']:g} 延后到主体完成后")
                    continue
                src_prof = src.get("profile") or {}
                if src.get("side_plane"):
                    warnings.append(f"{path}: {tid} 为 {src['side_plane']} 基准面拉伸，vertical_corners 仅支持 front 面拉伸竖棱，跳过")
                    continue
                if not src_prof or src_prof.get("type") == "circle":
                    warnings.append(f"{path}: 圆轮廓或无轮廓特征不支持竖直棱圆角，跳过")
                    continue
                corners = _corner_points_mm(src_prof)
                depth = float(src["z1"] - src["z0"])
                feat, _via = _step(model, f"{path} 圆角 R{f['radius']:g}",
                                   lambda: api.fillet_vertical_edges(
                                       model, corners, depth, f["radius"]))
                api.set_feature_name(feat, fid)
                print(f"[build-v2] {fid} 圆角 R{f['radius']:g} 竖直棱")
            except Exception as exc:
                warnings.append(f"{path}: {exc}")

        elif op == "chamfer":
            tid, face = f["target"].split(".", 1)
            src = states.get(tid)
            if src is None:
                warnings.append(f"{path}: 倒角目标 {tid} 没有几何状态，跳过")
                continue
            try:
                raw = []
                if face in ("vertical_corners", "vertical"):
                    depth = float(src["z1"] - src["z0"])
                    edges = api.find_vertical_edges(
                        model, depth, _corner_points_mm(src["profile"]))
                elif face in ("top_edges", "top"):
                    raw = api.find_edges_at_z(model, float(src["z1"]))
                    edges = _edges_on_profile_at_z(raw, src["profile"])
                elif face in ("bottom_edges", "bottom"):
                    raw = api.find_edges_at_z(model, float(src["z0"]))
                    edges = _edges_on_profile_at_z(raw, src["profile"])
                else:
                    warnings.append(f"{path}: 不支持的倒角目标 {f['target']}")
                    continue
                if os.environ.get("AIMR_DEBUG_REFS"):
                    print(f"[ref-dbg] chamfer {f['target']}: raw={len(raw)} "
                          f"filtered={len(edges)}")
                if not edges:
                    warnings.append(f"{path}: 倒角目标 {f['target']} 没有找到边")
                    continue
                feat = _step(model, f"{path} 倒角 C{f['distance']:g}",
                             lambda: api.chamfer_edges(
                                 model, edges, f["distance"], f["angle"]))
                api.set_feature_name(feat, fid)
                chamfer_done.append(f"C{f['distance']:g}×{len(edges)}")
                print(f"[build-v2] {fid} 倒角 C{f['distance']:g} ({len(edges)} 条边)")
            except Exception as exc:
                warnings.append(f"{path}: {exc}")

        elif op == "cosmetic_thread":
            def annotate():
                note = api.insert_cosmetic_thread(model, f["center_mm"], f["thread_diameter"], f["spec"],
                                                  through=False, depth_mm=f["depth"], axis=f["axis"],
                                                  edge_diameter_mm=f["edge_diameter"], callout=f["thread_callout"])
                if note is None:
                    raise RuntimeError("指定圆边未生成装饰螺纹")
                return note

            note = _step(model, f"{path} 装饰螺纹", annotate)
            api.set_feature_name(note, fid)

        elif op == "pattern":
            try:
                if f["type"] == "linear":
                    feat = _step(model, f"{path} 线性阵列",
                                 lambda: api.linear_pattern(
                                     model, f["source"], f["direction"],
                                     f["count"], f["spacing"], f.get("reverse", False)))
                else:
                    center = f.get("center")
                    if center is None:
                        center = _pattern_center(f["source"][0], holes_by_id, states)
                    feat = _step(model, f"{path} 圆周阵列",
                                 lambda: api.circular_pattern(
                                     model, f["source"], center, f["count"],
                                     f["angle"], f.get("reverse", False)))
                api.set_feature_name(feat, fid)
                pattern_done.append(f"{f['type']}×{f['count']}")
                print(f"[build-v2] {fid} 阵列 {f['type']} x{f['count']}")
            except Exception as exc:
                warnings.append(f"{path}: {exc}")

        else:
            warnings.append(f"{path}: 未知 op {op!r}，跳过")

    if pending is not None:
        if control is not None:
            control.check(model)
        run.complete(pending, model, warnings[pending_warn_at:])
        if control is not None:
            control.step(None, run.summary())
        cp = plan["checkpoint_by_id"].get(pending["id"])
        if cp:
            save_checkpoint(cp, pending["id"])
        pending = None

    # 延后圆角：在完成态几何上重找边再倒（细节最后；建模中段创建偶发不生效）
    for (_dp, _dfid, _df, _dsrc, _dface, _rec) in deferred_fillets:
        run.resume(_rec, model)
        _warn_at = len(warnings)
        try:
            z_edge = float(_dsrc["z1"] if _dface.startswith("top") else _dsrc["z0"])
            candidates=api.find_edges_at_z(model,z_edge)
            if _df.get('edge_kind','all')!='all':
                candidates=[item for item in candidates if item[1]==_df['edge_kind']]
            edges = _edges_on_profile_at_z(
                candidates, _dsrc["profile"])
            if not edges:
                raise RuntimeError("延后圆角没有找到边")
            if _df.get('expected_edges') is not None and len(edges)!=_df['expected_edges']:
                raise RuntimeError(f"圆角边数不符：要求{_df['expected_edges']}，实际{len(edges)}")
            if _df.get('edge_kind')=='line':
                def verified_finish():
                    try:
                        feature,evidence=fillet_operations.fillet_lines(model,edges,_df['radius'],_dfid)
                    except fillet_operations.FilletCoverageError as exc:
                        _rec['detail']={'target':_df['target'],'radius_mm':_df['radius'],
                                        'edge_kind':'line','edge_count':len(edges),'fillet_evidence':exc.evidence}
                        raise
                    _rec['detail']={'target':_df['target'],'radius_mm':_df['radius'],
                                    'edge_kind':'line','edge_count':len(edges),'fillet_evidence':evidence}
                    return feature,'verified_straight_edges'
                feat,_via=_step(model,f"{_dp} 圆角 R{_df['radius']:g}",verified_finish)
            else:
                feat, _via = _step(model, f"{_dp} 圆角 R{_df['radius']:g}",
                                   lambda e=edges, r=_df["radius"]: api.fillet_edges(model, e, r))
            api.set_feature_name(feat, _dfid)
            _rec.setdefault('detail',{'target':_df['target'],'radius_mm':_df['radius'],
                            'edge_kind':_df.get('edge_kind','all'),'edge_count':len(edges)})
            print(f"[build-v2] {_dfid} 延后圆角 R{_df['radius']:g} ({len(edges)} 条边)")
        except Exception as exc:
            run.note_error(model, f"{_dp} 延后圆角", exc)
            warnings.append(f"{_dp}: {exc}")
        run.complete(_rec, model, warnings[_warn_at:])
        cp = plan["checkpoint_by_id"].get(_dfid)
        if cp and _rec.get("ok"):
            save_checkpoint(cp, _dfid)

    api.rebuild(model)
    vol = api.volume_m3(model)
    bodies = api.body_count(model)
    print(f"[build-v2] 体积: {vol} m³" if vol is not None else "[build-v2] 体积: 读取失败")
    if bodies is not None and bodies > 1:
        warnings.append(f"模型包含 {bodies} 个实体（可能有未合并/悬空特征）")
        print(f"[build-v2] ⚠ 实体数={bodies}，请检查是否有未合并特征")
        # 几何级自愈：有"部分接触但没埋"的特征时，加大埋入预算整树重建一次
        if partial_contacts and not junction_boost and resume_from is None and control is None:
            print("[build-v2] ⚠ 加大埋入预算整树重建一次（几何级自愈）")
            return _build_v2(norm, session=session, out_dir=out_dir,
                             visible=visible, preview=preview, comp=comp,
                             junction_boost=True)

    # 薄片面扫描（楔形缝/近相切兜底；离线或读取失败时 available=False）
    quality = quality_scan.scan_part(model)
    if quality.get("available") and quality.get("sliver_faces"):
        warnings.append(f"检出 {quality['sliver_faces']} 个薄片面"
                        f"（面积 < {quality['threshold_mm2']:g} mm²），存在破面/缝风险")

    # 期望包围盒：所有实体特征（拉伸/回转/球）的包围盒并集
    xmins, ymins, xmaxs, ymaxs = [], [], [], []
    zmin, zmax = float("inf"), float("-inf")
    for (x0, y0, z0, x1, y1, z1) in bounds_list:
        xmins.append(x0); ymins.append(y0); xmaxs.append(x1); ymaxs.append(y1)
        zmin = min(zmin, z0)
        zmax = max(zmax, z1)
    dims_m, _ = api.read_part_box_m(model)
    if xmins:
        expect = ((max(xmaxs) - min(xmins)) / 1000.0,
                  (max(ymaxs) - min(ymins)) / 1000.0,
                  (zmax - zmin) / 1000.0)
    else:
        expect = dims_m
    tol = 2e-4  # 0.2mm（基准：轴对齐棱柱/同轴圆柱件 SW 包围盒是精确的）
    curved = int((quality or {}).get("curved_faces") or 0)
    dims_ok = all(abs(d - e) <= tol for d, e in zip(dims_m, expect))
    if not dims_ok and curved:
        # 曲面相交件上 SW GetPartBox/IFace2.GetBox 基于曲面参数域，是**近似值**
        # （实测锥×柱相交件 z 向多报 ~0.9mm，体积证明几何正确），按曲面件容差放宽
        loose = tol + 0.02 * (max(expect) if expect else 0.0)
        if all(abs(d - e) <= loose for d, e in zip(dims_m, expect)):
            dims_ok = True
            worst = max(abs(d - e) for d, e in zip(dims_m, expect)) * 1000
            warnings.append(
                f"包围盒与期望差 {worst:.2f}mm（含 {curved} 个曲面面片，SW 近似包围盒），"
                "已按曲面件容差 2% 判定通过；精确几何以体积/特征树为准")
    if not dims_ok:
        warnings.append(
            f"包围盒 {tuple(round(d * 1000, 3) for d in dims_m)}mm 与期望 "
            f"{tuple(round(e * 1000, 3) for e in expect)}mm 不符")

    # 验证层（优化方案 L4）：独立核对实体数/尺寸/孔轴/圆柱碎面/薄片面/特征存在性
    tree = api.feature_tree(model)
    dims_expected_mm = [round(v * 1000.0, 3) for v in expect]
    val = validator.validate_model(
        model, norm, plan, dims_expected_mm=dims_expected_mm,
        tree=tree, execution=run.summary())
    for _f in val.get("findings") or []:
        # 尺寸/薄片/实体数已有即时告警，这里只补充新的 L4 发现
        if _f["severity"] in ("error", "warning") and _f["code"] not in (
                "DIM_MISMATCH", "SLIVER_FACE", "BODY_COUNT_MISMATCH"):
            warnings.append(f"[{_f['code']}] {_f['message']}")
    if not val.get("ok", True):
        print("[build-v2] ⚠ 设计意图验证未通过："
              + "；".join(validator.finding_messages(val)))
    out_dir = Path(out_dir or PROJECT_ROOT / "output").resolve()
    safe = re.sub(r'[\\/:*?"<>|]', "_", norm["name"]) or "model"

    # v3.7.0: Automatic real SolidWorks material assignment + enterprise custom properties + mass readback
    mfg_report = None
    mfg_cfg = norm.get("manufacturing")
    drw_mat = (norm.get("drawing") or {}).get("material") if isinstance(norm.get("drawing"), dict) else ""
    if mfg_cfg or drw_mat:
        mc = dict(mfg_cfg or {})
        mat_in = mc.get("material") or drw_mat or "Q235"
        mat_res = None
        if mc.get("auto_apply_material", True):
            mat_res = mfg_prim.apply_sw_material(model, mat_in)
            if mat_res.get("error"):
                warnings.append(f"SolidWorks 赋材异常: {mat_res['error']}")
        props_res = None
        if mc.get("auto_custom_props", True):
            std_props = mfg_prim.build_standard_custom_properties(
                part_name=norm["name"],
                material=mat_in,
                drawing_no=mc.get("drawing_no") or (norm.get("drawing") or {}).get("drawing_no", ""),
                heat_treatment=mc.get("heat_treatment", ""),
                surface_finish=mc.get("surface_finish", ""),
                general_tolerance=mc.get("general_tolerance", "GB/T 1804-m"),
                surface_roughness=mc.get("surface_roughness", "Ra 3.2"),
                process=mc.get("process", "CNC 机加工"),
                revision=mc.get("revision", "Rev.A"),
                designer=mc.get("designer", "AIMR-v3.7"),
                model_filename=f"{safe}.sldprt",
            )
            props_res = mfg_prim.apply_sw_custom_properties(model, std_props)
        api.rebuild(model)
        mass_res = mfg_prim.read_sw_mass_properties(model)
        mfg_report = {
            "material": mat_res,
            "custom_properties": props_res,
            "mass_properties": mass_res,
        }

    if control is not None:
        control.check(model)
    delivered = delivery.save_delivery(
        session, norm["name"], out_dir, val, dims_ok=dims_ok,
        compliance_ok=comp.ok if comp else True,
        review_reasons=norm.get("review_reasons", ()))
    out_dir = Path(delivered["artifact_dir"])
    path = Path(delivered["saved"]) if delivered["saved"] else out_dir / f"{safe}.sldprt"
    saved = delivered["save_ok"]
    if not saved:
        warnings.append(f"保存失败：{path}")
    if saved:
        try:
            # 设计意图中间表示随零件一起落盘，便于审查/重新编译/恢复
            intent_ir.save_intent(intent, out_dir / f"{safe}.intent.json")
        except Exception as exc:
            warnings.append(f"Intent IR 保存失败: {type(exc).__name__}: {exc}")

    # v3.7.0: Automatic 1:1 flat-pattern DXF export for native sheet-metal parts
    flat_dxf_path = None
    has_sheet_metal = any(
        f.get("op") == "sheet_metal_base" and f.get("export_flat_dxf", True)
        for f in norm.get("features", [])
    )
    if saved and has_sheet_metal:
        dxf_target = out_dir / f"{safe}_flat.dxf"
        try:
            dxf_res = _step(model, "导出钣金1:1展开DXF", lambda: mfg_prim.export_sheet_metal_flat_dxf(model, path, dxf_target))
            if dxf_res and dxf_res.get("ok"):
                flat_dxf_path = dxf_res["dxf_path"]
                print(f"[build-v2] 钣金展开 DXF 导出: {flat_dxf_path}")
            else:
                warnings.append(f"钣金展开 DXF 导出失败: {(dxf_res or {}).get('error')}")
        except Exception as exc:
            warnings.append(f"钣金展开 DXF 导出异常: {exc}")

    stl_path = None
    if preview:
        sp = out_dir / f"{safe}.stl"
        try:
            if _step(model, "导出STL", lambda: api.export_stl(model, sp)):
                stl_path = str(sp)
                print(f"[build-v2] STL 导出: {sp}")
        except Exception as exc:
            warnings.append(f"STL 导出失败: {exc}")

    step_path = None
    if export_step:
        stp = out_dir / f"{safe}.step"
        try:
            ok_step = _step(model, "导出STEP", lambda: api.export_step(model, stp) or mfg_prim.export_step_unicode_safe(model, stp))
            if ok_step:
                step_path = str(stp)
                print(f"[build-v2] STEP 导出: {stp}")
        except Exception as exc:
            warnings.append(f"STEP 导出失败: {exc}")

    run.finish(model)

    # 版本快照（与 v1 同一套目录约定）：run_edit 靠 latest.json 读取 v2 定义
    history_dir = None
    if control is None:
        try:
            # Failed/review-only runs must not advance the editable model's latest version.
            hist_root = (PROJECT_ROOT / "output" / "history" / safe if delivered["accepted"]
                         else out_dir / "history")
            nums = [int(d.name[1:]) for d in hist_root.glob("v*") if d.name[1:].isdigit()]
            vs = hist_root / f"v{max(nums, default=0) + 1}"
            vs.mkdir(parents=True, exist_ok=True)
            if saved and path.exists():
                shutil.copy2(path, vs / path.name)
            (vs / "instruction.json").write_text(
                json.dumps(norm, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                for _fn, _obj in (("intent.json", intent),
                                  ("plan.json", compiler.public_plan(plan)),
                                  ("execution.json", run.summary()),
                                  ("validation.json", val)):
                    (vs / _fn).write_text(
                        json.dumps(_obj, ensure_ascii=False, indent=2),
                        encoding="utf-8")
            except Exception as _exc:            # noqa: BLE001 - 诊断文件失败不影响零件
                warnings.append(f"执行诊断文件保存失败: {_exc}")
            hist_root.mkdir(parents=True, exist_ok=True)
            if delivered["accepted"]:
                (hist_root / "latest.json").write_text(
                    json.dumps(norm, ensure_ascii=False, indent=2), encoding="utf-8")
            history_dir = str(vs)
            print(f"[build-v2] 版本快照: {vs}")
        except Exception as exc:
            warnings.append(f"版本快照失败: {type(exc).__name__}: {exc}")

    report = {
        **delivered,
        "schema_version": "2.0",
        "code_provenance": source_provenance,
        "instruction_binding_origin": "normalized_at_build",
        "name": norm["name"],
        "dims_mm": tuple(round(d * 1000, 3) for d in dims_m),
        "dims_ok": dims_ok,
        "_volume_m3": vol,
        "bodies": bodies,
        "holes": [f"{h.get('spec') or '孔'} Ø{h['diameter']:g} x{len(h['positions'])}"
                  for h in norm.get("features", []) if h["op"] == "hole"],
        "fillets": [f"R{f['radius']:g}" for f in norm.get("features", [])
                    if f["op"] == "fillet"],
        "chamfers": chamfer_done,
        "patterns": pattern_done,
        "hole_methods": hole_methods,
        "revolves": [f"球 Ø{f['diameter']:g}" if f["op"] == "sphere"
                     else f"回转 {f['angle']:g}°"
                     for f in norm.get("features", [])
                     if f["op"] in ("revolve", "sphere")],
        "features": tree,
        "execution_order": exec_meta,
        "junctions": junctions_done,
        "quality": quality,
        "intent": intent,
        "plan": compiler.public_plan(plan),
        "execution": run.summary(),
        "resumed_from": resume_info,
        "validation": val,
        "recovery_hints": recovery.hints_for_warnings(warnings),
        "history": history_dir,
        "warnings": warnings,
        "compliance": comp.to_dict() if comp else None,
        "compliance_ok": comp.ok if comp else True,
        "stl": stl_path,
        "step": step_path,
        "flat_dxf": flat_dxf_path,
        "manufacturing": mfg_report,
        "elapsed_s": round(time.time() - t0, 1),
    }
    delivery.write_report(report, instruction=norm)
    if not visible:
        try:
            session.close_current()      # 批量建模不留窗口
        except Exception:
            pass
    return report


def build(instr: dict, session: SWSession = None, out_dir=None, visible: bool = True,
          preview: bool = False, resume_from=None, control=None, export_step: bool = False) -> dict:
    """执行一条建模指令，返回建模报告（dict）。

    preview=True 时额外导出 STL（供 tools/make_preview.py 生成单文件 3D 预览页）。
    """
    t0 = time.time()
    source_provenance = artifacts.code_provenance(PROJECT_ROOT)
    log = SessionLog()

    # ⓪ 国标校验：不合格就不启动 SolidWorks（阶段 4）
    comp = validate_compliance(instr)
    log.event("compliance_check", ok=comp.ok)
    if not comp.ok:
        blocked = _blocked_report(instr, comp)
        log.finish(report=blocked)
        return blocked

    norm = schema.validate_instruction(instr)  # 校验失败抛 SchemaError
    if control is not None and (session is None or norm.get("version") != "2.0"):
        raise ValueError("Controlled execution requires a bound session and schema v2")
    if norm.get("version") == "2.0":
        global _ACTIVE_EXEC
        try:
            return _build_v2(norm, session=session, out_dir=out_dir,
                             visible=visible, preview=preview, comp=comp, resume_from=resume_from,
                             control=control, export_step=export_step)
        except Exception:
            if control is not None and _ACTIVE_EXEC is not None:
                control.failure(_ACTIVE_EXEC.summary())
            raise
        finally:
            _ACTIVE_EXEC = None          # 失败/成功都清掉执行日志钩子
    if resume_from is not None:
        raise ValueError('Checkpoint continuation requires schema v2')
    base = norm["base_feature"]
    log.save_json("instruction.json", norm)
    log.event("instruction", part=norm["name"])
    warnings = []
    for h in base["holes"]:
        if h.get("warn"):
            warnings.append(h["warn"])

    session = session or SWSession(visible=visible)
    model = session.new_part()

    # 1) 基准面 + 轮廓（含孔）+ 拉伸
    plane = _step(model, "选择基准面", lambda: api.select_plane(model, base["plane"]))
    print(f"[build] 基准面: {plane}")
    sketch_result = _step(model, "基础草图", lambda: api.sketch_profile_with_holes(
        model, base["profile"], base["holes"]))
    sketch_dims = 0
    if isinstance(sketch_result, dict):
        sketch_dims = int(sketch_result.get("dims_added", 0))
        warnings.extend(sketch_result.get("warnings") or [])
    print(f"[build] 草图完成: {base['profile']['type']} + 孔 x{len(base['holes'])}"
          f" + 草图尺寸 x{sketch_dims}")
    _step(model, "拉伸凸台", lambda: api.boss_extrude(model, base["depth"]))
    print(f"[build] 拉伸凸台: {base['depth']:g}mm")

    # 1.1) 多级凸台（v1.1 features：在当前实体顶面叠加拉伸）
    for i, ft in enumerate(norm.get("features") or []):
        _step(model, f"凸台[{i}]拉伸",
              lambda ft=ft: api.boss_extrude_on_face(model, ft["profile"], ft["depth"]))
        print(f"[build] 顶面凸台[{i}]: {ft['profile']['type']} 深 {ft['depth']:g}mm")

    # 2) 切除（在实体顶面画轮廓，贯穿或盲切）
    for i, c in enumerate(norm.get("cuts", [])):
        _, box = api.read_part_box_m(model)
        z_top = max(float(box[2]), float(box[5]))
        xmin, ymin, xmax, ymax = schema.profile_bounds(c["profile"])
        cx, cy = (xmin + xmax) / 2.0, (ymin + ymax) / 2.0
        def _select_top():
            if not api.select_face_by_point(model, cx / 1000.0, cy / 1000.0, z_top):
                raise RuntimeError("未能选中实体顶面")

        _step(model, f"贯穿切除[{i}]", _select_top)
        _cut_depth = None if c.get("through_all") else c.get("depth")
        _step(model, f"贯穿切除[{i}]",
              lambda c=c, d=_cut_depth: api.cut_profile_through_all(model, c["profile"], depth_mm=d))
        print(f"[build] 贯穿切除 {i + 1}: 完成")

    # 3) 圆角（竖直棱）
    via = None
    for f in norm.get("fillets", []):
        corners = _corner_points_mm(base["profile"])
        _, via = _step(model, f"圆角 R{f['radius']:g}",
                       lambda: api.fillet_vertical_edges(
                           model, corners, base["depth"], f["radius"]))
        print(f"[build] 圆角 R{f['radius']:g}（{len(corners)} 条竖直棱，调用形式 {via}）")

    api.rebuild(model)

    # 4) 尺寸核验（外包围盒 vs 指令轮廓）
    dims_m, _ = api.read_part_box_m(model)
    xmin, ymin, xmax, ymax = schema.profile_bounds(base["profile"])
    expect_m = ((xmax - xmin) / 1000.0, (ymax - ymin) / 1000.0, base["depth"] / 1000.0)
    tol = 2e-4  # 0.2mm
    dims_ok = all(abs(d - e) <= tol for d, e in zip(dims_m, expect_m))
    if not dims_ok:
        warnings.append(
            f"包围盒 {tuple(round(d * 1000, 3) for d in dims_m)}mm 与期望 "
            f"{tuple(round(e * 1000, 3) for e in expect_m)}mm 不符"
        )

    # 5) 保存
    # ⚠ 必须 resolve 成**绝对路径**：SolidWorks 的当前目录不是本项目目录，
    #   传相对路径（如 --out output）会被它解析到自己的工作目录 → SaveAs4 返回
    #   (False, 1, 0)，**静默保存失败**（2026-10-19 实测踩到）。
    out_dir = Path(out_dir or PROJECT_ROOT / "output").resolve()
    safe = re.sub(r'[\\/:*?"<>|]', "_", norm["name"]) or "model"
    legacy_plan = {"expected_bodies": 1, "expected_holes": []}
    curve_features = [{"id": "base", "op": "extrude", "plane": base["plane"],
                       "profile": base["profile"]}]
    # v1.1 bosses/cuts use the model's Z-normal top face. Their XY cylinder
    # axes are invariant under the top-face height chosen at runtime.
    curve_features.extend({"id": f"boss{i}", "op": "extrude", "plane": "front",
                           "profile": f["profile"]}
                          for i, f in enumerate(norm.get("features") or []))
    curve_features.extend({"id": f"cut{i}", "op": "cut", "plane": "front",
                           "profile": f["profile"]}
                          for i, f in enumerate(norm.get("cuts") or []))
    legacy_plan["expected_curves"], legacy_plan["unverified_curve_features"] = (
        compiler.expected_profile_curves(curve_features, {}))
    review_reasons = list(norm.get("review_reasons") or [])
    if base["plane"] == "front":
        legacy_plan["expected_holes"] = [
            {"feature": "base", "index": i, "center_mm": [*h["pos"], 0],
             "axis": [0, 0, 1], "radii_mm": [h["diameter_mm"] / 2]}
            for i, h in enumerate(base["holes"])]
    elif base["holes"]:
        review_reasons.append("舊版側平面孔軸尚未完成座標驗證，請使用v2指令或人工複核")
    val = validator.validate_model(model, norm, legacy_plan,
                                   dims_expected_mm=[v * 1000 for v in expect_m])
    delivered = delivery.save_delivery(session, norm["name"], out_dir, val,
                                        dims_ok=dims_ok, compliance_ok=comp.ok,
                                        review_reasons=review_reasons)
    out_dir = Path(delivered["artifact_dir"])
    path = Path(delivered["saved"]) if delivered["saved"] else out_dir / f"{safe}.sldprt"
    saved = delivered["save_ok"]
    if not saved:
        warnings.append(f"保存失败：{path}（路径不可写、文件被占用，或用了相对路径）")

    # 5.1) STEP 导出（drawing.mode=step 的 CAD 备选链路交换格式，Wave 1 / A4）
    step_path = None
    if (norm.get("drawing") or {}).get("mode") == "step":
        sp = out_dir / f"{safe}.step"
        if _step(model, "导出STEP", lambda: api.export_step(model, sp)):
            step_path = str(sp)
            print(f"[build] STEP 导出: {sp}")
        else:
            warnings.append(f"STEP 导出失败: {sp}")

    # 5.2) STL 导出（--preview 的 3D 预览链路输入，Wave 2 / B1）
    stl_path = None
    if preview:
        sp = out_dir / f"{safe}.stl"
        try:
            if _step(model, "导出STL", lambda: api.export_stl(model, sp)):
                stl_path = str(sp)
                print(f"[build] STL 导出: {sp}")
            else:
                warnings.append(f"STL 导出失败: {sp}")
        except Exception as exc:
            warnings.append(f"STL 导出失败: {type(exc).__name__}: {exc}")

    tree = api.feature_tree(model)

    # 6) 版本快照（Wave 2 / B2）：history/<零件>/vN/{sldprt,instruction.json} + latest.json
    history_dir = None
    try:
        hist_root = (PROJECT_ROOT / "output" / "history" / safe if delivered["accepted"]
                     else out_dir / "history")
        nums = [int(d.name[1:]) for d in hist_root.glob("v*") if d.name[1:].isdigit()]
        vs = hist_root / f"v{max(nums, default=0) + 1}"
        vs.mkdir(parents=True, exist_ok=True)
        if saved:
            shutil.copy2(path, vs / path.name)
        (vs / "instruction.json").write_text(
            json.dumps(norm, ensure_ascii=False, indent=2), encoding="utf-8")
        hist_root.mkdir(parents=True, exist_ok=True)
        if delivered["accepted"]:
            (hist_root / "latest.json").write_text(
                json.dumps(norm, ensure_ascii=False, indent=2), encoding="utf-8")
        history_dir = str(vs)
        print(f"[build] 版本快照: {vs}")
    except Exception as exc:
        warnings.append(f"版本快照失败: {type(exc).__name__}: {exc}")

    report = {
        **delivered,
        "name": norm["name"],
        "code_provenance": source_provenance,
        "instruction_binding_origin": "normalized_at_build",
        "dims_mm": tuple(round(d * 1000, 3) for d in dims_m),
        "dims_ok": dims_ok,
        "holes": [f"{h.get('spec') or '孔'} Ø{h['diameter_mm']:g} @({h['pos'][0]:g},{h['pos'][1]:g})"
                  for h in base["holes"]],
        "fillets": [f"R{f['radius']:g}" for f in norm.get("fillets", [])],
        "fillet_call": via,
        "features": tree,
        "validation": val,
        "sketch_dimensions": sketch_dims,
        "warnings": warnings,
        "compliance": comp.to_dict(),
        "compliance_ok": comp.ok,
        "step": step_path,
        "stl": stl_path,
        "history": history_dir,
        "log_dir": log.path,
        "elapsed_s": round(time.time() - t0, 1),
    }
    delivery.write_report(report, instruction=norm)
    log.finish(report=report)
    if not visible:
        try:
            session.close_current()      # 批量建模不留窗口
        except Exception:
            pass
    return report
