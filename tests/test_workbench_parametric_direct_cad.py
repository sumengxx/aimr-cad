# -*- coding: utf-8 -*-
"""Comprehensive tests for Breakthrough 3: Global Parametric Equations + B-rep Topology & Direct 3D STEP Editing."""

from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import run_web  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import mcp_server as mcp  # noqa: E402
from core import (  # noqa: E402
    occ_assembly,
    occ_builder,
    occ_direct_edit,
    parametric_equations as pe,
    schema,
    step_importer,
)


def _parametric_flange_instruction(name: str = "B3_Param_Flange") -> dict:
    return {
        "version": "2.0",
        "unit": "mm",
        "name": name,
        "manufacturing": {"material": "6061-T6"},
        "params": {
            "D": {"value": 120, "min": 60, "max": 300, "unit": "mm"},
            "T": {"value": 16, "min": 6, "max": 60, "unit": "mm"},
            "PCD": "D - 24",
            "R_OUT": "D / 2",
            "BORE_D": "round(D * 0.3)",
            "BOLT_D": 10,
        },
        "features": [
            {
                "id": "DISC",
                "op": "extrude",
                "plane": "front",
                "profile": {"type": "circle", "cx": 0, "cy": 0, "r": "R_OUT"},
                "depth": "T",
            },
            {
                "id": "BORE",
                "op": "hole",
                "plane": "front",
                "start_offset": "T",
                "diameter": "BORE_D",
                "through": True,
                "positions": [[0, 0]],
            },
            {
                "id": "BOLTS",
                "op": "hole",
                "plane": "front",
                "start_offset": "T",
                "diameter": "BOLT_D",
                "through": True,
                "positions": [
                    ["=PCD / 2", 0],
                    ["=-PCD / 2", 0],
                    [0, {"$expr": "PCD / 2"}],
                    [0, {"$expr": "-PCD / 2"}],
                ],
            },
        ],
    }


