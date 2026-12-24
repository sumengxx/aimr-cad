# -*- coding: utf-8 -*-
"""Interference triage (intra-group vs cross-group + vendor-baseline diffing) and portable reference auditing.

Codifies lessons from Challenges 02–05:
- Distinguishes intra-subassembly vendor baseline overlaps from true cross-group kinematic collisions.
- Supports strict zero-interference gates (Challenges 01, 03, 04, 05) AND exact baseline diffing
  against known vendor screw/motor overlaps (Challenge 02 Panthera-HT).
- Audits reopened assembly component paths to guarantee 100% self-contained portable packages.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable, Mapping


def normalize_pair_key(comp_a: str, comp_b: str) -> str:
    return " | ".join(sorted((str(comp_a), str(comp_b))))


def default_top_group(instance_name: str) -> str:
    return str(instance_name).split("/")[0]


def classify_interferences(
    raw_items: Iterable[tuple[str, str, float]],
    *,
    top_group_fn: Callable[[str], str] = default_top_group,
) -> dict:
    """Group interference tuples `(comp_a, comp_b, volume_mm3)` into intra-group vs cross-group maps."""
    intra: dict[str, float] = {}
    cross: dict[str, float] = {}
    for comp_a, comp_b, vol_mm3 in raw_items:
        v = float(vol_mm3)
        if v <= 0.0:
            continue
        pair = normalize_pair_key(comp_a, comp_b)
        if top_group_fn(comp_a) == top_group_fn(comp_b):
            intra[pair] = intra.get(pair, 0.0) + v
        else:
            cross[pair] = cross.get(pair, 0.0) + v
    return {
        "intra_group_count": len(intra),
        "cross_group_count": len(cross),
        "intra_group_pairs": {k: round(v, 5) for k, v in sorted(intra.items())},
        "cross_group_pairs": {k: round(v, 5) for k, v in sorted(cross.items())},
        "total_cross_volume_mm3": round(sum(cross.values()), 5),
    }


def audit_interference_against_baseline(
    classified: Mapping,
    *,
    baseline_cross_pairs: Iterable[str] = (),
    allow_intra_group: bool = True,
    max_new_cross_pairs: int = 0,
    nominal_thread_pairs: Mapping[str, float] | None = None,
) -> dict:
    """Evaluate a classified interference report against an optional known vendor baseline."""
    baseline_set = set(baseline_cross_pairs)
    cross_pairs = dict(classified.get("cross_group_pairs") or {})
    intra_pairs = dict(classified.get("intra_group_pairs") or {})
    nominal = {}
    for pair, expected in (nominal_thread_pairs or {}).items():
        measured = cross_pairs.get(pair, intra_pairs.get(pair))
        matches = measured is not None and abs(measured-expected) <= .05
        nominal[pair] = dict(expected_mm3=expected, measured_mm3=measured, passed=matches)
        if matches:
            cross_pairs.pop(pair, None)
            intra_pairs.pop(pair, None)

    new_cross = {k: v for k, v in cross_pairs.items() if k not in baseline_set}
    known_cross = {k: v for k, v in cross_pairs.items() if k in baseline_set}
    passed_cross = len(new_cross) <= max_new_cross_pairs
    passed_intra = allow_intra_group or len(intra_pairs) == 0
    return {
        "passed": bool(passed_cross and passed_intra and all(row["passed"] for row in nominal.values())),
        "new_cross_count": len(new_cross),
        "known_baseline_cross_count": len(known_cross),
        "intra_group_count": len(intra_pairs),
        "intra_group_pairs": intra_pairs,
        "new_cross_pairs": new_cross,
        "known_baseline_cross_pairs": known_cross,
        "total_new_cross_volume_mm3": round(sum(new_cross.values()), 5),
        **({"nominal_thread_overlaps": nominal} if nominal else {}),
    }


def audit_portable_references(
    component_loaded_paths: Iterable[tuple[str, Path | str]],
    package_dir: Path | str,
    *,
    expected_instance_count: int | None = None,
) -> dict:
    """Verify every component loaded during portable reopen resolves strictly inside `package_dir`."""
    pkg = Path(package_dir).resolve()
    rows = [(str(inst), Path(p).resolve()) for inst, p in component_loaded_paths]
    external = [
        {"instance": inst, "loaded_path": str(lp)}
        for inst, lp in rows
        if lp.parent != pkg
    ]
    count_ok = expected_instance_count is None or len(rows) == expected_instance_count
    unique_files = sorted({lp.name for _, lp in rows})
    return {
        "passed": len(external) == 0 and count_ok,
        "instance_count": len(rows),
        "expected_instance_count": expected_instance_count,
        "unique_file_count": len(unique_files),
        "unique_files": unique_files,
        "external_references": external,
    }
