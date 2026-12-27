"""Zero-COM Unit Tests & Benchmarks for v3.5.0:
  1. C3D10 Consistent-Mass 3D Structural Modal Eigenvalue Solver (vs exact Euler-Bernoulli beam).
  2. Modal Resonance Avoidance Gate (rpm / excitation_hz / min_natural_freq_hz -> passed vs failed).
  3. Autonomous 3D FEA-Driven Redesign Loop (multi-fidelity calibration -> jump to stiffer candidate -> passed).
  4. Autonomous Physics-Scaled Escalation Synthesis (single thin initial sweep -> auto-synthesize C_FEA2_* -> passed).
  5. Honest `infeasible_after_fea` Termination (impossible load + strict mass cap -> never relaxes limits).
  6. Level 1 + FastAPI REST `/fea-redesign-loop` end-to-end closed-loop with modal & trajectory in M5 report.
"""

from __future__ import annotations

import math
from pathlib import Path
import site
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from fastapi.testclient import TestClient

import run_web
from core import (
    workbench_case_design as case_design,
    workbench_fea_engine as fea_engine,
    workbench_language_design as wld,
)


def _export_parametric_l_bracket_step(
    path: Path,
    *,
    plate_t: float,
    rib_t: float,
    width: float = 80.0,
    arm_len: float = 95.0,
    wall_h: float = 95.0,
) -> Path:
    import gmsh

    with fea_engine._GMSH_LOCK:
        try:
            gmsh.initialize(interruptible=False)
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("param_l_bracket")
            wall = gmsh.model.occ.addBox(0.0, 0.0, 0.0, float(plate_t), float(wall_h), float(width))
            arm = gmsh.model.occ.addBox(0.0, 0.0, 0.0, float(arm_len), float(plate_t), float(width))
            tools = [(3, arm)]
            if float(rib_t) > 0.5:
                rib = gmsh.model.occ.addBox(
                    float(plate_t),
                    float(plate_t),
                    float(width) * 0.5 - float(rib_t) * 0.5,
                    float(arm_len) * 0.58,
                    float(wall_h) * 0.58,
                    float(rib_t),
                )
                tools.append((3, rib))
            fused, _ = gmsh.model.occ.fuse([(3, wall)], tools)
            hole = gmsh.model.occ.addCylinder(float(arm_len) - 15.0, -2.0, float(width) * 0.5, 0.0, float(plate_t) + 4.0, 0.0, 6.0)
            gmsh.model.occ.cut(fused, [(3, hole)])
            gmsh.model.occ.synchronize()
            gmsh.write(str(path))
        finally:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
    return path


def _export_box_step(path: Path, lx: float, ly: float, lz: float) -> Path:
    import gmsh

    with fea_engine._GMSH_LOCK:
        try:
            gmsh.initialize(interruptible=False)
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("beam")
            gmsh.model.occ.addBox(0.0, 0.0, 0.0, lx, ly, lz)
            gmsh.model.occ.synchronize()
            gmsh.write(str(path))
        finally:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
    return path


