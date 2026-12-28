# -*- coding: utf-8 -*-
"""Pure Open-Source Multi-Part 3D Assembly, Exploded Mesh & Boolean Interference Engine (v4.1.0).

Zero SolidWorks COM required (`sw_solver_calls = 0`):
  - Assembles multiple `.STEP` solids and/or inline Schema v2 part instructions into a single
    positioned 3D OpenCASCADE assembly with exact rigid-body transforms (`pos_mm`, `rot_deg`).
  - Performs exact 3D B-rep Boolean pairwise interference detection (`occ.intersect`), reporting
    colliding part pairs and exact interference volumes in `mm³`.
  - Exports combined multi-body `.STEP` assembly + per-part WebGL `assembly.mesh.json`
    (with individual colors, masses, and explode vectors for real-time exploded-view sliders!).
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

try:
    from core import app_paths, cots_standard_parts, factory_release_pack, manufacturing_primitives as mfg_prim, occ_builder, occ_wall_geometry, parametric_equations as param_eq
except ImportError:
    from src.core import app_paths, cots_standard_parts, factory_release_pack, manufacturing_primitives as mfg_prim, occ_builder, occ_wall_geometry, parametric_equations as param_eq


PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SAFE_RE = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff.-]+")
_ASM_ID_RE = re.compile(r"^ASM_[A-Za-z0-9_-]{4,64}$")
_THREAD_PART_RE = re.compile(
    r"(stud|bolt|screw|nut|spindle|leadscrew|thread|shcs|gb5782|gb6170|gb70|iso4034|螺柱|螺栓|螺母|螺钉|丝杠|阀杆)",
    re.IGNORECASE,
)

_PART_PALETTE: tuple[list[float], ...] = (
    [0.64, 0.72, 0.80],  # Brushed steel
    [0.22, 0.72, 0.92],  # Machined cyan-steel
    [0.16, 0.72, 0.54],  # Anodized emerald aluminum
    [0.86, 0.62, 0.24],  # Bronze / brass bushing
    [0.72, 0.48, 0.84],  # Polymer / seal
    [0.86, 0.44, 0.44],  # Highlight / clamp
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_slug(text: str, default: str = "AIMR_Assembly") -> str:
    s = _SAFE_RE.sub("_", str(text or "").strip()).strip("._")
    return (s or default)[:64]


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _normalize_color(raw: Any, idx: int) -> list[float]:
    if isinstance(raw, (list, tuple)) and len(raw) == 3:
        vals = [float(c) for c in raw]
        if max(vals) > 1.0:
            vals = [v / 255.0 for v in vals]
        return [round(max(0.0, min(1.0, v)), 4) for v in vals]
    if isinstance(raw, str):
        s = raw.strip().lstrip("#")
        if len(s) == 6:
            try:
                return [
                    round(int(s[0:2], 16) / 255.0, 4),
                    round(int(s[2:4], 16) / 255.0, 4),
                    round(int(s[4:6], 16) / 255.0, 4),
                ]
            except ValueError:
                pass
    return list(_PART_PALETTE[idx % len(_PART_PALETTE)])


_MIN_OVERLAP_MM3 = 0.05
_MAX_ASSEMBLY_PARTS = 128
_MATE_POSITION_TOL_MM = 0.01
_MATE_ANGLE_TOL_DEG = 0.01
_AXIAL_MATES = {"axis_align", "bolt_circle_align"}
_ALIGNMENTS = {
    "on_top", "under_bottom", "same_bottom", "same_top", "center_z",
    "face_coincident", "axis_align", "bolt_circle_align",
}
_AXIS_MAP: dict[str, tuple[int, float, tuple[float, float, float]]] = {
    "x": (0, 1.0, (1.0, 0.0, 0.0)),
    "+x": (0, 1.0, (1.0, 0.0, 0.0)),
    "-x": (0, -1.0, (-1.0, 0.0, 0.0)),
    "y": (1, 1.0, (0.0, 1.0, 0.0)),
    "+y": (1, 1.0, (0.0, 1.0, 0.0)),
    "-y": (1, -1.0, (0.0, -1.0, 0.0)),
    "z": (2, 1.0, (0.0, 0.0, 1.0)),
    "+z": (2, 1.0, (0.0, 0.0, 1.0)),
    "-z": (2, -1.0, (0.0, 0.0, -1.0)),
}


def _parse_axis_vec(raw: Any, field: str) -> tuple[float, float, float]:
    if isinstance(raw, str):
        key = raw.strip().lower()
        if key in _AXIS_MAP:
            return _AXIS_MAP[key][2]
        raise ValueError(f"{field} 轴向不支持 {raw!r}（可选 x/y/z/-x/-y/-z 或三维向量）。")
    if isinstance(raw, (list, tuple)) and len(raw) == 3:
        vx, vy, vz = (_finite(v, f"{field}[{k}]") for k, v in enumerate(raw))
        n = math.sqrt(vx * vx + vy * vy + vz * vz)
        if n < 1e-9:
            raise ValueError(f"{field} 不能是零向量。")
        return (vx / n, vy / n, vz / n)
    raise ValueError(f"{field} 必须是轴向名（x/y/z）或三维向量。")


def _rotation_between_cardinal_axes(src_axis: str, dst_axis: str) -> list[float]:
    """Return Euler [rx, ry, rz] degrees aligning cardinal `src_axis` onto `dst_axis`."""
    s = src_axis.strip().lower().lstrip("+")
    d = dst_axis.strip().lower().lstrip("+")
    if s.startswith("-"):
        s = s[1:]
        d = d[1:] if d.startswith("-") else "-" + d
    if s == d:
        return [0.0, 0.0, 0.0]
    table = {
        ("z", "x"): [0.0, 90.0, 0.0],
        ("z", "-x"): [0.0, -90.0, 0.0],
        ("z", "y"): [-90.0, 0.0, 0.0],
        ("z", "-y"): [90.0, 0.0, 0.0],
        ("z", "-z"): [180.0, 0.0, 0.0],
        ("x", "z"): [0.0, -90.0, 0.0],
        ("x", "-z"): [0.0, 90.0, 0.0],
        ("x", "y"): [0.0, 0.0, 90.0],
        ("x", "-y"): [0.0, 0.0, -90.0],
        ("x", "-x"): [0.0, 180.0, 0.0],
        ("y", "z"): [90.0, 0.0, 0.0],
        ("y", "-z"): [-90.0, 0.0, 0.0],
        ("y", "x"): [0.0, 0.0, -90.0],
        ("y", "-x"): [0.0, 0.0, 90.0],
        ("y", "-y"): [180.0, 0.0, 0.0],
    }
    return list(table.get((s, d), [0.0, 0.0, 0.0]))


def _cylinder_axes(model, volumes):
    """Read axis lines from the actual located OCC faces, before Boolean operations."""
    import numpy as np

    axes = []
    for _, face in model.getBoundary(volumes, combined=False, oriented=False):
        if model.getType(2, face) != "Cylinder":
            continue
        try:
            lo, hi = model.getParametrizationBounds(2, face)
            uv = (np.asarray(lo) + hi) * 0.5
            # On an OCC cylinder u is the angle and v is axial distance.
            # d²P/du² points back from the surface to the axis with length r.
            point = np.asarray(model.getValue(2, face, uv))
            radial = np.asarray(model.getSecondDerivative(2, face, uv)[:3])
            du, dv = np.asarray(model.getDerivative(2, face, uv)).reshape(2, 3)
            norm = np.linalg.norm(dv)
            if (norm > 1e-10 and np.all(np.isfinite([point, radial, du, dv]))
                    and np.linalg.norm(radial) > 1e-10
                    and math.isclose(np.linalg.norm(du), np.linalg.norm(radial), rel_tol=1e-6)):
                axes.append((point + radial, dv / norm))
            else:
                return []
        except Exception:
            # Gmsh can raise a plain Exception. Do not select a different bore
            # if one of the cylindrical faces could not be measured.
            return []
    return axes


def _axis_residual(source, target, reference, axis):
    """Compare cylinder axes at the specified shaft or bolt location in assembly coordinates."""
    import numpy as np

    datum = np.asarray(reference)
    nominal = np.asarray(_AXIS_MAP[axis][2])

    def angle(a, b):
        # Opposite parametrizations describe the same unoriented axis.
        return math.degrees(math.atan2(np.linalg.norm(np.cross(a, b)), abs(float(a @ b))))

    def select(lines):
        # Multiple shoulders on the same line are equivalent. Equidistant distinct
        # holes cannot be identified from the declared datum alone.
        candidates = []
        for point, direction in lines:
            delta = point - datum
            offset = delta - direction * (delta @ direction)
            candidates.append((float(np.linalg.norm(offset)), angle(direction, nominal), offset, direction))
        if not candidates:
            return None
        # Prefer cylinders parallel to the declared mate axis (<=15 deg) so cross-drilled
        # oil holes / pin holes passing through a shaft centerline never hijack axial checks!
        aligned = [c for c in candidates if c[1] <= 15.0]
        pool = aligned if aligned else candidates
        best = min(pool, key=lambda c: (round(c[0], 6), c[1]))
        for dist, tilt, offset, direction in pool:
            if (abs(dist - best[0]) < 1e-6 and abs(tilt - best[1]) < 1e-6
                    and (np.linalg.norm(offset - best[2]) > 1e-6 or angle(direction, best[3]) > 1e-6)):
                return None
        return best

    src, dst = select(source), select(target)
    if src is None or dst is None:
        return {"axis_verified": False, "angle_error_deg": None, "axis_distance_mm": None,
                "reason": "未能唯一识别配合双方的圆柱面轴线，请复核配合基准。"}
    delta = src[2] - dst[2]
    normal = np.cross(src[3], dst[3])
    length = np.linalg.norm(normal)
    separation = (abs(float(delta @ normal)) / length if length > 1e-10
                  else np.linalg.norm(np.cross(delta, src[3])))
    return {
        "axis_verified": True,
        "axis_distance_mm": round(float(separation), 8),
        "angle_error_deg": round(angle(src[3], dst[3]), 8),
        "datum_offset_mm": round(max(src[0], dst[0]), 8),
        "datum_angle_deg": round(max(src[1], dst[1]), 8),
    }


def _parse_face_spec(raw: Any, default_axis: int, default_side: str, field: str) -> tuple[int, str]:
    s = str(raw or default_side).strip().lower()
    if s in ("max", "top", "pos", "+"):
        return default_axis, "max"
    if s in ("min", "bottom", "neg", "-"):
        return default_axis, "min"
    if s in ("+x", "x_max", "right"):
        return 0, "max"
    if s in ("-x", "x_min", "left"):
        return 0, "min"
    if s in ("+y", "y_max", "back"):
        return 1, "max"
    if s in ("-y", "y_min", "front"):
        return 1, "min"
    if s in ("+z", "z_max"):
        return 2, "max"
    if s in ("-z", "z_min"):
        return 2, "min"
    raise ValueError(f"{field} 不支持面方向 {raw!r}（可选 min/max/+x/-x/+y/-y/+z/-z）。")


def _rodrigues_rotate(
    vec: tuple[float, float, float] | list[float],
    axis: tuple[float, float, float] | list[float],
    rad: float,
) -> tuple[float, float, float]:
    """Rotate 3D vector `vec` around unit `axis` by `rad` radians (right-hand rule)."""
    vx, vy, vz = float(vec[0]), float(vec[1]), float(vec[2])
    kx, ky, kz = float(axis[0]), float(axis[1]), float(axis[2])
    c = math.cos(rad)
    s = math.sin(rad)
    dot = kx * vx + ky * vy + kz * vz
    cx = ky * vz - kz * vy
    cy = kz * vx - kx * vz
    cz = kx * vy - ky * vx
    return (
        vx * c + cx * s + kx * dot * (1.0 - c),
        vy * c + cy * s + ky * dot * (1.0 - c),
        vz * c + cz * s + kz * dot * (1.0 - c),
    )


def _apply_drive_transform(occ, vols: list[tuple[int, int]], drive_spec: dict[str, Any], value: float) -> None:
    """Apply a single motion drive (prismatic / revolute / helical / eccentric_slider) in-place to OCC volumes."""
    dval = float(value) * float(drive_spec.get("ratio", 1.0))
    if abs(dval) <= 1e-12:
        return
    dtype = drive_spec["type"]
    if dtype == "prismatic":
        occ.translate(vols, *(v * dval for v in drive_spec["axis"]))
    elif dtype == "helical":
        # True single-body screw / leadscrew / valve-spindle helical motion:
        # Simultaneously rotates around (pivot_mm, axis) AND translates along axis linked by pitch_mm.
        pitch = float(drive_spec["pitch_mm"])
        axis = drive_spec["axis"]
        pivot = drive_spec["pivot_mm"]
        if str(drive_spec.get("drive_unit") or "mm").lower() == "deg":
            rad = math.radians(dval)
            dz = pitch * (dval / 360.0)
        else:
            dz = dval
            rad = 2.0 * math.pi * (dval / pitch)
        if abs(rad) > 1e-12:
            occ.rotate(vols, *pivot, *axis, rad)
        if abs(dz) > 1e-12:
            occ.translate(vols, *(v * dz for v in axis))
    elif dtype == "eccentric_slider":
        # Oldham / Scotch-yoke / Ternary-pump coupled slider:
        # 1) Rotate around primary pivot by θ;
        # 2) Slide along rotated slot unit vector u(θ) by (e·u(θ) - e·u(0)) so the slider
        #    stays aligned with the rotor slot while tracking the fixed eccentric pin at pivot + e.
        rad = math.radians(dval)
        axis = drive_spec["axis"]
        pivot = drive_spec["pivot_mm"]
        occ.rotate(vols, *pivot, *axis, rad)
        u0 = drive_spec["slot_dir"]
        u_th = _rodrigues_rotate(u0, axis, rad)
        ecc = drive_spec["eccentric_mm"]
        s0 = ecc[0] * u0[0] + ecc[1] * u0[1] + ecc[2] * u0[2]
        s1 = ecc[0] * u_th[0] + ecc[1] * u_th[1] + ecc[2] * u_th[2]
        ds = s1 - s0
        if abs(ds) > 1e-12:
            occ.translate(vols, u_th[0] * ds, u_th[1] * ds, u_th[2] * ds)
    else:
        occ.rotate(vols, *drive_spec["pivot_mm"], *drive_spec["axis"], math.radians(dval))


def _validate_motion_joints(motion_joints: list[dict[str, Any]] | None, valid_ids: set[str]) -> list[dict[str, Any]]:
    """Validate declarative rigid-body motion joints for multi-station interference sweeping."""
    validated: list[dict[str, Any]] = []
    seen_jids: set[str] = set()
    for idx, raw in enumerate(motion_joints or []):
        if not isinstance(raw, dict):
            raise ValueError(f"motion_joints[{idx}] 必须是对象。")
        jid = _safe_slug(str(raw.get("id") or f"J{idx + 1}"), f"J{idx + 1}")
        if jid in seen_jids:
            raise ValueError(f"运动副 ID 重复：{jid}")
        seen_jids.add(jid)
        jtype = str(raw.get("type") or "prismatic").strip().lower()
        if jtype not in ("prismatic", "revolute", "helical"):
            raise ValueError(f"motion_joints[{idx}].type 仅支持 prismatic、revolute 或 helical，收到 {jtype!r}")
        raw_parts = raw.get("parts")
        if not isinstance(raw_parts, (list, tuple)) or not raw_parts:
            raise ValueError(f"运动副 {jid} 必须指定至少 1 个联动零件 parts。")
        moving = [_safe_slug(str(p), "") for p in raw_parts]
        missing = [p for p in moving if p not in valid_ids]
        if missing:
            raise ValueError(f"运动副 {jid} 引用了不存在的零件：{missing}")
        axis_vec = _parse_axis_vec(raw.get("axis", "z"), f"motion_joints[{idx}].axis")
        raw_pivot = raw.get("pivot_mm", [0.0, 0.0, 0.0])
        if not isinstance(raw_pivot, (list, tuple)) or len(raw_pivot) != 3:
            raise ValueError(f"motion_joints[{idx}].pivot_mm 必须是三维坐标 [x,y,z]。")
        pivot = [_finite(v, f"motion_joints[{idx}].pivot_mm[{k}]") for k, v in enumerate(raw_pivot)]
        j_drive_unit = str(raw.get("drive_unit") or ("deg" if jtype == "revolute" else "mm")).strip().lower()
        if j_drive_unit not in ("mm", "deg"):
            raise ValueError(f"motion_joints[{idx}].drive_unit 仅支持 mm 或 deg，收到 {j_drive_unit!r}")
        j_pitch: float | None = None
        if jtype == "helical":
            j_pitch = _finite(raw.get("pitch_mm"), f"motion_joints[{idx}].pitch_mm")
            if abs(j_pitch) < 1e-6:
                raise ValueError(f"motion_joints[{idx}].pitch_mm 不能为 0。")
        min_v = _finite(raw.get("min_val", 0.0), f"motion_joints[{idx}].min_val")
        max_v = _finite(raw.get("max_val", 10.0 if j_drive_unit == "mm" else 360.0), f"motion_joints[{idx}].max_val")
        steps = int(raw.get("steps", 5))
        if not 2 <= steps <= 15:
            raise ValueError(f"motion_joints[{idx}].steps 须在 2 至 15 之间，收到 {steps}")
        primary_parts = list(dict.fromkeys(moving))
        used_parts = set(primary_parts)
        coupled_drives: list[dict[str, Any]] = []
        for c_idx, raw_c in enumerate(raw.get("coupled_drives") or []):
            if not isinstance(raw_c, dict):
                raise ValueError(f"motion_joints[{idx}].coupled_drives[{c_idx}] 必须是对象。")
            ctype = str(raw_c.get("type") or jtype).strip().lower()
            if ctype not in ("prismatic", "revolute", "helical", "eccentric_slider"):
                raise ValueError(
                    f"motion_joints[{idx}].coupled_drives[{c_idx}].type 仅支持 prismatic、revolute、helical 或 eccentric_slider"
                )
            c_raw_parts = raw_c.get("parts")
            if not isinstance(c_raw_parts, (list, tuple)) or not c_raw_parts:
                raise ValueError(f"motion_joints[{idx}].coupled_drives[{c_idx}] 必须指定至少 1 个联动零件 parts。")
            c_moving = list(dict.fromkeys(_safe_slug(str(p), "") for p in c_raw_parts))
            c_missing = [p for p in c_moving if p not in valid_ids]
            if c_missing:
                raise ValueError(f"motion_joints[{idx}].coupled_drives[{c_idx}] 引用了不存在的零件：{c_missing}")
            overlap_p = sorted(used_parts.intersection(c_moving))
            if overlap_p:
                raise ValueError(f"motion_joints[{idx}].coupled_drives[{c_idx}] 零件重复绑定：{overlap_p}")
            used_parts.update(c_moving)
            c_axis = _parse_axis_vec(raw_c.get("axis", raw.get("axis", "z")), f"motion_joints[{idx}].coupled_drives[{c_idx}].axis")
            c_raw_pivot = raw_c.get("pivot_mm", pivot if ctype in ("eccentric_slider", "helical") else [0.0, 0.0, 0.0])
            if not isinstance(c_raw_pivot, (list, tuple)) or len(c_raw_pivot) != 3:
                raise ValueError(f"motion_joints[{idx}].coupled_drives[{c_idx}].pivot_mm 必须是三维坐标 [x,y,z]。")
            c_pivot = [_finite(v, f"motion_joints[{idx}].coupled_drives[{c_idx}].pivot_mm[{k}]") for k, v in enumerate(c_raw_pivot)]
            default_ratio = 1.0 if ctype in ("eccentric_slider", "helical") else -1.0
            c_ratio = _finite(raw_c.get("ratio", default_ratio), f"motion_joints[{idx}].coupled_drives[{c_idx}].ratio")
            cd_entry: dict[str, Any] = {
                "type": ctype,
                "parts": c_moving,
                "axis": [round(c, 6) for c in c_axis],
                "pivot_mm": c_pivot,
                "ratio": c_ratio,
            }
            if ctype == "helical":
                c_pitch = _finite(raw_c.get("pitch_mm", j_pitch), f"motion_joints[{idx}].coupled_drives[{c_idx}].pitch_mm")
                if abs(c_pitch) < 1e-6:
                    raise ValueError(f"motion_joints[{idx}].coupled_drives[{c_idx}].pitch_mm 不能为 0。")
                c_du = str(raw_c.get("drive_unit") or j_drive_unit).strip().lower()
                if c_du not in ("mm", "deg"):
                    raise ValueError(f"motion_joints[{idx}].coupled_drives[{c_idx}].drive_unit 仅支持 mm 或 deg")
                cd_entry["pitch_mm"] = c_pitch
                cd_entry["drive_unit"] = c_du
            if ctype == "eccentric_slider":
                raw_ecc = raw_c.get("eccentric_mm")
                if not isinstance(raw_ecc, (list, tuple)) or len(raw_ecc) != 3:
                    raise ValueError(
                        f"motion_joints[{idx}].coupled_drives[{c_idx}].eccentric_mm 必须是三维偏心向量 [ex,ey,ez]。"
                    )
                c_ecc = [
                    _finite(v, f"motion_joints[{idx}].coupled_drives[{c_idx}].eccentric_mm[{k}]")
                    for k, v in enumerate(raw_ecc)
                ]
                c_slot = _parse_axis_vec(
                    raw_c.get("slot_dir", "y"),
                    f"motion_joints[{idx}].coupled_drives[{c_idx}].slot_dir",
                )
                dot_ax = abs(c_slot[0] * c_axis[0] + c_slot[1] * c_axis[1] + c_slot[2] * c_axis[2])
                if dot_ax > 1e-3:
                    raise ValueError(
                        f"motion_joints[{idx}].coupled_drives[{c_idx}].slot_dir 必须垂直于旋转轴 axis。"
                    )
                cd_entry["eccentric_mm"] = c_ecc
                cd_entry["slot_dir"] = [round(c, 6) for c in c_slot]
            coupled_drives.append(cd_entry)
        j_entry: dict[str, Any] = {
            "id": jid,
            "label": str(raw.get("label") or jid).strip(),
            "type": jtype,
            "parts": primary_parts,
            "axis": [round(c, 6) for c in axis_vec],
            "pivot_mm": pivot,
            "min_val": min_v,
            "max_val": max_v,
            "steps": steps,
            "unit": j_drive_unit,
            "coupled_drives": coupled_drives,
        }
        if jtype == "helical":
            j_entry["pitch_mm"] = j_pitch
            j_entry["drive_unit"] = j_drive_unit
        validated.append(j_entry)
    return validated


def _bboxes_overlap(a: list[float], b: list[float]) -> bool:
    # Even a very shallow overlap over a wide face can exceed the volume threshold.
    return all(a[k] < b[k + 3] and a[k + 3] > b[k] for k in range(3))


def _finite(value: Any, field: str) -> float:
    try:
        if not isinstance(value, bool) and math.isfinite(number := float(value)):
            return number
    except (TypeError, ValueError, OverflowError):
        pass
    raise ValueError(f"{field} 必须是有限数值。")


def _validate_placements(parts, threaded_mates):
    """Validate all references before constructing even the first component."""
    ids = set()
    validated = []
    for idx, part in enumerate(parts):
        if not isinstance(part, dict):
            raise ValueError(f"parts[{idx}] 必须是对象")
        pid = _safe_slug(str(part.get("id") or f"P{idx + 1}"), f"P{idx + 1}")
        if pid in ids:
            raise ValueError(f"零件实例 ID 重复：{pid}。同一零件的每个实例都需要独立 ID。")
        spec = dict(part, id=pid)
        for key in ("pos_mm", "rot_deg", "explode_dir", "explode_mm"):
            values = part.get(key)
            if values is None:
                continue
            if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 3:
                raise ValueError(f"{pid}.{key} 需要 1 至 3 个坐标值。")
            spec[key] = [_finite(v, f"{pid}.{key}") for v in values] + [0.0] * (3 - len(values))
        mate = part.get("mate_to")
        if mate is not None:
            if not isinstance(mate, dict) or not mate.get("target"):
                raise ValueError(f"{pid}.mate_to 缺少配合目标 target。")
            target = _safe_slug(str(mate["target"]), "")
            if target not in ids:
                raise ValueError(f"{pid}.mate_to 目标 {target} 不存在或尚未放置，请将目标排在前面。")
            align = str(mate.get("align") or mate.get("type") or "on_top").strip().lower()
            if align not in _ALIGNMENTS:
                raise ValueError(f"{pid}.mate_to.align 不支持 {align}。")
            norm_mate: dict[str, Any] = {
                "target": target,
                "align": align,
                "offset_mm": _finite(mate.get("offset_mm", 0), f"{pid}.mate_to.offset_mm"),
            }
            if align in ("face_coincident", "axis_align", "bolt_circle_align"):
                ax_raw = str(mate.get("axis") or mate.get("target_axis") or "z").strip().lower()
                if ax_raw not in _AXIS_MAP:
                    raise ValueError(f"{pid}.mate_to.axis 不支持 {ax_raw!r}。")
                ax_idx = _AXIS_MAP[ax_raw][0]
                norm_mate["axis"] = ax_raw
                norm_mate["source_axis"] = str(mate.get("source_axis") or "z").strip().lower()
                if norm_mate["source_axis"] not in _AXIS_MAP:
                    raise ValueError(f"{pid}.mate_to.source_axis 不支持 {norm_mate['source_axis']!r}。")
                if mate.get("target_face") is not None or align == "face_coincident":
                    t_ax, t_side = _parse_face_spec(mate.get("target_face"), ax_idx, "max", f"{pid}.mate_to.target_face")
                    s_ax, s_side = _parse_face_spec(mate.get("source_face"), t_ax, "min", f"{pid}.mate_to.source_face")
                    norm_mate["face_axis"] = t_ax
                    norm_mate["target_face_side"] = t_side
                    norm_mate["source_face_side"] = s_side
                    if s_ax != t_ax:
                        raise ValueError(f"{pid}.mate_to.source_face 与 target_face 必须沿同一坐标轴。")
                if mate.get("center_mm") is not None:
                    cm = mate["center_mm"]
                    if not isinstance(cm, (list, tuple)) or len(cm) != 3:
                        raise ValueError(f"{pid}.mate_to.center_mm 必须是三维坐标 [x,y,z]。")
                    norm_mate["center_mm"] = [_finite(v, f"{pid}.mate_to.center_mm[{k}]") for k, v in enumerate(cm)]
                if mate.get("source_center_mm") is not None:
                    scm = mate["source_center_mm"]
                    if not isinstance(scm, (list, tuple)) or len(scm) != 3:
                        raise ValueError(f"{pid}.mate_to.source_center_mm 必须是三维坐标 [x,y,z]。")
                    norm_mate["source_center_mm"] = [_finite(v, f"{pid}.mate_to.source_center_mm[{k}]") for k, v in enumerate(scm)]
                norm_mate["align_axes"] = bool(mate.get("align_axes", align in ("axis_align", "bolt_circle_align")))
                norm_mate["auto_orient"] = bool(mate.get("auto_orient", align in ("axis_align", "bolt_circle_align")))
                if align == "bolt_circle_align":
                    norm_mate["pcd_mm"] = _finite(mate.get("pcd_mm"), f"{pid}.mate_to.pcd_mm")
                    if norm_mate["pcd_mm"] <= 0:
                        raise ValueError(f"{pid}.mate_to.pcd_mm 必须 > 0。")
                    cnt = int(mate.get("count", 4))
                    if cnt < 1:
                        raise ValueError(f"{pid}.mate_to.count 必须 >= 1。")
                    norm_mate["count"] = cnt
                    norm_mate["index"] = int(mate.get("index", 0))
                    norm_mate["phase_deg"] = _finite(mate.get("phase_deg", 0.0), f"{pid}.mate_to.phase_deg")
            spec["mate_to"] = norm_mate
        ids.add(pid)
        validated.append(spec)

    pairs = set()
    for tm in threaded_mates or []:
        if not isinstance(tm, dict):
            raise ValueError("threaded_mates 必须提供 part_a 和 part_b。")
        pair = frozenset(_safe_slug(str(tm.get(key) or ""), "") for key in ("part_a", "part_b"))
        if len(pair) != 2 or not pair.issubset(ids):
            raise ValueError("threaded_mates 必须引用两个不同的现有零件实例。")
        pairs.add(pair)
    return validated, pairs


def _extract_volumes_mesh(gmsh, vol_tags: list[tuple[int, int]], coord_map) -> dict[str, Any]:
    """Extract WebGL triangles and B-rep edges exclusively for one component's volume tags."""
    # Gather boundary surfaces (dim=2) and curves (dim=1) of this component
    bnd_2 = gmsh.model.getBoundary(vol_tags, combined=False, oriented=False, recursive=False)
    bnd_1 = gmsh.model.getBoundary(bnd_2, combined=False, oriented=False, recursive=False)
    surf_tags = sorted({abs(t) for d, t in bnd_2 if d == 2})
    curve_tags = sorted({abs(t) for d, t in bnd_1 if d == 1})

    positions: list[float] = []
    normals: list[float] = []
    min_x = min_y = min_z = float("inf")
    max_x = max_y = max_z = float("-inf")

    for st in surf_tags:
        el_types, _el_tags, el_nodes = gmsh.model.mesh.getElements(2, st)
        for etype, enodes in zip(el_types, el_nodes):
            if int(etype) != 2:
                continue
            for k in range(0, len(enodes), 3):
                p0 = coord_map.get(int(enodes[k]))
                p1 = coord_map.get(int(enodes[k + 1]))
                p2 = coord_map.get(int(enodes[k + 2]))
                if p0 is None or p1 is None or p2 is None:
                    continue
                ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                nx = uy * vz - uz * vy
                ny = uz * vx - ux * vz
                nz = ux * vy - uy * vx
                nl = math.hypot(nx, ny, nz)
                if nl < 1e-12:
                    continue
                nx, ny, nz = nx / nl, ny / nl, nz / nl
                for px, py, pz in (p0, p1, p2):
                    positions.extend((round(px, 3), round(py, 3), round(pz, 3)))
                    normals.extend((round(nx, 4), round(ny, 4), round(nz, 4)))
                    if px < min_x: min_x = px
                    if py < min_y: min_y = py
                    if pz < min_z: min_z = pz
                    if px > max_x: max_x = px
                    if py > max_y: max_y = py
                    if pz > max_z: max_z = pz

    edges: list[float] = []
    for ct in curve_tags:
        el_types, _el_tags, el_nodes = gmsh.model.mesh.getElements(1, ct)
        for etype, enodes in zip(el_types, el_nodes):
            if int(etype) != 1:
                continue
            for k in range(0, len(enodes), 2):
                pa = coord_map.get(int(enodes[k]))
                pb = coord_map.get(int(enodes[k + 1]))
                if pa is None or pb is None:
                    continue
                edges.extend((
                    round(pa[0], 3), round(pa[1], 3), round(pa[2], 3),
                    round(pb[0], 3), round(pb[1], 3), round(pb[2], 3),
                ))

    if not positions:
        raise RuntimeError("零件没有可显示的三角面，无法生成完整的装配预览。")

    bounds = [round(min_x, 3), round(min_y, 3), round(min_z, 3), round(max_x, 3), round(max_y, 3), round(max_z, 3)]
    return {
        "bounds": bounds,
        "bbox_mm": [round(max_x - min_x, 3), round(max_y - min_y, 3), round(max_z - min_z, 3)],
        "triangle_count": len(positions) // 9,
        "edge_segment_count": len(edges) // 6,
        "positions": positions,
        "normals": normals,
        "edges": edges,
    }


