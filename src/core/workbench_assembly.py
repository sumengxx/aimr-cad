"""Source-bound workbench jobs for one-click part build, assembly and motion tests."""

from collections import Counter
import csv
from hashlib import sha256
from heapq import nlargest
import json
import math
import os
from pathlib import Path
import re
import shutil
from uuid import uuid4

from assembly.kinematic_schema import validate_kinematic_spec

from . import assembly_task, drawing_catalog, drawing_requirements, part_task, workbench_drawings as drawings
from . import workflow_runner as workflow


JOB_STATES = {"queued", "running"}
FILES = {
    "sldasm": "assembly.SLDASM",
    "slddrw": "assembly.slddrw",
    "pdf": "assembly.pdf",
    "views": "assembly_views.png",
    "bom": "bom.csv",
    "evidence": "acceptance.json",
}
ARCHIVE = "assembly.zip"
MAX_PLAN_BYTES = 512 * 1024
_ALIAS = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}")
_FILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\.sldprt", re.I)
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)
_PART_ROOTS = ("output", "deliverables")
_SOURCE_LIMIT = 200


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _vector(items, length):
    return isinstance(items, list) and len(items) == length and all(_finite(n) for n in items)


def _pose(value):
    if not _vector(value, 16) or value[12:] != [1, 0, 0, 0] or max(map(abs, value[9:12])) > 100:
        raise ValueError("位姿须为 16 个有限数值，平移以米为单位，缩放为 1。")
    r = value[:9]
    det = r[0]*(r[4]*r[8]-r[5]*r[7]) - r[1]*(r[3]*r[8]-r[5]*r[6]) + r[2]*(r[3]*r[7]-r[4]*r[6])
    if abs(det - 1) > 1e-6 or any(abs(sum(r[i*3+k]*r[j*3+k] for k in range(3)) - (i == j)) > 1e-6
                                   for i in range(3) for j in range(3)):
        raise ValueError("位姿的前三行须为右手正交旋转矩阵。")
    return value


def _object_list(value, limit, label):
    if not isinstance(value, list) or len(value) > limit or not all(isinstance(row, dict) for row in value):
        raise ValueError(f"{label}须为对象列表，最多 {limit} 条。")
    return value


def _name(value, pattern, label):
    if not isinstance(value, str) or not pattern.fullmatch(value) or _RESERVED.match(value):
        raise ValueError(f"{label}无效。")
    return value


def _binding(path):
    return {"path": drawing_requirements.source_reference(path), "sha256": workflow.sha(path)}


def _native_part_path(name):
    if not isinstance(name, str):
        raise ValueError("零件文件必须使用项目内的相对路径。")
    path = (workflow.ROOT / name).resolve()
    if not path.is_relative_to(workflow.ROOT.resolve()) or not any(
            path.is_relative_to((workflow.ROOT / folder).resolve()) for folder in _PART_ROOTS):
        raise ValueError("零件文件须在项目 output 或 deliverables 内。")
    if path.suffix.lower() != ".sldprt" or not path.is_file():
        raise ValueError("零件文件必须是已有的 SolidWorks SLDPRT。")
    return path


def _part_file(row):
    actual = _binding(_native_part_path(row["path"]))
    if row["sha256"] != actual["sha256"]:
        raise ValueError("零件文件 SHA-256 与确认方案不符。")
    return actual


def _task_binding(store, row):
    task = store.get(row["task_id"])
    return _confirmed_binding(store, row, task)


def _confirmed_binding(store, row, task):
    if (type(row["version"]) is not int or row["version"] < 1 or row["version"] != task["plan_version"]
            or task.get("family") in part_task.ASSEMBLY_FAMILIES or task.get("geometry_limitation")
            or task["status"] not in ("confirmed", "accepted")):
        raise ValueError("须绑定当前版本的已确认单件任务；待复核试件或装配任务不可用。")
    base = store.directory(task["task_id"]) / f'v{task["plan_version"]}'
    plan = _binding(base / "plan.json")
    if plan["sha256"] != task["plan_sha256"]:
        raise workflow.IntegrityError("已确认零件方案文件已变化。")
    part_task._read_confirmed_plan(base / "plan.json", plan["sha256"])
    return {"task_id": task["task_id"], "version": task["plan_version"], "plan": plan}


def _temporary_source(name):
    name = name.casefold()
    return (name.startswith((".", "~")) or name in {"tmp", "temp", "locks", "__pycache__"}
            or re.fullmatch(r"tmp[a-z0-9_]{8}", name) is not None
            or name.endswith((".tmp", ".lock")) or ".tmp." in name or ".lock." in name)


def _native_part_candidates():
    project = workflow.ROOT.resolve()
    for folder in _PART_ROOTS:
        try:
            root = (project / folder).resolve()
        except (OSError, RuntimeError):
            continue
        if not root.is_relative_to(project):
            continue
        for directory, subdirs, files in os.walk(root, followlinks=False):
            base = Path(directory)
            kept = []
            for name in subdirs:
                try:
                    path = base / name
                    # Avoid symlinks and junctions, including Windows directory links.
                    if not _temporary_source(name) and path.resolve() == path:
                        kept.append(name)
                except (OSError, RuntimeError):
                    continue
            subdirs[:] = kept
            for name in files:
                if not name.lower().endswith(".sldprt") or _temporary_source(name):
                    continue
                try:
                    path = _native_part_path(str(base / name))
                    yield path.stat().st_mtime_ns, path
                except (OSError, RuntimeError, ValueError):
                    continue


