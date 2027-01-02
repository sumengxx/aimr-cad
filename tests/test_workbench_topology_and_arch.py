# -*- coding: utf-8 -*-
"""Breakthrough 5: 3D SIMP Topology Optimization & Modular `run_web.py` Architecture Tests.

Zero SolidWorks COM, zero cloud AI quota, zero new third-party dependencies.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import shutil
import sys
import unittest
from uuid import uuid4

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_web  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from core import mcp_cad_engine, occ_builder, occ_topology_opt as topo, workbench_version  # noqa: E402


class TestBreakthrough5TopologyAndArchitecture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dirs: list[Path] = []

    def tearDown(self) -> None:
        for d in self._tmp_dirs:
            shutil.rmtree(d, ignore_errors=True)

    def _make_out_dir(self, tag: str) -> Path:
        p = ROOT / "output" / f"_b5_test_{tag}_{uuid4().hex[:8]}"
        p.mkdir(parents=True, exist_ok=True)
        self._tmp_dirs.append(p)
        return p

    def test_1_hex8_stiffness_physics_and_all_3_simp_presets(self) -> None:
        # 1. Exact 24x24 HEX8 element stiffness matrix verification
        Ke = topo.compute_hex8_unit_stiffness(6.0, 6.0, 6.0, nu=0.33)
        self.assertEqual(Ke.shape, (24, 24))
        self.assertLess(float(np.max(np.abs(Ke - Ke.T))), 1e-12)
        eigvals = np.linalg.eigvalsh(Ke)
        # Exactly 6 rigid-body zero modes + 18 strictly positive elastic strain modes
        self.assertLess(float(np.max(np.abs(eigvals[:6]))), 1e-10)
        self.assertGreater(float(eigvals[6]), 1e-3)

        # 2. All 3 zero-quota industrial presets
        work = self._make_out_dir("presets")
        for preset in ("cantilever_beam", "mbb_bridge", "l_bracket"):
            res = topo.run_topology_optimization_3d(preset=preset, out_dir=work / preset)
            self.assertEqual(res["sw_solver_calls"], 0)
            self.assertEqual(res["overall_status"], "OPTIMIZED_VERIFIED", f"{preset}: {res}")
            self.assertTrue(res["load_support_connected"])
            self.assertTrue(res["beats_uniform_thinning"])
            self.assertGreaterEqual(res["mass_reduction_pct"], 45.0)
            self.assertGreater(res["stiffness_efficiency_gain"], 1.10)
            self.assertLess(res["equilibrium_residual"], 1e-6)
            self.assertLess(res["binary_equilibrium_residual"], 1e-6)
            self.assertEqual(res["step_body_count"], 1)

            step_p = Path(res["step_path"])
            mesh_p = Path(res["mesh_path"])
            self.assertTrue(step_p.is_file() and step_p.stat().st_size > 1000)
            self.assertTrue(mesh_p.is_file())
            vol_err = abs(res["step_volume_mm3"] - res["optimized_volume_mm3"]) / res["optimized_volume_mm3"]
            self.assertLess(vol_err, 1e-4)

            mesh = json.loads(mesh_p.read_text(encoding="utf-8"))
            self.assertTrue(mesh["topo_mode"])
            self.assertEqual(len(mesh["parts"]), 2)
            self.assertEqual(mesh["topo_summary"]["overall_status"], "OPTIMIZED_VERIFIED")

    def test_2_external_step_voxelization_and_honest_disconnected_guard(self) -> None:
        work = self._make_out_dir("ext_step")
        part = occ_builder.build_part_occ(
            {
                "version": "2.0",
                "unit": "mm",
                "name": "B5_ExtBeam_Hole",
                "features": [
                    {
                        "id": "BODY",
                        "op": "extrude",
                        "plane": "front",
                        "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 16},
                        "depth": 32,
                    },
                    {
                        "id": "HOLE",
                        "op": "hole",
                        "plane": "front",
                        "start_offset": 32,
                        "diameter": 8,
                        "through": True,
                        "positions": [[40, 8]],
                    },
                ],
            },
            out_dir=work / "part",
        )
        res = topo.run_topology_optimization_3d(
            name="B5_Topo_From_STEP",
            step_path=part["step"],
            grid=[12, 4, 6],
            volume_fraction=0.50,
            max_iterations=20,
            supports=[{"face": "x_min", "dofs": ["x", "y", "z"]}],
            loads=[{"box": [78.0, -1.0, -1.0, 81.0, 17.0, 8.0], "force_n": [0.0, 0.0, -600.0]}],
            out_dir=work / "topo",
        )
        self.assertEqual(res["overall_status"], "OPTIMIZED_VERIFIED")
        # Through-hole must be carved out during OpenCASCADE voxelization
        self.assertLess(res["active_elements"], 12 * 4 * 6)
        self.assertTrue(res["beats_uniform_thinning"])
        self.assertEqual(res["step_body_count"], 1)

        # Honest connectivity check: severed structure MUST be flagged disconnected
        severed = np.zeros((6, 2, 2), dtype=bool)
        severed[0:2, :, :] = True
        severed[4:6, :, :] = True
        _cleaned, connected, comps, _pruned = topo._analyze_voxel_connectivity(
            severed, {(0, 0, 0)}, {(5, 0, 0)}
        )
        self.assertFalse(connected)
        self.assertEqual(comps, 2)

        # Invalid volume fraction / over-constrained passive zone must raise ValueError
        with self.assertRaises(ValueError):
            topo.solve_topology_optimization_3d(preset="cantilever_beam", volume_fraction=0.05)

    def test_3_fastapi_and_mcp_v2_21_tools_end_to_end(self) -> None:
        client = TestClient(run_web.app, base_url="http://127.0.0.1:8621")
        r_pre = client.get("/api/workbench/topology/presets")
        self.assertEqual(r_pre.status_code, 200)
        presets = r_pre.json()["presets"]
        self.assertEqual({p["preset"] for p in presets}, {"cantilever_beam", "mbb_bridge", "l_bracket"})

        # Path traversal rejection on step_path
        r_bad = client.post(
            "/api/workbench/topology/optimize",
            json={"preset": "cantilever_beam", "step_path": "../secret.step"},
        )
        self.assertEqual(r_bad.status_code, 400)

        # Live API optimize + step/mesh download
        r_opt = client.post(
            "/api/workbench/topology/optimize",
            json={"preset": "cantilever_beam", "grid": [12, 3, 6], "volume_fraction": 0.45, "max_iterations": 16},
        )
        self.assertEqual(r_opt.status_code, 200, r_opt.text)
        body = r_opt.json()
        self.assertEqual(body["overall_status"], "OPTIMIZED_VERIFIED")
        self.assertEqual(body["sw_solver_calls"], 0)
        tid = body["topo_id"]
        self._tmp_dirs.append(ROOT / "output" / "occ_topology" / tid)

        r_step = client.get(f"/api/workbench/topology/{tid}/file/step")
        self.assertEqual(r_step.status_code, 200)
        self.assertIn(b"ISO-10303-21", r_step.content[:256])

        r_mesh = client.get(f"/api/workbench/topology/{tid}/file/mesh")
        self.assertEqual(r_mesh.status_code, 200)
        self.assertTrue(r_mesh.json()["topo_mode"])

        # MCP v2: at least 24 open tools (32+ in v1.8+, incl. topology, FEA, diff, wall thickness & AFR)
        tool_defs = mcp_cad_engine.get_tool_definitions()
        self.assertGreaterEqual(len(tool_defs), 24)
        tool_names = {t["name"] for t in tool_defs}
        self.assertIn("list_topology_presets", tool_names)
        self.assertIn("run_topology_optimization_3d", tool_names)

        m_list = mcp_cad_engine.dispatch_tool("list_topology_presets", {}, project_root=ROOT)
        self.assertFalse(m_list.get("isError"))
        list_data = json.loads(m_list["content"][0]["text"])
        self.assertEqual(len(list_data["presets"]), 3)

        mcp_out = self._make_out_dir("mcp_topo")
        m_run = mcp_cad_engine.dispatch_tool(
            "run_topology_optimization_3d",
            {
                "preset": "mbb_bridge",
                "grid": [12, 3, 6],
                "volume_fraction": 0.45,
                "max_iterations": 16,
                "out_dir": str(mcp_out.relative_to(ROOT)),
            },
            project_root=ROOT,
        )
        self.assertFalse(m_run.get("isError"), m_run)
        run_data = json.loads(m_run["content"][0]["text"])
        self.assertEqual(run_data["overall_status"], "OPTIMIZED_VERIFIED")
        self.assertEqual(run_data["sw_solver_calls"], 0)
        self.assertTrue(Path(run_data["step_path"]).is_file())

    def test_4_run_web_modular_router_architecture_and_guardrails(self) -> None:
        # 1. Size guardrails ensuring run_web.py stays modular (shrunk from 7,535 -> ~2,160 lines!)
        guardrails = {
            "run_web.py": 2400,
            "src/api/runtime_bridge.py": 100,
            "src/api/router_occ_cad.py": 850,
            "src/api/router_manufacturing.py": 650,
            "src/api/router_workspace.py": 450,
            "src/api/router_case_language.py": 600,
            "src/core/occ_topology_opt.py": 1500,
        }
        for rel, cap in guardrails.items():
            fp = ROOT / rel
            self.assertTrue(fp.is_file(), f"Missing modular file: {rel}")
            n_lines = len(fp.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(n_lines, cap, f"{rel} exceeded line guardrail: {n_lines} > {cap}")

        # 2. Externalized HTML parity
        html_path = ROOT / "web" / "workbench" / "index.html"
        self.assertTrue(html_path.is_file())
        self.assertEqual(html_path.read_text(encoding="utf-8"), run_web._INDEX_HTML)

        # 3. Clean dual-namespace imports for src/api/*
        for mod in (
            "api.runtime_bridge",
            "api.router_occ_cad",
            "api.router_manufacturing",
            "api.router_workspace",
            "api.router_case_language",
            "core.occ_topology_opt",
        ):
            self.assertIsNotNone(importlib.import_module(mod))
            self.assertIsNotNone(importlib.import_module("src." + mod))

        # 4. Packager & code fingerprint auto-discovery
        from tools import package_release
        rel_files = {rel for rel, _abs in package_release.collect_release_files(ROOT)}
        for expected in (
            "web/workbench/index.html",
            "src/api/runtime_bridge.py",
            "src/api/router_occ_cad.py",
            "src/api/router_manufacturing.py",
            "src/api/router_workspace.py",
            "src/api/router_case_language.py",
            "src/core/occ_topology_opt.py",
        ):
            self.assertIn(expected, rel_files, f"Packager missed {expected}")

        tracked = {p.relative_to(ROOT).as_posix() for p in workbench_version.tracked_workbench_files(ROOT)}
        self.assertIn("web/workbench/index.html", tracked)
        self.assertIn("src/api/router_occ_cad.py", tracked)
        self.assertIn("src/core/occ_topology_opt.py", tracked)

        # 5. Route count completeness (159 baseline + 3 topology = 162; handles both flat & nested FastAPI 0.168+ routers)
        def _collect_routes(route_list, prefix=""):
            found = set()
            for r in route_list:
                sub = getattr(r, "routes", None)
                if sub is None and hasattr(r, "router") and hasattr(r.router, "routes"):
                    sub = r.router.routes
                if sub is None and hasattr(r, "app") and hasattr(r.app, "routes"):
                    sub = r.app.routes
                if sub is not None:
                    p = prefix + (getattr(r, "path", "") or "")
                    found.update(_collect_routes(sub, p))
                elif hasattr(r, "methods") and hasattr(r, "path"):
                    found.add((tuple(sorted(r.methods or [])), prefix + r.path))
            return found

        routes = _collect_routes(run_web.app.routes)
        if len(routes) < 162:
            # FastAPI 0.168+ may expose sub-router routes via OpenAPI schema paths
            for path_str, methods_map in (run_web.app.openapi().get("paths") or {}).items():
                for m_name in methods_map:
                    if m_name.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"):
                        routes.add(((m_name.upper(),), path_str))
        self.assertGreaterEqual(len(routes), 162)
        self.assertIn((("GET",), "/api/workbench/topology/presets"), routes)
        self.assertIn((("POST",), "/api/workbench/topology/optimize"), routes)
        self.assertIn((("GET",), "/api/workbench/topology/{topo_id}/file/{kind}"), routes)


if __name__ == "__main__":
    unittest.main()
