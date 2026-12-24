# -*- coding: utf-8 -*-
"""Zero-Quota External .STEP/.STP Importer, B-rep Inspector & Safe Staging (v4.6.0).

Allows engineers to drag-and-drop or upload ANY external ISO 10303-21 (.step / .stp)
model exported from SolidWorks, UG/NX, Creo, CATIA, Fusion, or FreeCAD directly into
the local workbench (zero cloud LLM quota, zero SolidWorks COM calls):
  1. Validates extension, size bound (<= 50 MB), and authentic ISO-10303-21 STEP structure.
  2. Stages safely under `output/imported_steps/IMP_<ts>_<hex>/` so downstream DFM audit,
     A3 production drawing (PDF + editable CAD DXF + A-A section), and factory 6-folder
     release packaging all work seamlessly via `resolve_safe_artifact()`.
  3. Extracts WebGL 3D triangle mesh + B-rep edges (`occ_builder.extract_step_preview_mesh`)
     AND deterministic B-rep feature summary (`occ_acceptance.measure_step_geometry`).
  4. Automatically removes invalid/corrupt staged files if OpenCASCADE finds 0 valid shapes.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from typing import Any
from uuid import uuid4

try:
    from core import app_paths, occ_acceptance, occ_builder
except ImportError:
    from src.core import app_paths, occ_acceptance, occ_builder

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MAX_STEP_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB hard ceiling
_ALLOWED_EXTS = frozenset({".step", ".stp"})
_SAFE_RE = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff.-]+")
_IMPORT_ID_RE = re.compile(r"^IMP_[A-Za-z0-9_-]{6,48}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_stem(filename: str) -> str:
    raw_name = Path(str(filename or "")).name
    stem = Path(raw_name).stem
    clean = _SAFE_RE.sub("_", stem).strip("._")
    return (clean or "Imported_Part")[:64]


def _sha256_bytes(data: bytes) -> str:
    return sha256(data).hexdigest()


def validate_step_upload_payload(filename: str, data: bytes, *, max_bytes: int = MAX_STEP_UPLOAD_BYTES) -> tuple[str, str]:
    """Validate filename extension, byte size, and authentic ISO-10303-21 STEP syntax."""
    raw_name = Path(str(filename or "")).name.strip()
    if not raw_name:
        raise ValueError("请提供有效的 .step 或 .stp 文件名。")
    ext = Path(raw_name).suffix.lower()
    if ext not in _ALLOWED_EXTS:
        raise ValueError(f"仅支持导入 .step / .stp 实体文件，不支持：{ext or '(无扩展名)'}")
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise ValueError("上传的 STEP 文件为空。")
    if len(data) > int(max_bytes):
        raise ValueError(f"STEP 文件体积超限（{len(data) / (1024 * 1024):.1f} MB > {max_bytes / (1024 * 1024):.0f} MB 上限）。")

    head_txt = bytes(data[:4096]).decode("latin-1", errors="ignore")
    tail_txt = bytes(data[-4096:]).decode("latin-1", errors="ignore")
    if "ISO-10303-21;" not in head_txt:
        raise ValueError("文件内容不是合法的 ISO-10303-21 STEP 实体（缺少文件头 ISO-10303-21;）。")
    if "HEADER;" not in head_txt:
        raise ValueError("STEP 文件缺少 HEADER 段，无法导入。")
    full_probe = head_txt if len(data) <= 4096 else (head_txt + "\n" + bytes(data[:65536]).decode("latin-1", errors="ignore"))
    if "DATA;" not in full_probe and "DATA;" not in tail_txt:
        raise ValueError("STEP 文件缺少 DATA 实体段，无法导入。")
    if "END-ISO-10303-21;" not in tail_txt:
        raise ValueError("STEP 文件疑似截断（尾部缺少 END-ISO-10303-21;）。")

    safe_stem = _safe_stem(raw_name)
    return safe_stem, ".step"


def import_external_step_bytes(
    filename: str,
    data: bytes,
    *,
    project_root: Path | None = None,
    max_bytes: int = MAX_STEP_UPLOAD_BYTES,
) -> dict[str, Any]:
    """Safely validate, stage, mesh, and B-rep-inspect an uploaded external .STEP file (zero COM)."""
    safe_stem, safe_ext = validate_step_upload_payload(filename, data, max_bytes=max_bytes)
    root = Path(project_root or PROJECT_ROOT).resolve()
    out_root = app_paths.get_output_root(root, create=True).resolve()

    import_id = f"IMP_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    target_dir = (out_root / "imported_steps" / import_id).resolve()
    if not target_dir.is_relative_to(out_root):
        raise ValueError("非法导入路径。")
    target_dir.mkdir(parents=True, exist_ok=True)
    saved_path = target_dir / f"{safe_stem}{safe_ext}"

    try:
        saved_path.write_bytes(bytes(data))
        mesh = occ_builder.extract_step_preview_mesh(saved_path)
        if int(mesh.get("triangle_count") or 0) <= 0:
            raise ValueError("OpenCASCADE 未在 STEP 文件中检测到有效实体或曲面几何。")

        step_meas: dict[str, Any] | None = None
        try:
            step_meas = occ_acceptance.measure_step_geometry(saved_path)
        except Exception:
            step_meas = None
    except Exception as exc:
        shutil.rmtree(target_dir, ignore_errors=True)
        if isinstance(exc, ValueError):
            raise
        raise ValueError(f"STEP 实体解析失败：{exc}") from exc

    rel_from_out = saved_path.relative_to(out_root).as_posix()
    step_sha = _sha256_bytes(bytes(data))
    bbox = list(mesh.get("dims_mm") or (step_meas.get("dims_mm") if step_meas else [0.0, 0.0, 0.0]))
    bounds = list(mesh.get("bounds_mm") or (step_meas.get("bounds_mm") if step_meas else [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]))

    geom_summary = {
        "body_count": int((step_meas or {}).get("body_count") or mesh.get("solid_count") or 1),
        "dims_mm": [round(float(v), 3) for v in bbox[:3]],
        "bounds_mm": [round(float(v), 3) for v in bounds[:6]],
        "volume_mm3": round(float((step_meas or {}).get("volume_mm3") or 0.0), 2),
        "hole_count": len((step_meas or {}).get("holes") or []),
        "pocket_count": len((step_meas or {}).get("pockets") or []),
        "step_count": len((step_meas or {}).get("bosses") or []),
        "triangle_count": int(mesh.get("triangle_count") or 0),
        "edge_segment_count": int(mesh.get("edge_segment_count") or 0),
    }

    receipt = {
        "import_id": import_id,
        "imported_at": _utc_now(),
        "source_filename": Path(str(filename)).name,
        "part_name": safe_stem,
        "step_path": str(saved_path),
        "step_rel_path": f"output/{rel_from_out}",
        "step_sha256": step_sha,
        "file_bytes": len(data),
        "download_url": f"/api/workbench/imported-steps/{import_id}/step",
        "geometry_summary": geom_summary,
        "sw_solver_calls": 0,
    }
    (target_dir / "import_receipt.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        **receipt,
        "mesh": mesh,
    }


def get_imported_step_path(import_id: str, *, project_root: Path | None = None) -> Path:
    """Safely locate an imported STEP file by strict import_id."""
    iid = str(import_id or "").strip()
    if not _IMPORT_ID_RE.match(iid):
        raise ValueError(f"非法导入编号：{import_id!r}")
    root = Path(project_root or PROJECT_ROOT).resolve()
    base = (app_paths.get_output_root(root) / "imported_steps").resolve()
    idir = (base / iid).resolve()
    if not idir.is_dir() or not idir.is_relative_to(base):
        raise FileNotFoundError(f"未找到导入的 STEP 模型：{iid}")
    steps = sorted(idir.glob("*.step"))
    if not steps:
        raise FileNotFoundError(f"导入目录中缺少 STEP 文件：{iid}")
    return steps[0]