def _round_vec(values):
    return [round(float(v), 4) if abs(float(v)) > 1e-9 else 0.0 for v in values]


def _profile_center_radius(profile):
    if not isinstance(profile, dict):
        return (0.0, 0.0), None
    ptype = profile.get("type")
    if ptype == "rect":
        try:
            x, y, w, h = float(profile["x"]), float(profile["y"]), float(profile["w"]), float(profile["h"])
            return (x + w / 2.0, y + h / 2.0), None
        except (KeyError, TypeError, ValueError):
            return (0.0, 0.0), None
    if ptype == "circle":
        try:
            cx, cy, r = float(profile.get("cx", 0.0)), float(profile.get("cy", 0.0)), float(profile["r"])
            return (cx, cy), (r if r > 0 else None)
        except (KeyError, TypeError, ValueError):
            return (0.0, 0.0), None
    if ptype == "polygon" and isinstance(profile.get("points"), list) and profile["points"]:
        try:
            xs = [float(p[0]) for p in profile["points"]]
            ys = [float(p[1]) for p in profile["points"]]
            return ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0), None
        except (IndexError, TypeError, ValueError):
            return (0.0, 0.0), None
    return (0.0, 0.0), None


def _plane_basis(plane):
    name = str(plane or "front").casefold()
    if name == "top":
        return (1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)
    if name == "right":
        return (0.0, 0.0, -1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)
    return (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)


def _plane_point(basis, u, v, w):
    ux, uy, uz = basis[0]
    vx, vy, vz = basis[1]
    wx, wy, wz = basis[2]
    return [u * ux + v * vx + w * wx, u * uy + v * vy + w * wy, u * uz + v * vz + w * wz]


def _parse_on_ref(on):
    if isinstance(on, dict):
        return str(on.get("target") or ""), str(on.get("kind") or "")
    if isinstance(on, str) and "." in on:
        target, kind = on.split(".", 1)
        return target.strip(), kind.strip()
    return "", ""


