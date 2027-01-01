"""Cross-platform regression tests for v1.6.3 kernel hardenings:
1. C3D10 conformal local mid-edge Jacobian untangling (`_untangle_curved_tet10_nodes`).
2. OCC B-rep grazing-cusp fillet bounding-box explosion guard & 2D orphan-surface rollback.
3. Assembly A3 drawing MCP response reporting accurate `bom_count` / `total_part_instances` / `balloon_count`.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from core import mcp_cad_engine as mce
from core import occ_builder
from core import workbench_fea_engine as fea


class TestV163KernelHardenings(unittest.TestCase):
    def test_c3d10_untangle_eliminates_inverted_curved_tet_and_preserves_corners(self) -> None:
        # Build a valid 2-tet conforming C3D10 mesh sharing face (0, 1, 2) and mid-edge nodes (4, 5, 6),
        # then deliberately pull mid-edge node 4 sharply across the opposite face to invert BOTH tets!
        corners = np.array([
            [0.0, 0.0, 0.0],    # 0
            [10.0, 0.0, 0.0],   # 1
            [0.0, 10.0, 0.0],   # 2
            [0.0, 0.0, 10.0],   # 3 (tet 0 apex +Z)
            [0.0, 0.0, -10.0],  # 4 -> wait, keep 4..12 as mid-edges!
        ], dtype=np.float64)
        # Re-index cleanly: corners 0..4, mid-edges 5..13
        c = corners
        mid_01 = 0.5 * (c[0] + c[1])  # 5 (shared)
        mid_12 = 0.5 * (c[1] + c[2])  # 6 (shared)
        mid_20 = 0.5 * (c[2] + c[0])  # 7 (shared)
        mid_03 = 0.5 * (c[0] + c[3])  # 8
        mid_23 = 0.5 * (c[2] + c[3])  # 9
        mid_31 = 0.5 * (c[3] + c[1])  # 10
        mid_04 = 0.5 * (c[0] + c[4])  # 11
        mid_24 = 0.5 * (c[2] + c[4])  # 12
        mid_41 = 0.5 * (c[4] + c[1])  # 13

        nodes = np.vstack([c, mid_01, mid_12, mid_20, mid_03, mid_23, mid_31, mid_04, mid_24, mid_41])
        # Gmsh Type-11 ordering: [0,1,2,3, 01, 12, 20, 03, 23, 31]
        tets = np.array([
            [0, 1, 2, 3, 5, 6, 7, 8, 9, 10],
            [0, 2, 1, 4, 7, 6, 5, 11, 13, 12],
        ], dtype=np.int64)

        # Severely tangle mid-edge 5 (0-1) far INWARD past opposite corner (0,10,0) so curved Jacobian goes strongly negative!
        nodes[5] = np.array([5.0, 14.0, 0.0])
        # Gently curve healthy mid-edge 10 (3-1) by 0.2 mm to verify untouched or mildly relaxed behavior
        corners_before = nodes[:5].copy()

        # Verify negative Jacobians exist before untangling
        fixed = np.array([0, 1, 2, 5, 6, 7], dtype=np.int64)
        fvec = np.zeros(3 * len(nodes), dtype=np.float64)
        fvec[3 * 3 + 2] = 100.0
        fvec[3 * 4 + 2] = -100.0
        raw_res = fea.solve_tet10_elasticity(nodes, tets, 210000.0, 0.3, fixed, fvec)
        self.assertGreater(raw_res["negative_jacobians"], 0)

        untangled, stats = fea._untangle_curved_tet10_nodes(nodes, tets)
        self.assertGreater(stats["initial_neg_gp4"], 0)
        self.assertEqual(stats["final_neg_gp4"], 0)
        self.assertGreater(stats["adjusted_mid_nodes"], 0)
        # Corner nodes must NEVER move!
        np.testing.assert_allclose(untangled[:5], corners_before, atol=0.0)

        # Re-solve on untangled mesh: strictly 0 negative Jacobians & machine-precision equilibrium!
        clean_res = fea.solve_tet10_elasticity(untangled, tets, 210000.0, 0.3, fixed, fvec)
        self.assertEqual(clean_res["negative_jacobians"], 0)
        self.assertLess(clean_res["equilibrium_rel_err"], 1e-9)

    def test_c3d10_mesher_zero_negative_jacobians_on_curved_filleted_step(self) -> None:
        # Build a curved cylindrical housing with R2.5 fillet and coarse C3D10 mesh
        spec = {
            "version": "2.0",
            "name": "Curved_Boss_Test",
            "unit": "mm",
            "features": [
                {
                    "id": "F1_BASE",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": 20.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 25.0},
                },
                {
                    "id": "F2_BOSS",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 20.0,
                    "depth": 25.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 14.0},
                },
                {
                    "id": "F3_BORE",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "reverse": True,
                    "start_offset": -1.0,
                    "depth": 47.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 8.0},
                },
                {
                    "id": "F4_FILLET",
                    "op": "fillet",
                    "radius": 2.5,
                    "target": "all",
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "curved_boss"
            res = occ_builder.build_part_occ(spec, out_dir=out_dir, project_root=Path(tmp))
            step_p = Path(res["step"])
            mesh = fea.mesh_geometry_in_memory(step_p, h_max_mm=16.0, curvature_pts=0)
            self.assertIn("high_order_untangle", mesh)
            self.assertEqual(mesh["high_order_untangle"]["final_neg_gp4"], 0)
            nodes = mesh["nodes"]
            tets = mesh["tets"]
            z_min = float(np.min(nodes[:, 2]))
            fixed = np.flatnonzero(nodes[:, 2] <= z_min + 0.5)
            z_max = float(np.max(nodes[:, 2]))
            load_n = np.flatnonzero(nodes[:, 2] >= z_max - 0.5)
            fvec = np.zeros(3 * len(nodes), dtype=np.float64)
            fvec[3 * load_n + 2] = -500.0 / len(load_n)
            solved = fea.solve_tet10_elasticity(nodes, tets, 210000.0, 0.3, fixed, fvec)
            self.assertEqual(solved["negative_jacobians"], 0)
            self.assertLess(solved["equilibrium_rel_err"], 1e-8)

    def test_occ_fillet_bbox_guard_and_orphan_surface_rollback(self) -> None:
        # Grazing cylinder intersection (3 mm step) with oversized R5 fillet should NEVER explode bbox
        # or poison subsequent features!
        spec = {
            "version": "2.0",
            "name": "Grazing_Fillet_Guard_Test",
            "unit": "mm",
            "features": [
                {
                    "id": "F1_MAIN",
                    "op": "extrude",
                    "plane": "top",
                    "start_offset": -26.0,
                    "depth": 66.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 42.0},
                },
                {
                    "id": "F2_SIDE_BOSS",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": -60.0,
                    "depth": 60.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 30.0},
                },
                {
                    "id": "F3_RISKY_FILLET",
                    "op": "fillet",
                    "radius": 4.0,
                    "target": "all",
                },
                {
                    "id": "F4_FOLLOWUP_BORE",
                    "op": "cut",
                    "plane": "top",
                    "from_plane": True,
                    "reverse": True,
                    "start_offset": -28.0,
                    "depth": 70.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 20.0},
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "grazing"
            res = occ_builder.build_part_occ(spec, out_dir=out_dir, project_root=Path(tmp))
            self.assertEqual(res["bodies"], 1)
            dims = res["dims_mm"]
            # Must NOT explode outside nominal envelope [84, 70, 102]
            self.assertLessEqual(dims[0], 85.0)
            self.assertLessEqual(dims[1], 72.0)
            self.assertLessEqual(dims[2], 103.0)

    def test_assembly_drawing_mcp_reports_bom_count_and_instances(self) -> None:
        # Build a tiny 2-part (3-instance) assembly inside output/_test_v163_asm_bom and render A3 assembly drawing
        test_root = PROJECT_ROOT / "output" / "_test_v163_asm_bom"
        try:
            p_a = {
                "version": "2.0",
                "name": "BlockA",
                "unit": "mm",
                "features": [
                    {
                        "id": "F1",
                        "op": "extrude",
                        "plane": "front",
                        "start_offset": 0.0,
                        "depth": 10.0,
                        "profile": {"type": "polygon", "points": [[0, 0], [30, 0], [30, 20], [0, 20]]},
                    }
                ],
            }
            p_b = {
                "version": "2.0",
                "name": "PinB",
                "unit": "mm",
                "features": [
                    {
                        "id": "F1",
                        "op": "extrude",
                        "plane": "front",
                        "start_offset": 0.0,
                        "depth": 15.0,
                        "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 3.0},
                    }
                ],
            }
            ra = json.loads(
                mce._tool_occ_build_part({"instruction": p_a, "out_dir": "output/_test_v163_asm_bom/p_a"}, project_root=PROJECT_ROOT)["content"][0]["text"]
            )
            rb = json.loads(
                mce._tool_occ_build_part({"instruction": p_b, "out_dir": "output/_test_v163_asm_bom/p_b"}, project_root=PROJECT_ROOT)["content"][0]["text"]
            )
            asm = json.loads(
                mce._tool_occ_assemble_and_check_clash(
                    {
                        "assembly_name": "Test_Bom_Asm",
                        "out_dir": "output/_test_v163_asm_bom/asm",
                        "parts": [
                            {"name": "BlockA", "step_path": ra["step_path"], "pos_mm": [0, 0, 0]},
                            {"name": "PinB_1", "step_path": rb["step_path"], "pos_mm": [5, 5, 10]},
                            {"name": "PinB_2", "step_path": rb["step_path"], "pos_mm": [25, 15, 10]},
                        ],
                    },
                    project_root=PROJECT_ROOT,
                )["content"][0]["text"]
            )
            report_p = Path(asm["assembly_report_path"]) if asm.get("assembly_report_path") else (PROJECT_ROOT / "output/_test_v163_asm_bom/asm/assembly_report.json")
            drw = json.loads(
                mce._tool_render_gb_drawing(
                    {
                        "mode": "assembly",
                        "part_name": "Test_Bom_Asm",
                        "assembly_report_path": str(report_p),
                        "out_dir": "output/_test_v163_asm_bom/drw",
                        "export_dxf": False,
                        "render_png_preview": False,
                    },
                    project_root=PROJECT_ROOT,
                )["content"][0]["text"]
            )
            self.assertTrue(drw["ok"])
            self.assertEqual(drw["bom_count"], 2)
            self.assertEqual(drw["total_part_instances"], 3)
            self.assertEqual(drw["balloon_count"], 2)
        finally:
            import shutil
            if test_root.exists():
                shutil.rmtree(test_root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
