# -*- coding: utf-8 -*-
"""SolidWorks 2020–2025 EN/ZH Multi-Version Compatibility Layer (v4.0-M4, Zero COM).

Provides authoritative multi-version discovery, bilingual/localized datum & template
resolution, and API capability gating across SolidWorks 2020 (v28) through 2025 (v33)
in both Chinese Simplified (zh-CN) and English (en-US) installations — with zero COM calls.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Any


SW_TLB_LIBID = "83A33D31-27C5-11CE-BFD4-00400513BB57"

SUPPORTED_SW_VERSIONS: dict[int, dict[str, Any]] = {
    2020: {"year": 2020, "major": 28, "progid": "SldWorks.Application.28", "sheet_metal_create_def": False},
    2021: {"year": 2021, "major": 29, "progid": "SldWorks.Application.29", "sheet_metal_create_def": False},
    2022: {"year": 2022, "major": 30, "progid": "SldWorks.Application.30", "sheet_metal_create_def": True},
    2023: {"year": 2023, "major": 31, "progid": "SldWorks.Application.31", "sheet_metal_create_def": True},
    2024: {"year": 2024, "major": 32, "progid": "SldWorks.Application.32", "sheet_metal_create_def": True},
    2025: {"year": 2025, "major": 33, "progid": "SldWorks.Application.33", "sheet_metal_create_def": True},
}

MAJOR_TO_YEAR: dict[int, int] = {info["major"]: year for year, info in SUPPORTED_SW_VERSIONS.items()}
SUPPORTED_YEARS: tuple[int, ...] = tuple(sorted(SUPPORTED_SW_VERSIONS.keys()))
SUPPORTED_LOCALES: tuple[str, ...] = ("zh-CN", "en-US")

PLANE_ALIASES: dict[str, tuple[str, ...]] = {
    "front": ("Front Plane", "前视基准面", "前基准面", "Front", "Plan de face", "Ebene vorne", "正面"),
    "top": ("Top Plane", "上视基准面", "上基准面", "Top", "Plan de dessus", "Ebene oben", "平面"),
    "right": ("Right Plane", "右视基准面", "右基准面", "Right", "Plan de droite", "Ebene rechts", "右面"),
}

_PLANE_INDEX_FALLBACK: dict[str, int] = {"front": 0, "top": 1, "right": 2}
_PLANE_HINTS: dict[str, tuple[str, ...]] = {
    "front": ("front", "前视", "前基准", "正面"),
    "top": ("top", "上视", "上基准", "平面"),
    "right": ("right", "右视", "右基准", "右面"),
}

FEATURE_NAME_ALIASES: dict[str, tuple[str, ...]] = {
    "boss_extrude": ("Boss-Extrude", "凸台-拉伸", "Extrude"),
    "cut_extrude": ("Cut-Extrude", "切除-拉伸", "Extrude-Cut"),
    "revolve": ("Revolve", "旋转"),
    "cut_revolve": ("Cut-Revolve", "切除-旋转"),
    "sheet_metal": ("Sheet-Metal", "钣金"),
    "base_flange": ("Base-Flange", "基体法兰"),
    "flat_pattern": ("Flat-Pattern", "平板型式"),
    "fillet": ("Fillet", "圆角"),
    "chamfer": ("Chamfer", "倒角"),
    "hole_wizard": ("Hole", "异型孔向导", "孔"),
}

_MARKER_MAJOR_RE = re.compile(r"x0x(\d{2})x0\.py$", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(202[0-9])\b")
_MAJOR_DOT_RE = re.compile(r"^\s*(\d{2})(?:\.(\d+))?(?:\.(\d+))?\s*$")


def parse_sw_version(raw: str | int | None) -> dict[str, Any]:
    """Parse a SolidWorks year (`2024`), internal major (`32`, `32.2.0`), path, or gen_py marker."""
    if raw is None:
        return {"year": None, "major": None, "sp": None, "supported": False, "source": ""}
    text = str(raw).strip()
    if not text:
        return {"year": None, "major": None, "sp": None, "supported": False, "source": ""}

    # 1. gen_py marker filename (e.g. ...x0x32x0.py)
    m_mark = _MARKER_MAJOR_RE.search(text)
    if m_mark:
        major = int(m_mark.group(1))
        year = MAJOR_TO_YEAR.get(major)
        return {
            "year": year,
            "major": major,
            "sp": None,
            "supported": year in SUPPORTED_SW_VERSIONS,
            "source": text,
        }

    # 2. Explicit 4-digit release year (e.g. "SOLIDWORKS 2023" or "2025")
    m_year = _YEAR_RE.search(text)
    if m_year:
        year = int(m_year.group(1))
        info = SUPPORTED_SW_VERSIONS.get(year)
        return {
            "year": year,
            "major": info["major"] if info else (year - 1992),
            "sp": None,
            "supported": info is not None,
            "source": text,
        }

    # 3. Internal COM major.minor.sp string (e.g. "32.2.0" or "28")
    m_dot = _MAJOR_DOT_RE.match(text)
    if m_dot:
        major = int(m_dot.group(1))
        sp = int(m_dot.group(2)) if m_dot.group(2) is not None else None
        year = MAJOR_TO_YEAR.get(major)
        return {
            "year": year,
            "major": major,
            "sp": sp,
            "supported": year in SUPPORTED_SW_VERSIONS,
            "source": text,
        }

    return {"year": None, "major": None, "sp": None, "supported": False, "source": text}


def capabilities_for_major(major: int | None) -> dict[str, Any]:
    """Return verified SolidWorks API capability flags for a given internal major version (28–33)."""
    m = int(major) if isinstance(major, int) else None
    year = MAJOR_TO_YEAR.get(m) if m is not None else None
    in_range = m is not None and 28 <= m <= 33
    return {
        "major": m,
        "year": year,
        "supported_range": "2020-2025 (major 28-33)",
        "in_supported_range": in_range,
        "mass_property_v2_si_units": True,
        "sheet_metal_create_definition": bool(m is None or m >= 30),
        "sheet_metal_legacy_fallback": True,
        "bilateral_dimension_tolerance": True,
        "bilingual_en_zh_planes": True,
        "opencascade_zero_com_fallback": True,
    }


def resolve_plane_name(available_planes: list[str] | tuple[str, ...], which: str = "front") -> str:
    """Resolve canonical datum plane ('front'|'top'|'right') across EN, ZH, DE, FR, JA templates."""
    planes = [str(p) for p in (available_planes or []) if str(p).strip()]
    if not planes:
        raise ValueError("模型中没有任何基准面（RefPlane）")
    key = str(which or "front").strip().lower()
    if key not in PLANE_ALIASES:
        key = "front"

    # 1. Exact bilingual/localized alias match
    aliases = PLANE_ALIASES[key]
    for cand in planes:
        if cand in aliases:
            return cand

    # 2. Case-insensitive alias or keyword substring match
    aliases_low = {a.casefold() for a in aliases}
    for cand in planes:
        if cand.casefold() in aliases_low:
            return cand
    hints = _PLANE_HINTS[key]
    for cand in planes:
        low = cand.casefold()
        if any(h in low for h in hints):
            return cand

    # 3. SolidWorks invariant creation order fallback (0=Front, 1=Top, 2=Right)
    idx = _PLANE_INDEX_FALLBACK[key]
    return planes[idx] if idx < len(planes) else planes[0]


def _extract_exe_from_local_server(raw_cmd: str) -> str:
    exe = str(raw_cmd or "").strip()
    if not exe:
        return ""
    if exe.startswith('"'):
        end = exe.find('"', 1)
        return exe[1:end] if end > 1 else exe.strip('"')
    idx = exe.lower().find(".exe")
    return exe[: idx + 4] if idx != -1 else exe


def _probe_registry_installations() -> list[dict[str, Any]]:
    if os.name != "nt":
        return []
    import winreg

    found: list[dict[str, Any]] = []
    seen_tlbs: set[str] = set()

    progids: list[tuple[str, int | None]] = [("SldWorks.Application", None)]
    for year in reversed(SUPPORTED_YEARS):
        info = SUPPORTED_SW_VERSIONS[year]
        progids.append((info["progid"], year))

    for progid, hint_year in progids:
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{progid}\CLSID") as k1:
                clsid, _ = winreg.QueryValueEx(k1, "")
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\LocalServer32") as k2:
                raw, _ = winreg.QueryValueEx(k2, "")
            exe = _extract_exe_from_local_server(str(raw or ""))
            if not exe:
                continue
            tlb = (Path(exe).parent / "sldworks.tlb").resolve()
            key = str(tlb).casefold()
            if tlb.is_file() and key not in seen_tlbs:
                seen_tlbs.add(key)
                parsed = parse_sw_version(str(tlb))
                year = hint_year or parsed["year"]
                major = SUPPORTED_SW_VERSIONS[year]["major"] if year in SUPPORTED_SW_VERSIONS else parsed["major"]
                found.append({
                    "source": f"registry:{progid}",
                    "tlb_path": str(tlb),
                    "install_dir": str(tlb.parent),
                    "year": year,
                    "major": major,
                })
        except OSError:
            continue
    return found


def discover_sw_installations(*, extra_roots: list[Path | str] | None = None) -> list[dict[str, Any]]:
    """Discover installed SolidWorks 2020–2025 type libraries without starting COM."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(tlb_cand: Path, source: str, year_hint: int | None = None) -> None:
        try:
            rp = tlb_cand.resolve()
        except OSError:
            return
        if not rp.is_file():
            return
        k = str(rp).casefold()
        if k in seen:
            return
        seen.add(k)
        parsed = parse_sw_version(str(rp))
        yr = year_hint or parsed["year"]
        maj = SUPPORTED_SW_VERSIONS[yr]["major"] if yr in SUPPORTED_SW_VERSIONS else parsed["major"]
        found.append({
            "source": source,
            "tlb_path": str(rp),
            "install_dir": str(rp.parent),
            "year": yr,
            "major": maj,
        })

    # 1. Explicit AIMR_SW_TLB override
    override = (os.environ.get("AIMR_SW_TLB") or "").strip().strip('"')
    if override:
        _add(Path(override), "env:AIMR_SW_TLB")

    # 2. Windows Registry (default + versioned SldWorks.Application.28..33)
    for rec in _probe_registry_installations():
        k = rec["tlb_path"].casefold()
        if k not in seen:
            seen.add(k)
            found.append(rec)

    # 3. Standard multi-version install directories on C:, D:, E: + optional extra roots
    cand_dirs: list[tuple[Path, int | None]] = []
    for er in (extra_roots or []):
        cand_dirs.append((Path(er), None))
    for drive in ("C:", "D:", "E:"):
        cand_dirs.append((Path(f"{drive}/Program Files/SOLIDWORKS Corp/SOLIDWORKS"), None))
        for yr in reversed(SUPPORTED_YEARS):
            cand_dirs.append((Path(f"{drive}/Program Files/SOLIDWORKS Corp/SOLIDWORKS {yr}"), yr))
            cand_dirs.append((Path(f"{drive}/SOLIDWORKS {yr}"), yr))
    cand_dirs.append((Path(r"D:\solidworks\SOLIDWORKS (2)"), None))

    for d, yr_hint in cand_dirs:
        _add(d / "sldworks.tlb", "filesystem", yr_hint)

    # Keep AIMR_SW_TLB / default registry first, then newest known year
    def _sort_key(item: dict[str, Any]) -> tuple[int, int]:
        prio = 0 if item["source"] == "env:AIMR_SW_TLB" else (
            1 if item["source"] == "registry:SldWorks.Application" else 2
        )
        return (prio, -(item["year"] or 0))

    found.sort(key=_sort_key)
    return found


