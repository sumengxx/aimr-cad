# -*- coding: utf-8 -*-
"""JSON 建模指令 Schema v1 校验器。

设计原则（源自项目方案）：
- LLM 只输出 JSON 指令，不输出代码；
- 本校验器是第一道闸门：结构错误直接拒收，国标数值查表校验；
- 校验通过返回规范化指令（数值转 float、孔径已按 GB/T 5277 解析）。

指令结构 v1：
{
  "version": "1.0",
  "unit": "mm",
  "name": "零件名",
  "base_feature": {
    "plane": "front" | "top" | "right",
    "profile": {"type":"rect","x":0,"y":0,"w":120,"h":60}
              | {"type":"polygon","points":[[x,y],...]}   # 自动闭合
    "holes": [{"spec":"M6","pos":[x,y],"fit":"medium"}, ...],  # 可选
    "feature": "boss_extrude",
    "depth": 8
  },
  "cuts": [ {"profile": {...}, "through_all": true, "depth": 4} ],  # 可选
  "fillets": [ {"edges":"vertical_corners","radius":5} ],           # 可选
  "tolerances": [ {"nominal_mm":10,"band":"H7","kind":"hole",
                   "limits":{"lower":0,"upper":0.015}} ],           # 可选，阶段4
  "dimensions": [ {"id":"D1","from":"A","to":"B","value":120,
                   "kind":"size"} ]                                 # 可选，阶段4
}

`strict=False` 仅供国标校验引擎使用：跳过 GB 数值类拒绝（单位、孔表、圆角系列、
fit 白名单、孔越界），让引擎把问题汇总成带条款号的报告；结构错误仍然抛
SchemaError。默认 `strict=True`，现有入口行为不变。
"""

import math
from pathlib import Path
from . import parametric_equations as param_eq
from . import profile_geometry as paths
from .drawing_requirements import normalize_id as normalize_requirements_id

try:                                    # sys.path 指向 src/
    from validation.gb_data import (check_chamfer_size, check_fillet_radius,
                                    check_hole_spec, tap_drill_diameter)
    from core.references import profile_points_mm
except ImportError:                     # 从项目根 import src.core...
    from src.validation.gb_data import (check_chamfer_size, check_fillet_radius,
                                        check_hole_spec, tap_drill_diameter)
    from src.core.references import profile_points_mm

SCHEMA_VERSION = "1.0"
VALID_PLANES = {"front", "top", "right"}
VALID_FIT = {"fine", "medium", "coarse"}
VALID_HOLE_TYPES = {"simple", "counterbore", "countersink", "threaded"}
VALID_PATTERN_TYPES = {"linear", "circular"}
VALID_FACE_KINDS = {"top", "bottom", "left", "right", "front", "back"}


class SchemaError(ValueError):
    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


def _err(errors, msg):
    errors.append(msg)


def _num(errors, v, field, min_val=None):
    try:
        f = float(v)
    except Exception:
        _err(errors, f"{field} 必须是数值，收到 {v!r}")
        return None
    if not math.isfinite(f):
        _err(errors, f"{field} 必须是有限数，收到 {v!r}")
        return None
    if min_val is not None and f <= min_val:
        _err(errors, f"{field} 必须大于 {min_val}，收到 {f}")
        return None
    return f


def _validate_profile(errors, p, field):
    if not isinstance(p, dict):
        _err(errors, f"{field} 必须是对象")
        return None
    t = p.get("type")
    if t == "rect":
        x = _num(errors, p.get("x", 0), f"{field}.x")
        y = _num(errors, p.get("y", 0), f"{field}.y")
        w = _num(errors, p.get("w"), f"{field}.w", min_val=0)
        h = _num(errors, p.get("h"), f"{field}.h", min_val=0)
        if None in (x, y, w, h):
            return None
        return {"type": "rect", "x": x, "y": y, "w": w, "h": h}
    if t == "circle":
        cx = _num(errors, p.get("cx"), f"{field}.cx")
        cy = _num(errors, p.get("cy"), f"{field}.cy")
        r = _num(errors, p.get("r"), f"{field}.r", min_val=0)
        if None in (cx, cy, r):
            return None
        return {"type": "circle", "cx": cx, "cy": cy, "r": r}
    if t == "polygon":
        pts = p.get("points")
        if not isinstance(pts, list) or len(pts) < 3:
            _err(errors, f"{field}.points 至少需要 3 个点")
            return None
        norm = []
        for i, pt in enumerate(pts):
            if not isinstance(pt, (list, tuple)) or len(pt) < 2:
                _err(errors, f"{field}.points[{i}] 必须是 [x, y]")
                return None
            px = _num(errors, pt[0], f"{field}.points[{i}].x")
            py = _num(errors, pt[1], f"{field}.points[{i}].y")
            if px is None or py is None:
                return None
            norm.append([px, py])
        return {"type": "polygon", "points": norm}
    if t == "path":
        try:
            return paths.normalize_path(p)
        except (ValueError, TypeError, OverflowError) as exc:
            _err(errors, f"{field}: {exc}")
            return None
    if t == "rounded_polygon":
        try:
            return paths.rounded_polygon_to_path(p)
        except (ValueError, TypeError, OverflowError) as exc:
            _err(errors, f"{field}: {exc}")
            return None
    if t == "tangent_hull":
        try:
            return paths.tangent_hull_to_path(p)
        except (ValueError, TypeError, OverflowError) as exc:
            _err(errors, f"{field}: {exc}")
            return None
    _err(errors, f"{field}.type 僅支援 rect / circle / polygon / path / rounded_polygon / tangent_hull，收到 {t!r}")
    return None


def _profile_bounds(profile):
    """返回 (xmin, ymin, xmax, ymax) mm。"""
    if profile["type"] == "rect":
        x, y, w, h = profile["x"], profile["y"], profile["w"], profile["h"]
        return x, y, x + w, y + h
    if profile["type"] == "circle":
        cx, cy, r = profile["cx"], profile["cy"], profile["r"]
        return cx - r, cy - r, cx + r, cy + r
    if profile["type"] == "path":
        return paths.path_bounds(profile)
    xs = [p[0] for p in profile["points"]]
    ys = [p[1] for p in profile["points"]]
    return min(xs), min(ys), max(xs), max(ys)


def _point_in_profile(profile, px, py, margin_mm=0.0):
    """包围盒判断（保留旧行为；真正的多边形判断在 validation.geometry）。"""
    if profile["type"] == "path":
        return (paths.contains_point(profile, px, py) and
                paths.distance_to_path(profile, px, py) >= margin_mm - 1e-9)
    xmin, ymin, xmax, ymax = _profile_bounds(profile)
    return (xmin + margin_mm) <= px <= (xmax - margin_mm) and \
           (ymin + margin_mm) <= py <= (ymax - margin_mm)


def _norm_tolerances(errors, items):
    if not isinstance(items, list):
        _err(errors, "tolerances 必须是数组")
        return []
    out = []
    for i, t in enumerate(items):
        if not isinstance(t, dict):
            _err(errors, f"tolerances[{i}] 必须是对象")
            continue
        nominal = _num(errors, t.get("nominal_mm"), f"tolerances[{i}].nominal_mm",
                       min_val=0)
        band = str(t.get("band", "")).strip()
        if not band:
            _err(errors, f"tolerances[{i}].band 不能为空")
            continue
        kind = str(t.get("kind", "")).lower()
        if kind not in ("hole", "shaft"):
            if band == band.upper():
                kind = "hole"
            elif band == band.lower():
                kind = "shaft"
            else:
                _err(errors, f"tolerances[{i}].kind 仅支持 hole/shaft，收到 {kind!r}")
                continue
        limits = t.get("limits")
        nlim = None
        if limits is not None:
            if not isinstance(limits, dict):
                _err(errors, f"tolerances[{i}].limits 必须是对象")
            else:
                lo = _num(errors, limits.get("lower"), f"tolerances[{i}].limits.lower")
                hi = _num(errors, limits.get("upper"), f"tolerances[{i}].limits.upper")
                if lo is not None and hi is not None:
                    nlim = {"lower": lo, "upper": hi}
        if nominal is None:
            continue
        out.append({"nominal_mm": nominal, "band": band, "kind": kind,
                    "limits": nlim, "path": str(t.get("path", ""))})
    return out


def _norm_dimensions(errors, items):
    if not isinstance(items, list):
        _err(errors, "dimensions 必须是数组")
        return []
    out = []
    for i, d in enumerate(items):
        if not isinstance(d, dict):
            _err(errors, f"dimensions[{i}] 必须是对象")
            continue
        did = str(d.get("id", "")).strip()
        frm = str(d.get("from", "")).strip()
        to = str(d.get("to", "")).strip()
        value = _num(errors, d.get("value"), f"dimensions[{i}].value", min_val=0)
        kind = str(d.get("kind", "size")).lower()
        if not did:
            _err(errors, f"dimensions[{i}].id 不能为空")
        if not frm or not to:
            _err(errors, f"dimensions[{i}] 的 from/to 不能为空")
        if kind not in ("size", "reference"):
            _err(errors, f"dimensions[{i}].kind 仅支持 size/reference，收到 {kind!r}")
        if did and frm and to and value is not None and kind in ("size", "reference"):
            out.append({"id": did, "from": frm, "to": to,
                        "value": value, "kind": kind})
    return out


_SCALE_RE = __import__("re").compile(r"^\d+(?:\.\d+)?:\d+(?:\.\d+)?$")
_DATE_RE = __import__("re").compile(r"^\d{4}-\d{2}-\d{2}$")


def _norm_drawing(errors, raw):
    """可选 drawing 元数据；缺省也返回完整默认值。"""
    out = {
        "paper": "A4", "scale": None, "drawing_no": None,
        "material": "", "designer": "AI", "checker": "", "approver": "",
        "standardizer": "", "process": "", "company": "", "date": None,
        "sheet_total": 1, "sheet_index": 1, "version": "A", "supervisor": "",
        "mode": "auto",
    }
    if raw is None:
        return out
    if not isinstance(raw, dict):
        _err(errors, "drawing 必须是对象")
        return out
    paper = str(raw.get("paper", "A4")).upper()
    if paper not in ("A4", "A3"):
        _err(errors, f"drawing.paper 仅支持 A4/A3，收到 {raw.get('paper')!r}")
    else:
        out["paper"] = paper
    mode = str(raw.get("mode", "auto")).lower()
    if mode not in ("auto", "native", "notes", "step"):
        _err(errors, f"drawing.mode 仅支持 auto/native/notes/step，收到 {raw.get('mode')!r}")
    else:
        out["mode"] = mode
    scale = raw.get("scale")
    if scale not in (None, "", "auto"):
        s = str(scale)
        if not _SCALE_RE.match(s):
            _err(errors, f"drawing.scale 必须形如 1:1，收到 {scale!r}")
        else:
            out["scale"] = s
    date = raw.get("date")
    if date not in (None, ""):
        if not _DATE_RE.match(str(date)):
            _err(errors, f"drawing.date 必须为 YYYY-MM-DD，收到 {date!r}")
        else:
            out["date"] = str(date)
    for key in ("drawing_no", "material", "designer", "checker", "approver",
                "standardizer", "process", "company", "version", "supervisor"):
        if key in raw and raw[key] is not None:
            out[key] = str(raw[key])
    for key in ("sheet_total", "sheet_index"):
        if raw.get(key) is not None:
            v = _num(errors, raw.get(key), f"drawing.{key}", min_val=0)
            if v is not None:
                out[key] = max(1, int(v))
    return out


def _review_reasons(errors, instr):
    values = instr.get("review_reasons", [])
    if not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() for v in values):
        _err(errors, "review_reasons 必須是非空文字組成的陣列")
        return []
    return list(dict.fromkeys(v.strip() for v in values))


def _requirements_id(errors, instr):
    try:
        return normalize_requirements_id(instr.get("requirements_id"))
    except ValueError as exc:
        _err(errors, str(exc))
        return None


