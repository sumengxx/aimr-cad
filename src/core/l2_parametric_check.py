# -*- coding: utf-8 -*-
"""Standardized L2 Read-Only Parametric Rebuild Verification (consolidated from Challenges 01, 03, 04, 05).

Contract:
1. Record original on-disk SHA-256 before opening.
2. Observe `initial` state (value, volume_mm3, body_count, healthy).
3. Modify parameter to `modified`, force rebuild, observe `changed` state, and validate that the
   edit produced the expected geometric/parameter change.
4. Restore parameter back to `initial`, force rebuild, and observe `restored` state.
5. Verify single valid solid + healthy feature tree in all 3 states, volume restoration within
   `volume_tol_mm3`, and strictly unchanged on-disk SHA-256 (read-only guarantee).
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Callable


def file_sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_readonly_roundtrip(
    path: Path | str,
    read_state_fn: Callable[[], dict[str, Any]],
    apply_value_fn: Callable[[Any], None],
    *,
    initial: Any,
    modified: Any,
    validate_change_fn: Callable[[dict[str, Any], dict[str, Any]], bool],
    volume_tol_mm3: float = 0.1,
    expected_bodies: int = 1,
) -> dict[str, Any]:
    """Run an L2 parametric edit -> rebuild -> restore verification with strict SHA preservation."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"L2 target part missing: {target}")
    orig_sha = file_sha256(target)

    s0 = dict(read_state_fn())
    _assert_valid_state("initial", s0, expected_bodies)

    apply_value_fn(modified)
    s1 = dict(read_state_fn())
    _assert_valid_state("modified", s1, expected_bodies)
    if not validate_change_fn(s0, s1):
        raise RuntimeError(f"L2 modified state failed change validation: initial={s0}, modified={s1}")

    apply_value_fn(initial)
    s2 = dict(read_state_fn())
    _assert_valid_state("restored", s2, expected_bodies)

    dv_restore = abs(float(s2["volume_mm3"]) - float(s0["volume_mm3"]))
    if dv_restore > volume_tol_mm3:
        raise RuntimeError(
            f"L2 restored volume mismatch: initial={s0['volume_mm3']} vs restored={s2['volume_mm3']} "
            f"(delta={dv_restore:.4f} > {volume_tol_mm3} mm3)"
        )

    after_sha = file_sha256(target)
    if after_sha != orig_sha:
        raise RuntimeError(f"L2 read-only test altered file on disk: {orig_sha} -> {after_sha}")

    return {
        "passed": True,
        "file": target.name,
        "sha256": orig_sha,
        "initial_param": initial,
        "modified_param": modified,
        "initial": s0,
        "modified": s1,
        "restored": s2,
        "delta_vol_mm3": round(float(s1["volume_mm3"]) - float(s0["volume_mm3"]), 4),
        "restore_vol_error_mm3": round(dv_restore, 6),
    }


def _assert_valid_state(stage: str, state: dict[str, Any], expected_bodies: int) -> None:
    if not state.get("healthy", False):
        raise RuntimeError(f"L2 feature tree unhealthy at stage '{stage}': {state}")
    bodies = state.get("bodies", state.get("body_count"))
    if bodies != expected_bodies:
        raise RuntimeError(f"L2 body count mismatch at stage '{stage}': got {bodies}, expected {expected_bodies}")
    if "volume_mm3" not in state or float(state["volume_mm3"]) <= 0:
        raise RuntimeError(f"L2 invalid volume at stage '{stage}': {state}")