def discover_sw_tlb_multiversion() -> str:
    """Return the best discovered `sldworks.tlb` path across SW 2020–2025, or default path."""
    override = (os.environ.get("AIMR_SW_TLB") or "").strip().strip('"')
    if override and os.path.isfile(override):
        return override
    installs = discover_sw_installations()
    if installs:
        return installs[0]["tlb_path"]
    return override or r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\sldworks.tlb"


def find_best_gen_py_marker(gen_dir: Path, *, preferred_major: int | None = None) -> Path | None:
    """Find the best SolidWorks `gen_py` makepy module across SW 2020–2025."""
    if not gen_dir.is_dir():
        return None
    if preferred_major is not None:
        exact = gen_dir / f"{SW_TLB_LIBID}x0x{int(preferred_major)}x0.py"
        if exact.is_file():
            return exact
    matches = list(gen_dir.glob(f"{SW_TLB_LIBID}x*.py"))
    if not matches:
        return None

    def _major_num(p: Path) -> int:
        parsed = parse_sw_version(p.name)
        return int(parsed["major"] or 0)

    matches.sort(key=_major_num, reverse=True)
    return matches[0]


def discover_template_dirs(*, extra_roots: list[Path | str] | None = None) -> list[Path]:
    """Discover SolidWorks template directories across 2025 -> 2020 (both EN & ZH)."""
    dirs: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        try:
            rp = p.resolve()
        except OSError:
            return
        if not rp.is_dir():
            return
        k = str(rp).casefold()
        if k not in seen:
            seen.add(k)
            dirs.append(rp)

    env_dir = (os.environ.get("AIMR_SW_TEMPLATE_DIR") or "").strip().strip('"')
    if env_dir:
        _add(Path(env_dir))

    for er in (extra_roots or []):
        _add(Path(er))

    prog_data = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    for base_name in ("SolidWorks", "SOLIDWORKS"):
        sw_base = prog_data / base_name
        if not sw_base.is_dir():
            continue
        for yr in reversed(SUPPORTED_YEARS):
            _add(sw_base / f"SOLIDWORKS {yr}" / "templates")
            _add(sw_base / f"SOLIDWORKS {yr}" / "lang" / "chinese-simplified" / "Tutorial")
            _add(sw_base / f"SOLIDWORKS {yr}" / "lang" / "english" / "Tutorial")
        # Any other versioned directory under ProgramData\SolidWorks
        for child in sorted(sw_base.glob("SOLIDWORKS*"), reverse=True):
            _add(child / "templates")

    return dirs