def _validate_v1(instr, *, strict=True):
    """Schema v1/v1.1：单基础特征 + cuts/fillets/features(boss)。"""
    errors = []
    if not isinstance(instr, dict):
        raise SchemaError(["指令必须是 JSON 对象"])
    out = {}

    if str(instr.get("version", "")) != SCHEMA_VERSION:
        _err(errors, f"version 必须为 {SCHEMA_VERSION!r}，收到 {instr.get('version')!r}")
    raw_unit = str(instr.get("unit", "")).lower()
    if raw_unit != "mm" and strict:
        _err(errors, f"unit 必须为 'mm'，收到 {instr.get('unit')!r}")
    name = str(instr.get("name") or "").strip() or "AI模型"
    out["version"] = SCHEMA_VERSION
    out["unit"] = "mm"
    out["name"] = name
    out["review_reasons"] = _review_reasons(errors, instr)
    out["requirements_id"] = _requirements_id(errors, instr)

    base = instr.get("base_feature")
    if not isinstance(base, dict):
        _err(errors, "缺少 base_feature 对象")
        raise SchemaError(errors)

    plane = str(base.get("plane", "front")).lower()
    if plane not in VALID_PLANES:
        _err(errors, f"base_feature.plane 仅支持 {sorted(VALID_PLANES)}，收到 {plane!r}")
    nb = {"plane": plane}

    profile = _validate_profile(errors, base.get("profile"), "base_feature.profile")
    if profile is not None:
        nb["profile"] = profile
    feat = str(base.get("feature", "boss_extrude")).lower()
    if feat != "boss_extrude":
        _err(errors, f"base_feature.feature 仅支持 boss_extrude（v1），收到 {feat!r}")
    depth = _num(errors, base.get("depth"), "base_feature.depth", min_val=0)
    if depth is not None:
        nb["depth"] = depth

    holes = base.get("holes") or []
    if not isinstance(holes, list):
        _err(errors, "base_feature.holes 必须是数组")
        holes = []
    nh = []
    profile_ok = profile is not None
    for i, h in enumerate(holes):
        if not isinstance(h, dict):
            _err(errors, f"holes[{i}] 必须是对象")
            continue
        if h.get("diameter_mm") is not None and not h.get("spec"):
            # v1.1 显式直径光孔（非螺纹连接孔）：规范化为 kind=plain，引擎走 PLAIN-01/02
            dia = _num(errors, h.get("diameter_mm"), f"holes[{i}].diameter_mm", min_val=0)
            if dia is None:
                continue
            pos_d = h.get("pos")
            if not isinstance(pos_d, (list, tuple)) or len(pos_d) < 2:
                _err(errors, f"holes[{i}].pos 必须是 [x, y]")
                continue
            pxd = _num(errors, pos_d[0], f"holes[{i}].pos[0]")
            pyd = _num(errors, pos_d[1], f"holes[{i}].pos[1]")
            if pxd is None or pyd is None:
                continue
            hole = {"kind": "plain", "diameter_mm": dia, "pos": [pxd, pyd]}
            if profile_ok and profile["type"] == "path":
                if not _point_in_profile(profile, pxd, pyd):
                    if strict:
                        _err(errors, f"holes[{i}] 中心 ({pxd:g},{pyd:g}) 在轮廓之外")
                        continue
                else:
                    clearance = paths.distance_to_path(profile, pxd, pyd) - dia / 2
                    if clearance < 1:
                        hole["warn"] = f"孔邊到曲線邊界淨距 {clearance:.2f}mm < 1mm，請核對壁厚"
            nh.append(hole)
            continue
        spec = str(h.get("spec", "")).upper().strip()
        plain_dia = h.get("diameter_mm")
        if not spec and plain_dia is not None:
            # v1.1 显式直径孔（非螺纹功能孔，如泵体 Ø32/Ø13）：不做 GB/T 5277 判定，
            # 只做几何校验（在轮廓内、壁厚预警）
            d = _num(errors, plain_dia, f"holes[{i}].diameter_mm", min_val=0)
            pos = h.get("pos")
            if not isinstance(pos, (list, tuple)) or len(pos) < 2:
                _err(errors, f"holes[{i}].pos 必须是 [x, y]")
                continue
            px = _num(errors, pos[0], f"holes[{i}].pos[0]")
            py = _num(errors, pos[1], f"holes[{i}].pos[1]")
            if d is None or px is None or py is None:
                continue
            warn = ""
            if profile_ok:
                if not _point_in_profile(profile, px, py):
                    if strict:
                        _err(errors, f"holes[{i}] 中心 ({px:g},{py:g}) 在轮廓之外")
                        continue
                else:
                    xmin, ymin, xmax, ymax = _profile_bounds(profile)
                    r = d / 2.0
                    clearance = min(px - xmin, xmax - px, py - ymin, ymax - py) - r
                    if clearance < 1.0:
                        warn = f"孔边到轮廓边净距 {clearance:.2f}mm < 1mm，请注意壁厚"
            nh.append({"kind": "plain", "pos": [px, py], "diameter_mm": d, "warn": warn})
            continue
        pos = h.get("pos")
        fit = str(h.get("fit", "medium")).lower()
        if fit not in VALID_FIT and strict:
            _err(errors, f"holes[{i}].fit 仅支持 fine/medium/coarse，收到 {fit!r}")
        ok, msg, dia = check_hole_spec(spec, fit)
        if not ok and strict:
            _err(errors, f"holes[{i}]: {msg}")
            continue
        declared = h.get("declared_diameter_mm")
        if declared is not None:
            declared = _num(errors, declared, f"holes[{i}].declared_diameter_mm",
                            min_val=0)
        if not isinstance(pos, (list, tuple)) or len(pos) < 2:
            _err(errors, f"holes[{i}].pos 必须是 [x, y]")
            continue
        px = _num(errors, pos[0], f"holes[{i}].pos[0]")
        py = _num(errors, pos[1], f"holes[{i}].pos[1]")
        if px is None or py is None:
            continue
        warn = ""
        if profile_ok:
            if not _point_in_profile(profile, px, py):
                if strict:
                    _err(errors, f"holes[{i}] 中心 ({px:g},{py:g}) 在轮廓之外")
                    continue
            elif dia is not None:
                xmin, ymin, xmax, ymax = _profile_bounds(profile)
                r = dia / 2.0
                clearance = min(px - xmin, xmax - px, py - ymin, ymax - py) - r
                if clearance < 1.0:
                    warn = f"孔边到轮廓边净距 {clearance:.2f}mm < 1mm，请注意壁厚"
        nh.append({"spec": spec, "fit": fit, "pos": [px, py],
                   "diameter_mm": dia, "declared_diameter_mm": declared, "warn": warn})
    nb["holes"] = nh
    out["base_feature"] = nb

    cuts = instr.get("cuts") or []
    if not isinstance(cuts, list):
        _err(errors, "cuts 必须是数组")
        cuts = []
    nc = []
    for i, c in enumerate(cuts):
        if not isinstance(c, dict):
            _err(errors, f"cuts[{i}] 必须是对象")
            continue
        cp = _validate_profile(errors, c.get("profile"), f"cuts[{i}].profile")
        if cp is None:
            continue
        through = bool(c.get("through_all", False))
        d = c.get("depth")
        if not through:
            d = _num(errors, d, f"cuts[{i}].depth", min_val=0)
            if d is None:
                continue
        nc.append({"profile": cp, "through_all": through,
                   "depth": d if not through else None})
    out["cuts"] = nc

    feats = instr.get("features") or []
    if not isinstance(feats, list):
        _err(errors, "features 必须是数组")
        feats = []
    nf = []
    for i, ft in enumerate(feats):
        if not isinstance(ft, dict):
            _err(errors, f"features[{i}] 必须是对象")
            continue
        if str(ft.get("type", "boss")).lower() != "boss":
            _err(errors, f"features[{i}].type v1.1 仅支持 boss")
            continue
        fp = _validate_profile(errors, ft.get("profile"), f"features[{i}].profile")
        if fp is None:
            continue
        fd = _num(errors, ft.get("depth"), f"features[{i}].depth", min_val=0)
        if fd is None:
            continue
        on = str(ft.get("on", "top")).lower()
        if on != "top":
            _err(errors, f"features[{i}].on v1.1 仅支持 top")
            continue
        nf.append({"type": "boss", "profile": fp, "depth": fd, "on": "top"})
    out["features"] = nf

    fillets = instr.get("fillets") or []
    if not isinstance(fillets, list):
        _err(errors, "fillets 必须是数组")
        fillets = []
    nf = []
    for i, f in enumerate(fillets):
        if not isinstance(f, dict):
            _err(errors, f"fillets[{i}] 必须是对象")
            continue
        r = _num(errors, f.get("radius"), f"fillets[{i}].radius", min_val=0)
        if r is None:
            continue
        ok, msg = check_fillet_radius(r)
        if not ok and strict:
            _err(errors, f"fillets[{i}]: {msg}")
            continue
        edges = str(f.get("edges", "vertical_corners")).lower()
        if edges != "vertical_corners":
            _err(errors, f"fillets[{i}].edges v1 仅支持 vertical_corners")
            continue
        nf.append({"edges": edges, "radius": r})
    out["fillets"] = nf

    out["tolerances"] = _norm_tolerances(errors, instr.get("tolerances") or [])
    out["dimensions"] = _norm_dimensions(errors, instr.get("dimensions") or [])
    out["drawing"] = _norm_drawing(errors, instr.get("drawing"))

    if errors:
        raise SchemaError(errors)
    return out


V2_OPS = {"extrude", "cut", "hole", "fillet", "chamfer", "pattern",
          "revolve", "sphere", "cut_sweep", "cut_revolve", "cosmetic_thread",
          "shell", "mirror", "sweep", "loft", "rib", "helix", "angled",
          "sheet_metal_base", "shaft_undercut", "subtract_body", "intersect_body", "import_step",
          "engrave_text"}


def _parse_ref(errors, raw, field):
    """解析面引用 `F2.top` / `F2.side.right` / `F2.left`。

    返回 {"target": "F2", "kind": "top"|"bottom"|"left"|"right"|"front"|"back"}。
    已规范化的 `{"target","kind"}` 也接受（保证“规范化 → 再校验”幂等，
    编辑链路会从 history/latest.json 读回规范化指令）。
    """
    if isinstance(raw, dict) and "target" in raw and "kind" in raw:
        target = str(raw.get("target") or "").strip()
        kind = str(raw.get("kind") or "").strip().lower()
        if not target:
            _err(errors, f"{field} 缺少特征 id")
            return None
        if kind not in VALID_FACE_KINDS:
            _err(errors, f"{field} 的面仅支持 {sorted(VALID_FACE_KINDS)}，收到 {raw!r}")
            return None
        ref = {"target": target, "kind": kind}
        # 语义角色只做记录，不参与拓扑解析（IR 用它表达设计意图）
        sr = raw.get("semantic_role")
        if sr:
            ref["semantic_role"] = str(sr)[:120]
        return ref
    s = str(raw or "").strip()
    if "." not in s:
        _err(errors, f"{field} 必须是 '特征id.面' 形式（如 F2.top），收到 {raw!r}")
        return None
    fid, face = s.split(".", 1)
    fid = fid.strip()
    face = face.strip().lower()
    if not fid:
        _err(errors, f"{field} 缺少特征 id")
        return None
    if face.startswith("side."):
        face = face[5:]
    if face not in VALID_FACE_KINDS:
        _err(errors, f"{field} 的面仅支持 {sorted(VALID_FACE_KINDS)}，收到 {raw!r}")
        return None
    return {"target": fid, "kind": face}


