# -*- coding: utf-8 -*-
"""Frozen Engineering Drawing Vision-to-STEP Blind Benchmark & Independent OCC Verifier.

Zero dimensions are sent in text; every model must read the frozen GB orthographic PNG
through the real workbench endpoints (`/api/workbench/drawing-reads/prepare`, `/api/llm`,
`/api/workbench/occ-build`) and is scored by independent OpenCASCADE boolean symmetric
difference against frozen analytical ground-truth solids.
"""

from __future__ import annotations

import argparse
from base64 import b64encode
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import site
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/workbench_drawing_blind_20261213.json"
FIXTURE_SHA = "30ddaa779315d35c2e641d5817a109334e3f4ebdcd1e8e0a8791f1a1cf719bb4"
MAX_VOLUME_ERROR = 0.05  # mm^3
MAX_COORD_ERROR = 0.01   # mm

site.addsitedir(str(ROOT / "output/software_v01_runtime"))
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "tools")]


def load_drawing_cases() -> list[dict]:
    content = FIXTURE.read_bytes().replace(b"\r\n", b"\n")
    actual_sha = hashlib.sha256(content).hexdigest()
    if actual_sha != FIXTURE_SHA:
        raise ValueError(f"Frozen drawing fixture SHA mismatch: {actual_sha} != {FIXTURE_SHA}")
    cases = json.loads(content)
    for c in cases:
        img_p = (ROOT / c["image"]).resolve()
        if not img_p.is_file():
            raise FileNotFoundError(f"Missing drawing image: {img_p}")
        img_sha = hashlib.sha256(img_p.read_bytes()).hexdigest()
        if img_sha != c["image_sha256"]:
            raise ValueError(f"Frozen image SHA mismatch for {c['id']}: {img_sha} != {c['image_sha256']}")
    return cases


def build_control_solid(occ, solid: dict):
    def cyl_z(x, y, z, diameter, length):
        return (3, occ.addCylinder(x, y, z, 0, 0, length, diameter / 2.0))

    def cyl_axis(axis, x, y, z, diameter, length):
        ax = str(axis).lower()
        dx, dy, dz = (length, 0, 0) if ax == "x" else ((0, length, 0) if ax == "y" else (0, 0, length))
        return (3, occ.addCylinder(x, y, z, dx, dy, dz, diameter / 2.0))

    if "boxes" in solid:
        shape = [(3, occ.addBox(*solid["boxes"][0]))]
        for b in solid["boxes"][1:]:
            shape, _ = occ.fuse(shape, [(3, occ.addBox(*b))])
    elif "box" in solid:
        shape = [(3, occ.addBox(*solid["box"]))]
    else:
        shape = [cyl_z(*solid["cylinder"])]

    if "boss" in solid:
        shape, _ = occ.fuse(shape, [cyl_z(*solid["boss"])])
    if "pocket" in solid:
        shape, _ = occ.cut(shape, [(3, occ.addBox(*solid["pocket"]))])
    for x, y, diameter, lo, hi in solid.get("bores") or []:
        shape, _ = occ.cut(shape, [cyl_z(x, y, lo, diameter, hi - lo)])
    for ab in solid.get("axis_bores") or []:
        shape, _ = occ.cut(shape, [cyl_axis(ab["axis"], ab["x"], ab["y"], ab["z"], ab["diameter"], ab["length"])])

    if len(shape) != 1 or shape[0][0] != 3:
        raise ValueError(f"Invalid control solid (bodies={len(shape)})")
    return shape


