"""Zero-COM Unit Tests & Analytical Benchmarks for v3.4.0 Independent 3D FEA Engine.

Verifies:
  1. Runtime & disk-budget checks (Gmsh + SciPy, zero scratch files, sw_solver_calls=0).
  2. Exact C3D10 (Gmsh Type-11) rigid-body zero-strain & stiffness symmetry.
  3. Textbook 3D Cantilever Beam (Timoshenko exact <= 2% error, force equilibrium < 1e-8).
  4. Textbook 3D Circular Torsion Shaft (exact Von Mises <= 3% error, equilibrium < 1e-8).
  5. Full 3-level progressive mesh refinement on real OCC .STEP L-bracket (<= 2.0% convergence,
     zero leftover .msh/.inp/.frd scratch files, total disk footprint < 400 KB).
  6. Level 2 full lifecycle: passed (engineering_accepted=True), honest overload failure (failed),
     geometry rebuild SHA mismatch (stale), delivery ZIP & Markdown report integration.
  7. Multi-part assembly component-level 3D FEA with explicit statically-determinate joint_model.
  8. Level 1 + FastAPI REST closed-loop (/disk-budget, /run-fea, /files/fea_views, /files/fea_receipt).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import site
import sys
import tempfile
import unittest
from zipfile import ZipFile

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


def _export_occ_step_box(path: Path, lx: float, ly: float, lz: float) -> Path:
    import gmsh

    with fea_engine._GMSH_LOCK:
        try:
            gmsh.initialize(interruptible=False)
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("box")
            gmsh.model.occ.addBox(0.0, 0.0, 0.0, lx, ly, lz)
            gmsh.model.occ.synchronize()
            gmsh.write(str(path))
        finally:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
    return path


def _export_occ_step_cylinder(path: Path, radius: float, length: float) -> Path:
    import gmsh

    with fea_engine._GMSH_LOCK:
        try:
            gmsh.initialize(interruptible=False)
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("cyl")
            gmsh.model.occ.addCylinder(0.0, 0.0, 0.0, 0.0, 0.0, length, radius)
            gmsh.model.occ.synchronize()
            gmsh.write(str(path))
        finally:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
    return path


def _export_occ_step_l_bracket(path: Path, plate_t: float = 12.0, width: float = 80.0, arm_len: float = 90.0, wall_h: float = 95.0) -> Path:
    import gmsh

    with fea_engine._GMSH_LOCK:
        try:
            gmsh.initialize(interruptible=False)
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("l_bracket")
            wall = gmsh.model.occ.addBox(0.0, 0.0, 0.0, plate_t, wall_h, width)
            arm = gmsh.model.occ.addBox(0.0, 0.0, 0.0, arm_len, plate_t, width)
            rib = gmsh.model.occ.addBox(plate_t, plate_t, width * 0.5 - 5.0, arm_len * 0.55, wall_h * 0.55, 10.0)
            fused, _ = gmsh.model.occ.fuse([(3, wall)], [(3, arm), (3, rib)])
            # Cut a load hole at X = arm_len - 18, Z = width/2
            hole = gmsh.model.occ.addCylinder(arm_len - 18.0, -2.0, width * 0.5, 0.0, plate_t + 4.0, 0.0, 6.0)
            gmsh.model.occ.cut(fused, [(3, hole)])
            gmsh.model.occ.synchronize()
            gmsh.write(str(path))
        finally:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
    return path


def _export_occ_step_housing(path: Path) -> Path:
    import gmsh

    with fea_engine._GMSH_LOCK:
        try:
            gmsh.initialize(interruptible=False)
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("housing")
            base = gmsh.model.occ.addCylinder(0.0, 0.0, 0.0, 0.0, 0.0, 10.0, 36.0)
            neck = gmsh.model.occ.addCylinder(0.0, 0.0, 10.0, 0.0, 0.0, 26.0, 19.0)
            fused, _ = gmsh.model.occ.fuse([(3, base)], [(3, neck)])
            bore = gmsh.model.occ.addCylinder(0.0, 0.0, -2.0, 0.0, 0.0, 42.0, 7.0)
            gmsh.model.occ.cut(fused, [(3, bore)])
            gmsh.model.occ.synchronize()
            gmsh.write(str(path))
        finally:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
    return path


class IndependentFeaCoreBenchmarks(unittest.TestCase):
    def test_runtime_and_disk_budget(self):
        rt = fea_engine.check_fea_runtime()
        self.assertTrue(rt["available"])
        self.assertTrue(rt["gmsh_available"])
        self.assertTrue(rt["scipy_available"])
        self.assertTrue(rt["disk_ok"])
        self.assertEqual(rt["sw_solver_calls"], 0)

        db = fea_engine.get_disk_budget_status(ROOT)
        self.assertEqual(db["scratch_files_policy"], "in_memory_zero_scratch")
        self.assertGreaterEqual(db["drive_free_gb"], fea_engine.MIN_FREE_DISK_GB)
        self.assertEqual(db["sw_solver_calls"], 0)

    def test_tet10_rigid_body_zero_strain_and_node_order(self):
        # Single Gmsh Type-11 canonical tetrahedron scaled to 10 mm
        corners = np.array([
            [0.0, 0.0, 0.0],
            [10.0, 0.0, 0.0],
            [0.0, 10.0, 0.0],
            [0.0, 0.0, 10.0],
        ])
        mids = np.array([
            0.5 * (corners[0] + corners[1]),  # 4: (0,1)
            0.5 * (corners[1] + corners[2]),  # 5: (1,2)
            0.5 * (corners[2] + corners[0]),  # 6: (2,0)
            0.5 * (corners[0] + corners[3]),  # 7: (0,3)
            0.5 * (corners[2] + corners[3]),  # 8: (2,3) Gmsh convention!
            0.5 * (corners[3] + corners[1]),  # 9: (3,1) Gmsh convention!
        ])
        nodes = np.vstack([corners, mids])
        D = fea_engine._elasticity_matrix_3d(210000.0, 0.3)
        # Assemble single-element K via _tet10_dN_dxi (shape (3, 10))
        Ke = np.zeros((30, 30), dtype=np.float64)
        for gp in range(4):
            dN_xi = fea_engine._TET10_DN_GAUSS[gp]  # (3, 10)
            J = dN_xi @ nodes  # (3, 3)
            detJ = float(np.linalg.det(J))
            self.assertGreater(detJ, 0.0)
            dN_dx = np.linalg.inv(J) @ dN_xi  # (3, 10)
            B = np.zeros((6, 30), dtype=np.float64)
            B[0, 0::3] = dN_dx[0, :]
            B[1, 1::3] = dN_dx[1, :]
            B[2, 2::3] = dN_dx[2, :]
            B[3, 0::3] = dN_dx[1, :]
            B[3, 1::3] = dN_dx[0, :]
            B[4, 1::3] = dN_dx[2, :]
            B[4, 2::3] = dN_dx[1, :]
            B[5, 0::3] = dN_dx[2, :]
            B[5, 2::3] = dN_dx[0, :]
            Ke += (fea_engine._TET_GAUSS_W * detJ) * (B.T @ D @ B)

        # Symmetry check
        self.assertLess(float(np.max(np.abs(Ke - Ke.T))), 1e-9)
        # Rigid translation + linearized rigid rotation -> K * u_rbm == 0
        omega = np.array([0.01, -0.02, 0.03])
        trans = np.array([1.2, -0.7, 0.5])
        u_rbm = (trans + np.cross(omega, nodes)).reshape(-1)
        res = float(np.linalg.norm(Ke @ u_rbm)) / float(np.linalg.norm(Ke))
        self.assertLess(res, 1e-12)

    def test_textbook_3d_cantilever_beam_benchmark(self):
        with tempfile.TemporaryDirectory() as td:
            step_p = _export_occ_step_box(Path(td) / "beam.step", 100.0, 20.0, 20.0)
            mesh = fea_engine.mesh_geometry_in_memory(step_p, h_max_mm=10.0)
            nodes = mesh["nodes"]
            fixed = np.where(nodes[:, 0] <= 0.05)[0]
            tip = np.where(nodes[:, 0] >= 99.95)[0]
            fvec = fea_engine._apply_distributed_force(nodes, tip, (0.0, -1000.0, 0.0))
            sol = fea_engine.solve_tet10_elasticity(
                nodes, mesh["tets"], e_mpa=210000.0, nu=0.3, fixed_nodes=fixed, force_vec=fvec
            )
            # Timoshenko exact: PL^3/(3EI) + 1.2 PL/(GA)
            I = 20.0 * (20.0**3) / 12.0
            A = 400.0
            G = 210000.0 / (2.0 * 1.3)
            u_exact = 1000.0 * (100.0**3) / (3.0 * 210000.0 * I) + 1.2 * 1000.0 * 100.0 / (G * A)
            rel_err_pct = abs(sol["max_displacement_mm"] - u_exact) / u_exact * 100.0
            self.assertLess(rel_err_pct, 2.0, f"Cantilever disp error {rel_err_pct:.2f}% >= 2.0%")
            self.assertLess(sol["equilibrium_rel_err"], 1e-8)

    def test_textbook_3d_circular_torsion_shaft_benchmark(self):
        with tempfile.TemporaryDirectory() as td:
            step_p = _export_occ_step_cylinder(Path(td) / "shaft.step", radius=10.0, length=80.0)
            mesh = fea_engine.mesh_geometry_in_memory(step_p, h_max_mm=5.0)
            nodes = mesh["nodes"]
            fixed = np.where(nodes[:, 2] <= 0.05)[0]
            tip = np.where(nodes[:, 2] >= 79.95)[0]
            fvec = fea_engine._apply_distributed_torque(nodes, tip, 50.0, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
            sol = fea_engine.solve_tet10_elasticity(
                nodes, mesh["tets"], e_mpa=210000.0, nu=0.3, fixed_nodes=fixed, force_vec=fvec
            )
            J = math.pi * (20.0**4) / 32.0
            tau_max = (50.0 * 1000.0) * 10.0 / J
            vm_exact = math.sqrt(3.0) * tau_max  # 55.133 MPa
            G = 210000.0 / (2.0 * 1.3)
            u_exact = ((50.0 * 1000.0) * 80.0 / (G * J)) * 10.0  # 0.03152 mm
            vm_err_pct = abs(sol["engineering_vm_mpa"] - vm_exact) / vm_exact * 100.0
            u_err_pct = abs(sol["max_displacement_mm"] - u_exact) / u_exact * 100.0
            self.assertLess(vm_err_pct, 3.0, f"Torsion VM error {vm_err_pct:.2f}% >= 3.0%")
            self.assertLess(u_err_pct, 3.0, f"Torsion disp error {u_err_pct:.2f}% >= 3.0%")
            self.assertLess(sol["equilibrium_rel_err"], 1e-8)

    def test_full_3level_step_l_bracket_convergence_and_disk_budget(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            step_p = _export_occ_step_l_bracket(root / "bracket.step")
            out_dir = root / "fea_out"
            receipt = fea_engine.run_independent_3d_fea(
                step_p,
                material={"id": "6061_T6", "E_mpa": 69000.0, "poisson": 0.33, "yield_mpa": 275.0},
                case_id="cantilever_mount_bracket",
                params={"arm_reach": 72.0, "plate_t": 12.0, "load_hole_d": 12.0},
                loads={"vertical_load_n": 1800.0},
                limits={"min_safety_factor": 2.0, "max_deflection_mm": 0.5},
                native_sha256="a" * 64,
                load_signature="sig_test_1",
                out_dir=out_dir,
                title="Test L-Bracket",
            )
            self.assertEqual(receipt["geometry_source_kind"], "step_brep")
            self.assertEqual(receipt["sw_solver_calls"], 0)
            self.assertGreaterEqual(len(receipt["mesh_levels"]), 3)
            self.assertTrue(receipt["mesh_converged"], f"Diagnostics: {receipt['diagnostics']}")
            self.assertLessEqual(receipt["disp_change_pct"], fea_engine.CONVERGENCE_TOL_PCT)
            self.assertLessEqual(receipt["stress_change_pct"], fea_engine.CONVERGENCE_TOL_PCT)
            self.assertLessEqual(receipt["equilibrium_rel_err"], fea_engine.EQUILIBRIUM_TOL)
            self.assertGreater(receipt["safety_factor"], 2.0)
            self.assertTrue(receipt["deflection_passed"])

            # Strict disk budget: ONLY fea_receipt.json & fea_stress_views.png (< 400 KB)
            files = sorted(p.name for p in out_dir.iterdir() if p.is_file())
            self.assertEqual(files, ["fea_receipt.json", "fea_stress_views.png"])
            total_kb = sum(p.stat().st_size for p in out_dir.iterdir()) / 1024.0
            self.assertLess(total_kb, 400.0)
            self.assertAlmostEqual(receipt["disk_total_kb"], total_kb, delta=1.0)


class IndependentFeaWorkbenchIntegrationTests(unittest.TestCase):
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

    def _make_step_part_builder(self, geom_fn, rev_tag: str = "rev1"):
        def _builder(instr, out_dir: Path, draw_part: bool = False):
            out_dir.mkdir(parents=True, exist_ok=True)
            sld = out_dir / "part.SLDPRT"
            sld.write_bytes(f"FAKE_SLDPRT_{instr.get('name')}_{rev_tag}".encode("utf-8"))
            stp = geom_fn(out_dir / "part.step")
            views = out_dir / "views_sheet.png"
            views.write_bytes(b"\x89PNG\r\n\x1a\nFAKEVIEW")
            return {
                "ok": True,
                "sldprt": str(sld),
                "step": str(stp),
                "stl": "",
                "views_sheet": str(views),
                "dims_mm": [90.0, 95.0, 80.0],
                "bodies": 1,
                "volume_mm3": 165000.0,
                "warnings": [],
                "elapsed_s": 0.1,
            }

        return _builder

    def test_l2_passed_failed_stale_and_delivery_zip_lifecycle(self):
        # 1. Passing cantilever bracket
        plan = case_design.create_design_plan(
            {
                "task_name": "FEAV34 悬臂支座闭环",
                "case_id": "cantilever_mount_bracket",
                "material_id": "6061_T6",
                "interface": {"base_width": 80, "arm_reach": 72, "wall_height": 95, "wall_bolt_spec": "M8", "load_hole_d": 12},
                "variants": {"plate_t": [12], "rib_t": [10]},
                "loads": {"vertical_load_n": 1500},
                "limits": {"min_safety_factor": 2.0, "max_deflection_mm": 0.5},
                "envelope": {"max_x_mm": 180, "max_y_mm": 150, "max_z_mm": 120},
            },
            designs_dir=self.ddir,
        )
        did = plan["design_id"]
        cid = plan["candidates"][0]["id"]
        case_design.build_design_candidate(
            did, cid, designs_dir=self.ddir, part_builder=self._make_step_part_builder(_export_occ_step_l_bracket, "rev1")
        )
        res = case_design.run_candidate_independent_fea(did, cid, designs_dir=self.ddir)
        self.assertEqual(res["audit"]["mechanical_status"], "passed")
        self.assertTrue(res["audit"]["engineering_accepted"])
        self.assertEqual(res["audit"]["sw_solver_calls"], 0)
        self.assertTrue(res["plan"]["engineering_accepted"])
        self.assertEqual(res["plan"]["mechanical_status"], "passed")

        # Delivery ZIP & Markdown report contain FEA receipt, stress PNG, STEP, and C3D10 convergence
        zip_path = case_design.build_delivery_zip(did, designs_dir=self.ddir)
        with ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
            self.assertTrue(any(n.endswith("fea/fea_receipt.json") for n in names))
            self.assertTrue(any(n.endswith("fea/fea_stress_views.png") for n in names))
            self.assertTrue(any(n.endswith(".step") for n in names))
            report_md = zf.read("design_report.md").decode("utf-8")
            self.assertIn("C3D10", report_md)
            self.assertIn("passed", report_md)

        # 2. Stale invalidation after geometry rebuild changes native_sha256
        old_receipt = res["receipt"]
        case_design.build_design_candidate(
            did, cid, designs_dir=self.ddir, part_builder=self._make_step_part_builder(_export_occ_step_l_bracket, "rev2_changed")
        )
        stale_audit = case_design.audit_candidate_external_fea(did, cid, old_receipt, designs_dir=self.ddir)
        self.assertEqual(stale_audit["mechanical_status"], "stale")
        self.assertFalse(stale_audit["engineering_accepted"])
        self.assertIn("MODEL_VERSION_MISMATCH_STALE", stale_audit["issues"])

        # 3. Honest overload negative control: FEA catches under-strength bracket -> mechanical_status='failed'
        plan_hi = case_design.create_design_plan(
            {
                "task_name": "FEAV34 过载阴性对照",
                "case_id": "cantilever_mount_bracket",
                "material_id": "6061_T6",
                "interface": {"base_width": 80, "arm_reach": 72, "wall_height": 95, "wall_bolt_spec": "M8", "load_hole_d": 12},
                "variants": {"plate_t": [12], "rib_t": [10]},
                "loads": {"vertical_load_n": 1500},
                "limits": {"min_safety_factor": 2.0, "max_deflection_mm": 0.5},
                "envelope": {"max_x_mm": 180, "max_y_mm": 150, "max_z_mm": 120},
            },
            designs_dir=self.ddir,
        )
        did2 = plan_hi["design_id"]
        cid2 = plan_hi["candidates"][0]["id"]
        case_design.build_design_candidate(
            did2, cid2, designs_dir=self.ddir, part_builder=self._make_step_part_builder(_export_occ_step_l_bracket, "rev_ov")
        )
        # Raise actual load in persisted plan to 45000 N (simulating real FEA discovering overload)
        p2 = case_design.load_design_plan(did2, designs_dir=self.ddir)
        p2["loads"]["vertical_load_n"] = 45000.0
        case_design.save_design_plan(p2, designs_dir=self.ddir)
        res_fail = case_design.run_candidate_independent_fea(did2, cid2, designs_dir=self.ddir)
        self.assertEqual(res_fail["audit"]["mechanical_status"], "failed")
        self.assertFalse(res_fail["audit"]["engineering_accepted"])
        self.assertIn("FEA_SAFETY_FACTOR_BELOW_LIMIT", res_fail["audit"]["issues"])

    def test_assembly_component_level_fea_explicit_joint_model(self):
        plan = case_design.create_design_plan(
            {
                "task_name": "FEAV34 装配体组件级FEA",
                "case_id": "coaxial_housing_shaft_assembly",
                "material_id": "45_QT",
                "interface": {
                    "bore_d": 14.0, "bolt_pcd": 52.0, "bolt_d": 8.0, "base_t": 10.0,
                    "neck_d": 38.0, "neck_h": 26.0, "collar_h": 8.0,
                    "nominal_radial_clearance_mm": 0.1, "fit_code": "H7/h6",
                },
                "variants": {"outer_d": [72.0]},
                "loads": {"radial_load_n": 2400.0},
                "limits": {"min_safety_factor": 2.0, "min_edge_margin_mm": 4.0, "max_mass_kg": 2.5},
                "envelope": {"max_x_mm": 76.0, "max_y_mm": 76.0, "max_z_mm": 64.0},
            },
            designs_dir=self.ddir,
        )
        did = plan["design_id"]
        cid = plan["candidates"][0]["id"]

        def _asm_runner(asm_spec, out_dir: Path, *, source_dirs, draw_assembly: bool = False):
            out_dir.mkdir(parents=True, exist_ok=True)
            asm_p = out_dir / "test_asm.SLDASM"
            asm_p.write_bytes(b"FAKE_SLDASM_HOUSING")
            return {
                "ok": True,
                "sldasm": str(asm_p),
                "views_sheet": "",
                "slddrw": "",
                "pdf": "",
                "zip_path": "",
                "mate_count": 3,
                "motion_pose_count": 5,
                "motion_max_pos_err_mm": 0.0,
                "interference_count": 0,
                "reopen_verified": True,
                "elapsed_s": 0.1,
            }

        case_design.build_design_candidate(
            did,
            cid,
            designs_dir=self.ddir,
            part_builder=self._make_step_part_builder(_export_occ_step_housing, "asm_rev1"),
            assembly_runner=_asm_runner,
        )
        res = case_design.run_candidate_independent_fea(did, cid, designs_dir=self.ddir)
        self.assertEqual(res["audit"]["joint_model"], "statically_determinate_component_interface_loads (housing)")
        self.assertEqual(res["audit"]["sw_solver_calls"], 0)
        self.assertTrue(res["audit"]["mesh_converged"])
        self.assertEqual(res["audit"]["mechanical_status"], "passed")
        self.assertTrue(res["audit"]["engineering_accepted"])

    def test_l1_and_fastapi_rest_fea_closed_loop(self):
        # 1. Disk budget endpoint
        db_resp = self.client.get("/api/workbench/disk-budget", headers=self.hdr)
        self.assertEqual(db_resp.status_code, 200)
        self.assertTrue(db_resp.json()["available"])
        self.assertEqual(db_resp.json()["sw_solver_calls"], 0)

        # 2. Level 1 session -> optimize -> build (with real Gmsh .STEP) -> POST /run-fea
        sess = wld.create_language_session(
            "做一个壁挂式L型悬臂支架，承重 150 kg 伺服电机，悬臂伸出 72 mm，底板宽 80 mm，立板高 95 mm，用 6061 铝合金，安全系数至少 2.0，优先轻量化",
            sessions_dir=self.sdir,
        )
        sid = sess["session_id"]
        wld.run_language_optimization(sid, max_rounds=2, sessions_dir=self.sdir, designs_dir=self.ddir)
        wld.build_language_optimal_design(
            sid,
            draw_part=False,
            sessions_dir=self.sdir,
            designs_dir=self.ddir,
            part_builder=self._make_step_part_builder(_export_occ_step_l_bracket, "l1_rev1"),
        )
        fea_resp = self.client.post(f"/api/workbench/language-designs/{sid}/run-fea", headers=self.hdr, json={})
        self.assertEqual(fea_resp.status_code, 200, fea_resp.text)
        data = fea_resp.json()
        self.assertEqual(data["audit"]["mechanical_status"], "passed")
        self.assertTrue(data["audit"]["engineering_accepted"])
        self.assertEqual(data["session"]["mechanical_status"], "passed")
        self.assertTrue(data["session"]["engineering_accepted"])

        did = data["session"]["final_design_id"]
        cid = data["session"]["final_summary"]["recommended_candidate_id"]

        # 3. Stress contour PNG & receipt JSON file download endpoints
        img_resp = self.client.get(f"/api/workbench/case-designs/{did}/candidates/{cid}/files/fea_views")
        self.assertEqual(img_resp.status_code, 200)
        self.assertTrue(img_resp.content.startswith(b"\x89PNG\r\n\x1a\n"))

        rec_resp = self.client.get(f"/api/workbench/case-designs/{did}/candidates/{cid}/files/fea_receipt")
        self.assertEqual(rec_resp.status_code, 200)
        rec_json = rec_resp.json()
        self.assertEqual(rec_json["sw_solver_calls"], 0)
        self.assertTrue(rec_json["mesh_converged"])

        # 4. M5 Markdown report contains independent 3D FEA section & passed verdict
        rep_resp = self.client.get(f"/api/workbench/language-designs/{sid}/report?format=md")
        self.assertEqual(rep_resp.status_code, 200)
        self.assertIn("C3D10", rep_resp.text)
        self.assertIn("passed", rep_resp.text)


if __name__ == "__main__":
    unittest.main()
