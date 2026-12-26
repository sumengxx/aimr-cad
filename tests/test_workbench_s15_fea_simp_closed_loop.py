"""S15 zero-COM regression: 100% self-contained (zero `output/` or `shapely` dependency) for CI portability."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "plugin/skills/cad-gb-standards-and-verify"
REFERENCE = "references/03_fea_c3d10_and_simp_topology_closed_loop.md"
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core import occ_builder, occ_topology_opt as simp, profile_geometry as profiles  # noqa: E402
from core import workbench_fea_engine as fea  # noqa: E402
from validation import dfm_audit  # noqa: E402

MATERIAL = dict(name="6061-T6", E_mpa=69000.0, nu=0.33, density_kg_m3=2700.0, yield_mpa=276.0)
FORCE = [0.0, -2500.0, 0.0]
THICKNESS = 12.0
NAMES = ["S15_Baseline_Bracket", "S15_SIMP_Topology", "S15_Lightweight_Redesign", "S15_OverThinned_Fail"]
OUTLINE = [[0, 0], [80, 0], [100, 20], [120, 20], [120, 40], [100, 40], [80, 60], [0, 60]]
BORES = [[12, 15], [12, 45], [110, 30]]
PASSIVE = [[0, 0, 0, 20, 60, 12], [100, 20, 0, 120, 40, 12]]
WINDOWS = [[[20, 12], [76, 25], [76, 35], [20, 48]]]
CONTROL = [[[20, 8], [80, 8], [80, 52], [20, 52]]]
RADIUS = 4.0
CUTTER_RADIUS = 3.0
MIN_WALL = 3.0
BC = dict(
    fixed_face="x_min",
    fixed_xyz=True,
    load_face="x_max",
    force_n=FORCE,
    traction="area-weighted +X end face",
    excitation_hz=100.0,
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rounded(points, radius: float) -> dict:
    return dict(type="path", start=points[0], segments=[
        dict(type="line", to=p, fillet_r=radius) for p in points[1:] + points[:1]
    ])


def _instruction(index: int, windows=()) -> dict:
    features = [
        dict(id="F1", op="extrude", plane="front", depth=THICKNESS, profile=_rounded(OUTLINE, RADIUS)),
        dict(id="H1", op="hole", on="F1.top", diameter=10, positions=BORES, through=True),
    ]
    for i, points in enumerate(windows):
        features.append(dict(id=f"C{i+1}", op="cut", on="F1.top", through=True, profile=_rounded(points, RADIUS)))
    return dict(version="2.0", unit="mm", name=NAMES[index], features=features)


def _min_ligament_mm(paths, bores, bore_r: float = 5.0) -> float:
    polys = [np.asarray(profiles.sample_path(p, sagitta=0.005), dtype=float) for p in paths]
    outer, wins = polys[0], polys[1:]

    def _pt_to_segs(pts: np.ndarray, segs: np.ndarray) -> float:
        p0, p1 = segs, np.roll(segs, -1, axis=0)
        v = p1 - p0
        vv = np.sum(v * v, axis=1)
        diff = pts[:, None, :] - p0[None, :, :]
        t = np.clip(np.sum(diff * v[None, :, :], axis=2) / np.maximum(vv[None, :], 1e-18), 0.0, 1.0)
        proj = p0[None, :, :] + t[:, :, None] * v[None, :, :]
        return float(np.min(np.linalg.norm(pts[:, None, :] - proj, axis=2)))

    dists: list[float] = []
    for i, w in enumerate(wins):
        dists.append(min(_pt_to_segs(w, outer), _pt_to_segs(outer, w)))
        for w2 in wins[:i]:
            dists.append(min(_pt_to_segs(w, w2), _pt_to_segs(w2, w)))
    for i, b in enumerate(bores):
        c = np.asarray([b], dtype=float)
        dists.append(_pt_to_segs(c, outer) - bore_r)
        for w in wins:
            dists.append(_pt_to_segs(c, w) - bore_r)
        for b2 in bores[:i]:
            dists.append(float(np.linalg.norm(np.asarray(b, dtype=float) - np.asarray(b2, dtype=float))) - 2.0 * bore_r)
    return min(dists)


def _analyze(directory: Path, index: int, windows=()) -> dict:
    ir = _instruction(index, windows)
    build_dir = directory / f"build_{index}"
    report = occ_builder.build_part_occ(ir, out_dir=build_dir, project_root=directory)
    path = directory / f"{NAMES[index]}.step"
    Path(report["step"]).replace(path)

    step = dfm_audit.audit_step_brep_dfm(path, material=MATERIAL["name"])
    spec = dfm_audit.audit_instruction_dfm(ir, material=MATERIAL["name"])
    paths = [profiles.normalize_path(f["profile"]) for f in ir["features"] if "profile" in f]
    clearance = _min_ligament_mm(paths, BORES, bore_r=5.0)
    area = abs(profiles.signed_area(paths[0])) - sum(abs(profiles.signed_area(p)) for p in paths[1:])
    expected_vol = THICKNESS * (area - len(BORES) * np.pi * 25.0)
    metrics = step["geometry_metrics"]
    if metrics["volumes"] != 1 or metrics["internal_hole_count"] != len(BORES) or abs(expected_vol - metrics["volume_mm3"]) > 0.05:
        raise AssertionError("STEP body, bores or volume differ from input profiles")
    sharp = sum(len(profiles.corner_points(p)) for p in paths[1:])
    dfm_ok = bool(
        step["manufacturing_ready"] and spec["manufacturing_ready"]
        and metrics["concave_sharp_plane_corners"] == 0 and sharp == 0
        and clearance >= MIN_WALL and RADIUS >= CUTTER_RADIUS
    )
    audit = dict(step=step, instruction=spec, score=step["score"], passed=dfm_ok,
                 min_ligament_mm=clearance, mass_kg=expected_vol * MATERIAL["density_kg_m3"] * 1e-9)

    levels = []
    for h in ((4.5, 4.0) if index == 3 else (7.0, 5.5)):
        mesh = fea.mesh_geometry_in_memory(path, h, h_min_mm=3.4, extract_surface_tris=True)
        nodes = mesh["nodes"]
        fixed = np.flatnonzero(np.isclose(nodes[:, 0], 0.0, atol=1e-6))
        loaded = np.flatnonzero(np.isclose(nodes[:, 0], 120.0, atol=1e-6))
        force = fea._apply_distributed_force(nodes, loaded, FORCE, surface_tris=mesh["surface_tris"])
        sol = fea.solve_tet10_elasticity(
            nodes, mesh["tets"], MATERIAL["E_mpa"], MATERIAL["nu"],
            fixed, force, density_kg_m3=MATERIAL["density_kg_m3"], n_modes=3,
        )
        levels.append({k: v for k, v in sol.items() if not k.startswith("_")})

    coarse, fine = levels
    changes = {k: 100.0 * abs(fine[k] - coarse[k]) / fine[k]
               for k in ("max_displacement_exact_mm", "engineering_vm_exact_mpa")}
    refinement = max(fine[k] / coarse[k] for k in ("elements", "dofs"))
    converged = bool(
        refinement >= 1.12 and max(changes.values()) <= fea.CONVERGENCE_TOL_PCT
        and all(lv["equilibrium_rel_err"] <= fea.EQUILIBRIUM_TOL and not lv["negative_jacobians"] for lv in levels)
    )
    modal = fine["modal_analysis"]
    frequencies = [m["frequency_hz_exact"] for m in modal["modes"]]
    modal_passed = bool(len(frequencies) == 3 and frequencies[0] >= 150.0 and all(m["eigen_residual"] < 1e-4 for m in modal["modes"]))
    mass = audit["mass_kg"]
    stress = fine["engineering_vm_exact_mpa"]
    sf = MATERIAL["yield_mpa"] / stress
    stiffness = float(np.dot(FORCE, FORCE) / fine["compliance_nmm"])
    passed = bool(converged and modal_passed and sf >= 2.0 and audit["passed"])
    return dict(
        step_file=path.name, step_sha256=_sha(path), dfm=audit, sw_solver_calls=0,
        boundary_conditions=BC, mass_kg=mass, mesh_levels=levels, mesh_converged=converged,
        refinement_ratio=refinement, changes_pct=changes, equilibrium_residual=fine["equilibrium_rel_err"],
        frequencies_hz=frequencies, modal_passed=modal_passed, max_displacement_mm=fine["max_displacement_exact_mm"],
        engineering_vm_mpa=stress, safety_factor=sf, safety_factor_passed=sf >= 2.0,
        specific_stiffness_n_mm_kg=stiffness / mass,
        failure_reasons=[lbl for lbl, ok in (("mesh/equilibrium", converged), ("modal", modal_passed), ("yield SF < 2", sf >= 2.0), ("DFM", audit["passed"])) if not ok],
        verdict="PASS" if passed else "FAIL",
    )


def _optimize(directory: Path, baseline_step: Path) -> dict:
    topo_dir = directory / "simp_out"
    res = simp.run_topology_optimization_3d(
        name=NAMES[1], step_path=baseline_step, material=MATERIAL["name"],
        grid=[24, 12, 3], volume_fraction=0.50, max_iterations=80, passive_boxes=PASSIVE,
        supports=[dict(face="x_min")], loads=[dict(face="x_max", force_n=FORCE)],
        out_dir=topo_dir, project_root=directory, include_voxel_fields=True,
    )
    out = directory / f"{NAMES[1]}.step"
    Path(res["step"]).replace(out)
    res["input_sha256"] = _sha(baseline_step)
    res["step_file"] = out.name
    res["STRUCTURAL_DISCONNECTED"] = not res["load_support_connected"]
    return res


class S15ClosedLoop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            baseline = _analyze(d, 0)
            topology = _optimize(d, d / baseline["step_file"])
            redesign = _analyze(d, 2, WINDOWS)
            control = _analyze(d, 3, CONTROL)
            for key, row in (("baseline", baseline), ("simp", topology), ("redesign", redesign), ("negative_control", control)):
                if _sha(d / row["step_file"]) != row["step_sha256"]:
                    raise AssertionError(f"STEP hash mismatch for {key}")
            cls.result = dict(
                sw_solver_calls=0,
                baseline=baseline,
                simp=topology,
                redesign=redesign,
                negative_control=control,
                passed=bool(
                    baseline["verdict"] == "PASS" and topology["overall_status"] == "OPTIMIZED_VERIFIED"
                    and redesign["verdict"] == "PASS" and redesign["mass_kg"] / baseline["mass_kg"] <= 0.80
                    and redesign["specific_stiffness_n_mm_kg"] > baseline["specific_stiffness_n_mm_kg"]
                    and control["mesh_converged"] and control["modal_passed"] and not control["safety_factor_passed"]
                ),
            )

    def check_solution(self, row: dict):
        self.assertEqual(row["sw_solver_calls"], 0)
        self.assertTrue(row["mesh_converged"])
        self.assertGreaterEqual(row["refinement_ratio"], 1.12)
        self.assertLessEqual(max(row["changes_pct"].values()), 2.0)
        self.assertEqual(len(row["frequencies_hz"]), 3)
        self.assertGreaterEqual(row["frequencies_hz"][0], 150.0)
        self.assertTrue(row["modal_passed"])
        for level in row["mesh_levels"]:
            self.assertEqual(level["negative_jacobians"], 0)
            self.assertLessEqual(level["free_dof_residual"], 1e-4)
            self.assertLessEqual(level["resultant_residual"], 1e-4)
            self.assertEqual(level["applied_force_sum_n"], [0.0, -2500.0, 0.0])
            self.assertEqual(level["reaction_force_sum_n"], [0.0, 2500.0, 0.0])
            self.assertAlmostEqual(level["modal_analysis"]["consistent_mass_kg"] / row["mass_kg"], 1.0, delta=0.01)
        self.assertAlmostEqual(row["safety_factor"], 276.0 / row["engineering_vm_mpa"])
        self.assertEqual(row["dfm"]["step"]["sw_solver_calls"], 0)
        self.assertEqual(row["dfm"]["step"]["geometry_metrics"]["volumes"], 1)
        self.assertEqual(row["dfm"]["step"]["geometry_metrics"]["internal_hole_count"], 3)

    def test_closed_loop(self):
        d = self.result
        self.assertTrue(d["passed"])
        self.assertEqual(d["sw_solver_calls"], 0)
        b, t, r = d["baseline"], d["simp"], d["redesign"]
        for part in (b, r):
            self.check_solution(part)
            self.assertEqual(part["verdict"], "PASS")
            self.assertGreaterEqual(part["safety_factor"], 2.0)
            self.assertTrue(part["dfm"]["passed"])
            self.assertEqual(part["dfm"]["step"]["fail_count"], 0)
            self.assertEqual(part["dfm"]["step"]["geometry_metrics"]["concave_sharp_plane_corners"], 0)
            self.assertGreaterEqual(part["dfm"]["min_ligament_mm"], 3.0)
        self.assertEqual(b["boundary_conditions"], r["boundary_conditions"])
        self.assertLessEqual(r["mass_kg"] / b["mass_kg"], 0.80)
        self.assertGreater(r["specific_stiffness_n_mm_kg"], b["specific_stiffness_n_mm_kg"])
        self.assertEqual(t["input_sha256"], b["step_sha256"])
        self.assertEqual(t["sw_solver_calls"], 0)
        self.assertTrue(t["converged"])
        self.assertEqual(t["overall_status"], "OPTIMIZED_VERIFIED")
        self.assertFalse(t["STRUCTURAL_DISCONNECTED"])
        self.assertEqual(t["step_body_count"], 1)
        self.assertEqual(t["passive_voxels_requested"], t["passive_voxels"])
        self.assertGreater(t["passive_voxels"], 0)
        self.assertLessEqual(t["equilibrium_residual"], 1e-5)
        self.assertLessEqual(t["binary_equilibrium_residual"], 1e-5)
        self.assertGreater(t["compliance_binary_nmm"], 0.0)
        self.assertGreater(t["stiffness_efficiency_gain"], 1.0)
        self.assertTrue(np.all(np.asarray(t["voxel_fields"]["solid"])[np.asarray(t["voxel_fields"]["passive"])]))

    def test_overthinned_control(self):
        row = self.result["negative_control"]
        self.check_solution(row)
        self.assertEqual(row["boundary_conditions"], self.result["baseline"]["boundary_conditions"])
        self.assertEqual(row["verdict"], "FAIL")
        self.assertFalse(row["safety_factor_passed"])
        self.assertLess(row["safety_factor"], 2.0)
        self.assertGreater(row["engineering_vm_mpa"], 138.0)
        self.assertEqual(row["failure_reasons"], ["yield SF < 2"])

    def test_playbook_reference(self):
        skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        playbook = (SKILL / REFERENCE).read_text(encoding="utf-8")
        self.assertEqual(skill.count(f"]({REFERENCE})"), 1)
        self.assertIn(f"]({REFERENCE})", skill.split("## 6.", 1)[1].split("\n## ", 1)[0])
        for page in (skill, playbook):
            self.assertNotRegex(page, r"(?i)(\b[a-z]:[\\/]|/users/|/home/|file://)")
        for term in ("Rule #6", "6061-T6", "run_fea_c3d10", "run_topology_optimization_3d", "dfm_audit_part"):
            self.assertIn(term, playbook)

    def test_disjoint_paths_are_not_one_connected_body(self):
        mask = np.ones((3, 3, 1), dtype=bool)
        mask[:, 1, :] = False
        _, connected, count, _ = simp._analyze_voxel_connectivity(
            mask, {(0, 0, 0), (0, 2, 0)}, {(2, 0, 0), (2, 2, 0)}
        )
        self.assertEqual(count, 2)
        self.assertFalse(connected)


if __name__ == "__main__":
    unittest.main()