def _rank_drawing_template(path: Path, paper: str) -> tuple[int, int]:
    """Rank `.drwdot` templates for a given paper ('A3'|'A4'), preferring GB then ISO then ANSI."""
    name = path.name.lower()
    p_low = paper.lower()  # 'a3' or 'a4'
    has_paper = p_low in name
    if name == f"gb_{p_low}.drwdot":
        return (0, len(name))
    if has_paper and "gb" in name:
        return (1, len(name))
    if has_paper and "iso" in name:
        return (2, len(name))
    if has_paper and ("ansi" in name or "din" in name or "jis" in name):
        return (3, len(name))
    if has_paper:
        return (4, len(name))
    if "gb" in name or "工程图" in name or "drawing" in name:
        return (5, len(name))
    return (6, len(name))


def discover_drawing_template(
    paper: str = "A4",
    *,
    template_dirs: list[Path | str] | None = None,
) -> Path | None:
    """Locate the best A4/A3 `.drwdot` template across SW 2020–2025 EN/ZH installations."""
    p = str(paper or "A4").upper()
    if p not in ("A3", "A4"):
        raise ValueError(f"不支持的图幅 {paper!r}，只支持 A4/A3")
    dirs = [Path(d) for d in template_dirs] if template_dirs is not None else discover_template_dirs()
    candidates: list[Path] = []
    for d in dirs:
        if d.is_dir():
            candidates.extend(fp for fp in d.glob("*.drwdot") if fp.is_file())
    if not candidates:
        return None
    candidates.sort(key=lambda fp: (_rank_drawing_template(fp, p), str(fp).casefold()))
    return candidates[0]