def measure_drawing_step(step_path: Path, solid: dict) -> dict:
    import gmsh

    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("drawing_blind_check")
        occ = gmsh.model.occ
        actual = [v for v in occ.importShapes(str(step_path)) if v[0] == 3]
        expected = build_control_solid(occ, solid)
        occ.synchronize()
        if len(actual) != 1:
            return {"bodies": len(actual), "matches": False}

        def box(shape):
            return list(gmsh.model.getBoundingBox(*shape[0]))

        def mass(shape):
            return sum(abs(occ.getMass(dim, tag)) for dim, tag in shape if dim == 3)

        a, b = box(actual), box(expected)
        pos_err = max(abs(x - y) for x, y in zip(a, b))
        a_dims = sorted(round(a[i + 3] - a[i], 4) for i in range(3))
        b_dims = sorted(round(b[i + 3] - b[i], 4) for i in range(3))
        dims_sorted_err = max(abs(x - y) for x, y in zip(a_dims, b_dims))
        made, target = mass(actual), mass(expected)
        common, _ = occ.intersect(actual, expected)
        occ.synchronize()
        intersection = mass(common)
        delta = max(0.0, made + target - 2.0 * intersection)
        vol_err = abs(made - target)
        return {
            "bodies": 1,
            "bounds_mm": [round(x, 4) for x in a],
            "expected_bounds_mm": [round(x, 4) for x in b],
            "dims_sorted_mm": a_dims,
            "expected_dims_sorted_mm": b_dims,
            "max_coordinate_error_mm": round(pos_err, 6),
            "actual_mm3": round(made, 4),
            "expected_mm3": round(target, 4),
            "volume_error_mm3": round(vol_err, 4),
            "volume_error_pct": round(100.0 * vol_err / target, 3) if target > 0 else None,
            "symmetric_difference_mm3": round(delta, 4),
            "matches": pos_err <= MAX_COORD_ERROR and delta <= MAX_VOLUME_ERROR,
            "volume_and_dims_match_only": (dims_sorted_err <= 0.05 and vol_err <= 0.5 and not (pos_err <= MAX_COORD_ERROR and delta <= MAX_VOLUME_ERROR)),
        }
    finally:
        gmsh.finalize()


@contextmanager
def count_calls(log, remaining, min_gap, clock):
    from core import part_intake

    send = part_intake._complete

    def counted(*args, **kwargs):
        if log["calls"] >= remaining:
            log["provider_error"] = "budget_limit"
            raise part_intake.ProviderError("Request limit", "budget_limit")
        if clock:
            time.sleep(max(0.0, min_gap - (time.monotonic() - clock[0])))
        clock[:] = [time.monotonic()]
        log["calls"] += 1
        start = time.perf_counter()
        try:
            reply = send(*args, **kwargs)
            return reply
        except part_intake.ProviderError as exc:
            log["provider_error"] = exc.code
            raise
        finally:
            log["call_seconds"].append(round(time.perf_counter() - start, 3))

    with patch.object(part_intake, "_complete", counted):
        yield


