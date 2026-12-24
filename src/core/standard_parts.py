"""Zero-COM GB standard-part parametric wizard and part-history snapshot browser."""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote

from core.schema import validate_instruction
from validation.engine import validate_compliance

# GB/T 276-2013 deep-groove ball bearings: code -> (bore d, outer D, width B) in mm.
BEARING_GB276: dict[str, tuple[float, float, float]] = {
    # 60xx series (light, narrow)
    "6000": (10.0, 26.0, 8.0),
    "6001": (12.0, 28.0, 8.0),
    "6002": (15.0, 32.0, 9.0),
    "6003": (17.0, 35.0, 10.0),
    "6004": (20.0, 42.0, 12.0),
    "6005": (25.0, 47.0, 12.0),
    "6006": (30.0, 55.0, 13.0),
    "6007": (35.0, 62.0, 14.0),
    "6008": (40.0, 68.0, 15.0),
    "6009": (45.0, 75.0, 16.0),
    "6010": (50.0, 80.0, 16.0),
    "6011": (55.0, 90.0, 18.0),
    "6012": (60.0, 95.0, 18.0),
    "6013": (65.0, 100.0, 18.0),
    "6014": (70.0, 110.0, 20.0),
    "6015": (75.0, 115.0, 20.0),
    "6016": (80.0, 125.0, 22.0),
    # 62xx series (light)
    "6200": (10.0, 30.0, 9.0),
    "6201": (12.0, 32.0, 10.0),
    "6202": (15.0, 35.0, 11.0),
    "6203": (17.0, 40.0, 12.0),
    "6204": (20.0, 47.0, 14.0),
    "6205": (25.0, 52.0, 15.0),
    "6206": (30.0, 62.0, 16.0),
    "6207": (35.0, 72.0, 17.0),
    "6208": (40.0, 80.0, 18.0),
    "6209": (45.0, 85.0, 19.0),
    "6210": (50.0, 90.0, 20.0),
    "6211": (55.0, 100.0, 21.0),
    "6212": (60.0, 110.0, 22.0),
    "6213": (65.0, 120.0, 23.0),
    "6214": (70.0, 125.0, 24.0),
    "6215": (75.0, 130.0, 25.0),
    "6216": (80.0, 140.0, 26.0),
    # 63xx series (medium)
    "6300": (10.0, 35.0, 11.0),
    "6301": (12.0, 37.0, 12.0),
    "6302": (15.0, 42.0, 13.0),
    "6303": (17.0, 47.0, 14.0),
    "6304": (20.0, 52.0, 15.0),
    "6305": (25.0, 62.0, 17.0),
    "6306": (30.0, 72.0, 19.0),
    "6307": (35.0, 80.0, 21.0),
    "6308": (40.0, 90.0, 23.0),
    "6309": (45.0, 100.0, 25.0),
    "6310": (50.0, 110.0, 27.0),
    "6311": (55.0, 120.0, 29.0),
    "6312": (60.0, 130.0, 31.0),
    "6313": (65.0, 140.0, 33.0),
    "6314": (70.0, 150.0, 35.0),
}

_BEARING_CLEAN = re.compile(r"^\s*(?:GB/T\s*276\s*)?([0-9]{4})(?:[- /]?(?:2RS1?|RS|2RZ|RZ|2Z|ZZ|Z|N|NR|C[2-5]))*\s*$", re.I)
_ALLOWED_HOLE_SPECS = ("M4", "M5", "M6", "M8", "M10", "M12")
_VERSION_DIR = re.compile(r"^v([1-9]\d*)$")
_MAX_HISTORY_JSON_BYTES = 256 * 1024


class WizardError(ValueError):
    """Structured validation error with optional model suggestions."""

    def __init__(self, message: str, *, suggestions: list[str] | None = None):
        super().__init__(message)
        self.suggestions = list(suggestions or [])


def _num(params: dict[str, Any], key: str, label: str, *, low: float = 0.5, high: float = 2000.0) -> float:
    raw = params.get(key)
    if raw is None or raw == "" or isinstance(raw, bool):
        raise WizardError(f"请填写「{label}」。")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise WizardError(f"「{label}」必须是有效数字。") from exc
    if not math.isfinite(val) or val < low or val > high:
        raise WizardError(f"「{label}」需在 {low:g}–{high:g} mm 范围内。")
    return round(val, 4)