def _extract_reference_faces(instruction):
    """Derive local geometric mate reference hints from a normalized instruction (zero COM)."""
    if not isinstance(instruction, dict):
        return []
    refs = []
    seen = set()

    def add(label, kind, origin_mm, axis, radius_mm=None):
        if len(refs) >= 24:
            return
        o = _round_vec(origin_mm)
        a = _round_vec(axis)
        r = round(float(radius_mm), 4) if radius_mm is not None else None
        key = (kind, tuple(o), tuple(a), r)
        if key in seen:
            return
        seen.add(key)
        item = {"label": label, "kind": kind, "origin_mm": o, "axis": a}
        if r is not None:
            item["radius_mm"] = r
        refs.append(item)

    if str(instruction.get("version") or "") == "2.0" and isinstance(instruction.get("features"), list):
        states = {}
        first_extrude = True
        for idx, ft in enumerate(instruction["features"]):
            if not isinstance(ft, dict):
                continue
            op = ft.get("op")
            fid = str(ft.get("id") or f"F{idx + 1}")
            if op == "extrude":
                parent_id, parent_face = _parse_on_ref(ft.get("on"))
                parent = states.get(parent_id)
                basis = parent["basis"] if parent else _plane_basis(ft.get("plane"))
                try:
                    depth = float(ft.get("depth", 0.0))
                    offset = float(ft.get("start_offset", 0.0))
                except (TypeError, ValueError):
                    continue
                if depth <= 0:
                    continue
                if parent:
                    z0 = (parent["z0"] if parent_face == "bottom" else parent["z1"]) + offset
                else:
                    z0 = offset
                z1 = z0 - depth if ft.get("reverse") else z0 + depth
                (cx, cy), radius = _profile_center_radius(ft.get("profile"))
                states[fid] = {"basis": basis, "z0": min(z0, z1), "z1": max(z0, z1), "center": (cx, cy)}
                normal = basis[2]
                neg_normal = [-n for n in normal]
                if first_extrude:
                    add(f"{fid} 底面 (Z={min(z0, z1):g})", "plane",
                        _plane_point(basis, cx, cy, min(z0, z1)), neg_normal)
                    first_extrude = False
                add(f"{fid} 顶面 (Z={max(z0, z1):g})", "plane",
                    _plane_point(basis, cx, cy, max(z0, z1)), normal)
                if radius:
                    add(f"{fid} 外圆柱 (Ø{2 * radius:g})", "cylinder",
                        _plane_point(basis, cx, cy, (z0 + z1) / 2.0), normal, radius)
            elif op == "hole":
                parent_id, _ = _parse_on_ref(ft.get("on"))
                parent = states.get(parent_id) or (next(iter(states.values())) if states else None)
                basis = parent["basis"] if parent else _plane_basis("front")
                z_mid = ((parent["z0"] + parent["z1"]) / 2.0) if parent else 0.0
                dia = ft.get("diameter") or ft.get("diameter_mm")
                try:
                    radius = float(dia) / 2.0 if dia is not None else None
                except (TypeError, ValueError):
                    radius = None
                if not radius or radius <= 0:
                    continue
                positions = ft.get("positions") if isinstance(ft.get("positions"), list) else []
                for h_idx, pos in enumerate(positions[:8], 1):
                    if not isinstance(pos, (list, tuple)) or len(pos) < 2:
                        continue
                    try:
                        px, py = float(pos[0]), float(pos[1])
                    except (TypeError, ValueError):
                        continue
                    add(f"{fid} 孔 #{h_idx} (Ø{2 * radius:g})", "cylinder",
                        _plane_point(basis, px, py, z_mid), basis[2], radius)
            elif op == "cut":
                parent_id, _ = _parse_on_ref(ft.get("on"))
                parent = states.get(parent_id) or (next(iter(states.values())) if states else None)
                basis = parent["basis"] if parent else _plane_basis(ft.get("plane"))
                z_mid = ((parent["z0"] + parent["z1"]) / 2.0) if parent else 0.0
                (cx, cy), radius = _profile_center_radius(ft.get("profile"))
                if radius:
                    add(f"{fid} 切除内孔 (Ø{2 * radius:g})", "cylinder",
                        _plane_point(basis, cx, cy, z_mid), basis[2], radius)
            elif op == "revolve":
                basis = _plane_basis(ft.get("plane"))
                ax = ft.get("axis")
                ax_kind = (ax.strip().lower() if isinstance(ax, str)
                           else str((ax or {}).get("kind") or "").strip().lower())
                if ax_kind in ("x", "y"):
                    try:
                        from . import references as _refmod
                        pts = _refmod.profile_points_mm(ft.get("profile") or {})
                    except Exception:
                        pts = []
                    if pts:
                        # Extract all cylindrical segments (constant radius) and interior planar steps
                        n_pts = len(pts)
                        cyl_segs = []
                        step_planes = []
                        for i_p in range(n_pts):
                            p1 = pts[i_p]
                            p2 = pts[(i_p + 1) % n_pts]
                            if ax_kind == "x":
                                a1, r1 = float(p1[0]), abs(float(p1[1]))
                                a2, r2 = float(p2[0]), abs(float(p2[1]))
                            else:
                                a1, r1 = float(p1[1]), abs(float(p1[0]))
                                a2, r2 = float(p2[1]), abs(float(p2[0]))
                            if abs(r1 - r2) <= 1e-4 and abs(a2 - a1) >= 0.5 and r1 > 1e-3:
                                cyl_segs.append((round(r1, 4), (a1 + a2) / 2.0, abs(a2 - a1)))
                            elif abs(a1 - a2) <= 1e-4 and abs(r2 - r1) >= 0.5:
                                step_planes.append((round(a1, 4), min(r1, r2), max(r1, r2)))

                        if ax_kind == "x":
                            us = [p[0] for p in pts]
                            rs = [abs(p[1]) for p in pts]
                            u0, u1, r_max, r_min = min(us), max(us), max(rs), min(rs)
                            ax_vec = basis[0]
                            neg_ax = [-v for v in ax_vec]
                            add(f"{fid} 左端面 ({u0:g})", "plane", _plane_point(basis, u0, 0.0, 0.0), neg_ax)
                            add(f"{fid} 右端面 ({u1:g})", "plane", _plane_point(basis, u1, 0.0, 0.0), ax_vec)
                            if r_max > 0:
                                add(f"{fid} 回转轴外圆 (Ø{2 * r_max:g})", "cylinder",
                                    _plane_point(basis, (u0 + u1) / 2.0, 0.0, 0.0), ax_vec, r_max)
                            if r_min > 1e-3:
                                add(f"{fid} 回转内孔 (Ø{2 * r_min:g})", "cylinder",
                                    _plane_point(basis, (u0 + u1) / 2.0, 0.0, 0.0), ax_vec, r_min)
                            for rad, mid_a, _span in sorted(cyl_segs, key=lambda x: -x[2])[:4]:
                                if abs(rad - r_max) > 1e-3 and abs(rad - r_min) > 1e-3:
                                    add(f"{fid} 回转台阶圆柱 (Ø{2 * rad:g})", "cylinder",
                                        _plane_point(basis, mid_a, 0.0, 0.0), ax_vec, rad)
                            for a_pos, r_lo, r_hi in step_planes[:4]:
                                if u0 + 0.5 < a_pos < u1 - 0.5:
                                    # Determine outward normal from adjacent cylindrical radii on either side
                                    r_left = max((r for r, ma, _ in cyl_segs if ma < a_pos), default=r_lo)
                                    r_right = max((r for r, ma, _ in cyl_segs if ma > a_pos), default=r_lo)
                                    n_vec = neg_ax if r_right > r_left else ax_vec
                                    add(f"{fid} 台阶端面 ({a_pos:g})", "plane",
                                        _plane_point(basis, a_pos, (r_lo + r_hi) / 2.0, 0.0), n_vec)
                        else:
                            vs = [p[1] for p in pts]
                            rs = [abs(p[0]) for p in pts]
                            v0, v1, r_max, r_min = min(vs), max(vs), max(rs), min(rs)
                            ax_vec = basis[1]
                            neg_ax = [-v for v in ax_vec]
                            add(f"{fid} 下端面 ({v0:g})", "plane", _plane_point(basis, 0.0, v0, 0.0), neg_ax)
                            add(f"{fid} 上端面 ({v1:g})", "plane", _plane_point(basis, 0.0, v1, 0.0), ax_vec)
                            if r_max > 0:
                                add(f"{fid} 回转轴外圆 (Ø{2 * r_max:g})", "cylinder",
                                    _plane_point(basis, 0.0, (v0 + v1) / 2.0, 0.0), ax_vec, r_max)
                            if r_min > 1e-3:
                                add(f"{fid} 回转内孔 (Ø{2 * r_min:g})", "cylinder",
                                    _plane_point(basis, 0.0, (v0 + v1) / 2.0, 0.0), ax_vec, r_min)
                            for rad, mid_a, _span in sorted(cyl_segs, key=lambda x: -x[2])[:4]:
                                if abs(rad - r_max) > 1e-3 and abs(rad - r_min) > 1e-3:
                                    add(f"{fid} 回转台阶圆柱 (Ø{2 * rad:g})", "cylinder",
                                        _plane_point(basis, 0.0, mid_a, 0.0), ax_vec, rad)
                            for a_pos, r_lo, r_hi in step_planes[:4]:
                                if v0 + 0.5 < a_pos < v1 - 0.5:
                                    r_below = max((r for r, ma, _ in cyl_segs if ma < a_pos), default=r_lo)
                                    r_above = max((r for r, ma, _ in cyl_segs if ma > a_pos), default=r_lo)
                                    n_vec = neg_ax if r_above > r_below else ax_vec
                                    add(f"{fid} 台阶端面 ({a_pos:g})", "plane",
                                        _plane_point(basis, (r_lo + r_hi) / 2.0, a_pos, 0.0), n_vec)
            elif op == "loft" and isinstance(ft.get("sections"), list) and len(ft["sections"]) >= 2:
                basis = _plane_basis(ft.get("plane"))
                secs = ft["sections"]
                normal = basis[2]
                neg_normal = [-n for n in normal]
                try:
                    off0 = float(secs[0].get("offset", 0.0))
                    off1 = float(secs[-1].get("offset", 0.0))
                except (TypeError, ValueError):
                    continue
                (c0x, c0y), r0 = _profile_center_radius(secs[0].get("profile"))
                (c1x, c1y), r1 = _profile_center_radius(secs[-1].get("profile"))
                lo_sec = (off0, c0x, c0y, r0) if off0 <= off1 else (off1, c1x, c1y, r1)
                hi_sec = (off1, c1x, c1y, r1) if off0 <= off1 else (off0, c0x, c0y, r0)
                add(f"{fid} 放样底面 ({lo_sec[0]:g})", "plane",
                    _plane_point(basis, lo_sec[1], lo_sec[2], lo_sec[0]), neg_normal)
                add(f"{fid} 放样顶面 ({hi_sec[0]:g})", "plane",
                    _plane_point(basis, hi_sec[1], hi_sec[2], hi_sec[0]), normal)
                if hi_sec[3]:
                    add(f"{fid} 放样端圆 (Ø{2 * hi_sec[3]:g})", "cylinder",
                        _plane_point(basis, hi_sec[1], hi_sec[2], hi_sec[0]), normal, hi_sec[3])
            elif op == "mirror" and ft.get("mirror_body"):
                mp = str(ft.get("mirror_plane") or "right").casefold()
                try:
                    poff = float(ft.get("plane_offset", 0.0))
                except (TypeError, ValueError):
                    poff = 0.0
                ax_idx = {"right": 0, "top": 1, "front": 2}.get(mp)
                if ax_idx is not None:
                    for existing in list(refs):
                        mo = list(existing["origin_mm"])
                        ma = list(existing["axis"])
                        mo[ax_idx] = 2.0 * poff - mo[ax_idx]
                        ma[ax_idx] = -ma[ax_idx] if existing["kind"] == "plane" else ma[ax_idx]
                        add(f"{existing['label']} (镜像)", existing["kind"], mo, ma, existing.get("radius_mm"))
    elif isinstance(instruction.get("base_feature"), dict):
        base = instruction["base_feature"]
        basis = _plane_basis(base.get("plane"))
        try:
            depth = float(base.get("depth", 0.0))
        except (TypeError, ValueError):
            depth = 0.0
        if depth > 0:
            (cx, cy), radius = _profile_center_radius(base.get("profile"))
            add(f"底面 (Z=0)", "plane", _plane_point(basis, cx, cy, 0.0), [-n for n in basis[2]])
            add(f"顶面 (Z={depth:g})", "plane", _plane_point(basis, cx, cy, depth), basis[2])
            if radius:
                add(f"外圆柱 (Ø{2 * radius:g})", "cylinder",
                    _plane_point(basis, cx, cy, depth / 2.0), basis[2], radius)
    return refs