def _norm_v2_feature(errors, i, f, strict):
    if not isinstance(f, dict):
        _err(errors, f"features[{i}] 必须是对象")
        return None
    op = str(f.get("op", "")).lower()
    if op not in V2_OPS:
        _err(errors, f"features[{i}].op 仅支持 {sorted(V2_OPS)}，收到 {op!r}")
        return None
    fid = str(f.get("id") or f"F{i + 1}").strip()
    if not fid:
        _err(errors, f"features[{i}].id 不能为空")
        return None

    out = {"id": fid, "op": op}
    if f.get("after") is not None:
        after = f["after"]
        if (not isinstance(after, list) or not after
                or any(not isinstance(v, str) or not v.strip() for v in after)):
            _err(errors, f"features[{i}].after 必须是非空特征id数组")
            return None
        out["after"] = list(dict.fromkeys(v.strip() for v in after))
    # 可选的设计意图标注（IR 会读取；不认识/非法类型直接拒绝，避免脏字段扩散）
    intent = f.get("intent")
    if intent is not None:
        if not isinstance(intent, dict):
            _err(errors, f"features[{i}].intent 必须是对象")
            return None
        clean = {}
        for key, limit in (("role", 80), ("semantic_role", 120), ("notes", 500)):
            if intent.get(key) is not None:
                clean[key] = str(intent[key])[:limit]
        if "critical" in intent:
            clean["critical"] = bool(intent["critical"])
        if "acceptance" in intent:
            if not isinstance(intent["acceptance"], list):
                _err(errors, f"features[{i}].intent.acceptance 必须是数组")
                return None
            clean["acceptance"] = list(intent["acceptance"])[:32]
        out["intent"] = clean
    role = f.get("role")
    if role is not None and str(role).strip():
        out["role"] = str(role).strip()[:80]
    if f.get("on") is not None:
        ref = _parse_ref(errors, f.get("on"), f"features[{i}].on")
        if ref is None:
            return None
        if float(f.get("start_offset", 0) or 0) != 0.0:
            _err(errors, f"features[{i}] 的 on 与 start_offset 不能同时使用")
            return None
        out["on"] = ref
        out["plane"] = "front"
        out["start_offset"] = 0.0
    else:
        plane = str(f.get("plane", "front")).lower()
        if plane not in VALID_PLANES:
            _err(errors, f"features[{i}].plane 仅支持 {sorted(VALID_PLANES)}，收到 {plane!r}")
            return None
        start = _num(errors, f.get("start_offset", 0), f"features[{i}].start_offset")
        if start is None:
            return None
        if start < 0 and (op not in ("extrude", "hole", "rib", "helix", "angled", "subtract_body", "intersect_body", "sweep", "cut_sweep", "sphere", "engrave_text") or f.get("tilt_angle") and op != "angled") and not (op == "cut" and f.get("from_plane") is True):
            _err(errors, f"features[{i}].start_offset 负值目前仅支持无倾斜的拉伸、孔、扫掠、球、加强筋、螺旋、斜面或 from_plane 切除特征，收到 {start}")
            return None
        out.update(plane=plane, start_offset=start)

    if op == "cosmetic_thread":
        field = f"features[{i}]"
        if f.get("on") or out["start_offset"] or f.get("reverse") or f.get("tilt_angle"):
            _err(errors, f"{field} 装饰螺纹直接使用圆边在模型坐标中的位置和方向")
            return None
        for key in ("center_mm", "axis"):
            raw = f.get(key)
            if not isinstance(raw, (list, tuple)) or len(raw) != 3 or any(isinstance(v, bool) for v in raw):
                _err(errors, f"{field}.{key} 必须有三个有限数")
                return None
            vector = [_num(errors, value, f"{field}.{key}") for value in raw]
            if None in vector:
                return None
            out[key] = vector
        axis_length = math.hypot(*out["axis"])
        if axis_length <= 1e-12:
            _err(errors, f"{field}.axis 不能为空方向")
            return None
        out["axis"] = [value / axis_length for value in out["axis"]]
        for key in ("edge_diameter", "thread_diameter", "depth"):
            raw = f.get(key)
            value = _num(errors, raw if not isinstance(raw, bool) else None, f"{field}.{key}", min_val=0)
            if value is None:
                return None
            out[key] = value
        for key, limit in (("spec", 32), ("thread_callout", 120)):
            raw = f.get(key)
            if not isinstance(raw, str) or not 0 < len(raw.strip()) <= limit:
                _err(errors, f"{field}.{key} 必须填写螺纹规格")
                return None
            out[key] = raw.strip()
        return out

    if op == "cut_sweep":
        from . import sweep_geometry as sweeps
        if f.get('on') or f.get('tilt_angle') or f.get('reverse'):
            _err(errors, f"features[{i}] 扫掠切除暂仅支持正交基准面或其平行偏置面轮廓")
            return None
        prof = _validate_profile(errors, f.get('profile'), f"features[{i}].profile")
        if prof is None:return None
        try:
            sweep_path=sweeps.normalize_path(f.get('path'))
            sweeps.validate_start(out['plane'],sweep_path,start_offset=out['start_offset'])
            if not _point_in_profile(prof,*sweeps.profile_uv(out['plane'],sweep_path['start'])):
                raise ValueError('Sweep start must pierce the closed profile')
        except (ValueError,KeyError,TypeError) as exc:
            _err(errors,f"features[{i}]: {exc}");return None
        checks=f.get('verification_checks')
        if not isinstance(checks,list) or not checks or any(not isinstance(c,str) or not c for c in checks) or len(set(checks))!=len(checks):
            _err(errors,f"features[{i}] 扫掠切除需要明确独立验收项verification_checks");return None
        tri = str(f.get("trihedron") or "").strip()
        if tri not in ("", "CorrectedFrenet", "DiscreteTrihedron", "Frenet", "Fixed", "ConstantNormal"):
            _err(errors, f"features[{i}].trihedron 不支持 {tri!r}")
            return None
        out.update(profile=prof,path=sweep_path,verification_checks=list(checks),trihedron=tri)
        return out

    if op == "sweep":
        from . import sweep_geometry as sweeps
        if f.get("on") or f.get("tilt_angle") or f.get("reverse"):
            _err(errors, f"features[{i}] 实体扫描暂仅支持正交基准面或其平行偏置面轮廓")
            return None
        prof = _validate_profile(errors, f.get("profile"), f"features[{i}].profile")
        if prof is None:
            return None
        try:
            sweep_path = sweeps.normalize_path(f.get("path"))
            sweeps.validate_start(out["plane"], sweep_path, start_offset=out["start_offset"])
            if not _point_in_profile(prof, *sweeps.profile_uv(out["plane"], sweep_path["start"])):
                raise ValueError("Sweep start must pierce the closed profile")
        except (ValueError, KeyError, TypeError) as exc:
            _err(errors, f"features[{i}]: {exc}")
            return None
        wall = f.get("wall_thickness")
        if wall is not None:
            wall = _num(errors, wall, f"features[{i}].wall_thickness", min_val=0)
            if wall is None:
                return None
        tri = str(f.get("trihedron") or "").strip()
        if tri not in ("", "CorrectedFrenet", "DiscreteTrihedron", "Frenet", "Fixed", "ConstantNormal"):
            _err(errors, f"features[{i}].trihedron 不支持 {tri!r}")
            return None
        out.update(profile=prof, path=sweep_path, merge=bool(f.get("merge", True)),
                   wall_thickness=wall, trihedron=tri)
        return out

    if op == "loft":
        if f.get("on") or out["start_offset"] != 0 or f.get("tilt_angle") or f.get("reverse"):
            _err(errors, f"features[{i}] 放样特征需使用 plane（front/top/right）+ offset 或 3D 定向截面（origin + normal），不可与 on/start_offset 混用")
            return None
        raw_secs = f.get("sections")
        if not isinstance(raw_secs, list) or not (2 <= len(raw_secs) <= 64):
            _err(errors, f"features[{i}].sections 需要 2~64 个截面")
            return None
        loft_mode = str(f.get("mode", "add") or "add").strip().lower()
        if loft_mode not in ("add", "cut"):
            _err(errors, f"features[{i}].mode 仅支持 add/cut，收到 {loft_mode!r}")
            return None
        is_oriented = any(isinstance(s, dict) and ("origin" in s or "normal" in s) for s in raw_secs)
        norm_secs = []
        if is_oriented:
            prev_origin = None
            for s_idx, sec in enumerate(raw_secs):
                if not isinstance(sec, dict):
                    _err(errors, f"features[{i}].sections[{s_idx}] 必须是对象")
                    return None
                raw_org = sec.get("origin")
                raw_nrm = sec.get("normal")
                if not isinstance(raw_org, (list, tuple)) or len(raw_org) != 3 or any(isinstance(v, bool) for v in raw_org):
                    _err(errors, f"features[{i}].sections[{s_idx}].origin 必须是 3D 坐标 [x, y, z]")
                    return None
                if not isinstance(raw_nrm, (list, tuple)) or len(raw_nrm) != 3 or any(isinstance(v, bool) for v in raw_nrm):
                    _err(errors, f"features[{i}].sections[{s_idx}].normal 必须是 3D 法向 [nx, ny, nz]")
                    return None
                org = [_num(errors, raw_org[k], f"features[{i}].sections[{s_idx}].origin[{k}]") for k in range(3)]
                nrm = [_num(errors, raw_nrm[k], f"features[{i}].sections[{s_idx}].normal[{k}]") for k in range(3)]
                prof = _validate_profile(errors, sec.get("profile"), f"features[{i}].sections[{s_idx}].profile")
                if None in org or None in nrm or prof is None:
                    return None
                nlen = math.hypot(nrm[0], nrm[1], nrm[2])
                if nlen <= 1e-9:
                    _err(errors, f"features[{i}].sections[{s_idx}].normal 不能为空向量")
                    return None
                nrm_unit = [nrm[0] / nlen, nrm[1] / nlen, nrm[2] / nlen]
                if prev_origin is not None and math.dist(org, prev_origin) <= 1e-4:
                    _err(errors, f"features[{i}].sections[{s_idx}].origin 与上一截面重合")
                    return None
                prev_origin = org
                sec_entry = {"origin": org, "normal": nrm_unit, "profile": prof}
                raw_u = sec.get("u_axis")
                if raw_u is not None:
                    if not isinstance(raw_u, (list, tuple)) or len(raw_u) != 3 or any(isinstance(v, bool) for v in raw_u):
                        _err(errors, f"features[{i}].sections[{s_idx}].u_axis 必须是 3D 向量 [ux, uy, uz]")
                        return None
                    uv = [_num(errors, raw_u[k], f"features[{i}].sections[{s_idx}].u_axis[{k}]") for k in range(3)]
                    if None in uv:
                        return None
                    # Orthogonalize u_axis against normal
                    dot_un = uv[0] * nrm_unit[0] + uv[1] * nrm_unit[1] + uv[2] * nrm_unit[2]
                    uo = [uv[k] - dot_un * nrm_unit[k] for k in range(3)]
                    ul = math.hypot(uo[0], uo[1], uo[2])
                    if ul <= 1e-9:
                        _err(errors, f"features[{i}].sections[{s_idx}].u_axis 不能与 normal 平行")
                        return None
                    sec_entry["u_axis"] = [uo[k] / ul for k in range(3)]
                norm_secs.append(sec_entry)
        else:
            seen_offs = []
            for s_idx, sec in enumerate(raw_secs):
                if not isinstance(sec, dict):
                    _err(errors, f"features[{i}].sections[{s_idx}] 必须是对象")
                    return None
                off = _num(errors, sec.get("offset", 0), f"features[{i}].sections[{s_idx}].offset")
                prof = _validate_profile(errors, sec.get("profile"), f"features[{i}].sections[{s_idx}].profile")
                if off is None or prof is None:
                    return None
                if any(abs(off - prev) <= 1e-4 for prev in seen_offs):
                    _err(errors, f"features[{i}].sections[{s_idx}].offset={off:g} 与其他截面重合")
                    return None
                seen_offs.append(off)
                norm_secs.append({"offset": off, "profile": prof})
            # Check strict monotonicity (ascending or descending) so parallel loft never folds back
            diffs = [seen_offs[k + 1] - seen_offs[k] for k in range(len(seen_offs) - 1)]
            if not (all(d > 0 for d in diffs) or all(d < 0 for d in diffs)):
                _err(errors, f"features[{i}].sections 的 offset 必须单调递增或单调递减，收到 {seen_offs}")
                return None
        wall = f.get("wall_thickness")
        if wall is not None:
            wall = _num(errors, wall, f"features[{i}].wall_thickness", min_val=0)
            if wall is None:
                return None
        out.update(sections=norm_secs, merge=bool(f.get("merge", True)),
                   closed=bool(f.get("closed", False)), wall_thickness=wall,
                   mode=loft_mode)
        if is_oriented:
            out["oriented"] = True
        if "ruled" in f:
            out["ruled"] = bool(f.get("ruled"))
        return out

    if op == "import_step":
        raw_sp = str(f.get("step_path") or "").strip()
        if not raw_sp:
            _err(errors, f"features[{i}] import_step 必须提供非空 step_path（.step/.stp）")
            return None
        if ".." in Path(raw_sp).parts:
            _err(errors, f"features[{i}].step_path 禁止路径穿越 '..'：{raw_sp!r}")
            return None
        if Path(raw_sp).suffix.lower() not in (".step", ".stp"):
            _err(errors, f"features[{i}].step_path 仅支持 .step/.stp 文件，收到 {raw_sp!r}")
            return None
        mode = str(f.get("mode") or "add").strip().lower()
        if mode not in ("add", "cut", "intersect"):
            _err(errors, f"features[{i}].mode 仅支持 add / cut / intersect，收到 {mode!r}")
            return None
        pos_raw = f.get("pos_mm")
        if pos_raw is None:
            pos_mm = [0.0, 0.0, 0.0]
        elif isinstance(pos_raw, (list, tuple)) and len(pos_raw) == 3 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in pos_raw):
            pos_mm = [float(v) for v in pos_raw]
        else:
            _err(errors, f"features[{i}].pos_mm 必须是长度为 3 的有限数值数组 [x, y, z]")
            return None
        rot_raw = f.get("rot_deg")
        if rot_raw is None:
            rot_deg = [0.0, 0.0, 0.0]
        elif isinstance(rot_raw, (list, tuple)) and len(rot_raw) == 3 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in rot_raw):
            rot_deg = [float(v) for v in rot_raw]
        else:
            _err(errors, f"features[{i}].rot_deg 必须是长度为 3 的有限数值数组 [rx, ry, rz]")
            return None
        scale_val = f.get("scale", 1.0)
        scale_num = _num(errors, scale_val, f"features[{i}].scale", min_val=0)
        if scale_num is None:
            return None
        out.update(
            step_path=raw_sp,
            mode=mode,
            pos_mm=pos_mm,
            rot_deg=rot_deg,
            scale=scale_num,
            merge=bool(f.get("merge", True)),
        )
        return out

    if op in ("subtract_body", "intersect_body"):
        target = str(f.get("target") or "").strip() or None
        tool = str(f.get("tool") or "").strip() or None
        prof = None
        depth = None
        if tool is None:
            if f.get("profile") is None:
                _err(errors, f"features[{i}] {op} 需要 tool（已有独立实体特征 id）或内联 profile + depth")
                return None
            prof = _validate_profile(errors, f.get("profile"), f"features[{i}].profile")
            if prof is None:
                return None
            depth = _num(errors, f.get("depth"), f"features[{i}].depth", min_val=0)
            if depth is None:
                return None
        out.update(
            target=target,
            tool=tool,
            profile=prof,
            depth=depth,
            reverse=bool(f.get("reverse", False)),
            keep_tool=bool(f.get("keep_tool", False)),
        )
        return out

    if op == "shell":
        if f.get("on") or out["start_offset"] != 0:
            _err(errors, f"features[{i}] 抽壳特征请使用 open_faces 指定开口面，不要使用 on/start_offset")
            return None
        thickness = _num(errors, f.get("thickness"), f"features[{i}].thickness", min_val=0)
        if thickness is None:
            return None
        raw_faces = f.get("open_faces")
        if raw_faces is None:
            raw_faces = []
        elif isinstance(raw_faces, (str, dict)):
            raw_faces = [raw_faces]
        if not isinstance(raw_faces, list):
            _err(errors, f"features[{i}].open_faces 必须是面引用数组（如 ['F1.top']）")
            return None
        norm_faces = []
        seen_face_keys = set()
        for f_idx, rf in enumerate(raw_faces):
            parsed = _parse_ref(errors, rf, f"features[{i}].open_faces[{f_idx}]")
            if parsed is None:
                return None
            key = (parsed["target"], parsed["kind"])
            if key not in seen_face_keys:
                seen_face_keys.add(key)
                norm_faces.append(parsed)
        out.update(thickness=thickness, open_faces=norm_faces, outward=bool(f.get("outward", False)))
        raw_ft = f.get("face_thicknesses")
        if raw_ft is not None:
            if not isinstance(raw_ft, list):
                _err(errors, f"features[{i}].face_thicknesses 必须是对象数组（如 [{{'face': 'F1.bottom', 'thickness': 4}}]）")
                return None
            norm_ft = []
            seen_ft_keys = set()
            for ft_idx, item in enumerate(raw_ft):
                if not isinstance(item, dict):
                    _err(errors, f"features[{i}].face_thicknesses[{ft_idx}] 必须是对象")
                    return None
                f_parsed = _parse_ref(errors, item.get("face"), f"features[{i}].face_thicknesses[{ft_idx}].face")
                t_val = _num(errors, item.get("thickness"), f"features[{i}].face_thicknesses[{ft_idx}].thickness", min_val=0)
                if f_parsed is None or t_val is None:
                    return None
                fkey = (f_parsed["target"], f_parsed["kind"])
                if fkey in seen_face_keys:
                    _err(errors, f"features[{i}].face_thicknesses[{ft_idx}].face 与 open_faces 重复（开口面不能同时指定多厚度）")
                    return None
                if fkey in seen_ft_keys:
                    _err(errors, f"features[{i}].face_thicknesses[{ft_idx}].face 重复指定")
                    return None
                seen_ft_keys.add(fkey)
                norm_ft.append({"face": f_parsed, "thickness": t_val})
            if norm_ft:
                out["face_thicknesses"] = norm_ft
        return out

    if op == "mirror":
        if f.get("on") or out["start_offset"] != 0:
            _err(errors, f"features[{i}] 镜像特征请使用 mirror_plane（front/top/right 或面引用）与 plane_offset")
            return None
        raw_mp = f.get("mirror_plane", "right")
        if isinstance(raw_mp, str) and raw_mp.strip().lower() in VALID_PLANES:
            mp = raw_mp.strip().lower()
        else:
            mp = _parse_ref(errors, raw_mp, f"features[{i}].mirror_plane")
            if mp is None:
                return None
        poff = _num(errors, f.get("plane_offset", 0.0), f"features[{i}].plane_offset")
        if poff is None:
            return None
        if isinstance(mp, dict) and abs(poff) > 1e-6:
            _err(errors, f"features[{i}] 当 mirror_plane 为面引用时 plane_offset 必须为 0")
            return None
        mirror_body = bool(f.get("mirror_body", False))
        raw_source = f.get("source")
        if isinstance(raw_source, (list, tuple)):
            source = [str(s).strip() for s in raw_source if str(s).strip()]
        else:
            source = [str(raw_source).strip()] if raw_source else []
        if not mirror_body and not source:
            _err(errors, f"features[{i}] 镜像特征需要 source（要镜像的特征 id 数组），或设 mirror_body=true 镜像整实体")
            return None
        out.update(
            mirror_plane=mp,
            plane_offset=poff,
            source=source,
            mirror_body=mirror_body,
            merge=bool(f.get("merge", True)),
            geometry_pattern=bool(f.get("geometry_pattern", False)),
        )
        return out

    if op == "rib":
        raw_pts = f.get("points")
        if not isinstance(raw_pts, list) or not (2 <= len(raw_pts) <= 32):
            _err(errors, f"features[{i}].points 加强筋草图折线需要 2~32 个 [u, v] 点")
            return None
        pts = []
        for p_idx, pt in enumerate(raw_pts):
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                _err(errors, f"features[{i}].points[{p_idx}] 必须是 [u, v]")
                return None
            pu = _num(errors, pt[0], f"features[{i}].points[{p_idx}][0]")
            pv = _num(errors, pt[1], f"features[{i}].points[{p_idx}][1]")
            if pu is None or pv is None:
                return None
            pts.append([pu, pv])
        for k in range(len(pts) - 1):
            if math.hypot(pts[k + 1][0] - pts[k][0], pts[k + 1][1] - pts[k][1]) <= 1e-4:
                _err(errors, f"features[{i}].points 第 {k} 段长度过短（重合点）")
                return None
        thickness = _num(errors, f.get("thickness"), f"features[{i}].thickness", min_val=0)
        if thickness is None:
            return None
        side = str(f.get("side", "both") or "both").strip().lower()
        if side not in ("both", "left", "right"):
            _err(errors, f"features[{i}].side 仅支持 both/left/right，收到 {side!r}")
            return None
        direction = str(f.get("direction", "parallel") or "parallel").strip().lower()
        if direction not in ("parallel", "normal"):
            _err(errors, f"features[{i}].direction 仅支持 parallel/normal，收到 {direction!r}")
            return None
        flip_raw = f.get("flip_material")
        flip_mat = None if flip_raw is None else bool(flip_raw)
        draft = _num(errors, f.get("draft_angle", 0.0), f"features[{i}].draft_angle")
        if draft is None:
            return None
        if not (-45.0 < draft < 45.0):
            _err(errors, f"features[{i}].draft_angle 必须在 (-45, 45) 度内，收到 {draft}")
            return None
        out.update(
            points=pts,
            thickness=thickness,
            side=side,
            direction=direction,
            flip_material=flip_mat,
            draft_angle=draft,
        )
        return out

    if op == "helix":
        if f.get("on"):
            _err(errors, f"features[{i}] 螺旋扫描请使用 plane（front/top/right）+ start_offset + cx/cy，不支持 on 面引用")
            return None
        mode = str(f.get("mode", "add") or "add").strip().lower()
        if mode not in ("add", "cut"):
            _err(errors, f"features[{i}].mode 仅支持 add/cut，收到 {mode!r}")
            return None
        cx = _num(errors, f.get("cx", 0.0), f"features[{i}].cx")
        cy = _num(errors, f.get("cy", 0.0), f"features[{i}].cy")
        diameter = _num(errors, f.get("diameter"), f"features[{i}].diameter", min_val=0)
        pitch = _num(errors, f.get("pitch"), f"features[{i}].pitch", min_val=0)
        revolutions = _num(errors, f.get("revolutions"), f"features[{i}].revolutions", min_val=0)
        start_angle = _num(errors, f.get("start_angle", 0.0), f"features[{i}].start_angle")
        taper_angle = _num(errors, f.get("taper_angle", 0.0), f"features[{i}].taper_angle")
        if None in (cx, cy, diameter, pitch, revolutions, start_angle, taper_angle):
            return None
        if revolutions > 200.0:
            _err(errors, f"features[{i}].revolutions 不能超过 200 圈，收到 {revolutions}")
            return None
        if not (-45.0 < taper_angle < 45.0):
            _err(errors, f"features[{i}].taper_angle 必须在 (-45, 45) 度内，收到 {taper_angle}")
            return None
        raw_sec = f.get("section")
        if not isinstance(raw_sec, dict):
            _err(errors, f"features[{i}].section 必须是截面对象（circle / rect / polygon）")
            return None
        sec_type = str(raw_sec.get("type", "") or "").strip().lower()
        if sec_type == "circle":
            sec_d = raw_sec.get("diameter")
            if sec_d is None and raw_sec.get("r") is not None:
                r_val = _num(errors, raw_sec.get("r"), f"features[{i}].section.r", min_val=0)
                if r_val is None:
                    return None
                sec_d = r_val * 2.0
            else:
                sec_d = _num(errors, sec_d, f"features[{i}].section.diameter", min_val=0)
                if sec_d is None:
                    return None
            sec_axial = sec_d
            sec_min_dr = -sec_d * 0.5
            norm_sec = {"type": "circle", "diameter": sec_d}
        elif sec_type == "rect":
            sw = _num(errors, raw_sec.get("w"), f"features[{i}].section.w", min_val=0)
            sh = _num(errors, raw_sec.get("h"), f"features[{i}].section.h", min_val=0)
            scx = _num(errors, raw_sec.get("cx", 0.0), f"features[{i}].section.cx")
            scy = _num(errors, raw_sec.get("cy", 0.0), f"features[{i}].section.cy")
            if None in (sw, sh, scx, scy):
                return None
            if abs(start_angle % 180.0) > 1e-4 and abs((start_angle % 180.0) - 180.0) > 1e-4:
                _err(errors, f"features[{i}] 矩形截面螺旋扫描的 start_angle 需为 0° 或 180°")
                return None
            sec_axial = sh
            sec_min_dr = scx - sw * 0.5
            norm_sec = {"type": "rect", "w": sw, "h": sh, "cx": scx, "cy": scy}
        elif sec_type == "polygon":
            raw_spts = raw_sec.get("points")
            if not isinstance(raw_spts, list) or not (3 <= len(raw_spts) <= 32):
                _err(errors, f"features[{i}].section.points 需要 3~32 个 [dr, da] 局部截面点")
                return None
            spts = []
            for p_idx, pt in enumerate(raw_spts):
                if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                    _err(errors, f"features[{i}].section.points[{p_idx}] 必须是 [dr, da]")
                    return None
                pr = _num(errors, pt[0], f"features[{i}].section.points[{p_idx}][0]")
                pa = _num(errors, pt[1], f"features[{i}].section.points[{p_idx}][1]")
                if pr is None or pa is None:
                    return None
                spts.append([pr, pa])
            if abs(start_angle % 180.0) > 1e-4 and abs((start_angle % 180.0) - 180.0) > 1e-4:
                _err(errors, f"features[{i}] 多边形截面螺旋扫描的 start_angle 需为 0° 或 180°")
                return None
            sec_axial = max(p[1] for p in spts) - min(p[1] for p in spts)
            if sec_axial <= 1e-6:
                _err(errors, f"features[{i}].section.points 轴向高度不能为零")
                return None
            sec_min_dr = min(p[0] for p in spts)
            norm_sec = {"type": "polygon", "points": spts}
        else:
            _err(errors, f"features[{i}].section.type 仅支持 circle/rect/polygon，收到 {sec_type!r}")
            return None
        orient = str(f.get("orientation") or "radial").strip().lower()
        if orient not in ("radial", "normal"):
            _err(errors, f"features[{i}].orientation 仅支持 radial/normal，收到 {orient!r}")
            return None
        out.update(
            mode=mode,
            cx=cx,
            cy=cy,
            diameter=diameter,
            pitch=pitch,
            revolutions=revolutions,
            clockwise=bool(f.get("clockwise", True)),
            reverse=bool(f.get("reverse", False)),
            start_angle=start_angle,
            taper_angle=taper_angle,
            orientation=orient,
            section=norm_sec,
            merge=bool(f.get("merge", True)),
        )
        return out

    if op == "angled":
        if f.get("on"):
            _err(errors, f"features[{i}] 斜基准面特征不支持 on 面引用，请使用 base_plane + plane_offset + tilt_axis + tilt_angle")
            return None
        mode = str(f.get("mode", "extrude") or "extrude").strip().lower()
        if mode not in ("extrude", "cut"):
            _err(errors, f"features[{i}].mode 仅支持 extrude/cut，收到 {mode!r}")
            return None
        bp = str(f.get("base_plane") or out.get("plane") or "front").strip().lower()
        if bp not in VALID_PLANES:
            _err(errors, f"features[{i}].base_plane 仅支持 {sorted(VALID_PLANES)}，收到 {bp!r}")
            return None
        poff_raw = f.get("plane_offset") if "plane_offset" in f else out.get("start_offset", 0.0)
        poff = _num(errors, poff_raw, f"features[{i}].plane_offset")
        if poff is None:
            return None
        valid_axes = {"front": ("x", "y"), "top": ("x", "z"), "right": ("y", "z")}[bp]
        taxis = str(f.get("tilt_axis") or valid_axes[0]).strip().lower()
        if taxis not in valid_axes:
            _err(errors, f"features[{i}].tilt_axis 在 {bp} 基准面上仅支持 {valid_axes}，收到 {taxis!r}")
            return None
        tangle = _num(errors, f.get("tilt_angle"), f"features[{i}].tilt_angle")
        if tangle is None:
            return None
        if not (-89.0 < tangle < 89.0) or abs(tangle) <= 1e-6:
            _err(errors, f"features[{i}].tilt_angle 必须在 (-89, 89) 度内且非零，收到 {tangle}")
            return None
        prof = _validate_profile(errors, f.get("profile"), f"features[{i}].profile")
        if prof is None:
            return None
        through = bool(f.get("through", f.get("through_all", False))) if mode == "cut" else False
        if through:
            depth = None
        else:
            depth = _num(errors, f.get("depth"), f"features[{i}].depth", min_val=0)
            if depth is None:
                return None
        draft = _num(errors, f.get("draft_angle", 0.0), f"features[{i}].draft_angle")
        if draft is None:
            return None
        if not (-89.0 < draft < 89.0):
            _err(errors, f"features[{i}].draft_angle 必须在 (-89, 89) 度内，收到 {draft}")
            return None
        origin_norm = None
        if f.get("origin") is not None:
            raw_org = f.get("origin")
            if not isinstance(raw_org, (list, tuple)) or len(raw_org) != 3 or any(isinstance(v, bool) for v in raw_org):
                _err(errors, f"features[{i}].origin 必须是 3D 世界坐标 [x, y, z]（mm）")
                return None
            ox = _num(errors, raw_org[0], f"features[{i}].origin[0]")
            oy = _num(errors, raw_org[1], f"features[{i}].origin[1]")
            oz = _num(errors, raw_org[2], f"features[{i}].origin[2]")
            if None in (ox, oy, oz):
                return None
            origin_norm = [ox, oy, oz]
        out.update(
            mode=mode,
            base_plane=bp,
            plane=bp,
            plane_offset=poff,
            start_offset=0.0,
            tilt_axis=taxis,
            tilt_angle=tangle,
            profile=prof,
            depth=depth,
            through=through,
            reverse=bool(f.get("reverse", False)),
            merge=bool(f.get("merge", True)),
            draft_angle=draft,
        )
        if origin_norm is not None:
            out["origin"] = origin_norm
        return out

    if op in ("extrude", "cut"):
        if "from_plane" in f:
            if not isinstance(f["from_plane"], bool):
                _err(errors, f"features[{i}].from_plane 必须是布尔值")
                return None
            if f["from_plane"]:
                if op != "cut" or f.get("on") or out["plane"] not in ("front", "right", "top"):
                    _err(errors, f"features[{i}].from_plane 仅支持无面引用的front/right/top切除")
                    return None
                out["from_plane"] = True
        prof = _validate_profile(errors, f.get("profile"), f"features[{i}].profile")
        if prof is None:
            return None
        out["profile"] = prof
        if op == "extrude":
            depth = _num(errors, f.get("depth"), f"features[{i}].depth", min_val=0)
            if depth is None:
                return None
            out["depth"] = depth
            out["merge"] = bool(f.get("merge", True))
            # v2.1 交接字段（可选）：embed=埋入预算 mm；junction=auto|butt|embed
            emb = f.get("embed")
            if emb is not None:
                emb = _num(errors, emb, f"features[{i}].embed", min_val=0)
                if emb is None:
                    return None
                out["embed"] = emb
            jun = f.get("junction")
            if jun is not None:
                jun = str(jun).lower()
                if jun not in ("auto", "butt", "embed"):
                    _err(errors, f"features[{i}].junction 仅支持 auto/butt/embed，"
                                 f"收到 {jun!r}")
                    return None
                out["junction"] = jun
            tilt = _num(errors, f.get("tilt_angle", 0), f"features[{i}].tilt_angle")
            if tilt is None:
                return None
            if tilt != 0.0:
                if out.get("on"):
                    _err(errors, f"features[{i}] 斜向拉伸不能与 on 面引用同时使用")
                    return None
                if out.get("plane") != "front":
                    _err(errors, f"features[{i}] 斜向拉伸目前只支持 plane:front")
                    return None
                if not (-89.0 < tilt < 89.0):
                    _err(errors, f"features[{i}].tilt_angle 必须在 (-89,89) 度内")
                    return None
                taxis = str(f.get("tilt_axis", "x")).lower()
                if taxis not in ("x", "y"):
                    _err(errors, f"features[{i}].tilt_axis 仅支持 x/y")
                    return None
                out["tilt_angle"] = tilt
                out["tilt_axis"] = taxis
        else:
            through = bool(f.get("through", f.get("through_all", False)))
            out["through"] = through
            if through:
                out["depth"] = None
            else:
                depth = _num(errors, f.get("depth"), f"features[{i}].depth", min_val=0)
                if depth is None:
                    return None
                out["depth"] = depth
            if f.get('tilt_angle') not in (None, 0):
                tilt=_num(errors,f['tilt_angle'],f"features[{i}].tilt_angle")
                axis=str(f.get('tilt_axis','x')).lower()
                checks=f.get('verification_checks')
                if (tilt is None or not -89<tilt<89 or axis not in ('x','y')
                        or f.get('on') or out['plane']!='front' or out['start_offset']!=0
                        or out.get('from_plane') or prof['type']!='circle'):
                    _err(errors,f"features[{i}] 斜孔仅支持front原点角度平面的圆轮廓，无面引用或偏置")
                    return None
                if (not isinstance(checks,list) or not checks or any(not isinstance(v,str) or not v for v in checks)
                        or len(set(checks))!=len(checks)):
                    _err(errors,f"features[{i}] 斜孔需要独立验收项verification_checks")
                    return None
                out.update(tilt_angle=tilt,tilt_axis=axis,verification_checks=list(checks))
        pick = f.get("pick")
        if pick is not None:
            if (not isinstance(pick, (list, tuple)) or len(pick) != 2):
                _err(errors, f"features[{i}].pick 必须是 [u,v]")
                return None
            pu = _num(errors, pick[0], f"features[{i}].pick[0]")
            pv = _num(errors, pick[1], f"features[{i}].pick[1]")
            if pu is None or pv is None:
                return None
            out["pick"] = [pu, pv]
        draft = _num(errors, f.get("draft_angle", 0), f"features[{i}].draft_angle")
        if draft is None:
            return None
        if not (-89.0 < draft < 89.0):
            _err(errors, f"features[{i}].draft_angle 必须在 (-89, 89) 度内，收到 {draft}")
            return None
        if out.get("tilt_angle") and abs(draft) > 1e-9:
            _err(errors, f"features[{i}] 斜向拉伸暂不支持 draft_angle")
            return None
        out["draft_angle"] = draft
        out["reverse"] = bool(f.get("reverse", False))
        return out

    if op == "hole":
        htype = str(f.get("type") or "simple").lower()
        if htype not in VALID_HOLE_TYPES:
            _err(errors, f"features[{i}].type 仅支持 {sorted(VALID_HOLE_TYPES)}，收到 {htype!r}")
            return None
        spec = str(f.get("spec") or "").upper().strip()
        fit = str(f.get("fit") or "medium").lower()
        dia = f.get("diameter")
        nominal = None
        pitch = None
        if htype == "threaded":
            # Normalized instructions already carry thread metadata. Preserve it
            # when an explicit drill diameter bypasses the standard lookup.
            for field in ('nominal_diameter', 'pitch'):
                if f.get(field) is not None:
                    if isinstance(f[field], bool):
                        _err(errors, f"features[{i}].{field} 必须是数值，不能是布尔值")
                        return None
                    value = _num(errors, f[field], f"features[{i}].{field}", min_val=0)
                    if value is None:
                        return None
                    if value <= 0:
                        _err(errors, f"features[{i}].{field} 必须大于0")
                        return None
                    if field == 'nominal_diameter':
                        nominal = value
                    else:
                        pitch = value
            # 螺纹孔：优先显式 tap_drill/diameter，其次按 GB/T 196 粗牙 d−P 计算
            tap = f.get("tap_drill")
            if tap is not None:
                dia = _num(errors, tap, f"features[{i}].tap_drill", min_val=0)
            elif dia is not None:
                dia = _num(errors, dia, f"features[{i}].diameter", min_val=0)
            elif spec:
                td, pitch = tap_drill_diameter(spec)
                if td is None:
                    _err(errors, f"features[{i}]: {spec} 的粗牙螺距未入库，"
                                 "请显式给 diameter（底孔直径）或改用 type:simple")
                    return None
                dia = td
                nominal = round(td + pitch, 4)
                if strict and "X" not in spec.upper() and "×" not in spec and "*" not in spec:
                    ok, msg, _ = check_hole_spec(spec, fit)
                    if not ok:
                        _err(errors, f"features[{i}]: {msg}")
                        return None
            else:
                _err(errors, f"features[{i}] 螺纹孔需要 spec（如 M6）或 diameter/tap_drill")
                return None
        elif spec:
            ok, msg, table_dia = check_hole_spec(spec, fit)
            if not ok and strict:
                _err(errors, f"features[{i}]: {msg}")
                return None
            dia = _num(errors, dia if dia is not None else table_dia,
                       f"features[{i}].diameter", min_val=0)
        else:
            dia = _num(errors, dia, f"features[{i}].diameter", min_val=0)
        if dia is None:
            return None
        if htype == "counterbore":
            cb_d = _num(errors, f.get("cb_diameter"), f"features[{i}].cb_diameter", min_val=0)
            cb_depth = _num(errors, f.get("cb_depth"), f"features[{i}].cb_depth", min_val=0)
            if cb_d is None or cb_depth is None:
                _err(errors, f"features[{i}] 沉孔需要 cb_diameter 与 cb_depth")
                return None
            if cb_d <= dia:
                _err(errors, f"features[{i}].cb_diameter（{cb_d:g}）必须大于孔直径（{dia:g}）")
                return None
            out.update(cb_diameter=cb_d, cb_depth=cb_depth)
        elif htype == "countersink":
            cs_d = _num(errors, f.get("cs_diameter", dia * 2),
                        f"features[{i}].cs_diameter", min_val=0)
            cs_angle = _num(errors, f.get("cs_angle", 90), f"features[{i}].cs_angle")
            if cs_d is None or cs_angle is None:
                return None
            if cs_d <= dia:
                _err(errors, f"features[{i}].cs_diameter（{cs_d:g}）必须大于孔直径（{dia:g}）")
                return None
            if not (0 < cs_angle < 180):
                _err(errors, f"features[{i}].cs_angle 必须在 (0,180) 度内")
                return None
            out.update(cs_diameter=cs_d, cs_angle=cs_angle)
        positions = f.get("positions") or []
        if not isinstance(positions, list) or not positions:
            _err(errors, f"features[{i}].positions 至少需要 1 个 [x,y]")
            return None
        npos = []
        for j, p in enumerate(positions):
            if not isinstance(p, (list, tuple)) or len(p) < 2:
                _err(errors, f"features[{i}].positions[{j}] 必须是 [x,y]")
                return None
            px = _num(errors, p[0], f"features[{i}].positions[{j}].x")
            py = _num(errors, p[1], f"features[{i}].positions[{j}].y")
            if px is None or py is None:
                return None
            npos.append([px, py])
        if "through" in f and f.get("through") is not None:
            through = bool(f.get("through"))
        elif "through_all" in f and f.get("through_all") is not None:
            through = bool(f.get("through_all"))
        else:
            through = f.get("depth") is None
        depth = None
        if not through:
            depth = _num(errors, f.get("depth"), f"features[{i}].depth", min_val=0)
            if depth is None:
                return None
        out.update(type=htype, spec=spec or None, fit=fit, diameter=dia,
                   nominal_diameter=nominal, pitch=pitch, positions=npos,
                   through=through, depth=depth,
                   reverse=bool(f.get("reverse", False)))
        if htype == "threaded":
            td = f.get("thread_diameter")
            if td is not None:
                td = _num(errors, td, f"features[{i}].thread_diameter", min_val=0)
                if td is None:
                    return None
            else:
                td = nominal
            thread_depth = f.get('thread_depth', depth)
            if thread_depth is not None:
                thread_depth = _num(errors, thread_depth, f"features[{i}].thread_depth", min_val=0)
                if thread_depth is None:
                    return None
                if depth is not None and thread_depth > depth:
                    _err(errors, f"features[{i}].thread_depth 不能超过底孔深度")
                    return None
            out.update(thread_diameter=td,
                       thread_depth=thread_depth,
                       cosmetic_thread=bool(f.get("cosmetic_thread", True)),
                       thread_standard=int(f.get("thread_standard", 4)))
            if 'thread_callout' in f:
                callout=f['thread_callout']
                if not isinstance(callout,str) or not callout.strip() or len(callout)>120:
                    _err(errors,f"features[{i}].thread_callout 必须是1..120字符的标注")
                    return None
                out['thread_callout']=callout.strip()
        # HoleWizard5 可选参数（版本/语言相关的原始枚举值，由调用方显式给出）
        hw = f.get("hole_wizard")
        if hw is not None:
            if not isinstance(hw, dict):
                _err(errors, f"features[{i}].hole_wizard 必须是对象")
                return None
            out["hole_wizard"] = {
                "standard_index": int(hw.get("standard_index", 0)),
                "fastener_type_index": int(hw.get("fastener_type_index", 0)),
                "hole_type": int(hw.get("hole_type", 0)),
                "size": str(hw.get("size") or spec or ""),
                "thread_class": str(hw.get("thread_class", "")),
            }
        return out

    if op == "sheet_metal_base":
        plane = str(f.get("plane") or "front").lower()
        if plane not in ("front", "top", "right"):
            _err(errors, f"features[{i}].plane 仅支持 front/top/right")
            return None
        thick = _num(errors, f.get("thickness"), f"features[{i}].thickness", min_val=0)
        if thick is None:
            return None
        bend_r = _num(errors, f.get("bend_radius", thick), f"features[{i}].bend_radius", min_val=0)
        k_fac = _num(errors, f.get("k_factor", 0.42), f"features[{i}].k_factor", min_val=0.2)
        if k_fac is not None and k_fac > 0.6:
            _err(errors, f"features[{i}].k_factor 必须在 [0.2, 0.6] 内，收到 {k_fac}")
            return None
        relief = _num(errors, f.get("relief_ratio", 0.5), f"features[{i}].relief_ratio", min_val=0.05)
        if bend_r is None or k_fac is None or relief is None:
            return None
        bend_pts = f.get("bend_points")
        if bend_pts is not None:
            if not isinstance(bend_pts, list) or len(bend_pts) < 2:
                _err(errors, f"features[{i}].bend_points 至少需要 2 个二维坐标点")
                return None
            pts_norm = []
            for k, pt in enumerate(bend_pts):
                if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                    _err(errors, f"features[{i}].bend_points[{k}] 必须是 [x,y]")
                    return None
                px = _num(errors, pt[0], f"features[{i}].bend_points[{k}][0]")
                py = _num(errors, pt[1], f"features[{i}].bend_points[{k}][1]")
                if px is None or py is None:
                    return None
                pts_norm.append([px, py])
            width = _num(errors, f.get("width"), f"features[{i}].width", min_val=0)
            if width is None:
                return None
            raw_cuts = f.get("leg_cutouts")
            norm_cuts = []
            if raw_cuts is not None:
                if not isinstance(raw_cuts, list):
                    _err(errors, f"features[{i}].leg_cutouts 必须是数组")
                    return None
                n_legs = len(pts_norm) - 1
                for c_idx, rc in enumerate(raw_cuts):
                    if not isinstance(rc, dict):
                        _err(errors, f"features[{i}].leg_cutouts[{c_idx}] 必须是对象")
                        return None
                    leg_i = rc.get("leg")
                    if type(leg_i) is not int or not (0 <= leg_i < n_legs):
                        _err(errors, f"features[{i}].leg_cutouts[{c_idx}].leg 须为 0..{n_legs - 1} 的整数")
                        return None
                    ctype = str(rc.get("type") or "circle").strip().lower()
                    if ctype not in ("circle", "slot", "rect"):
                        _err(errors, f"features[{i}].leg_cutouts[{c_idx}].type 仅支持 circle/slot/rect")
                        return None
                    s_mm = _num(errors, rc.get("s_mm"), f"features[{i}].leg_cutouts[{c_idx}].s_mm", min_val=0)
                    w_mm = _num(errors, rc.get("w_mm"), f"features[{i}].leg_cutouts[{c_idx}].w_mm", min_val=0)
                    if s_mm is None or w_mm is None:
                        return None
                    entry = {"leg": leg_i, "type": ctype, "s_mm": s_mm, "w_mm": w_mm}
                    if rc.get("id"):
                        entry["id"] = str(rc["id"]).strip()
                    if ctype == "circle":
                        dia = _num(errors, rc.get("diameter"), f"features[{i}].leg_cutouts[{c_idx}].diameter", min_val=0)
                        if dia is None:
                            return None
                        entry["diameter"] = dia
                    else:
                        clen = _num(errors, rc.get("length"), f"features[{i}].leg_cutouts[{c_idx}].length", min_val=0)
                        cwid = _num(errors, rc.get("width"), f"features[{i}].leg_cutouts[{c_idx}].width", min_val=0)
                        ang = _num(errors, rc.get("angle_deg", 0.0), f"features[{i}].leg_cutouts[{c_idx}].angle_deg")
                        if None in (clen, cwid, ang):
                            return None
                        if ctype == "slot" and clen <= cwid:
                            _err(errors, f"features[{i}].leg_cutouts[{c_idx}] 跑道槽 length 必须大于 width")
                            return None
                        entry.update(length=clen, width=cwid, angle_deg=ang)
                        if ctype == "rect" and rc.get("fillet_r") is not None:
                            fr = _num(errors, rc.get("fillet_r"), f"features[{i}].leg_cutouts[{c_idx}].fillet_r", min_val=0)
                            if fr is None:
                                return None
                            entry["fillet_r"] = fr
                    norm_cuts.append(entry)
            out.update(
                plane=plane, thickness=thick, bend_radius=bend_r, k_factor=k_fac,
                relief_ratio=relief, bend_points=pts_norm, width=width,
                export_flat_dxf=bool(f.get("export_flat_dxf", True)),
                **({"leg_cutouts": norm_cuts} if norm_cuts else {}),
            )
            return out
        prof = _validate_profile(errors, f.get("profile"), f"features[{i}].profile")
        if prof is None:
            return None
        raw_box = f.get("box_flanges")
        if raw_box is not None:
            if prof.get("type") != "rect":
                _err(errors, f"features[{i}].box_flanges 要求 profile 为 rect 类型（外包络矩形）")
                return None
            if not isinstance(raw_box, dict) or not raw_box:
                _err(errors, f"features[{i}].box_flanges 必须是非空对象（键为 north/south/east/west）")
                return None
            ossb = bend_r + thick
            norm_box = {}
            for side_k, side_v in raw_box.items():
                sk = str(side_k).strip().lower()
                if sk not in ("north", "south", "east", "west"):
                    _err(errors, f"features[{i}].box_flanges 仅支持 north/south/east/west，收到 {side_k!r}")
                    return None
                raw_h = side_v.get("height") if isinstance(side_v, dict) else side_v
                fh = _num(errors, raw_h, f"features[{i}].box_flanges.{sk}", min_val=ossb + 0.2)
                if fh is None:
                    return None
                norm_box[sk] = fh
            need_x = (ossb if "west" in norm_box else 0.0) + (ossb if "east" in norm_box else 0.0)
            need_y = (ossb if "south" in norm_box else 0.0) + (ossb if "north" in norm_box else 0.0)
            if prof["w"] <= need_x + 0.5 or prof["h"] <= need_y + 0.5:
                _err(errors, f"features[{i}] 盒体底面尺寸 {prof['w']}x{prof['h']} mm 过小，不足以容纳折弯退让 {need_x:.1f}x{need_y:.1f} mm")
                return None
            c_gap = _num(errors, f.get("corner_gap", max(0.3, 0.25 * thick)), f"features[{i}].corner_gap", min_val=0.04)
            c_rel = _num(errors, f.get("corner_relief_r", max(thick, 0.8 * bend_r)), f"features[{i}].corner_relief_r", min_val=0.1)
            if c_gap is None or c_rel is None:
                return None
            out.update(
                plane=plane, profile=prof, thickness=thick, bend_radius=bend_r,
                k_factor=k_fac, relief_ratio=relief,
                box_flanges=norm_box, corner_gap=c_gap, corner_relief_r=c_rel,
                export_flat_dxf=bool(f.get("export_flat_dxf", True)),
            )
            return out
        out.update(
            plane=plane, profile=prof, thickness=thick, bend_radius=bend_r,
            k_factor=k_fac, relief_ratio=relief,
            reverse_thickness=bool(f.get("reverse_thickness", False)),
            export_flat_dxf=bool(f.get("export_flat_dxf", True)),
        )
        return out

    if op == "engrave_text":
        raw_txt = f.get("text")
        if not isinstance(raw_txt, str) or not 1 <= len(raw_txt.strip()) <= 48:
            _err(errors, f"features[{i}].text 必须是 1~48 字符的非空字符串")
            return None
        mode = str(f.get("mode", "engrave") or "engrave").strip().lower()
        if mode not in ("engrave", "emboss", "cut", "add"):
            _err(errors, f"features[{i}].mode 仅支持 engrave/emboss（或 cut/add），收到 {mode!r}")
            return None
        fh_raw = f.get("font_height") if f.get("font_height") is not None else f.get("height_mm", 8.0)
        fh = _num(errors, fh_raw, f"features[{i}].font_height", min_val=0.5)
        dep = _num(errors, f.get("depth", 0.6), f"features[{i}].depth", min_val=0.05)
        cx = _num(errors, f.get("cx", 0.0), f"features[{i}].cx")
        cy = _num(errors, f.get("cy", 0.0), f"features[{i}].cy")
        ang = _num(errors, f.get("angle_deg", 0.0), f"features[{i}].angle_deg")
        if None in (fh, dep, cx, cy, ang):
            return None
        sw = None
        if f.get("stroke_width") is not None:
            sw = _num(errors, f.get("stroke_width"), f"features[{i}].stroke_width", min_val=0.1)
            if sw is None:
                return None
        al = str(f.get("align", "center") or "center").strip().lower()
        if al not in ("center", "left", "right"):
            _err(errors, f"features[{i}].align 仅支持 center/left/right，收到 {al!r}")
            return None
        out.update(
            text=raw_txt.strip(),
            mode=("engrave" if mode in ("engrave", "cut") else "emboss"),
            font_height=fh,
            depth=dep,
            stroke_width=sw,
            cx=cx,
            cy=cy,
            align=al,
            angle_deg=ang,
            reverse=bool(f.get("reverse", False)),
        )
        return out

    if op == "shaft_undercut":
        s_axis = str(f.get("shaft_axis") or "z").strip().lower()
        if s_axis not in ("z", "x", "y"):
            _err(errors, f"features[{i}].shaft_axis 仅支持 z/x/y，收到 {s_axis!r}")
            return None
        default_plane = "right" if s_axis == "z" else "front"
        plane = str(f.get("plane") or default_plane).lower()
        if plane not in ("front", "right"):
            _err(errors, f"features[{i}].plane 仅支持 front/right")
            return None
        sd = _num(errors, f.get("shaft_diameter"), f"features[{i}].shaft_diameter", min_val=2.0)
        zs = _num(errors, f.get("z_shoulder", 0.0), f"features[{i}].z_shoulder")
        if sd is None or zs is None:
            return None
        jside = str(f.get("journal_side") or "negative").lower()
        if jside not in ("negative", "positive"):
            _err(errors, f"features[{i}].journal_side 仅支持 negative/positive")
            return None
        uform = str(f.get("form") or "F").upper()
        if uform not in ("E", "F"):
            _err(errors, f"features[{i}].form 仅支持 E/F (GB/T 6403.5)")
            return None
        sh_d = f.get("shoulder_diameter")
        if sh_d is not None:
            sh_d = _num(errors, sh_d, f"features[{i}].shoulder_diameter", min_val=sd)
            if sh_d is None:
                return None
        out.update(
            plane=plane, shaft_axis=s_axis, shaft_diameter=sd, z_shoulder=zs, journal_side=jside,
            form=uform, shoulder_diameter=sh_d,
            bearing_code=str(f.get("bearing_code") or "").strip().upper() or None,
        )
        for opt_k in ("b1", "b2", "h", "r"):
            if f.get(opt_k) is not None:
                ov = _num(errors, f.get(opt_k), f"features[{i}].{opt_k}", min_val=0)
                if ov is None:
                    return None
                out[opt_k] = ov
        return out

    if op in ("revolve", "cut_revolve"):
        if op == "cut_revolve":
            if f.get('on') or out['plane'] not in ('front','right') or f.get('reverse') or f.get('tilt_angle'):
                _err(errors, f"features[{i}] 回转切除仅支持front/right基准面内轴线")
                return None
            checks = f.get('verification_checks')
            if (not isinstance(checks, list) or not checks
                    or any(not isinstance(c, str) or not c for c in checks)
                    or len(set(checks)) != len(checks)):
                _err(errors, f"features[{i}] 回转切除需要独立验收项verification_checks")
                return None
            out['verification_checks'] = list(checks)
        if float(f.get("start_offset", 0) or 0) != 0.0:
            _err(errors, f"features[{i}] 回转不支持 start_offset（轴线在草图平面内）")
            return None
        prof = _validate_profile(errors, f.get("profile"), f"features[{i}].profile")
        if prof is None:
            return None
        out["profile"] = prof
        axis_raw = f.get("axis", "x")
        rev_plane = str(out.get("plane") or "front").lower()
        if isinstance(axis_raw, dict) and "kind" in axis_raw:
            a = str(axis_raw.get("kind") or "").lower()
            if a == "z" and rev_plane in ("right", "top"):
                # R12.1: Global Z axis maps to sketch u-axis ('x') on right plane (-Z,Y) and v-axis ('y') on top plane (X,-Z)
                a = "x" if rev_plane == "right" else "y"
                out["world_axis"] = "z"
            if a not in ("x", "y"):
                _err(errors, f"features[{i}].axis 仅支持 x/y（或在 right/top 基准面用 z）或 {{from,to}}，收到 {axis_raw!r}")
                return None
            out["axis"] = {"kind": a}
        elif isinstance(axis_raw, str):
            a = axis_raw.lower()
            if a == "z" and rev_plane in ("right", "top"):
                a = "x" if rev_plane == "right" else "y"
                out["world_axis"] = "z"
            if a not in ("x", "y"):
                _err(errors, f"features[{i}].axis 仅支持 x/y（或在 right/top 基准面用 z）或 {{from,to}}，收到 {axis_raw!r}")
                return None
            out["axis"] = {"kind": a}
        elif isinstance(axis_raw, dict):
            pts = []
            for key in ("from", "to"):
                p = axis_raw.get(key)
                if not isinstance(p, (list, tuple)) or len(p) != 2:
                    _err(errors, f"features[{i}].axis.{key} 必须是 [x,y]")
                    return None
                px = _num(errors, p[0], f"features[{i}].axis.{key}[0]")
                py = _num(errors, p[1], f"features[{i}].axis.{key}[1]")
                if px is None or py is None:
                    return None
                pts.append([px, py])
            if abs(pts[0][0] - pts[1][0]) < 1e-9 and abs(pts[0][1] - pts[1][1]) < 1e-9:
                _err(errors, f"features[{i}].axis 的两个点不能重合")
                return None
            out["axis"] = {"from": pts[0], "to": pts[1]}
        else:
            _err(errors, f"features[{i}].axis 仅支持 x/y 或 {{from,to}}")
            return None
        # 轮廓不能跨越回转轴（SW 会生成自交实体或直接失败）
        ax = out["axis"]
        if "kind" in ax:
            ax0, ay0 = 0.0, 0.0
            ux, uy = (1.0, 0.0) if ax["kind"] == "x" else (0.0, 1.0)
        else:
            ax0, ay0 = ax["from"]
            bx0, by0 = ax["to"]
            ln = math.hypot(bx0 - ax0, by0 - ay0)
            ux, uy = (bx0 - ax0) / ln, (by0 - ay0) / ln
        points = (paths.extrema_points(prof, [(-uy, ux)]) if prof["type"] == "path"
                  else profile_points_mm(prof))
        sides = [ux * (py - ay0) - uy * (px - ax0) for px, py in points]
        if min(sides) < -1e-4 and max(sides) > 1e-4:
            _err(errors, f"features[{i}] 回转轮廓跨越轴线（两侧都有材料），"
                         "请把轮廓放在轴线一侧")
            return None
        if max(abs(v) for v in sides) < 1e-4:
            _err(errors, f"features[{i}] 回转轮廓落在轴线上（退化）")
            return None
        angle = _num(errors, f.get("angle", 360), f"features[{i}].angle", min_val=0)
        if angle is None:
            return None
        if angle > 360:
            _err(errors, f"features[{i}].angle 不能超过 360 度，收到 {angle}")
            return None
        if op == 'cut_revolve' and (angle != 360 or f.get('merge', True) is not True):
            _err(errors, f"features[{i}] 回转切除仅支持整周360度，不能禁用合并")
            return None
        out.update(angle=angle, merge=bool(f.get("merge", True)))
        return out

    if op == "sphere":
        center = f.get("center", [0, 0])
        if not isinstance(center, (list, tuple)) or len(center) != 2:
            _err(errors, f"features[{i}].center 必须是 [cx,cy]")
            return None
        cx = _num(errors, center[0], f"features[{i}].center[0]")
        cy = _num(errors, center[1], f"features[{i}].center[1]")
        if cx is None or cy is None:
            return None
        dia = _num(errors, f.get("diameter"), f"features[{i}].diameter", min_val=0)
        if dia is None:
            return None
        out.update(center=[cx, cy], diameter=dia,
                   merge=bool(f.get("merge", True)))
        return out

    if op == "fillet":
        radius = _num(errors, f.get("radius"), f"features[{i}].radius", min_val=0)
        if radius is None:
            return None
        ok, msg = check_fillet_radius(radius)
        allow_ns = bool(f.get("allow_nonstandard", False))
        if not ok and strict and not allow_ns:
            _err(errors, f"features[{i}]: {msg}")
            return None
        out["radius"] = radius
        if allow_ns:
            out["allow_nonstandard"] = True
        out["target"] = str(f.get("target") or "base.vertical_corners")
        if 'edge_kind' in f:
            if f['edge_kind'] not in ('all','line','circle'):
                _err(errors,f"features[{i}].edge_kind 必须为 all/line/circle")
                return None
            out['edge_kind']=f['edge_kind']
        if 'expected_edges' in f:
            count=f['expected_edges']
            if type(count) is not int or count<1:
                _err(errors,f"features[{i}].expected_edges 必须为正整数")
                return None
            out['expected_edges']=count
        if "bbox" in f and f["bbox"] is not None:
            raw_bb = f["bbox"]
            if not isinstance(raw_bb, (list, tuple)) or len(raw_bb) != 6:
                _err(errors, f"features[{i}].bbox 必须是 6 数值数组 [xmin,ymin,zmin,xmax,ymax,zmax]")
                return None
            bb_vals = [_num(errors, v, f"features[{i}].bbox[{k}]") for k, v in enumerate(raw_bb)]
            if any(v is None for v in bb_vals):
                return None
            if bb_vals[0] >= bb_vals[3] or bb_vals[1] >= bb_vals[4] or bb_vals[2] >= bb_vals[5]:
                _err(errors, f"features[{i}].bbox 必须满足 min < max")
                return None
            out["bbox"] = bb_vals
        return out

    if op == "chamfer":
        dist = _num(errors, f.get("distance"), f"features[{i}].distance", min_val=0)
        if dist is None:
            return None
        ok, msg = check_chamfer_size(dist)
        allow_ns = bool(f.get("allow_nonstandard", False))
        if not ok and strict and not allow_ns:
            _err(errors, f"features[{i}]: {msg}")
            return None
        angle = _num(errors, f.get("angle", 45), f"features[{i}].angle")
        if angle is None:
            return None
        if not (0 < angle < 90):
            _err(errors, f"features[{i}].angle 必须在 (0,90) 度内，收到 {angle}")
            return None
        target = str(f.get("target") or "").strip()
        if not target:
            _err(errors, f"features[{i}] 倒角需要 target（如 F1.top_edges）")
            return None
        out.update(distance=dist, angle=angle, target=target)
        if f.get("distance2") is not None:
            d2 = _num(errors, f.get("distance2"), f"features[{i}].distance2", min_val=0)
            if d2 is None:
                return None
            out["distance2"] = d2
        if allow_ns:
            out["allow_nonstandard"] = True
        if 'edge_kind' in f:
            if f['edge_kind'] not in ('all', 'line', 'circle'):
                _err(errors, f"features[{i}].edge_kind 必须为 all/line/circle")
                return None
            out['edge_kind'] = f['edge_kind']
        if "bbox" in f and f["bbox"] is not None:
            raw_bb = f["bbox"]
            if not isinstance(raw_bb, (list, tuple)) or len(raw_bb) != 6:
                _err(errors, f"features[{i}].bbox 必须是 6 数值数组 [xmin,ymin,zmin,xmax,ymax,zmax]")
                return None
            bb_vals = [_num(errors, v, f"features[{i}].bbox[{k}]") for k, v in enumerate(raw_bb)]
            if any(v is None for v in bb_vals):
                return None
            if bb_vals[0] >= bb_vals[3] or bb_vals[1] >= bb_vals[4] or bb_vals[2] >= bb_vals[5]:
                _err(errors, f"features[{i}].bbox 必须满足 min < max")
                return None
            out["bbox"] = bb_vals
        return out

    # pattern
    ptype = str(f.get("type") or "linear").lower()
    if ptype not in VALID_PATTERN_TYPES:
        _err(errors, f"features[{i}].type 仅支持 {sorted(VALID_PATTERN_TYPES)}，收到 {ptype!r}")
        return None
    raw_source = f.get("source")
    if isinstance(raw_source, (list, tuple)):
        source = [str(s).strip() for s in raw_source if str(s).strip()]
    else:
        source = [str(raw_source).strip()] if raw_source else []
    if not source:
        _err(errors, f"features[{i}] 阵列需要 source（种子特征 id）")
        return None
    count = f.get("count")
    try:
        count = int(count)
    except Exception:
        _err(errors, f"features[{i}].count 必须是整数")
        return None
    if count < 2:
        _err(errors, f"features[{i}].count 必须 ≥2，收到 {count}")
        return None
    out.update(type=ptype, source=source, count=count,
               reverse=bool(f.get("reverse", False)))
    if ptype == "linear":
        direction = f.get("direction", "x")
        if isinstance(direction, str):
            d = direction.lower()
            if d not in ("x", "y", "z"):
                _err(errors, f"features[{i}].direction 仅支持 x/y/z 或 [dx,dy,dz]")
                return None
            direction = d
        else:
            if not isinstance(direction, (list, tuple)) or len(direction) != 3:
                _err(errors, f"features[{i}].direction 必须是 x/y/z 或 [dx,dy,dz]")
                return None
            vec = [_num(errors, v, f"features[{i}].direction[{k}]")
                   for k, v in enumerate(direction)]
            if any(v is None for v in vec) or all(abs(v) < 1e-9 for v in vec):
                _err(errors, f"features[{i}].direction 不能是零向量")
                return None
            direction = vec
        spacing = _num(errors, f.get("spacing"), f"features[{i}].spacing", min_val=0)
        if spacing is None:
            return None
        out.update(direction=direction, spacing=spacing)
    else:
        center = f.get("center")
        if center is not None:
            if not isinstance(center, (list, tuple)) or len(center) != 2:
                _err(errors, f"features[{i}].center 必须是 [cx,cy]")
                return None
            cx = _num(errors, center[0], f"features[{i}].center[0]")
            cy = _num(errors, center[1], f"features[{i}].center[1]")
            if cx is None or cy is None:
                return None
            center = [cx, cy]
        angle = _num(errors, f.get("angle", 360), f"features[{i}].angle", min_val=0)
        if angle is None:
            return None
        if angle > 360:
            _err(errors, f"features[{i}].angle 不能超过 360 度，收到 {angle}")
            return None
        out.update(center=center, angle=angle)
        if f.get("axis") is not None:
            ax_s = str(f.get("axis")).lower().strip()
            if ax_s not in ("x", "y", "z"):
                _err(errors, f"features[{i}].axis 仅支持 x/y/z，收到 {f.get('axis')!r}")
                return None
            out["axis"] = ax_s
    return out