def lookup_bearing(code: str) -> dict[str, Any]:
    """Look up GB/T 276 bearing dimensions or return bore-matched suggestions."""
    raw = str(code or "").strip().upper()
    m = _BEARING_CLEAN.match(raw)
    base = m.group(1) if m else re.sub(r"[^0-9]", "", raw)[:4]
    if base in BEARING_GB276:
        d, D, B = BEARING_GB276[base]
        return {"found": True, "code": base, "standard": "GB/T 276-2013", "d": d, "D": D, "B": B, "suggestions": []}
    suggestions = []
    bore_hint = None
    if len(base) == 4 and base.isdigit():
        suffix = base[2:]
        for series in ("60", "62", "63"):
            cand = series + suffix
            if cand in BEARING_GB276:
                suggestions.append(cand)
        if suggestions:
            bore_hint = BEARING_GB276[suggestions[0]][0]
    msg = (
        f"未在 GB/T 276 常用深沟球轴承表查到型号「{raw or '空'}」"
        + (f"（内径 Ø{bore_hint:g} mm 常用标准型号为 {' / '.join(suggestions)}）" if suggestions else "（支持 6000–6016、6200–6216、6300–6314）")
        + "；可改选标准型号，或填写自定义 d/D/B 生成装配包络。"
    )
    return {"found": False, "code": base or raw, "message": msg, "suggestions": suggestions, "bore_hint": bore_hint}


def wizard_catalog() -> dict[str, Any]:
    """Return wizard definitions and GB/T 276 lookup table for the frontend."""
    return {
        "bearings": [
            {"code": code, "d": dims[0], "D": dims[1], "B": dims[2]}
            for code, dims in BEARING_GB276.items()
        ],
        "wizards": [
            {
                "id": "bearing",
                "name": "深沟球轴承包络 (GB/T 276)",
                "note": "输入标准型号（如 6206、6212、6308）自动查表，或自定义 d/D/B。生成装配包络件（精确内/外径与宽度，不含滚珠保持架）。",
                "defaults": {"code": "6212", "d": "", "D": "", "B": ""},
            },
            {
                "id": "stepped_shaft",
                "name": "三段阶梯轴",
                "note": "快速生成三段同轴阶梯轴（如轴承位 + 齿轮位 + 轴伸），生成后可继续在特征树加倒角/键槽。",
                "defaults": {"name": "三段阶梯轴", "d1": 40, "l1": 25, "d2": 30, "l2": 45, "d3": 20, "l3": 30},
            },
            {
                "id": "flanged_bushing",
                "name": "带法兰轴套 / 导套",
                "note": "法兰止口 + 轴套筒体 + 贯穿内孔，适用于导套、轴承座衬套与限位套。",
                "defaults": {"name": "带法兰轴套", "flange_d": 56, "flange_t": 8, "body_d": 36, "body_l": 28, "bore_d": 20},
            },
            {
                "id": "keyed_hub",
                "name": "带键槽轮毂 / 联轴器套",
                "note": "圆柱轮毂 + 中心孔 + 平键槽（贯穿切除），自动校核最小残余壁厚。",
                "defaults": {"name": "带键槽轮毂", "outer_d": 60, "length": 36, "bore_d": 25, "key_w": 8, "key_depth": 3.3},
            },
            {
                "id": "ribbed_bracket",
                "name": "L 型带安装孔支座",
                "note": "底板 + 立板 + 2 处国标安装通孔，自动检查孔位与立板避让距离。",
                "defaults": {"name": "L型安装支座", "width": 80, "base_len": 64, "base_t": 10, "wall_h": 48, "wall_t": 10, "hole_spec": "M8", "hole_span": 48},
            },
        ],
    }