def _extract_part_bounds(instruction, report_path=None):
    """Derive local 3D bounding box [x0, y0, z0, x1, y1, z1] (mm) without COM."""
    if isinstance(instruction, dict):
        try:
            from . import compiler, schema
            if str(instruction.get("version") or "") == "2.0" and isinstance(instruction.get("features"), list):
                norm = schema.validate_instruction(instruction, strict=False)
                ub = compiler.union_bounds_mm(compiler.static_states(norm.get("features") or []))
                if ub and len(ub) == 6:
                    return [round(float(v), 3) for v in ub]
            elif isinstance(instruction.get("base_feature"), dict):
                bf = instruction["base_feature"]
                b = schema.profile_bounds(bf["profile"])
                depth = float(bf.get("depth") or 0.0)
                if b and depth > 0:
                    return [round(float(b[0]), 3), round(float(b[1]), 3), 0.0,
                            round(float(b[2]), 3), round(float(b[3]), 3), round(depth, 3)]
        except Exception:
            pass
    if report_path is not None:
        try:
            if report_path.is_file() and report_path.resolve() == report_path and report_path.stat().st_size <= 256 * 1024:
                rep = json.loads(report_path.read_text(encoding="utf-8"))
                dims = rep.get("dims_mm")
                if isinstance(dims, list) and len(dims) == 3 and all(_finite(v) and v > 0 for v in dims):
                    return [0.0, 0.0, 0.0, round(float(dims[0]), 3), round(float(dims[1]), 3), round(float(dims[2]), 3)]
        except (OSError, RuntimeError, ValueError, TypeError):
            pass
    return None


