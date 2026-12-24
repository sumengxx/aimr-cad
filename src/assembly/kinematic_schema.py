# -*- coding: utf-8 -*-
"""Declarative schema and pre-CAD dimension-chain validator for multi-group kinematic assemblies.

Codifies lessons from Challenges 01–05:
- Hierarchical rigid subassemblies (`Stationary`, `Rotating`, `Moving`, `Link0..Link6`) rather than
  flat top-level lock mates.
- Pre-CAD dimension-chain closure checks (e.g., CNC rail chain 55+30=85 vs screw chain 28+32+25=85)
  catch vertical/axial stack-up errors before launching SolidWorks.
- Explicit mate specs referencing `fast_face_selector` (`plane`, `cylinder`, `sphere`).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from assembly.fast_face_selector import IDENTITY_TRANSFORM

VALID_MATE_TYPES = frozenset({"coincident", "concentric", "parallel", "distance", "angle"})
VALID_FACE_KINDS = frozenset({"plane", "cylinder", "sphere"})


class KinematicSpecError(ValueError):
    """Raised when a declarative kinematic assembly specification fails validation."""


def _validate_transform(tf: Any, label: str) -> list[float]:
    if tf is None:
        return list(IDENTITY_TRANSFORM)
    if not isinstance(tf, (list, tuple)) or len(tf) != 16:
        raise KinematicSpecError(f"{label}: transform must be a 16-float list, got {type(tf).__name__}")
    out = [float(v) for v in tf]
    if not all(math.isfinite(v) for v in out):
        raise KinematicSpecError(f"{label}: transform contains non-finite value")
    return out


def evaluate_stackup_checks(
    checks: list[dict[str, Any]], *, raise_on_failure: bool = True,
) -> list[dict[str, Any]]:
    """Evaluate pre-CAD dimension-chain closure checks (`sum(lhs_terms) == sum(rhs_terms)` within `tol_mm`)."""
    results = []
    for idx, chk in enumerate(checks):
        name = str(chk.get("name") or f"stackup_{idx}")
        lhs = sum(float(v) for v in chk.get("lhs_mm", ()))
        rhs = sum(float(v) for v in chk.get("rhs_mm", ()))
        tol = float(chk.get("tol_mm", 1e-4))
        err = abs(lhs - rhs)
        passed = err <= tol
        row = {
            "name": name,
            "lhs_mm": round(lhs, 6),
            "rhs_mm": round(rhs, 6),
            "error_mm": round(err, 6),
            "tol_mm": tol,
            "passed": passed,
        }
        results.append(row)
        if not passed and raise_on_failure:
            raise KinematicSpecError(
                f"Stack-up check '{name}' failed before CAD: lhs={lhs:.4f} mm vs rhs={rhs:.4f} mm "
                f"(error={err:.4f} mm > tol={tol} mm)"
            )
    return results


def _validate_face_ref(ref: Any, aliases: set[str], label: str) -> dict[str, Any]:
    if not isinstance(ref, dict):
        raise KinematicSpecError(f"{label}: face reference must be a dict")
    comp = str(ref.get("component") or "").strip()
    if not comp:
        raise KinematicSpecError(f"{label}: missing component alias")
    root_alias = comp.split("/")[0]
    if root_alias not in aliases:
        raise KinematicSpecError(f"{label}: unknown component alias {root_alias!r} (known: {sorted(aliases)})")
    kind = str(ref.get("kind") or "").lower()
    if kind not in VALID_FACE_KINDS:
        raise KinematicSpecError(f"{label}: unsupported face kind {kind!r}; expected {sorted(VALID_FACE_KINDS)}")
    out = dict(ref)
    out["component"] = comp
    out["kind"] = kind
    return out


def validate_kinematic_spec(
    spec: dict[str, Any],
    *,
    source_dirs: list[Path | str] | None = None,
    check_files: bool = False,
) -> dict[str, Any]:
    """Validate and normalize a declarative rigid-subassembly + kinematic-motion assembly spec."""
    if not isinstance(spec, dict):
        raise KinematicSpecError("Specification must be a dict")
    name = str(spec.get("name") or "").strip()
    if not name:
        raise KinematicSpecError("Specification missing non-empty 'name'")
    top_asm = str(spec.get("top_assembly") or f"{name}.SLDASM").strip()
    if not top_asm.lower().endswith(".sldasm"):
        raise KinematicSpecError(f"top_assembly must end with .SLDASM: {top_asm!r}")

    subassemblies = spec.get("subassemblies") or []
    top_parts = spec.get("top_parts") or []
    if not subassemblies and not top_parts:
        raise KinematicSpecError("Assembly must declare at least one subassembly or top_part")

    aliases: set[str] = set()
    fixed_count = 0
    referenced_parts: set[str] = set()
    norm_subs = []
    for i, sub in enumerate(subassemblies):
        alias = str(sub.get("alias") or "").strip()
        sfile = str(sub.get("file") or "").strip()
        if not alias or alias in aliases:
            raise KinematicSpecError(f"subassemblies[{i}]: missing or duplicate alias {alias!r}")
        if not sfile.lower().endswith(".sldasm"):
            raise KinematicSpecError(f"subassemblies[{i}]: file must end with .SLDASM: {sfile!r}")
        parts = sub.get("parts") or []
        if not parts:
            raise KinematicSpecError(f"subassemblies[{i}] ({alias}): must contain at least one part")
        norm_parts = []
        for j, p in enumerate(parts):
            pfile = str(p.get("file") or "").strip()
            if not pfile.lower().endswith(".sldprt"):
                raise KinematicSpecError(f"subassemblies[{i}].parts[{j}]: must be .SLDPRT: {pfile!r}")
            referenced_parts.add(pfile)
            norm_parts.append({
                "file": pfile,
                "alias": str(p.get("alias") or Path(pfile).stem),
                "pose": _validate_transform(p.get("pose"), f"{alias}.parts[{j}]"),
            })
        is_fixed = bool(sub.get("fixed", False))
        if is_fixed:
            fixed_count += 1
        aliases.add(alias)
        norm_subs.append({
            "alias": alias,
            "file": sfile,
            "fixed": is_fixed,
            "pose": _validate_transform(sub.get("pose"), f"subassemblies[{i}]"),
            "parts": norm_parts,
        })

    norm_top_parts = []
    for i, tp in enumerate(top_parts):
        alias = str(tp.get("alias") or "").strip()
        pfile = str(tp.get("file") or "").strip()
        if not alias or alias in aliases:
            raise KinematicSpecError(f"top_parts[{i}]: missing or duplicate alias {alias!r}")
        if not pfile.lower().endswith(".sldprt"):
            raise KinematicSpecError(f"top_parts[{i}]: file must end with .SLDPRT: {pfile!r}")
        is_fixed = bool(tp.get("fixed", False))
        if is_fixed:
            fixed_count += 1
        aliases.add(alias)
        referenced_parts.add(pfile)
        norm_top_parts.append({
            "alias": alias,
            "file": pfile,
            "fixed": is_fixed,
            "pose": _validate_transform(tp.get("pose"), f"top_parts[{i}]"),
        })

    if fixed_count < 1:
        raise KinematicSpecError("At least one subassembly or top_part must be fixed=True to ground the assembly")

    # Validate mates
    norm_mates = []
    for i, m in enumerate(spec.get("mates") or ()):
        mtype = str(m.get("type") or "").lower()
        if mtype not in VALID_MATE_TYPES:
            raise KinematicSpecError(f"mates[{i}]: invalid type {mtype!r}; expected {sorted(VALID_MATE_TYPES)}")
        ref_a = _validate_face_ref(m.get("a"), aliases, f"mates[{i}].a")
        ref_b = _validate_face_ref(m.get("b"), aliases, f"mates[{i}].b")
        if ref_a["component"].split("/")[0] == ref_b["component"].split("/")[0]:
            raise KinematicSpecError(f"mates[{i}]: cannot mate a top-level group to itself ({ref_a['component']})")
        row: dict[str, Any] = {
            "name": str(m.get("name") or f"mate_{i}"),
            "type": mtype,
            "a": ref_a,
            "b": ref_b,
            "flip": bool(m.get("flip", False)),
        }
        if mtype == "distance":
            if "distance_mm" not in m:
                raise KinematicSpecError(f"mates[{i}]: distance mate requires distance_mm")
            row["distance_mm"] = float(m["distance_mm"])
        elif mtype == "angle":
            if "angle_deg" not in m:
                raise KinematicSpecError(f"mates[{i}]: angle mate requires angle_deg")
            row["angle_deg"] = float(m["angle_deg"])
        norm_mates.append(row)

    # Validate pre-CAD dimension-chain stack-up checks
    stackup_results = evaluate_stackup_checks(list(spec.get("stackup_checks") or ()))

    # Validate motion poses
    norm_poses = []
    for i, mp in enumerate(spec.get("motion_poses") or ()):
        label = str(mp.get("label") or f"pose_{i}")
        targets = mp.get("targets") or {}
        if not isinstance(targets, dict) or not targets:
            raise KinematicSpecError(f"motion_poses[{i}] ({label}): requires non-empty targets dict")
        norm_targets = {}
        for k, tf in targets.items():
            if k not in aliases:
                raise KinematicSpecError(f"motion_poses[{i}] ({label}): unknown target alias {k!r}")
            norm_targets[k] = _validate_transform(tf, f"motion_poses[{i}].targets[{k}]")
        driver = str(mp.get("driver") or next(iter(norm_targets)))
        if driver not in norm_targets:
            raise KinematicSpecError(f"motion_poses[{i}] ({label}): driver {driver!r} must be in targets")
        norm_poses.append({
            "label": label,
            "driver": driver,
            "targets": norm_targets,
            "check_interference": bool(mp.get("check_interference", True)),
            "pose_tol": float(mp.get("pose_tol", 1e-4)),
            "position_tol_mm": float(mp.get("position_tol_mm", 0.02)),
        })

    # Cosmetic threads use smooth shank and pilot diameters. Their nominal overlap
    # must be declared between two exact leaf instances and remains volume-checked.
    leaf_aliases = {item["alias"] for item in norm_top_parts}
    leaf_aliases.update(f"{sub['alias']}/{child['alias']}" for sub in norm_subs for child in sub["parts"])
    overlaps = []
    pairs = set()
    definitions = spec.get("nominal_thread_overlaps", [])
    if not isinstance(definitions, list) or len(definitions) > 128:
        raise KinematicSpecError("nominal_thread_overlaps must be a list of at most 128 leaf pairs")
    for row in definitions:
        if not isinstance(row, dict) or set(row) != {"a", "b", "diameter_mm", "pilot_mm", "length_mm"}:
            raise KinematicSpecError("A nominal thread overlap requires two leaf aliases and three dimensions")
        a, b = row["a"], row["b"]
        if any(not isinstance(alias, str) or alias not in leaf_aliases for alias in (a, b)) or a == b:
            raise KinematicSpecError("A nominal thread overlap must match two distinct leaf aliases")
        pair = tuple(sorted((a, b)))
        if pair in pairs:
            raise KinematicSpecError("A nominal thread overlap pair can be declared once")
        values = [row[key] for key in ("diameter_mm", "pilot_mm", "length_mm")]
        if any(type(v) not in (int, float) or not 0 < v <= 100 for v in values) or values[1] >= values[0]:
            raise KinematicSpecError("A nominal thread overlap requires 0 < pilot < diameter and positive length")
        diameter, pilot, length = values
        overlaps.append({**row, "expected_mm3": math.pi*(diameter**2-pilot**2)*length/4})
        pairs.add(pair)

    # Optional on-disk check for all referenced .SLDPRT files
    resolved_files: dict[str, str] = {}
    if check_files:
        search_dirs = [Path(d).resolve() for d in (source_dirs or ())]
        if not search_dirs:
            raise KinematicSpecError("check_files=True requires non-empty source_dirs")
        for pfile in sorted(referenced_parts):
            found = next((d / pfile for d in search_dirs if (d / pfile).is_file()), None)
            if found is None:
                raise KinematicSpecError(f"Referenced part not found in source_dirs: {pfile}")
            resolved_files[pfile] = str(found)

    return {
        "name": name,
        "top_assembly": top_asm,
        "subassemblies": norm_subs,
        "top_parts": norm_top_parts,
        "mates": norm_mates,
        "stackup_checks": stackup_results,
        "motion_poses": norm_poses,
        "nominal_thread_overlaps": overlaps,
        "referenced_parts": sorted(referenced_parts),
        "resolved_files": resolved_files,
        "total_leaf_instances": sum(len(s["parts"]) for s in norm_subs) + len(norm_top_parts),
    }