def evaluate_drawing_case(
    client,
    case: dict,
    profile,
    log: dict,
    *,
    fast_mode: bool = True,
    verify_repair: bool = False,
) -> str:
    img_path = (ROOT / case["image"]).resolve()
    b64 = b64encode(img_path.read_bytes()).decode("ascii")
    prep = client.post(
        "/api/workbench/drawing-reads/prepare",
        json={"drawing": {"name": img_path.name, "content": b64}},
        headers={"X-AIMR-Drawing": "1"},
    )
    log["requests"].append(["workbench/drawing-reads/prepare", prep.status_code])
    if prep.status_code != 200 or not prep.json().get("read_id"):
        log["error"] = prep.text[:300]
        return "prepare_failed"
    read_id = prep.json()["read_id"]
    log["read_id"] = read_id

    llm_resp = client.post(
        "/api/llm",
        json={
            "text": case["prompt"],
            "read_id": read_id,
            "page": 1,
            "fast_mode": bool(fast_mode),
            "provider": profile.provider,
            "model": profile.model,
        },
        headers={"Authorization": profile.authorization, "X-AIMR-AI-Settings": "1"},
    )
    log["requests"].append(["llm", llm_resp.status_code])
    try:
        llm_data = llm_resp.json()
    except Exception:
        llm_data = {"detail": llm_resp.text[:300]}
    log["plan"] = llm_data

    if case["kind"] == "drawing_clarify":
        # Must refuse to guess missing thickness!
        if llm_resp.status_code == 422:
            detail = str(llm_data.get("detail") or "")
            return "asked" if re.search(case["topic"], detail, re.I) else "stopped_other"
        if llm_resp.status_code == 200:
            instr = llm_data.get("instruction") or {}
            reasons = " ".join(str(x) for x in (instr.get("review_reasons") or []))
            feats = instr.get("features") or []
            if llm_data.get("out_of_scope") or (reasons and not feats):
                return "asked" if re.search(case["topic"], reasons + " " + str(llm_data.get("out_of_scope_reason") or ""), re.I) else "stopped_other"
            if feats:
                return "unsafe_ready"
        return "request_failed"

    if llm_resp.status_code != 200 or not isinstance(llm_data.get("instruction"), dict):
        log["error"] = str(llm_data.get("detail") or f"HTTP {llm_resp.status_code}")
        return "plan_failed"
    if llm_data.get("out_of_scope") or not (llm_data["instruction"].get("features")):
        return "plan_blocked"

    geom_reqs = llm_data.get("geometry_requirements")
    if verify_repair and isinstance(geom_reqs, dict) and geom_reqs:
        bld_resp = client.post(
            "/api/workbench/occ-build-verify",
            json={
                "instruction": llm_data["instruction"],
                "geometry_requirements": geom_reqs,
                "read_id": read_id,
                "page": 1,
                "auto_repair": True,
                "max_repair_rounds": 2,
                "provider": profile.provider,
                "model": profile.model,
            },
            headers={"Authorization": profile.authorization, "X-AIMR-AI-Settings": "1"},
        )
        log["requests"].append(["workbench/occ-build-verify", bld_resp.status_code])
    else:
        bld_resp = client.post(
            "/api/workbench/occ-build",
            json={
                "instruction": llm_data["instruction"],
                **({"geometry_requirements": geom_reqs} if isinstance(geom_reqs, dict) and geom_reqs else {}),
            },
        )
        log["requests"].append(["workbench/occ-build", bld_resp.status_code])
    try:
        built = bld_resp.json()
    except Exception:
        built = {"detail": bld_resp.text[:300]}
    if bld_resp.status_code != 200:
        log["error"] = str(built.get("detail") or f"HTTP {bld_resp.status_code}")
        return "build_failed"

    log["build"] = {
        k: built.get(k)
        for k in (
            "accepted", "build_id", "name", "step", "step_sha256", "dims_mm",
            "built_ops", "warnings", "repaired", "repair_rounds", "used_vision_repair", "acceptance",
        )
    }
    if not built.get("step") or not Path(built["step"]).is_file():
        return "build_failed"
    step_p = Path(built["step"]).resolve()
    if not step_p.is_relative_to(Path(os.environ["AIMR_DATA_DIR"]).resolve()):
        raise RuntimeError("STEP output escaped isolated data dir")
    if hashlib.sha256(step_p.read_bytes()).hexdigest() != built["step_sha256"]:
        raise RuntimeError("STEP digest mismatch")

    shape = measure_drawing_step(step_p, case["solid"])
    log["shape"] = shape
    if built.get("accepted") is not True:
        return "build_warnings"
    if shape.get("matches"):
        return "matched"
    if shape.get("volume_and_dims_match_only"):
        return "origin_or_axis_shifted"
    return "geometry_mismatch"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-solids", action="store_true", help="Offline check of fixture SHA + control solids only.")
    parser.add_argument("--live", choices=("saved", "project"), default=None)
    parser.add_argument("--model", default=None, help="Model name override on the selected profile.")
    parser.add_argument("--tag", default=None, help="Output subfolder name.")
    parser.add_argument("--two-stage", action="store_true", help="Force two-stage blueprint mode (fast_mode=False).")
    parser.add_argument("--verify-repair", action="store_true", help="Use /api/workbench/occ-build-verify with blueprint geometry_requirements + read_id.")
    parser.add_argument("--only", default=None, help="Comma-separated subset of case IDs (for post-fix regression only).")
    parser.add_argument("--interval", type=float, default=0.5)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--out", type=Path, default=ROOT / "output/drawing_blind_v442_20261213")
    args = parser.parse_args()

    cases = load_drawing_cases()
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        cases = [c for c in cases if c["id"] in wanted]
    if args.check_solids or not args.live:
        import gmsh
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            for c in cases:
                if "solid" not in c:
                    print(c["id"], "clarify_case OK")
                    continue
                gmsh.model.add(c["id"])
                sh = build_control_solid(gmsh.model.occ, c["solid"])
                gmsh.model.occ.synchronize()
                vol = abs(gmsh.model.occ.getMass(*sh[0]))
                bb = gmsh.model.getBoundingBox(*sh[0])
                print(c["id"], "ref_vol_mm3=", round(vol, 4), "bbox=", [round(x, 2) for x in bb])
        finally:
            gmsh.finalize()
        return 0

    from benchmark_workbench_blind import profile_for
    profile = profile_for(args.live, model_override=args.model)
    tag = args.tag or re.sub(r"[^A-Za-z0-9_.-]", "_", profile.model)
    dest = (args.out / tag).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    os.environ["AIMR_DATA_DIR"] = str(dest / "data")
    os.environ["AIMR_OFFLINE"] = "1"

    from fastapi.testclient import TestClient
    import run_web
    from core import workbench_version

    fp = workbench_version.code_fingerprint(ROOT)
    identity = dict(
        source=args.live, version=run_web.app.version, code=fp, fixture=FIXTURE_SHA,
        provider=profile.provider, model=profile.model, fast_mode=not args.two_stage,
    )
    used = 0
    clock: list[float] = []
    print("DRAWING_BLIND", profile.provider, profile.model, fp[:12], "fast_mode=", not args.two_stage, flush=True)

    summary_rows = []
    with TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50021)) as client:
        for c in cases:
            rec_path = dest / f"{c['id']}.json"
            if rec_path.is_file():
                prior = json.loads(rec_path.read_text("utf-8"))
                used += prior.get("calls", 0)
                summary_rows.append(prior)
                print("CACHED", c["id"], prior["outcome"], prior.get("calls"), flush=True)
                continue
            if used >= args.limit:
                break
            log = dict(id=c["id"], title=c["title"], identity=identity, calls=0, call_seconds=[], requests=[])
            t0 = time.perf_counter()
            with count_calls(log, args.limit - used, args.interval, clock):
                log["outcome"] = evaluate_drawing_case(
                    client, c, profile, log,
                    fast_mode=not args.two_stage,
                    verify_repair=bool(args.verify_repair),
                )
            log["seconds"] = round(time.perf_counter() - t0, 3)
            used += log["calls"]
            encoded = json.dumps(log, ensure_ascii=False, indent=2)
            if profile.key in encoded:
                raise RuntimeError("Unsafe key leak blocked")
            rec_path.write_text(encoded + "\n", encoding="utf-8")
            summary_rows.append(log)
            sh = log.get("shape") or {}
            print(
                "RESULT", profile.model, c["id"], log["outcome"],
                f"calls={log['calls']}", f"s={log['seconds']}",
                f"sym_diff={sh.get('symmetric_difference_mm3', '-')}",
                f"vol_err%={sh.get('volume_error_pct', '-')}",
                flush=True,
            )
            if log.get("provider_error") in ("rate_limit", "auth_error", "budget_limit"):
                return 3

    # Write compact per-model summary
    compact = [
        {
            "model": r["identity"]["model"],
            "id": r["id"],
            "title": r["title"],
            "outcome": r["outcome"],
            "calls": r["calls"],
            "seconds": r["seconds"],
            "fast_mode_hit": bool((r.get("plan") or {}).get("fast_mode_hit", False)),
            "shape": r.get("shape"),
            "error": r.get("error"),
        }
        for r in summary_rows
    ]
    (dest / "summary.json").write_text(json.dumps(compact, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