def _read_sibling_metadata(part_path):
    """Best-effort read of sibling instruction.json & build_report.json next to a native SLDPRT (zero COM)."""
    candidate = part_path.parent / "instruction.json"
    instr = None
    try:
        if candidate.is_file() and candidate.resolve() == candidate and candidate.stat().st_size <= 256 * 1024:
            instr = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, RuntimeError, ValueError, TypeError):
        instr = None
    refs = _extract_reference_faces(instr) if instr is not None else []
    bounds = _extract_part_bounds(instr, part_path.parent / "build_report.json")
    dims = ([round(bounds[3] - bounds[0], 3), round(bounds[4] - bounds[1], 3), round(bounds[5] - bounds[2], 3)]
            if bounds else None)
    return refs, bounds, dims


def list_assembly_sources(store):
    """Read candidate task receipts and existing native files without a CAD connection."""
    tasks = []
    for path in store.root.glob("*/task.json"):
        try:
            task_id = path.parent.name
            if path.resolve() != path:
                continue
            task = store.get(task_id)
            if task["task_id"] != task_id:
                continue
            version = task["plan_version"]
            _confirmed_binding(store, {"task_id": task_id, "version": version}, task)
            plan_path = store.directory(task_id) / f"v{version}" / "plan.json"
            refs, bounds, dims = [], None, None
            try:
                plan_data = json.loads(plan_path.read_text(encoding="utf-8"))
                t_instr = plan_data.get("instruction")
                refs = _extract_reference_faces(t_instr)
                bounds = _extract_part_bounds(t_instr)
                if bounds:
                    dims = [round(bounds[3] - bounds[0], 3), round(bounds[4] - bounds[1], 3), round(bounds[5] - bounds[2], 3)]
            except (OSError, ValueError, TypeError):
                refs, bounds, dims = [], None, None
            family = task.get("family", part_task.FLANGE)
            label = str(task.get("text") or part_task.FAMILY_LABELS.get(family, "单件任务"))[:160]
            tasks.append(dict(task_id=task_id, version=version, label=label, family=family,
                              status=task["status"], updated=path.stat().st_mtime,
                              reference_faces=refs, bounds_mm=bounds, dims_mm=dims))
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            continue
    tasks.sort(key=lambda row: (row["updated"], row["task_id"]), reverse=True)

    parts, seen = [], set()
    for mtime, path in nlargest(_SOURCE_LIMIT, _native_part_candidates(),
                               key=lambda row: (row[0], str(row[1]))):
        if path in seen:
            continue
        try:
            size = path.stat().st_size
            binding = _binding(path)
            final = path.stat()
            if final.st_mtime_ns != mtime or final.st_size != size:
                continue
            refs, bounds, dims = _read_sibling_metadata(path)
            parts.append({**binding, "file": path.name, "size_bytes": size,
                          "updated": round(mtime / 1e9, 3),
                          "reference_faces": refs, "bounds_mm": bounds, "dims_mm": dims})
            seen.add(path)
        except (OSError, RuntimeError, ValueError):
            continue
    return {"tasks": tasks, "native_parts": parts}


def _parts(store, rows, catalog=None):
    result = []
    numbers, files = set(), set()
    required = {"number", "file", "quantity", "source_page"} if catalog is not None else {"number", "file", "quantity"}
    common = {"number", "file", "quantity", "source_page"}
    for row in _object_list(rows, 64, "零件绑定"):
        page = row.get("source_page", 1) if catalog is None else row.get("source_page")
        page_ok = (type(page) is int and 1 <= page <= catalog["pages"]) if catalog is not None else (
            type(page) is int and 1 <= page <= 9999
        )
        if not required <= row.keys() or type(row["quantity"]) is not int or not 1 <= row["quantity"] <= 96 or not page_ok:
            raise ValueError(
                "每件零件须指定编号、原页码、数量和装配文件名。" if catalog is not None
                else "每件零件须指定编号、数量（1–96）和装配文件名。"
            )
        number, file = _name(row["number"], drawing_catalog.NUMBER, "零件编号"), _name(row["file"], _FILE, "零件文件名")
        if number.casefold() in numbers or file.casefold() in files:
            raise ValueError("零件编号和装配文件名不可重复。")
        numbers.add(number.casefold())
        files.add(file.casefold())
        keys = row.keys() - common
        if keys == {"path", "sha256"}:
            source = {"native": _part_file(row)}
        elif keys == {"task_id", "version"} and isinstance(row["task_id"], str):
            source = _task_binding(store, row)
        else:
            raise ValueError("为每件零件绑定原生文件及其 SHA，或绑定已确认的单件任务及版本。")
        result.append({
            "number": row["number"], "file": row["file"],
            "quantity": row["quantity"], "source_page": page, **source,
        })
    if not result:
        raise ValueError("请先绑定经核对的零件。")
    return result