def generate_wizard_instruction(kind: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Generate a validated Schema v2 instruction for a common mechanical part."""
    p = params if isinstance(params, dict) else {}
    notes: list[str] = []

    if kind == "bearing":
        custom_dims = any(p.get(k) not in (None, "") for k in ("d", "D", "B"))
        code_raw = str(p.get("code") or "").strip()
        if custom_dims:
            d = _num(p, "d", "内径 d", low=3, high=500)
            D = _num(p, "D", "外径 D", low=8, high=1000)
            B = _num(p, "B", "宽度 B", low=2, high=300)
            label = re.sub(r"[^A-Za-z0-9_-]", "", code_raw.upper()) or f"{d:g}x{D:g}x{B:g}"
            summary = f"自定义轴承包络 {label}：内径 Ø{d:g} × 外径 Ø{D:g} × 宽 {B:g} mm"
            notes.append("按自定义包络尺寸生成（非国标查表）；仅用于装配占空与定位参考，不含滚珠和保持架。")
        else:
            info = lookup_bearing(code_raw)
            if not info["found"]:
                raise WizardError(info["message"], suggestions=info["suggestions"])
            d, D, B = info["d"], info["D"], info["B"]
            label = info["code"]
            summary = f"GB/T 276 深沟球轴承 {label} 包络：内径 Ø{d:g} × 外径 Ø{D:g} × 宽 {B:g} mm"
            notes.append(f"尺寸取自 GB/T 276-2013（{label}）；为装配包络简化件，不含滚珠与保持架。")
        if D <= d + 4:
            raise WizardError(f"外径 D（{D:g} mm）需至少比内径 d（{d:g} mm）大 4 mm。")
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"深沟球轴承_{label}_包络",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(D / 2.0, 4)}, "depth": B},
                {"id": "H1", "op": "hole", "type": "simple", "on": "F1.top",
                 "diameter": d, "positions": [[0, 0]], "through": True},
            ],
        }
    elif kind == "stepped_shaft":
        name = str(p.get("name") or "三段阶梯轴").strip()[:60] or "三段阶梯轴"
        d1, l1 = _num(p, "d1", "第 1 段直径", low=4, high=500), _num(p, "l1", "第 1 段长度", low=2, high=1000)
        d2, l2 = _num(p, "d2", "第 2 段直径", low=4, high=500), _num(p, "l2", "第 2 段长度", low=2, high=1000)
        d3, l3 = _num(p, "d3", "第 3 段直径", low=4, high=500), _num(p, "l3", "第 3 段长度", low=2, high=1000)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": name,
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(d1 / 2.0, 4)}, "depth": l1},
                {"id": "F2", "op": "extrude", "on": "F1.top",
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(d2 / 2.0, 4)}, "depth": l2},
                {"id": "F3", "op": "extrude", "on": "F2.top",
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(d3 / 2.0, 4)}, "depth": l3},
            ],
        }
        summary = f"{name}：Ø{d1:g}×{l1:g} + Ø{d2:g}×{l2:g} + Ø{d3:g}×{l3:g} mm（总长 {round(l1 + l2 + l3, 3):g} mm）"
    elif kind == "flanged_bushing":
        name = str(p.get("name") or "带法兰轴套").strip()[:60] or "带法兰轴套"
        flange_d = _num(p, "flange_d", "法兰外径", low=10, high=800)
        flange_t = _num(p, "flange_t", "法兰厚度", low=2, high=200)
        body_d = _num(p, "body_d", "筒体外径", low=6, high=600)
        body_l = _num(p, "body_l", "筒体长度", low=2, high=500)
        bore_d = _num(p, "bore_d", "中心孔径", low=2, high=500)
        if not (bore_d + 2 <= body_d and body_d + 2 <= flange_d):
            raise WizardError("需满足：中心孔径 + 2 ≤ 筒体外径，且筒体外径 + 2 ≤ 法兰外径。")
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": name,
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(flange_d / 2.0, 4)}, "depth": flange_t},
                {"id": "F2", "op": "extrude", "on": "F1.top",
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(body_d / 2.0, 4)}, "depth": body_l},
                {"id": "H1", "op": "hole", "type": "simple", "on": "F2.top",
                 "diameter": bore_d, "positions": [[0, 0]], "through": True},
            ],
        }
        summary = f"{name}：法兰 Ø{flange_d:g}×{flange_t:g}、筒体 Ø{body_d:g}×{body_l:g}、通孔 Ø{bore_d:g} mm"
    elif kind == "keyed_hub":
        name = str(p.get("name") or "带键槽轮毂").strip()[:60] or "带键槽轮毂"
        outer_d = _num(p, "outer_d", "轮毂外径", low=14, high=800)
        length = _num(p, "length", "轮毂长度", low=5, high=500)
        bore_d = _num(p, "bore_d", "轴孔直径", low=6, high=500)
        key_w = _num(p, "key_w", "键槽宽度", low=2, high=100)
        key_depth = _num(p, "key_depth", "键槽深度 t2", low=1, high=60)
        if bore_d >= outer_d - 4:
            raise WizardError("轮毂外径需至少比轴孔直径大 4 mm。")
        if key_w >= bore_d * 0.85:
            raise WizardError("键槽宽度过大，需小于轴孔直径的 85%。")
        remaining_wall = outer_d / 2.0 - (bore_d / 2.0 + key_depth)
        if remaining_wall < 2.0:
            raise WizardError(f"键槽顶部剩余壁厚仅 {remaining_wall:.2f} mm，需至少保留 2 mm。")
        slot_h = round(bore_d / 2.0 + key_depth, 4)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": name,
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(outer_d / 2.0, 4)}, "depth": length},
                {"id": "H1", "op": "hole", "type": "simple", "on": "F1.top",
                 "diameter": bore_d, "positions": [[0, 0]], "through": True},
                {"id": "C1", "op": "cut", "on": "F1.top",
                 "profile": {"type": "rect", "x": round(-key_w / 2.0, 4), "y": 0, "w": key_w, "h": slot_h},
                 "through": True},
            ],
        }
        summary = f"{name}：外径 Ø{outer_d:g} × 长 {length:g}、轴孔 Ø{bore_d:g}、键槽宽 {key_w:g} × 深 {key_depth:g} mm"
    elif kind == "ribbed_bracket":
        name = str(p.get("name") or "L型安装支座").strip()[:60] or "L型安装支座"
        width = _num(p, "width", "支座宽度", low=24, high=1000)
        base_len = _num(p, "base_len", "底板长度", low=24, high=1000)
        base_t = _num(p, "base_t", "底板厚度", low=3, high=200)
        wall_h = _num(p, "wall_h", "立板高度", low=10, high=800)
        wall_t = _num(p, "wall_t", "立板厚度", low=3, high=200)
        hole_span = _num(p, "hole_span", "两孔中心距", low=10, high=960)
        hole_spec = str(p.get("hole_spec") or "M8").strip().upper()
        if hole_spec not in _ALLOWED_HOLE_SPECS:
            raise WizardError(f"安装孔规格需为 {' / '.join(_ALLOWED_HOLE_SPECS)}。")
        if wall_t >= base_len - 16:
            raise WizardError("底板长度需比立板厚度至少多 16 mm，以留出安装孔区。")
        if hole_span >= width - 16:
            raise WizardError("两孔中心距过大，需至少比支座宽度小 16 mm。")
        hx1 = round((width - hole_span) / 2.0, 4)
        hx2 = round((width + hole_span) / 2.0, 4)
        hy = round(wall_t + (base_len - wall_t) / 2.0, 4)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": name,
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": width, "h": base_len}, "depth": base_t},
                {"id": "F2", "op": "extrude", "on": "F1.top",
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": width, "h": wall_t}, "depth": wall_h},
                {"id": "H1", "op": "hole", "type": "simple", "on": "F1.top",
                 "spec": hole_spec, "positions": [[hx1, hy], [hx2, hy]], "through": True},
            ],
        }
        summary = f"{name}：底板 {width:g}×{base_len:g}×{base_t:g}、立板高 {wall_h:g}×厚 {wall_t:g}、2×{hole_spec}（孔距 {hole_span:g} mm）"
    else:
        raise WizardError(f"不支持的参数向导类型：{kind}")

    validate_instruction(instr)
    comp = validate_compliance(instr)
    return {
        "kind": kind,
        "summary": summary,
        "notes": notes,
        "instruction": instr,
        "compliance_ok": comp.ok,
        "compliance_text": comp.format_text(),
    }


def _safe_history_root(output_root: Path) -> Path:
    return (Path(output_root).resolve() / "history").resolve()


def _safe_part_dir(history_root: Path, part_name: str) -> Path:
    if not part_name or "/" in part_name or "\\" in part_name or part_name in (".", "..") or ".." in part_name:
        raise ValueError("零件历史目录名无效。")
    candidate = history_root / part_name
    resolved = candidate.resolve()
    if resolved.parent != history_root or not resolved.is_dir() or candidate.is_symlink():
        raise FileNotFoundError("未找到对应零件的历史记录。")
    return resolved


def _history_sldprt_url(output_root: Path, part_dir: Path, version_dir: Path) -> tuple[bool, str | None]:
    for item in version_dir.iterdir():
        if item.is_file() and not item.is_symlink() and item.suffix.lower() == ".sldprt":
            rel = item.resolve().relative_to(output_root.resolve()).as_posix()
            encoded = "/".join(quote(seg, safe="") for seg in rel.split("/"))
            return True, f"/output/{encoded}"
    return False, None


def list_part_history(output_root: Path, *, limit: int = 40) -> list[dict[str, Any]]:
    """List saved output/history/<part>/vN snapshots newest-first (zero COM)."""
    history_root = _safe_history_root(output_root)
    if not history_root.is_dir():
        return []
    parts: list[dict[str, Any]] = []
    for part_dir in history_root.iterdir():
        try:
            if not part_dir.is_dir() or part_dir.is_symlink() or part_dir.resolve().parent != history_root:
                continue
            versions = []
            newest_mtime = 0.0
            for vdir in part_dir.iterdir():
                m = _VERSION_DIR.match(vdir.name)
                if not m or not vdir.is_dir() or vdir.is_symlink():
                    continue
                instr_path = vdir / "instruction.json"
                if not instr_path.is_file() or instr_path.is_symlink() or instr_path.stat().st_size > _MAX_HISTORY_JSON_BYTES:
                    continue
                mtime = instr_path.stat().st_mtime
                newest_mtime = max(newest_mtime, mtime)
                feat_count = None
                schema_ver = None
                try:
                    data = json.loads(instr_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        schema_ver = str(data.get("version") or ("1.0" if "base_feature" in data else "?"))
                        if isinstance(data.get("features"), list):
                            feat_count = len(data["features"])
                except (OSError, ValueError):
                    pass
                val_ok = None
                val_path = vdir / "validation.json"
                if val_path.is_file() and not val_path.is_symlink() and val_path.stat().st_size <= _MAX_HISTORY_JSON_BYTES:
                    try:
                        vdata = json.loads(val_path.read_text(encoding="utf-8"))
                        if isinstance(vdata, dict) and isinstance(vdata.get("ok"), bool):
                            val_ok = vdata["ok"]
                    except (OSError, ValueError):
                        pass
                has_sldprt, sldprt_url = _history_sldprt_url(output_root, part_dir, vdir)
                versions.append({
                    "version": vdir.name,
                    "num": int(m.group(1)),
                    "updated": round(mtime, 3),
                    "schema_version": schema_ver,
                    "feature_count": feat_count,
                    "validation_ok": val_ok,
                    "has_sldprt": has_sldprt,
                    "sldprt_url": sldprt_url,
                })
            if not versions:
                continue
            versions.sort(key=lambda row: row["num"], reverse=True)
            parts.append({
                "name": part_dir.name,
                "updated": round(newest_mtime, 3),
                "version_count": len(versions),
                "latest_version": versions[0]["version"],
                "versions": versions[:20],
            })
        except (OSError, RuntimeError, ValueError):
            continue
    parts.sort(key=lambda row: (row["updated"], row["name"]), reverse=True)
    return parts[:limit]


def load_part_history_version(output_root: Path, part_name: str, version: str) -> dict[str, Any]:
    """Load one saved history snapshot's instruction.json safely."""
    history_root = _safe_history_root(output_root)
    part_dir = _safe_part_dir(history_root, part_name)
    if not _VERSION_DIR.match(str(version or "")):
        raise ValueError("版本号格式无效（应为 v1、v2 等）。")
    vdir = part_dir / version
    resolved_vdir = vdir.resolve()
    if resolved_vdir.parent != part_dir or not resolved_vdir.is_dir() or vdir.is_symlink():
        raise FileNotFoundError("未找到对应历史版本。")
    instr_path = resolved_vdir / "instruction.json"
    if not instr_path.is_file() or instr_path.is_symlink() or instr_path.stat().st_size > _MAX_HISTORY_JSON_BYTES:
        raise FileNotFoundError("该版本缺少可读的 instruction.json。")
    instruction = json.loads(instr_path.read_text(encoding="utf-8"))
    if not isinstance(instruction, dict):
        raise ValueError("历史指令文件格式无效。")
    has_sldprt, sldprt_url = _history_sldprt_url(output_root, part_dir, resolved_vdir)
    return {
        "name": part_name,
        "version": version,
        "updated": round(instr_path.stat().st_mtime, 3),
        "has_sldprt": has_sldprt,
        "sldprt_url": sldprt_url,
        "instruction": instruction,
    }