def _validate_v2(instr, *, strict=True):
    errors = []
    out = {"version": "2.0", "unit": "mm"}
    if str(instr.get("version")) != "2.0":
        _err(errors, "version 必须为 '2.0'")
    if str(instr.get("unit", "")).lower() != "mm" and strict:
        _err(errors, f"unit 必须为 'mm'，收到 {instr.get('unit')!r}")
    out["name"] = str(instr.get("name") or "").strip() or "AI模型"
    out["review_reasons"] = _review_reasons(errors, instr)
    out["requirements_id"] = _requirements_id(errors, instr)

    feats = instr.get("features")
    if not isinstance(feats, list) or not feats:
        _err(errors, "version 2.0 需要非空的 features 数组")
        feats = []
    norm, seen = [], set()
    for i, f in enumerate(feats):
        nf = _norm_v2_feature(errors, i, f, strict)
        if nf is None:
            continue
        if nf["id"] in seen:
            _err(errors, f"features[{i}].id {nf['id']!r} 重复")
            continue
        seen.add(nf["id"])
        norm.append(nf)
    def _is_base_solid(feat):
        fop = feat["op"]
        if fop in ("extrude", "revolve", "sphere", "sweep", "sheet_metal_base"):
            return True
        if fop in ("loft", "helix", "angled", "import_step") and str(feat.get("mode") or "add").lower() not in ("cut", "intersect"):
            return True
        return False

    if norm and not any(_is_base_solid(f) for f in norm):
        _err(errors, "features 至少需要一个基础实体特征（extrude/revolve/sphere/sweep/loft/helix/angled/sheet_metal_base/import_step）")

    # 引用必须指向**前面已经出现**的特征（顺序执行，不能前向引用）
    seen = {}
    for i, f in enumerate(norm):
        for tid in f.get("after", []):
            if tid not in seen:
                _err(errors, f"features[{i}]/{f['id']} 的 after 依赖 {tid} 不在前面")
        ref = f.get("on")
        if ref:
            tid = ref["target"]
            if tid not in seen:
                _err(errors, f"features[{i}]/{f['id']} 引用 {tid}，但它不在前面")
            elif seen[tid] not in ("extrude", "revolve", "sheet_metal_base"):
                _err(errors, f"features[{i}]/{f['id']} 的面引用只能指向 extrude/revolve/sheet_metal_base 特征，"
                             f"{tid} 是 {seen[tid]}")
        if f["op"] == "chamfer":
            tid = f["target"].split(".", 1)[0]
            if tid not in seen:
                _err(errors, f"features[{i}]/{f['id']} 倒角目标 {tid} 不在前面")
        if f["op"] == "pattern":
            for sid in f["source"]:
                if sid not in seen:
                    _err(errors, f"features[{i}]/{f['id']} 阵列种子 {sid} 不在前面")
        if f["op"] == "shell":
            for fref in f.get("open_faces") or []:
                tid = fref["target"]
                if tid not in seen:
                    _err(errors, f"features[{i}]/{f['id']} 抽壳开口面引用 {tid} 不在前面")
            for ft in f.get("face_thicknesses") or []:
                tid = ft["face"]["target"]
                if tid not in seen:
                    _err(errors, f"features[{i}]/{f['id']} 抽壳多厚度面引用 {tid} 不在前面")
        if f["op"] == "mirror":
            mp = f.get("mirror_plane")
            if isinstance(mp, dict) and mp["target"] not in seen:
                _err(errors, f"features[{i}]/{f['id']} 镜像面引用 {mp['target']} 不在前面")
            for sid in f.get("source") or []:
                if sid not in seen:
                    _err(errors, f"features[{i}]/{f['id']} 镜像源特征 {sid} 不在前面")
        if f["op"] in ("subtract_body", "intersect_body"):
            if f.get("target") and f["target"] not in seen:
                _err(errors, f"features[{i}]/{f['id']} 布尔目标实体 {f['target']} 不在前面")
            if f.get("tool") and f["tool"] not in seen:
                _err(errors, f"features[{i}]/{f['id']} 布尔工具实体 {f['tool']} 不在前面")
        seen[f["id"]] = f["op"]

    out["features"] = norm
    out["tolerances"] = _norm_tolerances(errors, instr.get("tolerances") or [])
    out["dimensions"] = _norm_dimensions(errors, instr.get("dimensions") or [])
    out["drawing"] = _norm_drawing(errors, instr.get("drawing"))
    mfg_raw = instr.get("manufacturing")
    if isinstance(mfg_raw, dict):
        out["manufacturing"] = {
            "material": str(mfg_raw.get("material") or "").strip(),
            "drawing_no": str(mfg_raw.get("drawing_no") or "").strip(),
            "heat_treatment": str(mfg_raw.get("heat_treatment") or "").strip(),
            "surface_finish": str(mfg_raw.get("surface_finish") or "").strip(),
            "general_tolerance": str(mfg_raw.get("general_tolerance") or "GB/T 1804-m").strip(),
            "surface_roughness": str(mfg_raw.get("surface_roughness") or "Ra 3.2").strip(),
            "process": str(mfg_raw.get("process") or "CNC 机加工").strip(),
            "revision": str(mfg_raw.get("revision") or "Rev.A").strip(),
            "designer": str(mfg_raw.get("designer") or "AIMR-v3.7").strip(),
            "auto_apply_material": bool(mfg_raw.get("auto_apply_material", True)),
            "auto_custom_props": bool(mfg_raw.get("auto_custom_props", True)),
        }
    if errors:
        raise SchemaError(errors)
    return out


def validate_instruction(instr, *, strict=True):
    """Schema 入口：v1/v1.1（1.0）或 v2 特征树（2.0）；支持全局参数方程自动求值。"""
    if not isinstance(instr, dict):
        raise SchemaError(["指令必须是 JSON 对象"])
    param_meta = None
    work_instr = instr
    if param_eq.has_parametric_content(instr):
        try:
            resolved = param_eq.resolve_parametric_instruction(instr)
        except param_eq.ParametricEquationError as exc:
            raise SchemaError([str(exc)]) from exc
        work_instr = resolved["instruction"]
        param_meta = {
            "params": work_instr.get("params") or param_eq.extract_instruction_params(instr),
            "resolved_params": resolved["resolved_params"],
        }
    version = str(work_instr.get("version", ""))
    out = _validate_v2(work_instr, strict=strict) if version == "2.0" else _validate_v1(work_instr, strict=strict)
    if param_meta is not None:
        if param_meta["params"]:
            out["params"] = param_meta["params"]
        if param_meta["resolved_params"]:
            out["resolved_params"] = param_meta["resolved_params"]
    return out


def profile_bounds(profile: dict):
    """公开接口：返回轮廓 (xmin, ymin, xmax, ymax) mm。"""
    return _profile_bounds(profile)