def _is_thread_engagement(
    rec_a: dict[str, Any],
    rec_b: dict[str, Any],
    overlap_vol_mm3: float,
    overlap_bbox_mm: list[float],
    explicit_pairs: set[frozenset[str]],
    *,
    auto_classify_threads: bool = True,
) -> bool:
    """Distinguish expected cylindrical thread engagement from real structural part collisions."""
    declared = frozenset((rec_a["id"], rec_b["id"])) in explicit_pairs
    if not declared and not auto_classify_threads:
        return False

    def _has_thread_role(rec: dict[str, Any]) -> bool:
        role = str(rec.get("role") or "").lower()
        if role in ("fastener", "threaded", "thread", "bolt", "stud", "nut", "spindle"):
            return True
        return bool(_THREAD_PART_RE.search(f"{rec.get('id', '')} {rec.get('name', '')}"))

    if not declared and not (_has_thread_role(rec_a) or _has_thread_role(rec_b)):
        return False

    dx, dy, dz = (float(v) for v in overlap_bbox_mm)
    # Check if overlap bbox is an axisymmetric cylinder (two equal transverse dimensions = thread OD)
    cand_axes = [
        (abs(dx - dy), 0.5 * (dx + dy), dz),
        (abs(dy - dz), 0.5 * (dy + dz), dx),
        (abs(dx - dz), 0.5 * (dx + dz), dy),
    ]
    cand_axes.sort(key=lambda item: item[0])
    diff_d, d_nom, h_ax = cand_axes[0]
    if diff_d > 0.05 or d_nom <= 1.0 or d_nom > 48.0 or h_ax <= 0.5:
        return False
    # Hollow annular thread overlap occupies a fraction (<55%) of the full nominal cylinder volume
    full_cyl_vol = math.pi * (0.5 * d_nom) ** 2 * h_ax
    if full_cyl_vol <= 1e-6:
        return False
    return (overlap_vol_mm3 / full_cyl_vol) <= 0.55