def inspect_solidworks_compatibility(project_root: Path | str | None = None) -> dict[str, Any]:
    """Return a zero-COM multi-version EN/ZH SolidWorks compatibility summary."""
    root = Path(project_root or Path(__file__).resolve().parents[2]).resolve()
    installs = discover_sw_installations()
    gen_dir = root / "gen_py"
    marker = find_best_gen_py_marker(gen_dir)
    marker_info = parse_sw_version(marker.name) if marker else {"year": None, "major": None}

    primary_year = (installs[0]["year"] if installs else None) or marker_info["year"]
    primary_major = (installs[0]["major"] if installs else None) or marker_info["major"]
    tpl_dirs = discover_template_dirs()
    a3_tpl = discover_drawing_template("A3", template_dirs=tpl_dirs)
    a4_tpl = discover_drawing_template("A4", template_dirs=tpl_dirs)

    return {
        "ok": True,
        "sw_solver_calls": 0,
        "supported_years": list(SUPPORTED_YEARS),
        "supported_locales": list(SUPPORTED_LOCALES),
        "detected_count": len(installs),
        "detected_installations": installs,
        "active_tlb": installs[0]["tlb_path"] if installs else None,
        "gen_py_marker": marker.name if marker else None,
        "detected_year": primary_year,
        "detected_major": primary_major,
        "template_dirs": [str(d) for d in tpl_dirs],
        "drawing_templates": {
            "A3": str(a3_tpl) if a3_tpl else None,
            "A4": str(a4_tpl) if a4_tpl else None,
        },
        "capabilities": capabilities_for_major(primary_major),
        "plane_aliases_count": {k: len(v) for k, v in PLANE_ALIASES.items()},
    }
