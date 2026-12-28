# -*- coding: utf-8 -*-
"""Cross-Platform Zero-COM Anti-Guess Drawing Audit + OpenCASCADE Reconstruction Loop.

Brings AIMR's full anti-guess engineering reconstruction pipeline to macOS, Linux, and
Windows without requiring SolidWorks COM (`sw_solver_calls = 0`):
  1. Rational linear dimension closure & inventory preflight (`drawing_audit.preflight`)
     — blocks CAD execution immediately on missing/underconstrained/contradictory dims.
  2. Parametric OpenCASCADE B-rep build (`occ_builder.build_part_occ`) with SHA-256 receipt.
  3. Independent read-only STEP reopen & B-rep metrology:
       - Tight outer envelope (`dims_mm`)
       - Exact solid body count & analytical B-rep volume (`occ.getMass`)
       - Exact B-rep surface type counts (`planar`/`cylindrical`/`conical`/`spherical`/`toroidal`/`other`)
       - Exact cylindrical face groups (holes + bosses + oblique cylinders) compatible with `validator.match_hole`
       - Exact 3D B-rep ray-solid material intervals (`occ.addLine` + `occ.intersect`) compatible with
         `section_checks.evaluate_group` (`metric='ray_group'`)
  4. Independent requirements evaluation (`drawing_requirements.evaluate_spec`) &
     audit inventory verification (`drawing_audit.verify`).
  5. Optional studio 3D multi-view + cutaway preview PNG / GLB / 3MF (`occ_step_preview`).
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

try:
    from core import (
        drawing_audit,
        drawing_requirements,
        occ_acceptance,
        occ_builder,
        occ_step_preview,
        reconstruction,
        schema,
        section_checks,
    )
except ImportError:
    from src.core import (
        drawing_audit,
        drawing_requirements,
        occ_acceptance,
        occ_builder,
        occ_step_preview,
        reconstruction,
        schema,
        section_checks,
    )


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _surface_kind_from_gmsh(raw_type: str) -> str:
    t = str(raw_type or "").strip().lower()
    if "plane" in t:
        return "planar"
    if "cylinder" in t:
        return "cylindrical"
    if "cone" in t:
        return "conical"
    if "sphere" in t:
        return "spherical"
    if "torus" in t:
        return "toroidal"
    return "other"


def _scan_step_surfaces_and_cylinders(step_path: Path) -> tuple[dict[str, int], list[dict[str, Any]], list[list[float]]]:
    """Independently reopen a STEP file in Gmsh/OCC and extract surface counts, cylinders, and body bboxes."""
    import gmsh

    counts: dict[str, int] = {
        "planar": 0,
        "cylindrical": 0,
        "conical": 0,
        "spherical": 0,
        "toroidal": 0,
        "other": 0,
    }
    body_boxes: list[list[float]] = []

    with occ_builder._OCC_BUILD_LOCK:
        try:
            gmsh.initialize(interruptible=False)
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setNumber("General.Verbosity", 0)
            gmsh.model.add("aimr_audit_scan")
            gmsh.model.occ.importShapes(str(step_path))
            gmsh.model.occ.synchronize()
            for _, vtag in gmsh.model.getEntities(3):
                body_boxes.append([float(v) for v in gmsh.model.getBoundingBox(3, vtag)])
            for _, stag in gmsh.model.getEntities(2):
                kind = _surface_kind_from_gmsh(gmsh.model.getType(2, stag))
                counts[kind] = counts.get(kind, 0) + 1
        finally:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()

    # Reuse independent STEP metrology for merged cylindrical faces (holes + bosses + oblique cylinders)
    meas = occ_acceptance.measure_step_geometry(step_path)
    cylinders: list[dict[str, Any]] = []
    for entry in [*(meas.get("holes") or []), *(meas.get("bosses") or [])]:
        ax_vec = entry.get("axis_vec")
        if not ax_vec:
            ax_name = str(entry.get("axis") or "z").lower()
            ax_vec = {"x": [1.0, 0.0, 0.0], "y": [0.0, 1.0, 0.0], "z": [0.0, 0.0, 1.0]}.get(ax_name, [0.0, 0.0, 1.0])
        origin = entry.get("axis_point") or entry.get("center_mm")
        if not origin or len(origin) != 3:
            # Reconstruct 3D axis point from center_2d + axis span midpoint
            c2 = entry.get("center_2d") or [0.0, 0.0]
            mid = 0.5 * (float(entry.get("span_lo", 0.0)) + float(entry.get("span_hi", 0.0)))
            ax_name = str(entry.get("axis") or "z").lower()
            if ax_name == "x":
                origin = [mid, float(c2[0]), float(c2[1])]
            elif ax_name == "y":
                origin = [float(c2[0]), mid, float(c2[1])]
            else:
                origin = [float(c2[0]), float(c2[1]), mid]
        diam = float(entry.get("diameter_mm") or 0.0)
        if diam > 0.0:
            cylinders.append({
                "axis": [float(v) for v in ax_vec],
                "origin_mm": [float(v) for v in origin],
                "radius_mm": round(diam * 0.5, 6),
                "diameter_mm": round(diam, 6),
                "kind": entry.get("kind", "cylinder"),
            })
    return counts, cylinders, body_boxes, meas


def _make_occ_ray_observer(step_path: Path, body_boxes: list[list[float]]):
    """Build an independent 3D B-rep ray-solid interval observer using exact OpenCASCADE occ.intersect."""

    def observe(origin: list[float], direction: list[float], *, include_hits: bool = False) -> dict[str, Any]:
        import gmsh

        udir = section_checks.unit_vector(direction)
        if len(origin) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in origin):
            raise ValueError("Invalid ray origin")
        orig = [float(v) for v in origin]
        for box in body_boxes:
            if all(box[i] - 1e-4 <= orig[i] <= box[i + 3] + 1e-4 for i in range(3)):
                raise ValueError("Ray origin must be outside each solid envelope")

        # Compute generous ray span guaranteed to pass cleanly past every body
        max_dist = 500.0
        for box in body_boxes:
            for cx in (box[0], box[3]):
                for cy in (box[1], box[4]):
                    for cz in (box[2], box[5]):
                        max_dist = max(max_dist, math.dist(orig, (cx, cy, cz)))
        ray_len = max_dist * 2.0 + 200.0
        end_pt = [orig[i] + udir[i] * ray_len for i in range(3)]

        intervals: list[list[float]] = []
        with occ_builder._OCC_BUILD_LOCK:
            try:
                gmsh.initialize(interruptible=False)
                gmsh.option.setNumber("General.Terminal", 0)
                gmsh.option.setNumber("General.Verbosity", 0)
                gmsh.model.add("aimr_ray_probe")
                gmsh.model.occ.importShapes(str(step_path))
                gmsh.model.occ.synchronize()
                vols = gmsh.model.getEntities(3)
                if not vols:
                    raise ValueError("No solid bodies in reopened STEP")
                p0 = gmsh.model.occ.addPoint(orig[0], orig[1], orig[2])
                p1 = gmsh.model.occ.addPoint(end_pt[0], end_pt[1], end_pt[2])
                ltag = gmsh.model.occ.addLine(p0, p1)
                out_ents, _ = gmsh.model.occ.intersect(
                    [(1, ltag)], vols, removeObject=True, removeTool=False
                )
                gmsh.model.occ.synchronize()

                for edim, etag in out_ents:
                    if edim != 1:
                        continue
                    bdy = gmsh.model.getBoundary([(1, etag)], oriented=False, combined=False)
                    pts: list[list[float]] = []
                    for pdim, ptag in bdy:
                        if pdim == 0:
                            coords = gmsh.model.getValue(0, abs(int(ptag)), [])
                            if len(coords) >= 3:
                                pts.append([float(coords[0]), float(coords[1]), float(coords[2])])
                    if len(pts) < 2:
                        continue
                    dists = [sum((pt[i] - orig[i]) * udir[i] for i in range(3)) for pt in pts]
                    lo, hi = min(dists), max(dists)
                    if hi > lo + 1e-6 and hi > 0.0:
                        intervals.append([round(max(0.0, lo), 6), round(hi, 6)])
            finally:
                if gmsh.isInitialized():
                    gmsh.clear()
                    gmsh.finalize()

        # Merge touching intervals (within 1e-5 mm across internal B-rep seams)
        merged: list[list[float]] = []
        for lo, hi in sorted(intervals):
            if merged and lo <= merged[-1][1] + 1e-5:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])

        return {
            "origin_mm": orig,
            "direction": udir,
            "intersection_count": len(merged) * 2,
            "material_intervals_mm": merged,
        }

    return observe


def _extract_built_feature_ids(instruction: dict[str, Any], warnings: list[str]) -> list[str]:
    """Return feature IDs that actually executed in OCC, excluding any skipped/failed features."""
    warn_blob = "\n".join(str(w) for w in (warnings or []))
    built: list[str] = []
    for feat in instruction.get("features") or []:
        fid = str(feat.get("id") or "").strip()
        if not fid:
            continue
        # If OCC explicitly warned that this feature ID was skipped or failed, exclude it so audit catches it!
        skipped = False
        for w in warnings or []:
            ws = str(w)
            if fid in ws and any(tok in ws.lower() for tok in ("跳过", "skip", "失败", "failed", "不支持", "unsupported")):
                skipped = True
                break
        if not skipped:
            built.append(f"{fid}[OCC]")
    return built


def build_and_audit_reconstruction_occ(
    *,
    batch_path: str | Path | None = None,
    drawing_audit_doc: dict[str, Any] | None = None,
    instruction: dict[str, Any] | None = None,
    requirements: dict[str, Any] | None = None,
    out_dir: str | Path | None = None,
    render_preview: bool = True,
    section_plane: str | None = None,
    section_offset_mm: float | None = None,
    export_glb: bool = False,
    export_3mf: bool = False,
) -> dict[str, Any]:
    """Run the full cross-platform zero-COM anti-guess reconstruction + independent STEP audit loop."""
    part_id = "occ_reconstructed_part"
    loaded_from_batch = False

    if batch_path is not None and str(batch_path).strip():
        bp = reconstruction.workspace_path(str(batch_path))
        batch = reconstruction.load_batch(bp)
        items = batch.get("items") or []
        if not items:
            raise ValueError("BATCH_HAS_NO_ITEMS")
        item = items[0]
        part_id = str(item.get("id") or batch.get("id") or part_id)
        drawing_audit_doc = item.get("drawing_audit")
        instruction = item.get("instruction")
        requirements = item.get("requirements")
        loaded_from_batch = True

    if not isinstance(drawing_audit_doc, dict) or not isinstance(instruction, dict) or not isinstance(requirements, dict):
        raise ValueError("需要提供有效的 batch_path，或同时提供 drawing_audit、instruction 与 requirements 三个对象。")

    # 1. Mandatory Anti-Guess Preflight Gate (blocks BEFORE building CAD!)
    preflight_res = drawing_audit.preflight(drawing_audit_doc, instruction, requirements)
    if not preflight_res.get("ready"):
        return {
            "ok": False,
            "status": "blocked_preflight",
            "part_id": part_id,
            "geometry_verified": False,
            "evidence_kind": "occ_preflight_blocked",
            "loaded_from_batch": loaded_from_batch,
            "preflight": preflight_res,
            "issues": preflight_res.get("issues") or [],
            "sw_solver_calls": 0,
        }

    # 2. Pure OpenCASCADE 3D Build
    validated = schema.validate_instruction(instruction)
    dest_dir = Path(out_dir).resolve() if out_dir else (Path.cwd() / "output" / "occ_reconstructions" / part_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    build_res = occ_builder.build_part_occ(validated, out_dir=dest_dir)
    step_path = Path(build_res["step"]).resolve()
    step_sha256 = _sha256_file(step_path)
    build_warnings = list(build_res.get("warnings") or [])
    built_tree = _extract_built_feature_ids(validated, build_warnings)

    # 3. Independent Read-Only STEP Reopen & B-Rep Metrology
    surface_counts, cylinders, body_boxes, meas = _scan_step_surfaces_and_cylinders(step_path)
    ray_observer = _make_occ_ray_observer(step_path, body_boxes)
    req_eval = drawing_requirements.evaluate_spec(
        requirements,
        dims_mm=meas.get("dims_mm"),
        cylinders=cylinders,
        surfaces_verified=True,
        section_observer=ray_observer,
        volume_mm3=meas.get("volume_mm3"),
        body_count=meas.get("body_count"),
        surface_counts=surface_counts,
    )

    # 4. Full Inventory & Audit Closure Verification
    audit_verify = drawing_audit.verify(
        drawing_audit_doc,
        validated,
        requirements,
        req_eval["checks"],
        built_tree,
    )

    critical_checks = [c for c in req_eval["checks"] if c.get("critical")]
    passed_critical = sum(1 for c in critical_checks if c.get("status") == "passed")
    geometry_verified = bool(
        req_eval.get("ok")
        and req_eval.get("verified")
        and audit_verify.get("geometry_verified")
    )

    # 5. Optional Studio 3D Multi-View + Cutaway Visual Verification Preview
    preview_res: dict[str, Any] | None = None
    if render_preview:
        preview_res = occ_step_preview.render_step_preview(
            step_path,
            out_dir=dest_dir,
            output_name=step_path.stem,
            title=f"{requirements.get('part') or validated.get('name') or part_id} (OCC Audited)",
            section_plane=section_plane,
            section_offset_mm=section_offset_mm,
            export_glb=export_glb,
            export_3mf=export_3mf,
        )

    report = {
        "ok": geometry_verified,
        "status": "passed" if geometry_verified else "needs_review",
        "part_id": part_id,
        "geometry_verified": geometry_verified,
        "evidence_kind": "occ_independent_step_reopen",
        "scope": "nominal_drawing_geometry",
        "loaded_from_batch": loaded_from_batch,
        "step_path": str(step_path),
        "step_sha256": step_sha256,
        "stl_path": str(build_res.get("stl") or ""),
        "preview_png": preview_res.get("preview_png") if preview_res else None,
        "glb_path": preview_res.get("glb_path") if preview_res else None,
        "threemf_path": preview_res.get("threemf_path") if preview_res else None,
        "dims_mm": meas.get("dims_mm"),
        "volume_mm3": meas.get("volume_mm3"),
        "body_count": meas.get("body_count"),
        "surface_counts": surface_counts,
        "critical_checks_passed": passed_critical,
        "critical_checks_total": len(critical_checks),
        "build_warnings": build_warnings,
        "drawing_requirements": req_eval,
        "drawing_audit": audit_verify,
        "sw_solver_calls": 0,
    }
    report_path = dest_dir / f"{step_path.stem}_occ_audit_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    report["report_path"] = str(report_path)
    return report