def _pair_intersection(gmsh, a, b, left, right, thread_pairs, auto_threads):
    """Apply identical Boolean and thread checks to the baseline and each sampled pose."""
    model = gmsh.model
    occ = model.occ
    ids = {"part_a_id": a["id"], "part_b_id": b["id"]}
    volumes = []
    try:
        result, _ = occ.intersect(left, right, removeObject=False, removeTool=False)
        volumes = [v for v in result if v[0] == 3]
        if not volumes:
            return None
        occ.synchronize()
        volume = sum(abs(float(occ.getMass(3, t))) for _, t in volumes)
        if not math.isfinite(volume):
            raise ValueError("invalid intersection volume")
        if volume <= _MIN_OVERLAP_MM3:
            return None
        boxes = [model.getBoundingBox(3, t) for _, t in volumes]
        spans = [round(max(bb[k + 3] for bb in boxes) - min(bb[k] for bb in boxes), 3) for k in range(3)]
        kind = "structural_clash"
        if len(volumes) == 1 and _is_thread_engagement(a, b, volume, spans, thread_pairs,
                                                        auto_classify_threads=auto_threads):
            faces = model.getBoundary(volumes, oriented=False)
            if sum(model.getType(d, t) == "Cylinder" for d, t in faces) >= 2:
                kind = "thread_engagement" if frozenset(ids.values()) in thread_pairs else "possible_thread"
        return {**ids, "part_a_name": a["name"], "part_b_name": b["name"],
                "volume_mm3": round(volume, 3), "bbox_mm": spans, "classification": kind}
    except Exception as exc:
        return {**ids, "error": type(exc).__name__}
    finally:
        # A contained input solid can itself be the intersection.
        temporary = [v for v in volumes if v not in left and v not in right]
        if temporary:
            occ.remove(temporary, recursive=True)
            occ.synchronize()


def _check_moved_pairs(gmsh, joint, value, moving_groups, fixed, volumes, boxes, records, thread_pairs, auto_threads):
    """Transform one or more coupled rigid-body groups by `value * ratio` and check:
    1) Every moving part against every stationary `fixed` part;
    2) Every pair of moving parts belonging to DIFFERENT coupled groups (e.g., meshing gears!)."""
    occ = gmsh.model.occ
    copies: dict[int, list[tuple[int, int]]] = {}
    moved_boxes: dict[int, list[float]] = {}
    group_of: dict[int, int] = {}
    results = []
    try:
        for g_idx, (drive_spec, part_indices) in enumerate(moving_groups):
            for i in sorted(part_indices):
                group_of[i] = g_idx
                copies[i] = [v for v in occ.copy(volumes[i]) if v[0] == 3]
                if len(copies[i]) != len(volumes[i]):
                    raise RuntimeError("行程检查复制实体不完整，已停止检查。")
                _apply_drive_transform(occ, copies[i], drive_spec, value)
        occ.synchronize()
        for i, moved in copies.items():
            bounds = [gmsh.model.getBoundingBox(3, t) for _, t in moved]
            moved_boxes[i] = [min(bb[k] for bb in bounds) for k in range(3)] + [max(bb[k] for bb in bounds) for k in range(3, 6)]
        # 1) Moving vs stationary
        for i, moved in copies.items():
            box_i = moved_boxes[i]
            for j in sorted(fixed):
                if _bboxes_overlap(box_i, boxes[j]):
                    item = _pair_intersection(gmsh, records[i], records[j], moved, volumes[j], thread_pairs, auto_threads)
                    if item:
                        results.append(item)
        # 2) Inter-group moving vs moving (e.g., coupled meshing gear teeth!)
        moved_ids = sorted(copies.keys())
        for idx_a, ia in enumerate(moved_ids):
            for ib in moved_ids[idx_a + 1:]:
                if group_of[ia] == group_of[ib]:
                    continue
                if _bboxes_overlap(moved_boxes[ia], moved_boxes[ib]):
                    item = _pair_intersection(gmsh, records[ia], records[ib], copies[ia], copies[ib], thread_pairs, auto_threads)
                    if item:
                        results.append(item)
        return results
    finally:
        temporary = [v for group in copies.values() for v in group]
        if temporary:
            occ.remove(temporary, recursive=True)
            occ.synchronize()