class TestBreakthrough3ParametricAndDirectCad(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.run_tag = f"_b3_test_{uuid4().hex[:8]}"
        cls.work_dir = ROOT / "output" / cls.run_tag
        cls.work_dir.mkdir(parents=True, exist_ok=True)
        cls.extra_cleanup: list[Path] = []
        cls.client = TestClient(run_web.app)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.work_dir, ignore_errors=True)
        for p in cls.extra_cleanup:
            shutil.rmtree(p, ignore_errors=True)

    def test_01_parametric_equations_solver_and_security(self) -> None:
        solved = pe.solve_parameter_table(
            {
                "D": 120,
                "T": {"value": 16, "min": 5, "max": 50},
                "PCD": "D - 24",
                "HALF_PCD": "PCD / 2",
                "DIAG": "hypot(D, T)",
                "ANG_X": "HALF_PCD * cos(radians(60))",
            }
        )
        vals = solved["values"]
        self.assertEqual(vals["PCD"], 96.0)
        self.assertEqual(vals["HALF_PCD"], 48.0)
        self.assertAlmostEqual(vals["DIAG"], math.hypot(120, 16), places=4)
        self.assertAlmostEqual(vals["ANG_X"], 24.0, places=4)
        # Topological order must resolve D before PCD before HALF_PCD
        order = solved["order"]
        self.assertLess(order.index("D"), order.index("PCD"))
        self.assertLess(order.index("PCD"), order.index("HALF_PCD"))

        # Protected string keys must never be mangled even if a param shares a name
        res = pe.resolve_parametric_instruction(
            {
                "version": "2.0",
                "unit": "mm",
                "name": "D",
                "params": {"D": 100},
                "features": [
                    {
                        "id": "D",
                        "op": "extrude",
                        "plane": "front",
                        "profile": {"type": "rect", "x": "=-D/2", "y": "=-D/2", "w": "D", "h": "D"},
                        "depth": 10,
                    }
                ],
            }
        )
        self.assertEqual(res["instruction"]["name"], "D")
        self.assertEqual(res["instruction"]["features"][0]["id"], "D")
        self.assertEqual(res["instruction"]["features"][0]["profile"]["w"], 100)
        self.assertEqual(res["instruction"]["features"][0]["profile"]["x"], -50)

        # Cycle detection
        with self.assertRaises(pe.ParametricEquationError) as ctx:
            pe.solve_parameter_table({"A": "B + 1", "B": "A + 1"})
        self.assertIn("循环引用", str(ctx.exception))

        # Undefined variable, division by zero, bounds violation
        with self.assertRaises(pe.ParametricEquationError):
            pe.solve_parameter_table({"A": "NO_SUCH_VAR + 2"})
        with self.assertRaises(pe.ParametricEquationError):
            pe.solve_parameter_table({"A": "10 / (5 - 5)"})
        with self.assertRaises(pe.ParametricEquationError):
            pe.solve_parameter_table({"T": {"value": 100, "min": 5, "max": 50}})

        # AST sandbox security guards: reject dunders, imports, attribute access, huge powers
        for evil in (
            "__import__('os').system('echo pwn')",
            "(1).__class__.__bases__",
            "eval('1+1')",
            "2 ** 500",
            "lambda x: x",
        ):
            with self.assertRaises(pe.ParametricEquationError, msg=f"Must reject: {evil}"):
                pe.evaluate_expression(evil, {"D": 100.0})

    def test_02_parametric_part_and_assembly_regeneration(self) -> None:
        instr = _parametric_flange_instruction("B3_Flange_Regen")
        # Schema validation automatically resolves parametric expressions
        norm = schema.validate_instruction(instr)
        self.assertEqual(norm["resolved_params"]["PCD"], 96.0)
        self.assertEqual(norm["features"][0]["profile"]["r"], 60.0)

        # Build baseline (D=120, T=16) and parametric override (D=160, T=22)
        b1 = occ_builder.build_part_occ(instr, out_dir=self.work_dir / "part_120")
        b2 = occ_builder.build_part_occ(
            instr,
            out_dir=self.work_dir / "part_160",
            param_overrides={"D": 160, "T": 22},
        )
        self.assertAlmostEqual(b1["dims_mm"][0], 120.0, delta=0.25)
        self.assertAlmostEqual(b1["dims_mm"][2], 16.0, delta=0.25)
        self.assertAlmostEqual(b2["dims_mm"][0], 160.0, delta=0.25)
        self.assertAlmostEqual(b2["dims_mm"][2], 22.0, delta=0.25)
        self.assertEqual(b2["resolved_params"]["PCD"], 136.0)
        self.assertEqual(b2["resolved_params"]["BORE_D"], 48.0)

        # Verify mesh.json carries B-rep faces & edges_meta topology
        mesh1 = json.loads(Path(b1["mesh_json"]).read_text(encoding="utf-8"))
        self.assertGreaterEqual(mesh1["topology_summary"]["face_count"], 8)
        self.assertGreaterEqual(mesh1["topology_summary"]["hole_faces"], 5)
        self.assertTrue(all("face_id" in f and "tri_count" in f for f in mesh1["faces"]))
        self.assertTrue(all("edge_id" in e and "seg_count" in e for e in mesh1["edges_meta"]))

        # Assembly-level shared parameters driving 2 mating parts + pos_mm simultaneously
        asm_parts = [
            {
                "id": "flange_base",
                "name": "FlangeBase",
                "instruction": {
                    "version": "2.0",
                    "unit": "mm",
                    "name": "AsmBase",
                    "features": [
                        {
                            "id": "B",
                            "op": "extrude",
                            "plane": "front",
                            "profile": {"type": "circle", "cx": 0, "cy": 0, "r": "D / 2"},
                            "depth": "T",
                        }
                    ],
                },
            },
            {
                "id": "flange_cap",
                "name": "FlangeCap",
                "pos_mm": [0, 0, "T"],
                "instruction": {
                    "version": "2.0",
                    "unit": "mm",
                    "name": "AsmCap",
                    "features": [
                        {
                            "id": "C",
                            "op": "extrude",
                            "plane": "front",
                            "profile": {"type": "circle", "cx": 0, "cy": 0, "r": "D / 2"},
                            "depth": "T / 2",
                        }
                    ],
                },
            },
        ]
        asm = occ_assembly.build_occ_assembly(
            "B3_Param_Asm",
            asm_parts,
            params={"D": 100, "T": 12},
            param_overrides={"D": 150, "T": 18},
            out_dir=self.work_dir / "asm_150",
        )
        self.assertTrue(asm["ok"])
        self.assertTrue(asm["interference_free"])
        self.assertAlmostEqual(asm["bbox_mm"][0], 150.0, delta=0.3)
        self.assertAlmostEqual(asm["bbox_mm"][2], 27.0, delta=0.3)
        self.assertEqual(asm["resolved_params"]["D"], 150.0)
        self.assertEqual(asm["resolved_params"]["T"], 18.0)

    def test_03_external_step_topology_and_all_five_direct_edits(self) -> None:
        # Build a clean flanged ring STEP, then re-import it as an EXTERNAL STEP file
        ring_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "External_Source_Ring",
            "features": [
                {
                    "id": "RING",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 60},
                    "depth": 16,
                },
                {
                    "id": "BORE",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 16,
                    "diameter": 36,
                    "through": True,
                    "positions": [[0, 0]],
                },
            ],
        }
        src_built = occ_builder.build_part_occ(ring_instr, out_dir=self.work_dir / "ext_src")
        ext_imp = step_importer.import_external_step_bytes(
            "customer_flange.step",
            Path(src_built["step"]).read_bytes(),
            project_root=ROOT,
        )
        ext_step = Path(ext_imp["step_path"])
        self.extra_cleanup.append(ext_step.parent)

        topo = occ_direct_edit.inspect_step_topology(ext_step, project_root=ROOT)
        self.assertTrue(topo["ok"])
        self.assertEqual(topo["sw_solver_calls"], 0)
        top_face = next(f for f in topo["faces"] if f["kind"] == "plane" and f["normal_mm"][2] > 0.9)
        hole_face = next(f for f in topo["faces"] if f["kind"] == "cylinder" and f.get("is_hole"))
        rim_edge = next(e for e in topo["edges"] if e["kind"] == "circle" and abs(e.get("diameter_mm", 0) - 120.0) < 1.0)

        # 1. hole_on_face (off-center D=10 through hole)
        e_hole = occ_direct_edit.apply_direct_step_edit(
            ext_step,
            {"op": "hole_on_face", "face_id": top_face["face_id"], "point_mm": [42, 0, 16], "diameter_mm": 10, "through": True},
            project_root=ROOT,
            out_dir=self.work_dir / "de_hole",
        )
        self.assertAlmostEqual(e_hole["volume_delta_mm3"], -math.pi * 25.0 * 16.0, delta=2.0)

        # 2a & 2b. extrude_on_face (add rect boss + cut rect pocket)
        e_boss = occ_direct_edit.apply_direct_step_edit(
            ext_step,
            {"op": "extrude_on_face", "face_id": top_face["face_id"], "mode": "add", "shape": "rect", "point_mm": [-40, 0, 16], "width_mm": 14, "height_mm": 12, "depth_mm": 8},
            project_root=ROOT,
            out_dir=self.work_dir / "de_boss",
        )
        self.assertAlmostEqual(e_boss["volume_delta_mm3"], 14.0 * 12.0 * 8.0, delta=3.0)

        e_pocket = occ_direct_edit.apply_direct_step_edit(
            ext_step,
            {"op": "extrude_on_face", "face_id": top_face["face_id"], "mode": "cut", "shape": "rect", "point_mm": [0, 40, 16], "width_mm": 12, "height_mm": 10, "depth_mm": 6},
            project_root=ROOT,
            out_dir=self.work_dir / "de_pocket",
        )
        self.assertAlmostEqual(e_pocket["volume_delta_mm3"], -(12.0 * 10.0 * 6.0), delta=3.0)

        # 3 & 4. fillet_edges & chamfer_edges
        e_fil = occ_direct_edit.apply_direct_step_edit(
            ext_step,
            {"op": "fillet_edges", "edge_ids": [rim_edge["edge_id"]], "radius_mm": 2.0},
            project_root=ROOT,
            out_dir=self.work_dir / "de_fillet",
        )
        self.assertLess(e_fil["volume_delta_mm3"], -100.0)

        e_ch = occ_direct_edit.apply_direct_step_edit(
            ext_step,
            {"op": "chamfer_edges", "edge_ids": [rim_edge["edge_id"]], "distance_mm": 2.0},
            project_root=ROOT,
            out_dir=self.work_dir / "de_chamfer",
        )
        self.assertLess(e_ch["volume_delta_mm3"], -400.0)

        # 5a & 5b. resize_cylindrical_hole (enlarge 36 -> 46 & shrink 36 -> 24)
        e_big = occ_direct_edit.apply_direct_step_edit(
            ext_step,
            {"op": "resize_cylindrical_hole", "face_id": hole_face["face_id"], "new_diameter_mm": 46.0},
            project_root=ROOT,
            out_dir=self.work_dir / "de_big",
        )
        e_small = occ_direct_edit.apply_direct_step_edit(
            ext_step,
            {"op": "resize_cylindrical_hole", "face_id": hole_face["face_id"], "new_diameter_mm": 24.0},
            project_root=ROOT,
            out_dir=self.work_dir / "de_small",
        )
        d_big = next(f["diameter_mm"] for f in e_big["mesh"]["faces"] if f.get("is_hole"))
        d_small = next(f["diameter_mm"] for f in e_small["mesh"]["faces"] if f.get("is_hole"))
        self.assertAlmostEqual(d_big, 46.0, delta=0.05)
        self.assertAlmostEqual(d_small, 24.0, delta=0.05)

        # Error guards: wrong face kind, missing face/edge, path traversal
        with self.assertRaises(ValueError):
            occ_direct_edit.apply_direct_step_edit(
                ext_step,
                {"op": "hole_on_face", "face_id": hole_face["face_id"], "diameter_mm": 8, "through": True},
                project_root=ROOT,
                out_dir=self.work_dir / "de_err1",
            )
        with self.assertRaises(ValueError):
            occ_direct_edit.apply_direct_step_edit(
                ext_step,
                {"op": "fillet_edges", "edge_ids": ["E999"], "radius_mm": 2.0},
                project_root=ROOT,
                out_dir=self.work_dir / "de_err2",
            )
        with self.assertRaises(ValueError):
            occ_direct_edit.inspect_step_topology("../../Windows/System32/drivers/etc/hosts", project_root=ROOT)

    def test_04_fastapi_routes_and_mcp_v2_direct_cad(self) -> None:
        # 1. FastAPI /api/workbench/params/evaluate
        instr = _parametric_flange_instruction("B3_API_Flange")
        r_eval = self.client.post(
            "/api/workbench/params/evaluate",
            json={"instruction": instr, "overrides": {"D": 150, "T": 20}},
        )
        self.assertEqual(r_eval.status_code, 200, r_eval.text)
        ev = r_eval.json()
        self.assertTrue(ev["ok"])
        self.assertEqual(ev["resolved_params"]["PCD"], 126.0)
        self.assertEqual(ev["resolved_params"]["BORE_D"], 45.0)

        # Cycle error returns HTTP 400
        r_cyc = self.client.post("/api/workbench/params/evaluate", json={"params": {"X": "Y+1", "Y": "X+1"}})
        self.assertEqual(r_cyc.status_code, 400)

        # 2. FastAPI /api/workbench/occ-build (with param_overrides) -> /step-topology -> /occ-direct-edit -> download
        b = occ_builder.build_part_occ(instr, out_dir=self.work_dir / "api_part")
        r_topo = self.client.post("/api/workbench/step-topology", json={"step_path": b["step"]})
        self.assertEqual(r_topo.status_code, 200, r_topo.text)
        topo = r_topo.json()
        top_face = next(f for f in topo["faces"] if f["kind"] == "plane" and f["normal_mm"][2] > 0.9)

        r_edit = self.client.post(
            "/api/workbench/occ-direct-edit",
            json={
                "step_path": b["step"],
                "operation": {
                    "op": "hole_on_face",
                    "face_id": top_face["face_id"],
                    "point_mm": [30, 30, 16],
                    "diameter_mm": 8,
                    "through": True,
                },
            },
        )
        self.assertEqual(r_edit.status_code, 200, r_edit.text)
        ed = r_edit.json()
        self.assertTrue(ed["ok"])
        self.assertLess(ed["volume_delta_mm3"], -500.0)
        edit_dir = Path(ed["step_path"]).parent
        self.extra_cleanup.append(edit_dir)

        r_dl = self.client.get(ed["urls"]["step"])
        self.assertEqual(r_dl.status_code, 200)
        self.assertIn(b"ISO-10303-21;", r_dl.content[:256])

        # Path traversal blocked at API boundary
        r_bad = self.client.post("/api/workbench/step-topology", json={"step_path": "../../Windows/win.ini"})
        self.assertEqual(r_bad.status_code, 400)

        # 3. MCP v2 tools: occ_build_part(param_overrides) -> occ_inspect_step_topology -> occ_direct_edit_step
        m_build = mcp.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 101,
                "method": "tools/call",
                "params": {
                    "name": "occ_build_part",
                    "arguments": {
                        "instruction": instr,
                        "param_overrides": {"D": 140},
                        "out_dir": f"{self.run_tag}/mcp_param",
                    },
                },
            },
            project_root=ROOT,
        )
        mb = json.loads(m_build["result"]["content"][0]["text"])
        self.assertTrue(mb["ok"])
        self.assertAlmostEqual(mb["dims_mm"][0], 140.0, delta=0.25)

        m_topo = mcp.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 102,
                "method": "tools/call",
                "params": {"name": "occ_inspect_step_topology", "arguments": {"step_path": mb["step_path"]}},
            },
            project_root=ROOT,
        )
        mt = json.loads(m_topo["result"]["content"][0]["text"])
        self.assertTrue(mt["ok"])
        m_hole_face = next(f for f in mt["faces"] if f.get("is_hole") and abs(f["diameter_mm"] - 42.0) < 0.5)

        m_edit = mcp.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 103,
                "method": "tools/call",
                "params": {
                    "name": "occ_direct_edit_step",
                    "arguments": {
                        "step_path": mb["step_path"],
                        "operation": {
                            "op": "resize_cylindrical_hole",
                            "face_id": m_hole_face["face_id"],
                            "new_diameter_mm": 50.0,
                        },
                        "out_dir": f"{self.run_tag}/mcp_direct",
                    },
                },
            },
            project_root=ROOT,
        )
        me = json.loads(m_edit["result"]["content"][0]["text"])
        self.assertTrue(me["ok"])
        self.assertEqual(me["sw_solver_calls"], 0)
        self.assertEqual(me["operation"]["new_diameter_mm"], 50.0)


if __name__ == "__main__":
    unittest.main()