def _parametric_bracket_part_builder(instr: dict, out_dir: Path, draw_part: bool = False) -> dict:
    """Zero-COM parametric part builder that exports an actual OCC .STEP matching the candidate's plate_t & rib_t."""
    out_dir.mkdir(parents=True, exist_ok=True)
    # Extract plate_t and rib_t directly from the Schema v2 features!
    feats = instr.get("features") or []
    plate_t = 10.0
    rib_t = 0.0
    width = 80.0
    arm_len = 95.0
    wall_h = 95.0
    for f in feats:
        if f.get("id") == "F1" and f.get("op") == "extrude":
            width = float(f.get("depth") or 80.0)
            pts = (f.get("profile") or {}).get("points") or []
            if len(pts) >= 5:
                xs = [float(p[0]) for p in pts]
                ys = [float(p[1]) for p in pts]
                arm_len = max(xs)
                wall_h = max(ys)
                # Inner corner point has (plate_t, plate_t)
                inner = [p for p in pts if 0.5 < float(p[0]) < arm_len - 0.5 and 0.5 < float(p[1]) < wall_h - 0.5]
                if inner:
                    plate_t = float(inner[0][0])
        elif f.get("op") == "rib":
            rib_t = float(f.get("thickness") or 8.0)
        elif f.get("op") == "extrude" and f.get("id") != "F1":
            rib_t = float(f.get("depth") or 0.0)

    sld = out_dir / f"{instr.get('name', 'bracket')}.SLDPRT"
    sld.write_bytes(f"FAKE_SLDPRT_t{plate_t}_r{rib_t}".encode("utf-8"))
    stp = _export_parametric_l_bracket_step(
        out_dir / f"{instr.get('name', 'bracket')}.step",
        plate_t=plate_t,
        rib_t=rib_t,
        width=width,
        arm_len=arm_len,
        wall_h=wall_h,
    )
    views = out_dir / "views_sheet.png"
    views.write_bytes(b"\x89PNG\r\n\x1a\nFAKEVIEW")
    vol_est = (wall_h * plate_t + (arm_len - plate_t) * plate_t) * width + rib_t * (arm_len * 0.58 * wall_h * 0.58)
    return {
        "ok": True,
        "sldprt": str(sld),
        "step": str(stp),
        "stl": "",
        "views_sheet": str(views),
        "dims_mm": [arm_len, wall_h, width],
        "bodies": 1,
        "volume_mm3": round(vol_est, 1),
        "warnings": [],
        "elapsed_s": 0.1,
    }