def _inspection_status(clashes, failures, pending):
    if clashes:
        return "INTERFERENCE_DETECTED"
    if failures:
        return "INCOMPLETE"
    return "REVIEW_REQUIRED" if pending else "CLEARANCE_OK"


def build_occ_assembly(
    assembly_name: str,
    parts: list[dict[str, Any]],
    *,
    check_interference: bool = True,
    auto_classify_threads: bool = True,
    threaded_mates: list[dict[str, Any]] | None = None,
    motion_joints: list[dict[str, Any]] | None = None,
    params: dict[str, Any] | None = None,
    param_overrides: dict[str, Any] | None = None,
    out_dir: str | Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Assemble multiple STEP files / inline instructions in OpenCASCADE with multi-axis mates,
    thread-aware interference checking, optional multi-station motion-stroke sweeping, and shared parametric equations."""
    import gmsh  # type: ignore

    if not isinstance(parts, list) or len(parts) < 1:
        raise ValueError("多零件装配至少需要 1 个零件项。")
    if len(parts) > _MAX_ASSEMBLY_PARTS:
        raise ValueError(f"单次纯开源 3D 装配最多支持 {_MAX_ASSEMBLY_PARTS} 个零件实例。")

    asm_param_res: dict[str, Any] | None = None
    if params or param_overrides:
        asm_param_res = param_eq.resolve_parametric_assembly(
            parts,
            params=params,
            overrides=param_overrides,
            motion_joints=motion_joints,
            threaded_mates=threaded_mates,
        )
        parts = asm_param_res["parts"]
        motion_joints = asm_param_res["motion_joints"]
        threaded_mates = asm_param_res["threaded_mates"]

    parts, explicit_thread_pairs = _validate_placements(parts, threaded_mates)
    valid_part_ids = {p["id"] for p in parts}
    validated_joints = _validate_motion_joints(motion_joints, valid_part_ids)

    root = Path(project_root or PROJECT_ROOT).resolve()
    out_root = app_paths.get_output_root(root, create=True)
    asm_id = f"ASM_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    safe_name = _safe_slug(assembly_name or "AIMR_OCC_Assembly")
    target_dir = Path(out_dir).resolve() if out_dir else (out_root / "occ_assemblies" / asm_id).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    # Resolve or build every component STEP file BEFORE entering the assembly Gmsh session
    resolved_specs: list[dict[str, Any]] = []
    sub_parts_dir = target_dir / "_parts"
    for idx, raw_p in enumerate(parts):
        pid = raw_p["id"]
        pname = str(raw_p.get("name") or pid).strip()
        warnings = []
        if raw_p.get("step_path"):
            sp = factory_release_pack.resolve_safe_artifact(raw_p["step_path"], project_root=root, must_exist=True)
            if sp.suffix.lower() not in (".step", ".stp"):
                raise ValueError(f"零件 {pname} 必须是 .step/.stp 文件：{sp.name}")
            raw_m = raw_p.get("material")
            mat_name = str(raw_m).strip() if raw_m is not None else ""
            mat_source = "assembly_part_spec" if mat_name else "unconfirmed"
        elif isinstance(raw_p.get("instruction"), dict):
            p_out = sub_parts_dir / f"{idx + 1:02d}_{pid}"
            built = occ_builder.build_part_occ(raw_p["instruction"], out_dir=p_out, project_root=root)
            sp = Path(built["step"])
            warnings = built.get("warnings") or []
            mfg = raw_p["instruction"].get("manufacturing") or {}
            if raw_p.get("material"):
                mat_name = str(raw_p["material"]).strip()
                mat_source = "assembly_part_spec"
            elif mfg.get("material"):
                mat_name = str(mfg["material"]).strip()
                mat_source = "instruction_manufacturing"
            else:
                mat_name = ""
                mat_source = "unconfirmed"
        else:
            raise ValueError(f"零件 {pname} 必须提供 step_path 或 instruction。")

        mat_info = mfg_prim.resolve_sw_material(mat_name)
        resolved_specs.append({
            "id": pid,
            "name": pname,
            "role": str(raw_p.get("role") or "").strip().lower(),
            "sku": str(raw_p.get("sku") or "").strip() or None,
            "drawing_no": str(raw_p.get("drawing_no") or "").strip() or None,
            "step_path": sp,
            "source_step_is_shared": bool(raw_p.get("step_path")),
            "pos_mm": raw_p.get("pos_mm") or [0.0, 0.0, 0.0],
            "rot_deg": raw_p.get("rot_deg") or [0.0, 0.0, 0.0],
            "mate_to": raw_p.get("mate_to"),
            "warnings": warnings,
            "color": _normalize_color(raw_p.get("color"), idx),
            "material": mat_info["gb_grade"],
            "material_source": mat_source,
            "material_grade_status": mat_info["grade_status"],
            "density_kg_m3": float(mat_info["density_kg_m3"]) if mat_info.get("density_kg_m3") is not None else None,
            "explode_dir": raw_p.get("explode_dir"),
            "explode_mm": raw_p.get("explode_mm"),
        })

    step_out = target_dir / f"{safe_name}.step"
    mesh_out = target_dir / f"{safe_name}.assembly.mesh.json"

    part_records: list[dict[str, Any]] = []
    mate_report: list[dict[str, Any]] = []
    motion_sweeps: list[dict[str, Any]] = []
    interferences: list[dict[str, Any]] = []
    thread_engagements: list[dict[str, Any]] = []
    thread_candidates: list[dict[str, Any]] = []
    failed_pairs: list[dict[str, str]] = []
    build_warnings = [f"{p['id']} · {msg}" for p in resolved_specs for msg in p["warnings"]]
    checked_pairs = 0

    with occ_builder._OCC_BUILD_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add(safe_name)
            occ = gmsh.model.occ

            comp_vols: list[list[tuple[int, int]]] = []
            comp_bboxes: list[list[float]] = []
            bbox_by_id: dict[str, list[float]] = {}
            axial_ids = {pid for p in resolved_specs if (m := p.get("mate_to")) and m["align"] in _AXIAL_MATES
                         for pid in (p["id"], m["target"])}
            axes_by_id = {}

            for spec in resolved_specs:
                imported = occ.importShapes(str(spec["step_path"]))
                vols = [(d, t) for d, t in imported if d == 3]
                if not vols:
                    raise RuntimeError(f"零件 {spec['name']} 的 STEP 文件不包含 3D 实体：{spec['step_path'].name}")

                mate = spec.get("mate_to")
                rx, ry, rz = list(spec["rot_deg"])
                if (
                    mate
                    and mate.get("align") in ("axis_align", "bolt_circle_align")
                    and mate.get("auto_orient", True)
                    and abs(rx) < 1e-6 and abs(ry) < 1e-6 and abs(rz) < 1e-6
                ):
                    auto_r = _rotation_between_cardinal_axes(mate.get("source_axis", "z"), mate.get("axis", "z"))
                    rx, ry, rz = auto_r
                    spec["rot_deg"] = [round(rx, 4), round(ry, 4), round(rz, 4)]

                if abs(rx) > 1e-6:
                    occ.rotate(vols, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, math.radians(rx))
                if abs(ry) > 1e-6:
                    occ.rotate(vols, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, math.radians(ry))
                if abs(rz) > 1e-6:
                    occ.rotate(vols, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, math.radians(rz))

                tx, ty, tz = list(spec["pos_mm"])
                intended_check: dict[str, Any] | None = None
                if mate:
                    occ.synchronize()
                    t_bb = bbox_by_id[str(mate["target"])]
                    l_bb = occ_wall_geometry.tight_face_union_bounds(gmsh.model, vols)
                    l_center_bbox = [0.5 * (l_bb[k] + l_bb[k + 3]) for k in range(3)]
                    l_center = list(mate.get("source_center_mm") or l_center_bbox)
                    t_center = list(mate.get("center_mm") or [0.5 * (t_bb[k] + t_bb[k + 3]) for k in range(3)])
                    align = str(mate.get("align") or "on_top").lower()
                    off = float(mate.get("offset_mm") or 0.0)
                    pos = [tx, ty, tz]

                    if align == "on_top":
                        pos[2] = t_bb[5] - l_bb[2] + off
                        intended_check = {"face_axis": 2, "source_side": "min", "expected": t_bb[5] + off}
                    elif align == "under_bottom":
                        pos[2] = t_bb[2] - l_bb[5] + off
                        intended_check = {"face_axis": 2, "source_side": "max", "expected": t_bb[2] + off}
                    elif align == "same_bottom":
                        pos[2] = t_bb[2] - l_bb[2] + off
                        intended_check = {"face_axis": 2, "source_side": "min", "expected": t_bb[2] + off}
                    elif align == "same_top":
                        pos[2] = t_bb[5] - l_bb[5] + off
                        intended_check = {"face_axis": 2, "source_side": "max", "expected": t_bb[5] + off}
                    elif align == "center_z":
                        pos[2] = t_center[2] - l_center[2] + off
                        intended_check = {"center_axes": {2: t_center[2] + off}}
                    elif align == "face_coincident":
                        ax = int(mate["face_axis"])
                        t_val = t_bb[ax + 3] if mate["target_face_side"] == "max" else t_bb[ax]
                        s_val = l_bb[ax + 3] if mate["source_face_side"] == "max" else l_bb[ax]
                        pos[ax] = t_val - s_val + off
                        center_checks: dict[int, float] = {}
                        if mate.get("align_axes"):
                            for k in range(3):
                                if k != ax:
                                    pos[k] = t_center[k] - l_center[k]
                                    center_checks[k] = t_center[k]
                        intended_check = {
                            "face_axis": ax,
                            "source_side": mate["source_face_side"],
                            "expected": t_val + off,
                            "center_axes": center_checks,
                        }
                    elif align == "axis_align":
                        ax = _AXIS_MAP[mate["axis"]][0]
                        center_checks = {}
                        for k in range(3):
                            if k != ax:
                                pos[k] = t_center[k] - l_center[k]
                                center_checks[k] = t_center[k]
                        if "face_axis" in mate:
                            fax = int(mate["face_axis"])
                            t_val = t_bb[fax + 3] if mate["target_face_side"] == "max" else t_bb[fax]
                            s_val = l_bb[fax + 3] if mate["source_face_side"] == "max" else l_bb[fax]
                            pos[fax] = t_val - s_val + off
                            intended_check = {
                                "face_axis": fax,
                                "source_side": mate["source_face_side"],
                                "expected": t_val + off,
                                "center_axes": center_checks,
                            }
                        else:
                            if abs(pos[ax]) < 1e-9 and mate.get("center_mm") is not None:
                                pos[ax] = t_center[ax] - l_center[ax] + off
                            elif abs(off) > 1e-9:
                                pos[ax] = pos[ax] + off
                            intended_check = {"center_axes": center_checks}
                    elif align == "bolt_circle_align":
                        ax = _AXIS_MAP[mate["axis"]][0]
                        u_ax, v_ax = {0: (1, 2), 1: (0, 2), 2: (0, 1)}[ax]
                        rad = float(mate["pcd_mm"]) * 0.5
                        ang_deg = float(mate["phase_deg"]) + 360.0 * float(mate["index"]) / float(mate["count"])
                        ang_rad = math.radians(ang_deg)
                        exp_u = t_center[u_ax] + rad * math.cos(ang_rad)
                        exp_v = t_center[v_ax] + rad * math.sin(ang_rad)
                        pos[u_ax] = exp_u - l_center[u_ax]
                        pos[v_ax] = exp_v - l_center[v_ax]
                        center_checks = {u_ax: exp_u, v_ax: exp_v}
                        if "face_axis" in mate:
                            fax = int(mate["face_axis"])
                            t_val = t_bb[fax + 3] if mate["target_face_side"] == "max" else t_bb[fax]
                            s_val = l_bb[fax + 3] if mate["source_face_side"] == "max" else l_bb[fax]
                            pos[fax] = t_val - s_val + off
                            intended_check = {
                                "face_axis": fax,
                                "source_side": mate["source_face_side"],
                                "expected": t_val + off,
                                "center_axes": center_checks,
                                "angle_deg": round(ang_deg % 360.0, 3),
                            }
                        else:
                            t_val = t_bb[ax + 3]
                            pos[ax] = t_val - l_bb[ax] + off
                            intended_check = {
                                "face_axis": ax,
                                "source_side": "min",
                                "expected": t_val + off,
                                "center_axes": center_checks,
                                "angle_deg": round(ang_deg % 360.0, 3),
                            }

                    tx, ty, tz = pos[0], pos[1], pos[2]
                    spec["pos_mm"] = [round(tx, 4), round(ty, 4), round(tz, 4)]

                if abs(tx) > 1e-6 or abs(ty) > 1e-6 or abs(tz) > 1e-6:
                    occ.translate(vols, tx, ty, tz)
                occ.synchronize()

                # Compute exact per-component volume, centroid, and bounding box
                vol_mm3 = sum(abs(float(occ.getMass(3, t))) for _, t in vols)
                com = [0.0, 0.0, 0.0]
                for _, t in vols:
                    vm = abs(float(occ.getMass(3, t)))
                    cx, cy, cz = occ.getCenterOfMass(3, t)
                    com[0] += cx * vm
                    com[1] += cy * vm
                    com[2] += cz * vm
                centroid = [round(c / vol_mm3, 3) for c in com] if vol_mm3 > 0 else [0.0, 0.0, 0.0]
                bb_list = occ_wall_geometry.tight_face_union_bounds(gmsh.model, vols)
                if spec["id"] in axial_ids:
                    axes_by_id[spec["id"]] = _cylinder_axes(gmsh.model, vols)
                if mate and intended_check is not None:
                    errs: list[float] = []
                    if "face_axis" in intended_check:
                        fax = int(intended_check["face_axis"])
                        actual = bb_list[fax + 3] if intended_check["source_side"] == "max" else bb_list[fax]
                        errs.append(abs(actual - float(intended_check["expected"])))
                    for cax, exp_c in (intended_check.get("center_axes") or {}).items():
                        ci = int(cax)
                        if mate.get("source_center_mm") is not None:
                            act_c = float(mate["source_center_mm"][ci]) + float(spec["pos_mm"][ci])
                        else:
                            act_c = 0.5 * (bb_list[ci] + bb_list[ci + 3])
                        errs.append(abs(act_c - float(exp_c)))
                    measured = {"angle_error_deg": None}
                    angle_ok = True
                    if mate["align"] in _AXIAL_MATES:
                        reference = list(t_center)
                        for k, value in intended_check["center_axes"].items():
                            reference[k] = value
                        measured = _axis_residual(axes_by_id[spec["id"]], axes_by_id[mate["target"]],
                                                  reference, mate["axis"])
                        angle_ok = measured["axis_verified"]
                        if angle_ok:
                            errs.extend((measured["axis_distance_mm"], measured["datum_offset_mm"]))
                            angle_ok = max(measured["angle_error_deg"], measured["datum_angle_deg"]) <= _MATE_ANGLE_TOL_DEG
                    pos_err = max(errs, default=0.0)
                    mate_report.append({
                        "part_id": spec["id"],
                        "target": mate["target"],
                        "mate_type": mate["align"],
                        "axis": mate.get("axis", "z"),
                        "solved_pos_mm": list(spec["pos_mm"]),
                        "solved_rot_deg": list(spec["rot_deg"]),
                        "pos_error_mm": round(pos_err, 8),
                        **measured,
                        **({"bolt_angle_deg": intended_check["angle_deg"]} if "angle_deg" in intended_check else {}),
                        "ok": bool(angle_ok and pos_err <= _MATE_POSITION_TOL_MM),
                    })
                comp_vols.append(vols)
                comp_bboxes.append(bb_list)
                bbox_by_id[spec["id"]] = bb_list
                part_records.append({
                    "id": spec["id"],
                    "name": spec["name"],
                    "role": spec["role"],
                    "material": spec["material"],
                    **({"sku": spec["sku"]} if spec.get("sku") else {}),
                    **({"drawing_no": spec["drawing_no"]} if spec.get("drawing_no") else {}),
                    "source_step_file": str(spec["step_path"].resolve()) if spec.get("source_step_is_shared") else None,
                    "source_step_name": spec["step_path"].name,
                    "color": spec["color"],
                    "pos_mm": spec["pos_mm"],
                    "rot_deg": spec["rot_deg"],
                    "volume_mm3": round(vol_mm3, 2),
                    "mass_kg": round((vol_mm3 * 1e-9) * spec["density_kg_m3"], 5) if spec["density_kg_m3"] is not None else None,
                    "material_source": spec.get("material_source", "unconfirmed"),
                    "material_grade_status": spec.get("material_grade_status", "unconfirmed"),
                    "centroid_mm": centroid,
                    "bbox_bounds": [round(v, 3) for v in bb_list],
                    "explode_dir": spec["explode_dir"],
                    "explode_mm": spec["explode_mm"],
                })

            clearance_summary: dict[str, Any] | None = None
            if check_interference:
                overlap_pairs: set[frozenset[str]] = set()
                for i, a in enumerate(part_records):
                    for j in range(i + 1, len(comp_vols)):
                        if not _bboxes_overlap(comp_bboxes[i], comp_bboxes[j]):
                            continue
                        item = _pair_intersection(gmsh, a, part_records[j], comp_vols[i], comp_vols[j],
                                                  explicit_thread_pairs, auto_classify_threads)
                        if item and "error" in item:
                            failed_pairs.append(item)
                            continue
                        checked_pairs += 1
                        if item:
                            overlap_pairs.add(frozenset((a["id"], part_records[j]["id"])))
                            if item["classification"] == "thread_engagement":
                                thread_engagements.append(item)
                            elif item["classification"] == "possible_thread":
                                thread_candidates.append(item)
                            else:
                                interferences.append(item)

                # Compute exact 3D B-rep minimum clearance via OpenCASCADE occ.getDistance for non-overlapping pairs
                min_clear: float | None = None
                closest_pair: dict[str, Any] | None = None
                min_pos_clear: float | None = None
                closest_pos_pair: dict[str, Any] | None = None
                touching_cnt = 0
                measured_clear_pairs = 0
                near_limit_mm = 25.0 if len(part_records) > 12 else float("inf")
                for i, a in enumerate(part_records):
                    for j in range(i + 1, len(comp_vols)):
                        b = part_records[j]
                        pk = frozenset((a["id"], b["id"]))
                        if pk in overlap_pairs or pk in explicit_thread_pairs:
                            continue
                        bb_a, bb_b = comp_bboxes[i], comp_bboxes[j]
                        bb_gap = math.sqrt(
                            sum(max(0.0, bb_a[k] - bb_b[k + 3], bb_b[k] - bb_a[k + 3]) ** 2 for k in range(3))
                        )
                        if bb_gap > near_limit_mm:
                            continue
                        best_d: float | None = None
                        best_pts: tuple[list[float], list[float]] | None = None
                        for _, ta in comp_vols[i]:
                            for _, tb in comp_vols[j]:
                                try:
                                    d_res = occ.getDistance(3, ta, 3, tb)
                                    d_val = float(d_res[0])
                                except Exception:
                                    continue
                                if not math.isfinite(d_val):
                                    continue
                                if best_d is None or d_val < best_d:
                                    best_d = d_val
                                    best_pts = (
                                        [round(float(d_res[1]), 4), round(float(d_res[2]), 4), round(float(d_res[3]), 4)],
                                        [round(float(d_res[4]), 4), round(float(d_res[5]), 4), round(float(d_res[6]), 4)],
                                    )
                        if best_d is None:
                            continue
                        measured_clear_pairs += 1
                        pair_info = {
                            "part_a_id": a["id"],
                            "part_b_id": b["id"],
                            "part_a_name": a["name"],
                            "part_b_name": b["name"],
                            "clearance_mm": round(best_d, 4),
                            "point_a_mm": best_pts[0] if best_pts else None,
                            "point_b_mm": best_pts[1] if best_pts else None,
                        }
                        if min_clear is None or best_d < min_clear:
                            min_clear = best_d
                            closest_pair = pair_info
                        if best_d <= 0.005:
                            touching_cnt += 1
                        elif min_pos_clear is None or best_d < min_pos_clear:
                            min_pos_clear = best_d
                            closest_pos_pair = pair_info
                clearance_summary = {
                    "measured_pairs": measured_clear_pairs,
                    "touching_pairs_count": touching_cnt,
                    "min_clearance_mm": round(min_clear, 4) if min_clear is not None else None,
                    "closest_pair": closest_pair,
                    "min_positive_clearance_mm": round(min_pos_clear, 4) if min_pos_clear is not None else None,
                    "closest_positive_pair": closest_pos_pair,
                }

            # One joint (with optional coupled_drives for geared/multi-axis synchronous sweeps) at a time.
            idx_by_id = {rec["id"]: idx for idx, rec in enumerate(part_records)}
            for joint in validated_joints if check_interference else ():
                moving_groups: list[tuple[dict[str, Any], set[int]]] = [
                    ({**joint, "ratio": 1.0}, {idx_by_id[pid] for pid in joint["parts"]})
                ]
                for cd in (joint.get("coupled_drives") or []):
                    moving_groups.append((cd, {idx_by_id[pid] for pid in cd["parts"]}))
                all_moving = set().union(*(g for _, g in moving_groups))
                fixed = set(range(len(comp_vols))) - all_moving
                if not fixed and len(moving_groups) < 2:
                    continue
                group_map = {idx_p: g_i for g_i, (_, grp) in enumerate(moving_groups) for idx_p in grp}
                stations = []
                for s_idx in range(joint["steps"]):
                    frac = s_idx / (joint["steps"] - 1)
                    val = joint["min_val"] + frac * (joint["max_val"] - joint["min_val"])
                    if val == 0.0:
                        # Reuse failures and unresolved candidates for pairs whose relative pose changes.
                        results = [item for group in (interferences, thread_engagements, failed_pairs, thread_candidates)
                                   for item in group
                                   if group_map.get(idx_by_id[item["part_a_id"]], -1) != group_map.get(idx_by_id[item["part_b_id"]], -1)]
                    else:
                        results = _check_moved_pairs(gmsh, joint, val, moving_groups, fixed, comp_vols, comp_bboxes,
                                                     part_records, explicit_thread_pairs, auto_classify_threads)
                    failures = [item for item in results if "error" in item]
                    candidates = [item for item in results if item.get("classification") == "possible_thread"]
                    clashes = [dict(item, classification="motion_clash") for item in results
                               if item.get("classification") == "structural_clash"]
                    stations.append({
                        "station": s_idx,
                        "fraction": round(frac, 4),
                        "value": round(val, 6),
                        "unit": joint["unit"],
                        "clash_count": len(clashes),
                        "clashes": clashes,
                        "thread_engagements": sum(item.get("classification") == "thread_engagement" for item in results),
                        "thread_candidates": candidates,
                        "failed_pairs": len(failures),
                        "failure_details": failures,
                        "status": _inspection_status(clashes, failures, candidates),
                    })
                motion_sweeps.append({
                    **joint,
                    "station_count": len(stations),
                    "all_clear": all(st["status"] == "CLEARANCE_OK" for st in stations),
                    "max_clash_count": max(st["clash_count"] for st in stations),
                    "stations": stations,
                })

            occ.synchronize()
            if set(gmsh.model.getEntities(3)) != {v for vols in comp_vols for v in vols}:
                raise RuntimeError("布尔检查后实体清单变化，已停止导出以免写入错误装配。")
            # Export clean positioned multi-body ISO 10303 STEP assembly BEFORE meshing
            gmsh.write(str(step_out))

            # Generate surface mesh for WebGL multi-part viewport
            all_bb = gmsh.model.getBoundingBox(-1, -1)
            diag = max(10.0, math.hypot(all_bb[3] - all_bb[0], all_bb[4] - all_bb[1], all_bb[5] - all_bb[2]))
            occ_builder.generate_surface_mesh_safe(
                gmsh,
                max(0.8, diag / 55.0),
                max(2.2, diag / 20.0),
                curv_pts=12,
            )

            asm_center = [
                0.5 * (all_bb[0] + all_bb[3]),
                0.5 * (all_bb[1] + all_bb[4]),
                0.5 * (all_bb[2] + all_bb[5]),
            ]
            # Precompute layered axial rank for automatic non-clumping coaxial explode
            spans = [all_bb[3] - all_bb[0], all_bb[4] - all_bb[1], all_bb[5] - all_bb[2]]
            dom_axis = 2 if spans[2] >= max(spans[0], spans[1]) * 0.85 else int(spans.index(max(spans)))
            z_order = sorted(range(len(part_records)), key=lambda k: part_records[k]["centroid_mm"][dom_axis])
            rank_map = {k: r for r, k in enumerate(z_order)}
            n_parts = max(1, len(part_records))

            mesh_parts: list[dict[str, Any]] = []
            tot_tris = 0
            tot_edges = 0
            # All components share one mesh. Read the global node array only once.
            tags, coords, _ = gmsh.model.mesh.getNodes()
            coord_map = {int(tag): tuple(map(float, coords[3 * i:3 * i + 3])) for i, tag in enumerate(tags)}
            for idx, vols in enumerate(comp_vols):
                m = _extract_volumes_mesh(gmsh, vols, coord_map)
                rec = part_records[idx]
                exp_mm = rec.get("explode_mm")
                exp_v = rec.get("explode_dir")
                if exp_mm is not None:
                    exp_vec = [round(exp_mm[k], 2) for k in range(3)]
                elif exp_v is not None:
                    # Preserve relative magnitude/layer weight instead of normalizing every coaxial part to the same distance!
                    exp_vec = [round(exp_v[k] * diag * 0.42, 2) for k in range(3)]
                else:
                    # Automatic layered explode along dominant assembly axis + mild radial offset for outer bolts
                    layer_frac = (rank_map[idx] / max(1, n_parts - 1)) - 0.5 if n_parts > 1 else 0.0
                    exp_vec = [0.0, 0.0, 0.0]
                    exp_vec[dom_axis] = round(layer_frac * diag * 0.95, 2)
                    for ax_k in range(3):
                        if ax_k != dom_axis:
                            d_rad = rec["centroid_mm"][ax_k] - asm_center[ax_k]
                            if abs(d_rad) > 2.0:
                                exp_vec[ax_k] = round(d_rad * 0.35, 2)

                tot_tris += m["triangle_count"]
                tot_edges += m["edge_segment_count"]
                mesh_parts.append({
                    "id": rec["id"],
                    "name": rec["name"],
                    "role": rec["role"],
                    "material": rec["material"],
                    "color": rec["color"],
                    "mass_kg": rec["mass_kg"],
                    "volume_mm3": rec["volume_mm3"],
                    "centroid_mm": rec["centroid_mm"],
                    "explode_vector": exp_vec,
                    **m,
                })

            # P1: Extract real 3D triangle+edge highlight meshes ONLY for detected static/motion clashes
            # (runs strictly AFTER STEP export & main mesh extraction -> zero impact on clean assemblies!)
            clash_overlays: list[dict[str, Any]] = []
            clash_specs: list[dict[str, Any]] = []
            for ci in interferences[:8]:
                clash_specs.append({
                    "kind": "static_clash",
                    "part_a_id": ci["part_a_id"],
                    "part_b_id": ci["part_b_id"],
                    "part_a_name": ci.get("part_a_name") or ci["part_a_id"],
                    "part_b_name": ci.get("part_b_name") or ci["part_b_id"],
                    "volume_mm3": ci.get("volume_mm3", 0.0),
                    "station_fraction": None,
                    "value": 0.0,
                    "unit": "",
                    "joint": None,
                })
            for sw in motion_sweeps:
                for st in sw.get("stations") or []:
                    for mc in (st.get("clashes") or []):
                        if len(clash_specs) >= 12:
                            break
                        clash_specs.append({
                            "kind": "motion_clash",
                            "part_a_id": mc["part_a_id"],
                            "part_b_id": mc["part_b_id"],
                            "part_a_name": mc.get("part_a_name") or mc["part_a_id"],
                            "part_b_name": mc.get("part_b_name") or mc["part_b_id"],
                            "volume_mm3": mc.get("volume_mm3", 0.0),
                            "station_fraction": st.get("fraction"),
                            "value": st.get("value", 0.0),
                            "unit": sw.get("unit", ""),
                            "joint": sw,
                        })

            if clash_specs:
                try:
                    gmsh.model.mesh.clear()
                    idx_map = {rec["id"]: idx for idx, rec in enumerate(part_records)}
                    base_all = [v for grp in comp_vols for v in grp]
                    created_clash_groups: list[tuple[dict[str, Any], list[tuple[int, int]]]] = []
                    temp_copies_all: list[tuple[int, int]] = []
                    for cs in clash_specs:
                        ia = idx_map.get(cs["part_a_id"])
                        ib = idx_map.get(cs["part_b_id"])
                        if ia is None or ib is None:
                            continue
                        left_v = comp_vols[ia]
                        right_v = comp_vols[ib]
                        jnt = cs.get("joint")
                        val_m = float(cs.get("value") or 0.0)
                        if jnt is not None and val_m != 0.0:
                            drive_by_part: dict[str, dict[str, Any]] = {
                                pid: {**jnt, "ratio": 1.0} for pid in (jnt.get("parts") or [])
                            }
                            for cd in (jnt.get("coupled_drives") or []):
                                for pid in (cd.get("parts") or []):
                                    drive_by_part[pid] = cd
                            for side_key, side_pid in (("left", cs["part_a_id"]), ("right", cs["part_b_id"])):
                                drv = drive_by_part.get(side_pid)
                                if drv is None:
                                    continue
                                dval = val_m * float(drv.get("ratio", 1.0))
                                if abs(dval) <= 1e-12:
                                    continue
                                src_v = left_v if side_key == "left" else right_v
                                c_side = [v for v in occ.copy(src_v) if v[0] == 3]
                                _apply_drive_transform(occ, c_side, drv, val_m)
                                temp_copies_all.extend(c_side)
                                if side_key == "left":
                                    left_v = c_side
                                else:
                                    right_v = c_side
                        res_int, _ = occ.intersect(left_v, right_v, removeObject=False, removeTool=False)
                        cvols = [v for v in (res_int or []) if v[0] == 3]
                        if cvols:
                            # Copy if intersection reused an input solid so removing base solids keeps it alive
                            owned = [v for v in occ.copy(cvols) if v[0] == 3]
                            temp_extra = [v for v in cvols if v not in left_v and v not in right_v]
                            if temp_extra:
                                temp_copies_all.extend(temp_extra)
                            if owned:
                                created_clash_groups.append((cs, owned))
                    if created_clash_groups:
                        keep_clash = {v for _, grp in created_clash_groups for v in grp}
                        drop_ents = [v for v in (base_all + temp_copies_all) if v not in keep_clash]
                        if drop_ents:
                            occ.remove(drop_ents, recursive=True)
                        occ.synchronize()
                        cbb = gmsh.model.getBoundingBox(-1, -1)
                        cdiag = max(2.0, math.hypot(cbb[3] - cbb[0], cbb[4] - cbb[1], cbb[5] - cbb[2]))
                        occ_builder.generate_surface_mesh_safe(
                            gmsh,
                            max(0.3, cdiag / 30.0),
                            max(1.0, cdiag / 12.0),
                            curv_pts=12,
                        )
                        ctags, ccoords, _ = gmsh.model.mesh.getNodes()
                        ccoord_map = {int(t): tuple(map(float, ccoords[3 * i:3 * i + 3])) for i, t in enumerate(ctags)}
                        for c_idx, (cs, cvols) in enumerate(created_clash_groups, 1):
                            cm = _extract_volumes_mesh(gmsh, cvols, ccoord_map)
                            if cm["triangle_count"] > 0:
                                clash_overlays.append({
                                    "id": f"clash_{c_idx}",
                                    "kind": cs["kind"],
                                    "pair_label": f"{cs['part_a_name']} ↔ {cs['part_b_name']}",
                                    "part_a_id": cs["part_a_id"],
                                    "part_b_id": cs["part_b_id"],
                                    "volume_mm3": cs["volume_mm3"],
                                    "station_fraction": cs["station_fraction"],
                                    "value": cs["value"],
                                    "unit": cs["unit"],
                                    "color": [0.96, 0.12, 0.14],
                                    **cm,
                                })
                except Exception:
                    clash_overlays = []
        finally:
            gmsh.finalize()

    asm_bounds = [
        round(min(p["bounds"][0] for p in mesh_parts), 3),
        round(min(p["bounds"][1] for p in mesh_parts), 3),
        round(min(p["bounds"][2] for p in mesh_parts), 3),
        round(max(p["bounds"][3] for p in mesh_parts), 3),
        round(max(p["bounds"][4] for p in mesh_parts), 3),
        round(max(p["bounds"][5] for p in mesh_parts), 3),
    ]
    asm_bbox = [
        round(asm_bounds[3] - asm_bounds[0], 3),
        round(asm_bounds[4] - asm_bounds[1], 3),
        round(asm_bounds[5] - asm_bounds[2], 3),
    ]
    total_mass = round(sum((p["mass_kg"] or 0.0) for p in part_records), 5)
    status = (_inspection_status(interferences, failed_pairs, thread_candidates or build_warnings)
              if check_interference else "NOT_CHECKED")
    samples = [st for sweep in motion_sweeps for st in sweep["stations"]]
    motion_status = None
    if validated_joints:
        motion_status = _inspection_status(
            any(st["clashes"] for st in samples),
            len(motion_sweeps) != len(validated_joints) or any(st["failed_pairs"] for st in samples),
            any(st["thread_candidates"] for st in samples),
        ) if check_interference else "NOT_CHECKED"
    mate_failures = [m for m in mate_report if not m["ok"]]
    overall = _inspection_status(
        interferences or motion_status == "INTERFERENCE_DETECTED",
        failed_pairs or motion_status == "INCOMPLETE",
        mate_failures or thread_candidates or build_warnings or motion_status == "REVIEW_REQUIRED",
    ) if check_interference else "NOT_CHECKED"
    inspection = {
        "overall_status": overall,
        "motion_status": motion_status,
        "mate_position_tolerance_mm": _MATE_POSITION_TOL_MM,
        "mate_angle_tolerance_deg": _MATE_ANGLE_TOL_DEG,
        "checked_pairs": checked_pairs,
        "failed_pairs": failed_pairs,
        "volume_threshold_mm3": _MIN_OVERLAP_MM3,
        "interference_free": False if interferences else (True if status == "CLEARANCE_OK" else None),
        "interference_status": status,
        "interferences": interferences,
        "thread_engagements": thread_engagements,
        "thread_engagement_count": len(thread_engagements),
        "thread_candidates": thread_candidates,
        "clearance_summary": clearance_summary,
        "warnings": build_warnings,
    }

    mesh_payload = {
        "format": "aimr_occ_assembly_mesh_v1",
        "assembly_id": asm_id,
        "assembly_name": assembly_name,
        "bounds": asm_bounds,
        "bbox_mm": asm_bbox,
        "part_count": len(mesh_parts),
        "total_mass_kg": total_mass,
        "triangle_count": tot_tris,
        "edge_segment_count": tot_edges,
        "mate_report": mate_report,
        "motion_joints": validated_joints,
        "motion_sweeps": motion_sweeps,
        "clash_overlays": clash_overlays,
        **inspection,
        "parts": mesh_parts,
    }
    mesh_out.write_text(json.dumps(mesh_payload, ensure_ascii=False), encoding="utf-8")

    rel_step = step_out.relative_to(out_root).as_posix() if step_out.is_relative_to(out_root) else ""
    report = {
        "ok": True,
        "engine": "opencascade_assembly_v4.2",
        "engine_capabilities": ["multi_axis_mates", "motion_sweep", "helical_joint", "min_clearance_distance", "thread_aware_clash", "clash_3d_highlight", "parametric_equations"],
        "sw_solver_calls": 0,
        **(
            {
                "resolved_params": asm_param_res["resolved_params"],
                "param_definitions": asm_param_res["definitions"],
                "param_substitutions": len(asm_param_res["substitutions"]),
            }
            if asm_param_res
            else {}
        ),
        "solidworks_required": False,
        "assembly_id": asm_id,
        "assembly_name": assembly_name,
        "built_at": _utc_now(),
        "part_count": len(part_records),
        "parts": part_records,
        "mate_report": mate_report,
        "motion_joints": validated_joints,
        "motion_sweeps": motion_sweeps,
        "clash_overlay_count": len(clash_overlays),
        "bbox_mm": asm_bbox,
        "total_mass_kg": total_mass,
        **inspection,
        "step": str(step_out),
        "relative_step_path": rel_step,
        "step_bytes": step_out.stat().st_size,
        "step_sha256": _sha256_file(step_out),
        "mesh_json": str(mesh_out),
        "triangle_count": tot_tris,
        "edge_segment_count": tot_edges,
        "urls": {
            "step": f"/api/workbench/occ-assembly/{asm_id}/file/step",
            "mesh_json": f"/api/workbench/occ-assembly/{asm_id}/file/mesh",
        },
    }
    (target_dir / "assembly_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def _build_feed_check_valve_demo(*, project_root: Path | None = None, check_interference=True,
                                 auto_classify_threads=True) -> dict[str, Any]:
    """Build the 24-instance Feed Check Valve benchmark assembly using v4.2.0 OCC features."""
    def _pcd(d_mm: float, n: int) -> list[list[float]]:
        r = d_mm * 0.5
        return [[round(r * math.cos(2.0 * math.pi * k / n), 4), round(r * math.sin(2.0 * math.pi * k / n), 4)] for k in range(n)]

    # 1. Body: revolved main barrel + side branch + external ribs + `on: MAIN_REV.top` + side +X circular pattern!
    body_rz = [
        (0.0, 40.0), (0.0, 103.0), (16.0, 103.0),
        (16.0, 74.0), (26.0, 62.0), (40.0, 54.0), (51.0, 52.0),
        (51.0, 56.0), (91.0, 56.0), (91.0, 76.0), (231.0, 76.0),
        (231.0, 103.0), (251.0, 103.0), (251.0, 54.0), (239.0, 54.0), (231.0, 64.0),
        (95.0, 64.0), (91.0, 58.0), (91.0, 44.0), (51.0, 44.0), (51.0, 40.0),
    ]
    body_instr = {
        "version": "2.0", "unit": "mm", "name": "FCV_01_Body",
        "manufacturing": {"material": "HT200"},
        "features": [
            {"id": "MAIN_REV", "op": "revolve", "plane": "right", "axis": {"from": [0, 0], "to": [-10, 0]}, "angle": 360,
             "profile": {"type": "polygon", "points": [[-z, r] for z, r in body_rz]}},
            {"id": "SIDE_NECK", "op": "extrude", "plane": "right", "start_offset": 56.0, "depth": 74.0,
             "profile": {"type": "circle", "cx": -140.0, "cy": 0.0, "r": 48.0}},
            {"id": "SIDE_FLANGE", "op": "extrude", "plane": "right", "start_offset": 130.0, "depth": 16.0,
             "profile": {"type": "circle", "cx": -140.0, "cy": 0.0, "r": 103.0}},
            {"id": "SIDE_NOZZLE", "op": "extrude", "plane": "right", "start_offset": 146.0, "depth": 15.0,
             "profile": {"type": "circle", "cx": -140.0, "cy": 0.0, "r": 48.0}},
            {"id": "RIB_TOP", "op": "extrude", "plane": "top", "start_offset": -6.0, "depth": 12.0,
             "profile": {"type": "polygon", "points": [[68.0, -242.0], [134.0, -242.0], [134.0, -184.0], [68.0, -184.0]]}},
            {"id": "RIB_BOT", "op": "extrude", "plane": "top", "start_offset": -6.0, "depth": 12.0,
             "profile": {"type": "polygon", "points": [[74.0, -98.0], [134.0, -98.0], [134.0, -38.0], [92.0, -38.0], [56.0, -16.0], [56.0, -91.0]]}},
            {"id": "RIB_LEFT", "op": "extrude", "plane": "top", "start_offset": -6.0, "depth": 12.0,
             "profile": {"type": "polygon", "points": [[-98.0, -16.0], [-52.0, -16.0], [-52.0, -91.0], [-74.0, -91.0], [-78.0, -56.0]]}},
            {"id": "SIDE_BORE", "op": "cut", "plane": "right", "start_offset": 165.0, "depth": 165.0, "reverse": False,
             "profile": {"type": "circle", "cx": -140.0, "cy": 0.0, "r": 37.5}},
            {"id": "BOT_H1", "op": "hole", "plane": "front", "start_offset": 20.0, "diameter": 16.0, "depth": 24.0, "through": False,
             "positions": [[76.0, 0.0]]},
            {"id": "BOT_PAT", "op": "pattern", "type": "circular", "source": ["BOT_H1"], "count": 6, "angle": 360, "center": [0.0, 0.0]},
            {"id": "TOP_H1", "op": "hole", "on": "MAIN_REV.top", "diameter": 15.0, "depth": 17.0, "through": False,
             "positions": [[76.0, 0.0]]},
            {"id": "TOP_PAT", "op": "pattern", "type": "circular", "source": ["TOP_H1"], "count": 6, "angle": 360, "center": [0.0, 0.0]},
            {"id": "SIDE_H1", "op": "hole", "plane": "right", "start_offset": 150.0, "diameter": 16.0, "depth": 26.0, "through": False,
             "positions": [[-140.0 + 76.0, 0.0]]},
            {"id": "SIDE_PAT", "op": "pattern", "type": "circular", "source": ["SIDE_H1"], "count": 6, "angle": 360, "center": [-140.0, 0.0]},
        ],
    }

    # 2. Cover: revolved conical cover + `on: COV_REV.top`
    cov_rz = [
        (0.0, 11.75), (0.0, 22.0), (110.0, 44.0), (110.0, 54.0), (120.0, 54.0),
        (120.0, 103.0), (136.0, 103.0), (136.0, 51.0), (141.0, 51.0),
        (141.0, 22.0), (93.0, 22.0), (85.8, 11.1), (65.5, 11.1),
        (58.0, 16.0), (38.0, 16.0), (38.0, 11.75),
    ]
    cover_instr = {
        "version": "2.0", "unit": "mm", "name": "FCV_02_Cover",
        "manufacturing": {"material": "HT200"},
        "features": [
            {"id": "COV_REV", "op": "revolve", "plane": "right", "axis": {"from": [0, 0], "to": [-10, 0]}, "angle": 360,
             "profile": {"type": "polygon", "points": [[-z, r] for z, r in cov_rz]}},
            {"id": "COV_H1", "op": "hole", "on": "COV_REV.top", "diameter": 16.2, "depth": 25.0, "through": False,
             "positions": [[76.0, 0.0]]},
            {"id": "COV_PAT", "op": "pattern", "type": "circular", "source": ["COV_H1"], "count": 6, "angle": 360, "center": [0.0, 0.0]},
            {"id": "GLAND_TAPS", "op": "hole", "on": "COV_REV.top", "diameter": 8.5, "depth": 18.0, "through": False,
             "positions": [[-38.0, 0.0], [38.0, 0.0]]},
        ],
    }

    # 3. Packing Gland (diamond tangent flange + sleeve)
    R, r, d = 25.0, 13.0, 38.0
    sa = (R - r) / d
    ca = math.sqrt(1.0 - sa * sa)
    gland_path = {
        "type": "path", "closed": True,
        "start": [round(R * sa, 4), round(R * ca, 4)],
        "segments": [
            {"type": "arc", "center": [0.0, 0.0], "to": [round(-R * sa, 4), round(R * ca, 4)], "clockwise": False},
            {"type": "line", "to": [round(-d - r * sa, 4), round(r * ca, 4)]},
            {"type": "arc", "center": [-d, 0.0], "to": [round(-d - r * sa, 4), round(-r * ca, 4)], "clockwise": False},
            {"type": "line", "to": [round(-R * sa, 4), round(-R * ca, 4)]},
            {"type": "arc", "center": [0.0, 0.0], "to": [round(R * sa, 4), round(-R * ca, 4)], "clockwise": False},
            {"type": "line", "to": [round(d + r * sa, 4), round(-r * ca, 4)]},
            {"type": "arc", "center": [d, 0.0], "to": [round(d + r * sa, 4), round(r * ca, 4)], "clockwise": False},
            {"type": "line", "to": [round(R * sa, 4), round(R * ca, 4)]},
        ],
    }
    gland_instr = {
        "version": "2.0", "unit": "mm", "name": "FCV_03_Gland",
        "manufacturing": {"material": "H62"},
        "features": [
            {"id": "GL_SLV", "op": "revolve", "plane": "right", "axis": {"from": [0, 0], "to": [-10, 0]}, "angle": 360,
             "profile": {"type": "polygon", "points": [[-z, rad] for z, rad in [(0.0, 21.85), (45.0, 21.85), (45.0, 11.15), (6.2, 11.15)]]}},
            {"id": "GL_FLG", "op": "extrude", "plane": "front", "start_offset": 44.0, "depth": 13.0, "profile": gland_path},
            {"id": "GL_BORE", "op": "hole", "on": "GL_FLG.top", "diameter": 22.3, "depth": 60.0, "through": False, "positions": [[0.0, 0.0]]},
            {"id": "GL_HOLES", "op": "hole", "on": "GL_FLG.top", "diameter": 10.4, "depth": 20.0, "through": False, "positions": [[-38.0, 0.0], [38.0, 0.0]]},
        ],
    }

    # 7. Valve Seat & 8. Check Valve (4 cruciform wings via additive circular pattern x4!)
    seat_instr = {
        "version": "2.0", "unit": "mm", "name": "FCV_07_Valve_Seat",
        "manufacturing": {"material": "QSn6.5-0.1"},
        "features": [
            {"id": "SEAT_REV", "op": "revolve", "plane": "right", "axis": {"from": [0, 0], "to": [-10, 0]}, "angle": 360,
             "profile": {"type": "polygon", "points": [[-z, rad] for z, rad in [
                 (0.0, 37.5), (0.0, 43.9), (40.0, 43.9), (40.0, 51.0), (46.0, 51.0), (46.0, 40.5), (43.0, 37.5),
             ]]}},
        ],
    }
    wing_half = [[0.0, 0.0], [37.0, 0.0], [37.0, 39.0], [33.0, 43.5], [0.0, 43.5]]
    valve_instr = {
        "version": "2.0", "unit": "mm", "name": "FCV_08_Valve",
        "manufacturing": {"material": "QSn6.5-0.1"},
        "features": [
            {"id": "DISC", "op": "revolve", "plane": "right", "axis": {"from": [0, 0], "to": [-10, 0]}, "angle": 360,
             "profile": {"type": "polygon", "points": [[-z, rad] for z, rad in [
                 (43.0, 0.0), (43.0, 38.5), (46.0, 41.5), (49.0, 41.5), (49.0, 16.0), (52.0, 16.0), (52.0, 0.0),
             ]]}},
            {"id": "WING1", "op": "extrude", "plane": "top", "start_offset": -3.0, "depth": 6.0,
             "profile": {"type": "polygon", "points": [[x, -z] for x, z in wing_half]}},
            {"id": "WING_PAT", "op": "pattern", "type": "circular", "source": ["WING1"], "count": 4, "angle": 360, "axis": "z", "center": [0.0, 0.0]},
        ],
    }

    # 9. Spindle & 10. Hand Wheel (native analytic circle torus + 1 spoke patterned x6!)
    spindle_rz = [
        (0.0, 0.0), (0.0, 16.0), (10.0, 16.0), (10.0, 11.0), (13.0, 11.0),
        (13.0, 12.5), (63.0, 12.5), (63.0, 11.0), (241.0, 11.0),
        (241.0, 6.0), (265.0, 6.0), (265.0, 5.0), (278.5, 5.0), (279.0, 4.5), (279.0, 0.0),
    ]
    spindle_instr = {
        "version": "2.0", "unit": "mm", "name": "FCV_09_Spindle",
        "manufacturing": {"material": "H62"},
        "features": [
            {"id": "SP_REV", "op": "revolve", "plane": "right", "axis": {"from": [0, 0], "to": [-10, 0]}, "angle": 360,
             "profile": {"type": "polygon", "points": [[-z, rad] for z, rad in spindle_rz]}},
        ],
    }
    handwheel_instr = {
        "version": "2.0", "unit": "mm", "name": "FCV_10_Hand_Wheel",
        "manufacturing": {"material": "HT200"},
        "features": [
            {"id": "HW_RIM", "op": "revolve", "plane": "right", "axis": {"from": [0, 0], "to": [-10, 0]}, "angle": 360,
             "profile": {"type": "circle", "cx": -12.0, "cy": 70.0, "r": 13.0}},
            {"id": "HW_HUB", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 24.0,
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 13.0}},
            {"id": "SPK1", "op": "extrude", "plane": "front", "start_offset": 6.0, "depth": 12.0,
             "profile": {"type": "rect", "x": 10.0, "y": -4.0, "w": 62.0, "h": 8.0}},
            {"id": "SPK_PAT", "op": "pattern", "type": "circular", "source": ["SPK1"], "count": 6, "angle": 360, "center": [0.0, 0.0]},
            {"id": "HW_BORE", "op": "hole", "on": "HW_HUB.top", "diameter": 12.2, "through": True, "positions": [[0.0, 0.0]]},
        ],
    }

    def _stud(name: str, diam: float, length: float) -> dict[str, Any]:
        rad, ch = diam * 0.5, 0.6
        pts = [[-z, rv] for z, rv in [(0.0, 0.0), (0.0, rad - ch), (ch, rad), (length - ch, rad), (length, rad - ch), (length, 0.0)]]
        return {
            "version": "2.0", "unit": "mm", "name": name, "manufacturing": {"material": "45钢"},
            "features": [{"id": "ST", "op": "revolve", "plane": "right", "axis": {"from": [0, 0], "to": [-10, 0]}, "angle": 360,
                          "profile": {"type": "polygon", "points": pts}}],
        }

    # Build reusable fastener STEPs once so 17 fastener instances share cached STEPs cleanly!
    root = Path(project_root or PROJECT_ROOT).resolve()
    out_root = app_paths.get_output_root(root, create=True)
    cache_dir = out_root / "occ_assemblies" / "_fcv_shared_parts"
    stud_m10 = occ_builder.build_part_occ(_stud("FCV_04_Stud_M10x76", 10.0, 76.0), out_dir=cache_dir / "stud_m10", project_root=root)["step"]
    stud_m16 = occ_builder.build_part_occ(_stud("FCV_11_Stud_M16x52", 16.0, 52.0), out_dir=cache_dir / "stud_m16", project_root=root)["step"]
    nut_m10 = occ_builder.build_part_occ(cots_standard_parts.generate_cots_part("hex_nut", "M10")["instruction_v2"], out_dir=cache_dir / "nut_m10", project_root=root)["step"]
    nut_m16 = occ_builder.build_part_occ(cots_standard_parts.generate_cots_part("hex_nut", "M16")["instruction_v2"], out_dir=cache_dir / "nut_m16", project_root=root)["step"]

    parts_list: list[dict[str, Any]] = [
        {"id": "body", "name": "1. 阀体 Body (HT200)", "instruction": body_instr, "pos_mm": [0, 0, 0], "color": "#22d3ee", "explode_mm": [0, 0, -65]},
        {"id": "valve_seat", "name": "7. 阀座 Valve Seat", "instruction": seat_instr,
         "mate_to": {"target": "body", "align": "same_bottom", "offset_mm": 51.0}, "color": "#94a3b8", "explode_mm": [0, 0, 35]},
        {"id": "valve", "name": "8. 阀瓣 Valve (4翼)", "instruction": valve_instr,
         "mate_to": {"target": "valve_seat", "align": "same_bottom", "offset_mm": 2.5}, "color": "#e879f9", "explode_mm": [0, 0, 105]},
        {"id": "cover", "name": "2. 阀盖 Cover (HT200)", "instruction": cover_instr,
         "mate_to": {"target": "body", "align": "on_top", "offset_mm": -120.0}, "color": "#ef4444", "explode_mm": [0, 0, 185]},
        {"id": "gland", "name": "3. 填料压盖 Gland (H62)", "instruction": gland_instr,
         "mate_to": {"target": "cover", "align": "same_top", "offset_mm": 32.0}, "color": "#22c55e", "explode_mm": [0, 0, 270]},
        {"id": "spindle", "name": "9. 阀杆 Spindle (H62)", "role": "threaded", "instruction": spindle_instr,
         "mate_to": {"target": "valve", "align": "on_top", "offset_mm": 0.5}, "color": "#eab308", "explode_mm": [0, 0, 330]},
        {"id": "hand_wheel", "name": "10. 手轮 Hand Wheel (6辐)", "instruction": handwheel_instr,
         "mate_to": {"target": "spindle", "align": "same_top", "offset_mm": -13.0}, "color": "#818cf8", "explode_mm": [0, 0, 415]},
        {"id": "nut_m10_top", "name": "5. 螺母 M10 (手轮)", "role": "fastener", "step_path": nut_m10, "material": "45钢",
         "mate_to": {"target": "hand_wheel", "align": "on_top", "offset_mm": -0.8}, "color": "#334155", "explode_mm": [0, 0, 465]},
    ]
    # Design intent for nominal simplified threads. Geometry is still checked for each pair.
    mates = [{"part_a": "spindle", "part_b": part} for part in ("cover", "nut_m10_top")]
    for idx, sx in enumerate((-38.0, 38.0), 1):
        mates.extend({"part_a": f"stud_m10_{idx}", "part_b": part} for part in ("cover", f"nut_m10_gland_{idx}"))
        parts_list.append({
            "id": f"stud_m10_{idx}", "name": f"4. 双头螺柱 M10×76 #{idx}", "role": "fastener",
            "step_path": stud_m10, "material": "45钢", "pos_mm": [sx, 0, 257.0],
            "color": "#475569", "explode_mm": [sx * 0.25, 0, 225],
        })
        parts_list.append({
            "id": f"nut_m10_gland_{idx}", "name": f"5. 压盖螺母 M10 #{idx}", "role": "fastener",
            "step_path": nut_m10, "material": "45钢", "pos_mm": [sx, 0, 304.2],
            "color": "#334155", "explode_mm": [sx * 0.25, 0, 315],
        })
    for idx, (fx, fy) in enumerate(_pcd(152.0, 6), 1):
        mates.extend({"part_a": f"stud_m16_{idx}", "part_b": part} for part in ("body", f"nut_m16_{idx}"))
        parts_list.append({
            "id": f"stud_m16_{idx}", "name": f"11. 阀盖螺柱 M16×52 #{idx}", "role": "fastener",
            "step_path": stud_m16, "material": "45钢", "pos_mm": [fx, fy, 236.0],
            "color": "#64748b", "explode_mm": [fx * 0.15, fy * 0.15, 130],
        })
        parts_list.append({
            "id": f"nut_m16_{idx}", "name": f"6. 阀盖螺母 M16 #{idx}", "role": "fastener",
            "step_path": nut_m16, "material": "45钢", "pos_mm": [fx, fy, 267.2],
            "color": "#334155", "explode_mm": [fx * 0.15, fy * 0.15, 225],
        })

    motion_joints = [
        {
            "id": "spindle_stroke",
            "label": "阀杆/阀瓣开度行程 (0–12 mm)",
            "type": "prismatic",
            "parts": ["spindle", "hand_wheel", "nut_m10_top", "valve"],
            "axis": [0, 0, 1],
            "pivot_mm": [0, 0, 0],
            "min_val": 0.0,
            "max_val": 12.0,
            "steps": 5,
        }
    ]
    return build_occ_assembly(
        "Demo_Feed_Check_Valve_24pcs",
        parts_list,
        check_interference=check_interference,
        auto_classify_threads=auto_classify_threads,
        threaded_mates=mates if auto_classify_threads else None,
        motion_joints=motion_joints if check_interference else None,
        project_root=root,
    )


def build_demo_assembly(
    preset: str = "shaft_bearing_flange",
    *,
    project_root: Path | None = None,
    check_interference: bool = True,
    auto_classify_threads: bool = True,
) -> dict[str, Any]:
    """Build a zero-SolidWorks demo assembly (`shaft_bearing_flange` or `feed_check_valve`)."""
    if preset == "feed_check_valve":
        return _build_feed_check_valve_demo(project_root=project_root, check_interference=check_interference,
                                           auto_classify_threads=auto_classify_threads)
    if preset != "shaft_bearing_flange":
        raise ValueError(f"未知的演示装配预设：{preset!r}（可选：shaft_bearing_flange / feed_check_valve）")

    shaft_instr = {
        "version": "2.0", "unit": "mm", "name": "DemoAsm_Shaft_45",
        "manufacturing": {"material": "45钢"},
        "features": [
            {"id": "J1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 45,
             "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 20.0}},
            {"id": "S1", "op": "extrude", "plane": "front", "start_offset": 45, "depth": 45,
             "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 26.0}},
            {"id": "UC1", "op": "shaft_undercut", "shaft_axis": "z", "shaft_diameter": 40.0,
             "shoulder_diameter": 52.0, "z_shoulder": 45.0, "journal_side": "negative", "form": "F"},
        ],
    }
    bearing_instr = {
        "version": "2.0", "unit": "mm", "name": "DemoAsm_Bearing_6208",
        "manufacturing": {"material": "45钢"},
        "features": [
            {"id": "B1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 18,
             "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 40.0}},
            {"id": "H1", "op": "hole", "on": "B1.top", "positions": [[0, 0]], "diameter": 40.2, "through": True},
        ],
    }
    housing_instr = {
        "version": "2.0", "unit": "mm", "name": "DemoAsm_FlangeHousing_6061",
        "manufacturing": {"material": "6061"},
        "features": [
            {"id": "FL1", "op": "extrude", "plane": "front", "start_offset": 0, "depth": 14,
             "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 62.0}},
            {"id": "HUB", "op": "extrude", "plane": "front", "start_offset": 14, "depth": 14,
             "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 49.0}},
            {"id": "BORE", "op": "hole", "on": "HUB.top", "positions": [[0, 0]], "diameter": 80.2, "through": True},
            {"id": "MH", "op": "hole", "on": "FL1.top", "positions": [[51, 0]], "diameter": 9.0, "through": True},
            {"id": "MP", "op": "pattern", "type": "circular", "source": ["MH"], "count": 4, "angle": 360, "center": [0, 0]},
        ],
    }
    return build_occ_assembly(
        "Demo_Coaxial_Shaft_Bearing_Housing",
        [
            {"id": "shaft", "name": "45# 阶梯轴 (Ø40/Ø52)", "instruction": shaft_instr, "pos_mm": [0, 0, 0], "color": "#94a3b8", "explode_dir": [0, 0, -1]},
            {"id": "bearing", "name": "6208 滚动轴承 (Ø40×Ø80×18)", "instruction": bearing_instr, "pos_mm": [0, 0, 22], "color": "#38bdf8", "explode_dir": [0, 0, 0.15]},
            {"id": "housing", "name": "6061 轴承法兰座", "instruction": housing_instr, "pos_mm": [0, 0, 16], "color": "#10b981", "explode_dir": [0, 0, 1]},
        ],
        check_interference=check_interference,
        auto_classify_threads=auto_classify_threads,
        project_root=project_root,
    )


def get_occ_assembly_file(asm_id: str, kind: str, *, project_root: Path | None = None) -> Path:
    """Safely locate an exported assembly artifact (`step` or `mesh`) by strict assembly_id."""
    aid = str(asm_id or "").strip()
    if not _ASM_ID_RE.match(aid):
        raise ValueError(f"非法装配编号：{asm_id!r}")
    pat = {"step": "*.step", "mesh": "*.assembly.mesh.json"}.get(str(kind or "").lower())
    if not pat:
        raise ValueError(f"不支持的装配文件类型：{kind!r}（可选：step / mesh）")
    root = Path(project_root or PROJECT_ROOT).resolve()
    base = (app_paths.get_output_root(root) / "occ_assemblies").resolve()
    adir = (base / aid).resolve()
    if not adir.is_dir() or not adir.is_relative_to(base):
        raise FileNotFoundError(f"未找到开源装配记录：{aid}")
    matches = sorted(adir.glob(pat))
    if not matches:
        raise FileNotFoundError(f"开源装配记录 {aid} 缺少 {kind} 文件")
    return matches[0]