def _assembly(spec, parts):
    if not isinstance(spec, dict):
        raise ValueError("缺少装配和运动方案。")
    name = spec.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise ValueError("请填写装配名称。")
    top = _object_list(spec.get("top_parts", []), 96, "顶层零件")
    subs = _object_list(spec.get("subassemblies", []), 32, "刚性子装")
    aliases, children, leafs = {}, {}, list(top)
    sub_files = {FILES["sldasm"].casefold()}
    for row in top + subs:
        alias = _name(row.get("alias"), _ALIAS, "实例名")
        if alias in aliases or type(row.get("fixed")) is not bool:
            raise ValueError("顶层实例名须唯一，并显式指定 fixed。")
        aliases[alias] = row
        _pose(row.get("pose"))
    for sub in subs:
        file = _name(sub.get("file"), re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\.sldasm", re.I), "子装文件名")
        if file.casefold() in sub_files:
            raise ValueError("原生装配文件名不可重复。")
        sub_files.add(file.casefold())
        group = _object_list(sub.get("parts"), 96, "子装零件")
        for item in group:
            alias = sub["alias"] + "/" + _name(item.get("alias"), _ALIAS, "子装零件实例名")
            if alias in children:
                raise ValueError("同一子装内的实例名不可重复。")
            children[alias] = item
            _pose(item.get("pose"))
        leafs.extend(group)
    if len(leafs) > 96 or Counter(_name(row.get("file"), _FILE, "装配零件文件名") for row in leafs) != {
            row["file"]: row["quantity"] for row in parts}:
        raise ValueError("装配中使用的零件和实例数量须与已核对 BOM 一致。")

    fixed = {alias for alias, row in aliases.items() if row["fixed"]}
    links = {alias: set() for alias in aliases}
    mates = _object_list(spec.get("mates", []), 160, "装配配合")
    for row in mates:
        refs = []
        for end in ("a", "b"):
            ref = row.get(end)
            if (not isinstance(ref, dict) or not isinstance(ref.get("component"), str)
                    or ref["component"] not in aliases and ref["component"] not in children
                    or not _vector(ref.get("origin_mm"), 3)
                    or ref.get("kind") not in ("plane", "cylinder", "sphere")):
                raise ValueError("配合须引用存在的实例和明确的原生面位置。")
            if ref["kind"] != "sphere" and (not _vector(ref.get("axis"), 3)
                                               or math.isclose(math.hypot(*ref["axis"]), 0)):
                raise ValueError("平面或圆柱配合须填写有效方向。")
            if ref["kind"] != "plane" and (not _finite(ref.get("radius_mm")) or ref["radius_mm"] <= 0):
                raise ValueError("圆柱或球面配合须填写半径。")
            refs.append(ref["component"].split("/")[0])
        for key in ("distance_mm", "angle_deg"):
            if (key in row or row.get("type") == key.split("_")[0]) and not _finite(row.get(key)):
                raise ValueError("距离或角度配合须提供有限数值。")
        if all(ref in fixed for ref in refs):
            raise ValueError("配合两端均为固定组件，请解除至少一端的固定并保留原生配合。")
        links[refs[0]].add(refs[1])
        links[refs[1]].add(refs[0])
    reached, pending = set(fixed), list(fixed)
    while pending:
        for neighbor in links[pending.pop()] - reached:
            reached.add(neighbor)
            pending.append(neighbor)
    if not fixed or reached != set(aliases):
        raise ValueError("每个可动件须通过配合连接到固定基座。")

    poses = _object_list(spec.get("motion_poses", []), 180, "运动采样")
    movable = set(aliases) - fixed
    labels, active, normalized = set(), set(), []
    for pose in poses:
        label, driver, targets = pose.get("label"), pose.get("driver"), pose.get("targets")
        if (not isinstance(label, str) or not 0 < len(label) <= 80 or label in labels
                or not isinstance(driver, str) or driver not in movable or not isinstance(targets, dict)
                or targets.keys() != movable):
            raise ValueError("运动采样须有唯一名称、可动驱动件和全部可动件的目标位姿。")
        if pose.get("check_interference", True) is not True:
            raise ValueError("工作台的每个运动采样点都须核验干涉。")
        for alias, value in targets.items():
            _pose(value)
        position, rotation = pose.get("position_tol_mm", .02), pose.get("pose_tol", 1e-4)
        if not (_finite(position) and 0 < position <= .5 and _finite(rotation) and 0 < rotation <= .01):
            raise ValueError("位姿核验容差无效，请检查毫米位置容差和旋转矩阵容差。")
        labels.add(label)
        active.add((driver, tuple(targets[driver])))
        normalized.append({**pose, "targets": {**targets, **{key: aliases[key]["pose"] for key in fixed}}})
    if poses and (len(poses) < 2 or not any(list(target) != aliases[driver]["pose"] for driver, target in active)):
        raise ValueError("进行运动核验时须设置至少两处采样，且必须包含非初始驱动位姿。")
    if poses and len(active) < 2:
        raise ValueError("运动采样没有变化，请检查驱动位姿。")

    stack = _object_list(spec.get("stackup_checks", []), 100, "尺寸链")
    for check in stack:
        for side in ("lhs_mm", "rhs_mm"):
            terms = check.get(side)
            if not isinstance(terms, list) or not 1 <= len(terms) <= 64 or not all(_finite(v) for v in terms):
                raise ValueError("尺寸链两侧须分别给出可查的有限尺寸项。")
    result = dict(name=name, top_assembly=FILES["sldasm"], top_parts=top, subassemblies=subs,
                  mates=mates, stackup_checks=stack, motion_poses=normalized)
    if "nominal_thread_overlaps" in spec:
        result["nominal_thread_overlaps"] = spec["nominal_thread_overlaps"]
    validate_kinematic_spec(result)
    return result


def _directory(store, job_id):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise FileNotFoundError("整机任务不存在。")
    return store.root / "whole-assemblies" / job_id


def _bom_scope_covered(parts, catalog):
    if catalog["notes"]:
        return False
    bom_rows = [row for row in catalog["parts"] if row.get("kind") == "bom"]
    if not bom_rows:
        return False
    matched = {row["number"].casefold(): row["quantity"] for row in parts}
    children_by_parent = {}
    for row in catalog["parts"]:
        if row.get("parent"):
            children_by_parent.setdefault(row["parent"].casefold(), []).append(row)

    accounted = set()
    for bom in bom_rows:
        key = bom["number"].casefold()
        children = children_by_parent.get(key, [])
        if key in matched:
            if matched[key] != bom["quantity"]:
                return False
            accounted.add(key)
        elif children:
            child_keys = {child["number"].casefold() for child in children}
            if not child_keys <= matched.keys():
                return False
            for child in children:
                c_qty = child.get("quantity")
                if isinstance(c_qty, int) and matched[child["number"].casefold()] != c_qty:
                    return False
            accounted |= child_keys
        else:
            return False
    return accounted == matched.keys()


def _normalize_drawing_paper(value):
    paper = str(value or "A3").strip().upper()
    if paper not in ("A3", "A4"):
        raise ValueError("总装工程图图幅仅支持 A3 或 A4。")
    return paper


def prepare(store, read_id, plan, reviewed, *, draw_assembly=False, drawing_paper="A3"):
    if not reviewed:
        raise ValueError("请先核对 BOM、配合及运动预期。")
    if (not isinstance(plan, dict) or set(plan) != {"scope", "parts", "assembly"}
            or plan["scope"] not in ("all_bom", "reviewed_subset")):
        raise ValueError("方案须指定 scope、parts 和 assembly。")
    draw_flag = bool(draw_assembly)
    paper = _normalize_drawing_paper(drawing_paper) if draw_flag else "A3"
    source_dir = drawings._directory(store, read_id)
    catalog = drawing_catalog.catalog(store, read_id)
    stored, _ = drawings._record(source_dir)
    parts = _parts(store, plan["parts"], catalog)
    if plan["scope"] == "all_bom" and not _bom_scope_covered(parts, catalog):
        raise ValueError("整机范围须覆盖同一图册全部 BOM 项（或展开后的全部子装详图）及数量，且清单无冲突。")
    spec = _assembly(plan["assembly"], parts)
    sources = [stored["sources"][0], _binding(source_dir / "catalog.json")]
    bundle = dict(spec=spec, parts=parts, sources=sources, scope=plan["scope"])
    if draw_flag:
        bundle.update(draw_assembly=True, drawing_paper=paper)
    job_id = uuid4().hex
    directory = _directory(store, job_id)
    directory.mkdir(parents=True, exist_ok=False)
    workflow.atomic(directory / "plan.json", bundle)
    state = dict(id=job_id, read_id=read_id, name=spec["name"], assembly_scope=plan["scope"],
                 part_types=len(parts), instances=sum(row["quantity"] for row in parts),
                 mates=len(spec["mates"]), motion_poses=len(spec["motion_poses"]),
                 draw_assembly=draw_flag, drawing_paper=paper,
                 status="confirmed", plan_sha256=workflow.sha(directory / "plan.json"), created_at=workflow.now())
    workflow.atomic(directory / "job.json", state)
    return state


def prepare_custom(store, plan, reviewed, *, draw_assembly=False, drawing_paper="A3"):
    """Confirm a standalone custom assembly plan without requiring a PDF drawing catalog."""
    if not reviewed:
        raise ValueError("请先核对零件清单、配合及运动预期。")
    if (not isinstance(plan, dict) or set(plan) != {"scope", "parts", "assembly"}
            or plan["scope"] not in ("custom", "reviewed_subset")):
        raise ValueError("自由装配方案须指定 scope（custom）、parts 和 assembly。")
    draw_flag = bool(draw_assembly)
    paper = _normalize_drawing_paper(drawing_paper) if draw_flag else "A3"
    parts = _parts(store, plan["parts"], catalog=None)
    spec = _assembly(plan["assembly"], parts)
    bundle = dict(spec=spec, parts=parts, sources=[], scope="custom")
    if draw_flag:
        bundle.update(draw_assembly=True, drawing_paper=paper)
    job_id = uuid4().hex
    directory = _directory(store, job_id)
    directory.mkdir(parents=True, exist_ok=False)
    workflow.atomic(directory / "plan.json", bundle)
    state = dict(id=job_id, read_id=None, name=spec["name"], assembly_scope="custom",
                 part_types=len(parts), instances=sum(row["quantity"] for row in parts),
                 mates=len(spec["mates"]), motion_poses=len(spec["motion_poses"]),
                 draw_assembly=draw_flag, drawing_paper=paper,
                 status="confirmed", plan_sha256=workflow.sha(directory / "plan.json"), created_at=workflow.now())
    workflow.atomic(directory / "job.json", state)
    return state


def get(store, job_id):
    directory = _directory(store, job_id)
    state = workflow.read(directory / "job.json")
    if state["status"] in JOB_STATES and state.get("instance") != store.instance:
        state.update(status="interrupted", error="服务会话已结束，原生状态须复核。")
    elif state["status"] == "running" and state.get("run_id") and state.get("motion_poses"):
        rec = directory / state["run_id"] / "DECLARATIVE_ASSEMBLY_RECORD.json"
        if rec.is_file():
            try:
                samples = workflow.read(rec).get("completed_motion_samples")
                if isinstance(samples, list):
                    state["passed_motion_poses"] = len(samples)
            except (OSError, ValueError, KeyError):
                pass
    return state


def claim(store, job_id):
    directory = _directory(store, job_id)
    if not (directory / "job.json").is_file():
        raise FileNotFoundError("整机任务不存在。")
    with workflow.lock(directory / "job.lock"):
        state = get(store, job_id)
        if state["status"] != "confirmed":
            return state, False
        state.update(status="queued", instance=store.instance, run_id=uuid4().hex)
        workflow.atomic(directory / "job.json", state)
        return state, True


def run(store, state, native_pid):
    from assembly.declarative_runner import run_declarative_assembly
    from . import part_task_native

    directory = _directory(store, state["id"])
    run_dir = directory / state["run_id"]

    def progress(stage, **details):
        state.update(status="running", stage=stage, **details)
        workflow.atomic(directory / "job.json", state)

    try:
        progress("checking")
        plan_path = directory / "plan.json"
        plan_data = plan_path.read_bytes()
        plan = json.loads(plan_data)
        if sha256(plan_data).hexdigest() != state["plan_sha256"] or drawing_requirements.source_errors(plan):
            raise workflow.IntegrityError("总装方案或图纸来源已改变。")
        source_paths = [drawing_requirements.source_path(row["path"]) for row in plan["sources"]]
        staging = run_dir / "bound_parts"
        staging.mkdir(parents=True, exist_ok=False)
        for row in plan["parts"]:
            progress("parts", current_part=row["number"])
            if "native" in row:
                binding = _part_file(row["native"])
                source = workflow.ROOT / binding["path"]
            else:
                binding = _task_binding(store, row)
                if binding["plan"] != row["plan"]:
                    raise workflow.IntegrityError("零件方案在排队后已变化。")
                task, created = store.claim(row["task_id"], row["version"])
                if created:
                    store.run(task, lambda plan, path, update: part_task_native.execute(plan, path, update, native_pid))
                    task = store.get(row["task_id"])
                if task["status"] != "accepted":
                    raise RuntimeError(f'零件 {row["number"]} 未通过验收：{task.get("error") or task["status"]}')
                source = store.artifact(row["task_id"], row["version"], "sldprt")
                binding = _binding(source)
            target = staging / row["file"]
            shutil.copyfile(source, target)
            if workflow.sha(target) != binding["sha256"]:
                raise workflow.IntegrityError("零件文件复制时发生变化。")
            source_paths.append(source)
        if workflow.sha(plan_path) != state["plan_sha256"] or drawing_requirements.source_errors(plan):
            raise workflow.IntegrityError("总装方案或图纸来源在建模过程中变化。")
        progress("assembly_motion", current_part=None)
        run_kwargs = dict(native_pid=native_pid, source_dirs=[staging], driver_only=True,
                          extra_inputs=[plan_path, *source_paths])
        if plan.get("draw_assembly"):
            run_kwargs["draw_assembly"] = True
            run_kwargs["drawing_paper"] = plan.get("drawing_paper") or "A3"
        result = run_declarative_assembly(plan["spec"], run_dir, **run_kwargs)
        report = result["portable_verification"]
        if workflow.sha(plan_path) != state["plan_sha256"] or drawing_requirements.source_errors(plan):
            raise workflow.IntegrityError("总装方案或原图绑定已变化。")
        package = run_dir / "package"
        workflow.atomic(package / FILES["evidence"], dict(
            assembly_scope=plan["scope"], plan_sha256=state["plan_sha256"], mechanical_status="not_run", **result))
        with (package / FILES["bom"]).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["图纸编号", "原图页", "数量", "文件"])
            writer.writerows((r["number"], r["source_page"], r["quantity"], r["file"]) for r in plan["parts"])
        checks = ["组件与配合" if state["mates"] else "组件位姿", "独立目录重开与实体检查"]
        if state["motion_poses"]:
            checks.append("逐姿态驱动及干涉")
        has_slddrw = bool(plan.get("draw_assembly") and (package / FILES["slddrw"]).is_file())
        has_pdf = bool(plan.get("draw_assembly") and (package / FILES["pdf"]).is_file())
        has_views = bool((package / FILES["views"]).is_file())
        has_drawing = has_slddrw
        if has_views:
            checks.append("总装 Z-buffer 四视图预览")
        if has_slddrw:
            checks.append("GB 原生总装工程图与明细栏" + ("（SLDDRW + PDF）" if has_pdf else "（SLDDRW）"))
        state.update(assembly_task.seal_bundle(run_dir, ARCHIVE, checks))
        state.update(passed_motion_poses=len(report["motion_samples"]), session_receipt=result["session_receipt"],
                     has_drawing=has_drawing, has_slddrw=has_slddrw, has_pdf=has_pdf, has_views=has_views)
    except Exception as error:
        state.update(status="failed", error=str(error))
    state["finished_at"] = workflow.now()
    workflow.atomic(directory / "job.json", state)


def artifact(store, job_id, role):
    state = get(store, job_id)
    directory = _directory(store, job_id) / state.get("run_id", "")
    if role == "diagnostic" and state["status"] == "failed":
        path = directory / "DECLARATIVE_ASSEMBLY_RECORD.json"
        if path.is_file():
            return path
    if state["status"] != "accepted":
        raise FileNotFoundError("装配还未通过验收。")
    return assembly_task.artifact(directory, state, role, files=FILES, archive_name=ARCHIVE)