class ModalEigenvalueTests(unittest.TestCase):
    def test_textbook_slender_cantilever_modal_benchmark(self):
        with tempfile.TemporaryDirectory() as td:
            sp = _export_box_step(Path(td) / "slender.step", 200.0, 10.0, 10.0)
            m = fea_engine.mesh_geometry_in_memory(sp, h_max_mm=6.0)
            fixed = np.where(m["nodes"][:, 0] <= 0.05)[0]
            res = fea_engine.solve_tet10_modal(
                m["nodes"], m["tets"], e_mpa=210000.0, nu=0.3, density_kg_m3=7850.0, fixed_nodes=fixed, n_modes=4
            )
            # Exact Euler-Bernoulli: f1 = (1.875104^2 / (2*pi*L^2)) * sqrt(EI / rhoA)
            L, b, h, E, rho = 0.2, 0.01, 0.01, 210e9, 7850.0
            f1_exact = (1.87510407**2 / (2.0 * math.pi * L**2)) * math.sqrt(E * (b * h**3 / 12.0) / (rho * b * h))
            rel_err_pct = abs(res["first_natural_freq_hz"] - f1_exact) / f1_exact * 100.0
            self.assertLess(rel_err_pct, 1.0, f"Modal f1 error {rel_err_pct:.2f}% >= 1.0%")
            # Degenerate square cross-section pair f1 ~= f2
            self.assertAlmostEqual(res["modes"][0]["freq_hz"], res["modes"][1]["freq_hz"], delta=1.5)
            # Consistent mass integral == exact mass 0.1570 kg
            self.assertAlmostEqual(res["total_mass_kg"], 0.157, delta=0.0005)
            self.assertLess(res["modal_solve_s"], 2.0)

    def test_resonance_avoidance_gate_passes_and_fails_honestly(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sp = _export_box_step(root / "slender.step", 200.0, 10.0, 10.0)
            mat = {"id": "45_QT", "E_gpa": 210.0, "poisson": 0.3, "yield_mpa": 355.0, "density_kg_m3": 7850.0}
            # 1. Safe excitation (3000 rpm = 50 Hz -> 1.4x = 70 Hz << f1 ~ 209 Hz) -> modal_passed = True
            r_ok = fea_engine.run_independent_3d_fea(
                sp,
                material=mat,
                case_id="cantilever_mount_bracket",
                params={"arm_reach": 195.0, "plate_t": 10.0, "load_hole_d": 4.0},
                loads={"vertical_load_n": 100.0, "rpm": 3000.0},
                limits={"min_safety_factor": 1.5},
                native_sha256="b" * 64,
                load_signature="sig_m_ok",
                out_dir=root / "ok",
            )
            self.assertTrue(r_ok["modal_passed"])
            self.assertGreater(r_ok["first_natural_freq_hz"], 180.0)
            self.assertGreater(r_ok["modal_analysis"]["resonance_ratio"], 3.5)

            # 2. Unsafe min_natural_freq_hz = 500 Hz (> f1 ~ 209 Hz) -> modal_passed = False
            r_fail = fea_engine.run_independent_3d_fea(
                sp,
                material=mat,
                case_id="cantilever_mount_bracket",
                params={"arm_reach": 195.0, "plate_t": 10.0, "load_hole_d": 4.0},
                loads={"vertical_load_n": 100.0, "excitation_hz": 400.0},
                limits={"min_safety_factor": 1.5, "min_natural_freq_hz": 500.0},
                native_sha256="b" * 64,
                load_signature="sig_m_fail",
                out_dir=root / "fail",
            )
            self.assertFalse(r_fail["modal_passed"])
            self.assertTrue(any("共振" in d for d in r_fail["diagnostics"]))


class FeaAutoRedesignLoopTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ddir = self.root / "l2_designs"
        self.sdir = self.root / "l1_sessions"
        self._orig_d = case_design.DEFAULT_DESIGNS_DIR
        self._orig_s = wld.DEFAULT_SESSIONS_DIR
        case_design.DEFAULT_DESIGNS_DIR = self.ddir
        wld.DEFAULT_SESSIONS_DIR = self.sdir
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.hdr = {"X-AIMR-AI-Settings": "1", "Origin": "http://127.0.0.1:8621"}

    def tearDown(self):
        case_design.DEFAULT_DESIGNS_DIR = self._orig_d
        wld.DEFAULT_SESSIONS_DIR = self._orig_s
        self._tmp.cleanup()

    def test_redesign_loop_auto_escalates_from_failed_thin_to_passed_stiff(self):
        # Create plan with thin unribbed C01 (plate_t=8, rib_t=0) and stiff ribbed C02 (plate_t=14, rib_t=10).
        # Under 950 N & max_deflection_mm=0.45 mm: 1D beam passes C01, but real 3D FEA catches C01 deflection > 0.45 mm -> auto-escalates to C02 -> PASS!
        plan = case_design.create_design_plan(
            {
                "task_name": "V35自动改模闭环测试",
                "case_id": "cantilever_mount_bracket",
                "material_id": "6061_T6",
                "ranking_mode": "min_mass",
                "interface": {"base_width": 80, "arm_reach": 80, "wall_h": 78, "wall_bolt_spec": "M8", "load_hole_d": 12},
                "variants": {"plate_t": [8, 14], "rib_t": [0, 10]},
                "loads": {"vertical_load_n": 600},
                "limits": {"min_safety_factor": 2.0, "max_deflection_mm": 0.42},
                "envelope": {"max_x_mm": 180, "max_y_mm": 150, "max_z_mm": 120},
            },
            designs_dir=self.ddir,
        )
        did = plan["design_id"]
        # Ensure C01 is the thin unribbed candidate (lightest)
        c01 = plan["candidates"][0]
        self.assertEqual(c01["overrides"]["plate_t"], 8.0)

        res = case_design.run_case_fea_redesign_loop(
            did,
            max_iterations=3,
            designs_dir=self.ddir,
            part_builder=_parametric_bracket_part_builder,
        )
        rh = res["redesign"]
        self.assertEqual(rh["status"], "passed")
        self.assertTrue(rh["converged_to_accepted"])
        self.assertEqual(rh["iterations_executed"], 2)
        self.assertEqual(rh["iterations"][0]["mechanical_status"], "failed")
        self.assertIn("FEA_DEFLECTION_EXCEEDS_LIMIT", rh["iterations"][0]["issues"])
        self.assertEqual(rh["iterations"][1]["mechanical_status"], "passed")
        self.assertTrue(rh["iterations"][1]["engineering_accepted"])
        self.assertGreater(rh["iterations"][1]["first_natural_freq_hz"], 100.0)
        self.assertEqual(res["plan"]["mechanical_status"], "passed")
        self.assertTrue(res["plan"]["engineering_accepted"])
        self.assertEqual(res["plan"]["summary"]["recommended_candidate_id"], rh["accepted_candidate_id"])

        md = case_design.render_design_report_markdown(res["plan"])
        self.assertIn("4.6 3D FEA 闭环自动改模寻优轨迹", md)
        self.assertIn("3D 结构模态固有频率", md)

    def test_redesign_loop_synthesizes_escalated_candidate_when_sweep_exhausted(self):
        # Initial plan ONLY contains a single thin unribbed candidate [8]/[0].
        # When 3D FEA rejects C01, the loop must synthesize physics-escalated C_FEA2_* candidates automatically and converge!
        plan = case_design.create_design_plan(
            {
                "task_name": "V35自动扩扫升规测试",
                "case_id": "cantilever_mount_bracket",
                "material_id": "6061_T6",
                "ranking_mode": "min_mass",
                "interface": {"base_width": 80, "arm_reach": 80, "wall_h": 78, "wall_bolt_spec": "M8", "load_hole_d": 12},
                "variants": {"plate_t": [8], "rib_t": [0]},
                "loads": {"vertical_load_n": 600},
                "limits": {"min_safety_factor": 2.0, "max_deflection_mm": 0.42},
                "envelope": {"max_x_mm": 180, "max_y_mm": 150, "max_z_mm": 120},
            },
            designs_dir=self.ddir,
        )
        did = plan["design_id"]
        self.assertEqual(len(plan["candidates"]), 1)

        res = case_design.run_case_fea_redesign_loop(
            did,
            max_iterations=3,
            designs_dir=self.ddir,
            part_builder=_parametric_bracket_part_builder,
        )
        rh = res["redesign"]
        self.assertEqual(rh["status"], "passed", f"Iterations: {rh['iterations']}")
        self.assertTrue(rh["converged_to_accepted"])
        self.assertGreaterEqual(rh["iterations_executed"], 2)
        self.assertTrue(rh["accepted_candidate_id"].startswith("C_FEA"))

    def test_redesign_loop_infeasible_after_fea_never_relaxes_limits(self):
        # Single thin candidate + tight mass cap that blocks any stiffer escalation -> must stop honestly with infeasible_after_fea!
        plan = case_design.create_design_plan(
            {
                "task_name": "V35无解诚实拦截测试",
                "case_id": "cantilever_mount_bracket",
                "material_id": "6061_T6",
                "ranking_mode": "min_mass",
                "interface": {"base_width": 80, "arm_reach": 80, "wall_h": 78, "wall_bolt_spec": "M8", "load_hole_d": 12},
                "variants": {"plate_t": [8], "rib_t": [0]},
                "loads": {"vertical_load_n": 600},
                "limits": {"min_safety_factor": 2.0, "max_deflection_mm": 0.42, "max_mass_kg": 0.30},
                "envelope": {"max_x_mm": 180, "max_y_mm": 150, "max_z_mm": 120},
            },
            designs_dir=self.ddir,
        )
        did = plan["design_id"]
        res = case_design.run_case_fea_redesign_loop(
            did,
            max_iterations=3,
            designs_dir=self.ddir,
            part_builder=_parametric_bracket_part_builder,
        )
        rh = res["redesign"]
        self.assertEqual(rh["status"], "infeasible_after_fea")
        self.assertFalse(rh["converged_to_accepted"])
        self.assertFalse(res["plan"]["engineering_accepted"])
        self.assertTrue(bool(rh["engineering_advice"]))

    def test_l1_redesign_loop_and_fastapi_rest_endpoint(self):
        sess = wld.create_language_session(
            "做一个壁挂式L型悬臂支架，承重 120 kg 伺服电机，悬臂伸出 80 mm，底板宽 80 mm，立板高 95 mm，用 6061 铝合金，安全系数至少 2.0，优先轻量化",
            sessions_dir=self.sdir,
        )
        sid = sess["session_id"]
        wld.run_language_optimization(sid, max_rounds=2, sessions_dir=self.sdir, designs_dir=self.ddir)
        # Pre-build the recommended candidate with real parametric .STEP so REST endpoint runs 100% zero-COM!
        wld.build_language_optimal_design(
            sid,
            draw_part=False,
            sessions_dir=self.sdir,
            designs_dir=self.ddir,
            part_builder=_parametric_bracket_part_builder,
        )
        # Use direct service call with injected part_builder AND REST check on already-built passing candidate
        res = wld.run_language_fea_redesign_loop(
            sid,
            max_iterations=3,
            sessions_dir=self.sdir,
            designs_dir=self.ddir,
            part_builder=_parametric_bracket_part_builder,
        )
        self.assertEqual(res["redesign"]["status"], "passed")
        self.assertTrue(res["session"]["engineering_accepted"])
        self.assertEqual(res["session"]["mechanical_status"], "passed")
        self.assertIsNotNone(res["audit"]["first_natural_freq_hz"])

        # Now hit REST endpoint on the already-verified winning candidate (passes on Iteration 1 without SW COM!)
        resp = self.client.post(
            f"/api/workbench/language-designs/{sid}/fea-redesign-loop",
            headers=self.hdr,
            json={"max_iterations": 2, "draw_part": False, "draw_assembly": False},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["redesign"]["status"], "passed")
        self.assertTrue(data["session"]["engineering_accepted"])

        md_resp = self.client.get(f"/api/workbench/language-designs/{sid}/report?format=md")
        self.assertEqual(md_resp.status_code, 200)
        self.assertIn("3D 结构模态固有频率", md_resp.text)
        self.assertIn("3D FEA 闭环自动改模寻优轨迹", md_resp.text)

    def test_mcp_run_fea_c3d10_curvature_zero_fallback_recovers_from_empty_curvature_mesh(self):
        """When Gmsh curvature meshing raises or overruns max_dofs on complex curved parts,
        run_fea_c3d10 steps down to curvature_pts=0 isotropic fallback and solves cleanly."""
        import json
        from unittest import mock
        from src.core import mcp_cad_engine

        # Use an authorized path under project output/ so resolve_safe_read_path accepts it
        tmp_dir = ROOT / "output" / "_test_fea_curv_fallback"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        sp = tmp_dir / "beam.step"
        try:
            _export_box_step(sp, 100.0, 20.0, 20.0)
            seen_curv: list[int] = []
            real_mesh = fea_engine.mesh_geometry_in_memory

            def _flaky_curv_mesh(geom_path, h_max_mm, **kwargs):
                c = int(kwargs.get("curvature_pts", 12))
                seen_curv.append(c)
                if c > 0:
                    raise RuntimeError("Gmsh 3D 网格划分未产生节点")
                return real_mesh(geom_path, h_max_mm=h_max_mm, **kwargs)

            with mock.patch.object(fea_engine, "mesh_geometry_in_memory", side_effect=_flaky_curv_mesh):
                res = mcp_cad_engine.dispatch_tool(
                    "run_fea_c3d10",
                    {
                        "step_path": str(sp),
                        "material": "45_QT",
                        "fixed_face": "x_min",
                        "load_face": "x_max",
                        "load_vector_n": [0.0, 0.0, -500.0],
                        "h_max_mm": 12.0,
                        "n_modes": 1,
                        "max_dofs": 24000,
                    },
                    project_root=ROOT,
                )
            self.assertFalse(res.get("isError"), res)
            payload = json.loads(res["content"][0]["text"])
            self.assertTrue(payload["ok"])
            self.assertEqual(seen_curv, [12, 10, 8, 0])
            self.assertGreater(payload["results"]["dofs"], 300)
            self.assertGreater(payload["safety_factor"], 1.0)
        finally:
            if sp.is_file():
                sp.unlink()
            try:
                tmp_dir.rmdir()
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()
