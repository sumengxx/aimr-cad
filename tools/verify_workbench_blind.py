"""Reopen exported STEP and compare material in the fixed design coordinates.
No AI, workbench builder, meshed approximation or native CAD is used here.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

from benchmark_workbench_blind import FIXTURE_SHA, ROOT, load_cases, resolve_fixture

MAX_VOLUME_ERROR = 0.05  # mm³, numerical comparison only
MAX_COORD_ERROR = 0.01   # mm


def reference(occ, solid):
    def cylinder(x, y, z, diameter, length):
        return (3, occ.addCylinder(x, y, z, 0, 0, length, diameter / 2))

    shape = ([(3, occ.addBox(*solid["box"]))] if "box" in solid
             else [cylinder(*solid["cylinder"])])
    if "boss" in solid:
        shape, _ = occ.fuse(shape, [cylinder(*solid["boss"])])
    if "pocket" in solid:
        shape, _ = occ.cut(shape, [(3, occ.addBox(*solid["pocket"]))])
    for x, y, diameter, lo, hi in solid["bores"]:
        shape, _ = occ.cut(shape, [cylinder(x, y, lo, diameter, hi - lo)])
    if len(shape) != 1 or shape[0][0] != 3:
        raise ValueError("Invalid control solid")
    return shape


def measure(path, solid):
    import gmsh
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("offline_step_check")
        occ = gmsh.model.occ
        actual = [v for v in occ.importShapes(str(path)) if v[0] == 3]
        expected = reference(occ, solid)
        occ.synchronize()
        if len(actual) != 1:
            return {"bodies": len(actual), "matches": False}

        def box(shape):
            return list(gmsh.model.getBoundingBox(*shape[0]))

        def mass(shape):
            return sum(abs(occ.getMass(dim, tag)) for dim, tag in shape if dim == 3)

        a, b = box(actual), box(expected)
        pos_err = max(abs(x - y) for x, y in zip(a, b))
        made, target = mass(actual), mass(expected)
        common, _ = occ.intersect(actual, expected)
        occ.synchronize()
        intersection = mass(common)
        if (not all(math.isfinite(x) for x in (*a, *b, made, target, intersection))
                or min(made, target) <= 0 or intersection > min(made, target) + 1e-6):
            raise ValueError("Invalid geometric comparison")
        delta = max(0, made + target - 2 * intersection)
        return {
            "bodies": 1, "bounds_mm": [round(x, 5) for x in a],
            "expected_bounds_mm": [round(x, 5) for x in b],
            "max_coordinate_error_mm": round(pos_err, 6),
            "actual_mm3": round(made, 6), "expected_mm3": round(target, 6),
            "symmetric_difference_mm3": round(delta, 6),
            "matches": pos_err <= MAX_COORD_ERROR and delta <= MAX_VOLUME_ERROR,
        }
    finally:
        gmsh.finalize()


def verify(root, cases, fixture_sha=FIXTURE_SHA):
    rows = []
    # Support standard sources ("local", "saved", "project") AND custom multi-model tag subdirectories!
    std = ("local", "saved", "project")
    extra = sorted(
        d.name for d in root.iterdir()
        if d.is_dir() and d.name not in std and any((d / (c["id"] + ".json")).is_file() for c in cases)
    ) if root.is_dir() else []
    for source in (*std, *extra):
        folder = root / source
        for case in cases:
            path = folder / (case["id"] + ".json")
            if not path.exists():
                continue
            logs = [json.loads(p.read_text("utf-8")) for p in (path, path.with_suffix(".retry.json")) if p.is_file()]
            data = logs[-1]
            if any(r["identity"]["fixture"] != fixture_sha or r["identity"] != data["identity"]
                   or r["id"] != case["id"] for r in logs):
                raise ValueError(f"Case binding mismatch: {path}")
            build = data.get("build") or {}
            row = dict(source=source, id=case["id"], outcome=data["outcome"], model=data["identity"]["model"],
                       fingerprint=data["identity"]["code"], calls=sum(r["calls"] for r in logs),
                       seconds=round(sum(sum(r["call_seconds"]) for r in logs), 3),
                       errors=[r["provider_error"] for r in logs if r.get("provider_error")],
                       repaired=bool(build.get("repaired", False)),
                       repair_rounds=int(build.get("repair_rounds", 0)))
            init_att = build.get("initial_attempt") if isinstance(build.get("initial_attempt"), dict) else None
            if init_att and init_att.get("step") and "solid" in case:
                init_step = Path(init_att["step"]).resolve()
                if init_step.is_file() and init_step.is_relative_to(folder.resolve()):
                    row["initial_accepted"] = bool(init_att.get("accepted"))
                    row["initial_failure_codes"] = [
                        f.get("code") for f in ((init_att.get("acceptance") or {}).get("failures") or [])
                    ]
                    row["initial_shape"] = measure(init_step, case["solid"])
            if data["outcome"] == "exported":
                step = Path(build["step"]).resolve()
                if not step.is_relative_to(folder.resolve()) or hashlib.sha256(step.read_bytes()).hexdigest() != build["step_sha256"]:
                    raise ValueError(f"STEP binding mismatch: {path}")
                row["step"] = step.relative_to(root.resolve()).as_posix()
                row["step_sha256"] = build["step_sha256"]
                row["shape"] = measure(step, case["solid"])
                row["outcome"] = "matched" if row["shape"]["matches"] else "geometry_mismatch"
            rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--round", type=int, choices=(1, 2), default=1)
    parser.add_argument("--fixture", type=Path, default=None)
    parser.add_argument("--fixture-sha", default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    fixture_path, fixture_sha = resolve_fixture(args.round, args.fixture, args.fixture_sha)
    root = args.out or (ROOT / ("output/blind_r2_v442_20261213" if args.round == 2 else "output/blind_v441_20261213"))
    rows = verify(root, load_cases(fixture_path, fixture_sha), fixture_sha=fixture_sha)
    for row in rows:
        print(row["source"], row["id"], row["outcome"], row["calls"], row["seconds"],
              row.get("shape", {}).get("symmetric_difference_mm3", "-"),
              f"repaired={row['repaired']}({row['repair_rounds']})", row["errors"])
    (root / "geometry.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
