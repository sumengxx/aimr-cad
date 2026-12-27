# -*- coding: utf-8 -*-
"""Plugin v1.4.0 Cross-Tool Composition, Textbook COTS, OCC & FEA Pressure Regression Tests.

Zero-COM, zero-SolidWorks positive + negative tests covering:
  1. Unified authorized user workspace (`AIMR_USER_WORKSPACE`) across pure-OSS OCC tools
     + negative security guards (traversal `..`, `.env`, protected `src/` blocked).
  2. Custom `out_dir` assembly -> `render_gb_drawing(mode="assembly")` automatic discovery
     via `assembly_id` + `step_path` and explicit `assembly_report_path`.
  3. True single-part `helical` screw motion joint (positive clearance + negative over-travel
     clash control) + exact 3D B-rep `clearance_summary.min_positive_clearance_mm`.
  4. OCC kernel upgrades: standalone 360-deg circle torus meshing (4-arc split), real
     asymmetric chamfer (`distance2` & `angle != 45`), and `pattern` of `loft` + `sweep`.
  5. 5 extended textbook COTS & transmission parts (`spur_gear` + GB/T 1096 keyway,
     `double_end_stud`, `dowel_pin`, `bore_circlip`, `o_ring`) + invalid spec rejection.
  6. 3D C3D10 FEA normal surface pressure (`face`), auto-detected internal pressure cavities
     (`internal_cavities` vs Lame thick-wall cylinder), `radial_bore`, and solid-body rejection.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import (
    cots_standard_parts,
    mcp_cad_engine,
    occ_acceptance,
    occ_builder,
    schema,
)


def _call_tool(name: str, args: dict) -> tuple[dict, bool]:
    raw = mcp_cad_engine.dispatch_tool(name, args, project_root=ROOT)
    payload = json.loads(raw["content"][0]["text"])
    return payload, bool(raw.get("isError", False))


class TestV140CompositionAndCots(unittest.TestCase):
    def test_1_unified_workspace_sandbox_and_security_guards(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v140_ws_") as tmp_ws:
            old_ws = os.environ.get("AIMR_USER_WORKSPACE")
            os.environ["AIMR_USER_WORKSPACE"] = tmp_ws
            try:
                out_dir = Path(tmp_ws) / "custom_job"
                res, is_err = _call_tool(
                    "occ_build_part",
                    {
                        "out_dir": str(out_dir),
                        "instruction": {
                            "version": "2.0",
                            "name": "WsBlock",
                            "unit": "mm",
                            "features": [
                                {
                                    "id": "b1",
                                    "op": "extrude",
                                    "plane": "front",
                                    "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": 20.0, "h": 15.0},
                                    "depth": 10.0,
                                }
                            ],
                        },
                    },
                )
                self.assertFalse(is_err, res)
                self.assertTrue(res["ok"])
                step_p = Path(res["step_path"]).resolve()
                self.assertTrue(step_p.is_file())
                self.assertTrue(step_p.is_relative_to(Path(tmp_ws).resolve()))

                # Authorized workspace files must be readable by downstream pure-OSS tools
                meas, meas_err = _call_tool("occ_measure_and_accept_step", {"step_path": str(step_p)})
                self.assertFalse(meas_err, meas)
                self.assertAlmostEqual(meas["measured"]["volume_mm3"], 3000.0, delta=1.0)

                # Negative security controls: traversal, protected repo dir, and sensitive .env must be rejected
                with self.assertRaises(PermissionError):
                    mcp_cad_engine.resolve_safe_out_dir("../outside_escape", project_root=ROOT)
                with self.assertRaises(PermissionError):
                    mcp_cad_engine.resolve_safe_out_dir("src/hack_out", project_root=ROOT)
                with self.assertRaises(PermissionError):
                    mcp_cad_engine.resolve_safe_read_path(str(Path(tmp_ws) / ".env"), project_root=ROOT, must_exist=False)
            finally:
                if old_ws is None:
                    os.environ.pop("AIMR_USER_WORKSPACE", None)
                else:
                    os.environ["AIMR_USER_WORKSPACE"] = old_ws

    def test_2_helical_joint_clearance_and_assembly_drawing_handoff(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v140_asm_") as tmp_ws:
            old_ws = os.environ.get("AIMR_USER_WORKSPACE")
            os.environ["AIMR_USER_WORKSPACE"] = tmp_ws
            try:
                p_dir = Path(tmp_ws) / "parts"
                sleeve, _ = _call_tool(
                    "occ_build_part",
                    {
                        "out_dir": str(p_dir),
                        "instruction": {
                            "version": "2.0",
                            "name": "GuideBushing",
                            "unit": "mm",
                            "features": [
                                {"id": "b", "op": "extrude", "plane": "front", "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 20.0}, "depth": 20.0},
                                {"id": "h", "op": "hole", "on": "b.top", "positions": [[0.0, 0.0]], "diameter": 24.0, "through": True},
                            ],
                        },
                    },
                )
                spindle, _ = _call_tool(
                    "occ_build_part",
                    {
                        "out_dir": str(p_dir),
                        "instruction": {
                            "version": "2.0",
                            "name": "ScrewShaft",
                            "unit": "mm",
                            "features": [
                                {"id": "s", "op": "extrude", "plane": "front", "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 9.5}, "depth": 30.0},
                            ],
                        },
                    },
                )
                stop_cap, _ = _call_tool(
                    "occ_build_part",
                    {
                        "out_dir": str(p_dir),
                        "instruction": {
                            "version": "2.0",
                            "name": "TopStopCap",
                            "unit": "mm",
                            "features": [
                                {"id": "c", "op": "extrude", "plane": "front", "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 18.0}, "depth": 6.0},
                            ],
                        },
                    },
                )

                # Positive: exact 2.5 mm radial clearance & 0-8 mm helical screw stroke clears cap at z=42 mm
                asm_ok, is_err = _call_tool(
                    "occ_assemble_and_check_clash",
                    {
                        "assembly_name": "HelicalValveDemo",
                        "out_dir": str(Path(tmp_ws) / "asm_ok"),
                        "parts": [
                            {"id": "sleeve", "name": "GuideBushing", "step_path": sleeve["step_path"], "pos_mm": [0, 0, 0]},
                            {"id": "spindle", "name": "ScrewShaft", "step_path": spindle["step_path"], "pos_mm": [0, 0, 0]},
                            {"id": "cap", "name": "TopStopCap", "step_path": stop_cap["step_path"], "pos_mm": [0, 0, 42.0]},
                        ],
                        "motion_joints": [
                            {
                                "id": "screw_drive",
                                "type": "helical",
                                "parts": ["spindle"],
                                "axis": "z",
                                "pivot_mm": [0, 0, 0],
                                "pitch_mm": 2.0,
                                "drive_unit": "mm",
                                "min_val": 0.0,
                                "max_val": 8.0,
                                "steps": 3,
                            }
                        ],
                    },
                )
                self.assertFalse(is_err, asm_ok)
                self.assertTrue(asm_ok["ok"])
                self.assertEqual(asm_ok["motion_status"], "CLEARANCE_OK")
                self.assertAlmostEqual(asm_ok["clearance_summary"]["min_positive_clearance_mm"], 2.5, delta=0.02)
                self.assertEqual(asm_ok["motion_sweeps"][0]["type"], "helical")
                self.assertAlmostEqual(asm_ok["motion_sweeps"][0]["pitch_mm"], 2.0, delta=1e-6)

                # Zero-unpack assembly drawing handoff from custom out_dir via assembly_id + step_path
                drw_auto, drw_err = _call_tool(
                    "render_gb_drawing",
                    {
                        "mode": "assembly",
                        "assembly_id": asm_ok["assembly_id"],
                        "step_path": asm_ok["step_path"],
                        "out_dir": str(Path(tmp_ws) / "drawings_auto"),
                        "export_dxf": True,
                    },
                )
                self.assertFalse(drw_err, drw_auto)
                self.assertTrue(drw_auto["ok"])
                self.assertTrue(Path(drw_auto["pdf_path"]).is_file())
                self.assertTrue(Path(drw_auto["dxf_path"]).is_file())

                # Explicit assembly_report_path handoff
                report_json = Path(asm_ok["step_path"]).parent / "assembly_report.json"
                self.assertTrue(report_json.is_file())
                drw_rep, rep_err = _call_tool(
                    "render_gb_drawing",
                    {
                        "mode": "assembly",
                        "assembly_report_path": str(report_json),
                        "out_dir": str(Path(tmp_ws) / "drawings_rep"),
                        "export_dxf": False,
                    },
                )
                self.assertFalse(rep_err, drw_rep)
                self.assertTrue(Path(drw_rep["pdf_path"]).is_file())

                # Negative control: over-travel helical stroke (20 mm) MUST collide with TopStopCap at z=42 mm!
                asm_clash, _ = _call_tool(
                    "occ_assemble_and_check_clash",
                    {
                        "assembly_name": "HelicalOverTravel",
                        "out_dir": str(Path(tmp_ws) / "asm_clash"),
                        "parts": [
                            {"id": "sleeve", "name": "GuideBushing", "step_path": sleeve["step_path"], "pos_mm": [0, 0, 0]},
                            {"id": "spindle", "name": "ScrewShaft", "step_path": spindle["step_path"], "pos_mm": [0, 0, 0]},
                            {"id": "cap", "name": "TopStopCap", "step_path": stop_cap["step_path"], "pos_mm": [0, 0, 42.0]},
                        ],
                        "motion_joints": [
                            {
                                "id": "screw_overtravel",
                                "type": "helical",
                                "parts": ["spindle"],
                                "axis": "z",
                                "pivot_mm": [0, 0, 0],
                                "pitch_mm": 2.0,
                                "drive_unit": "mm",
                                "min_val": 0.0,
                                "max_val": 20.0,
                                "steps": 3,
                            }
                        ],
                    },
                )
                self.assertEqual(asm_clash["motion_status"], "INTERFERENCE_DETECTED")
                self.assertGreater(asm_clash["motion_sweeps"][0]["stations"][-1]["clash_count"], 0)
            finally:
                if old_ws is None:
                    os.environ.pop("AIMR_USER_WORKSPACE", None)
                else:
                    os.environ["AIMR_USER_WORKSPACE"] = old_ws

    def test_3_occ_asymmetric_chamfer_and_pattern_loft_sweep(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v140_occ_") as tmp_dir:
            td = Path(tmp_dir)
            # Asymmetric chamfer distance=1.0, distance2=3.0 on 10x10x10 cube -> exact vol = 944.000 mm^3
            res_asym = occ_builder.build_part_occ(
                {
                    "version": "2.0",
                    "name": "AsymBox",
                    "unit": "mm",
                    "features": [
                        {"id": "f1", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": -5.0, "y": -5.0, "w": 10.0, "h": 10.0}, "depth": 10.0},
                        {"id": "f2", "op": "chamfer", "distance": 1.0, "distance2": 3.0, "target": "f1.top_edges"},
                    ],
                },
                out_dir=td,
            )
            m_asym = occ_acceptance.measure_step_geometry(res_asym["step"])
            self.assertEqual(m_asym["body_count"], 1)
            self.assertEqual(res_asym["warnings"], [])
            self.assertAlmostEqual(m_asym["volume_mm3"], 944.0, delta=0.05)

            # Angle=30 deg must differ materially from angle=45 deg
            res_30 = occ_builder.build_part_occ(
                {
                    "version": "2.0",
                    "name": "Ang30Box",
                    "unit": "mm",
                    "features": [
                        {"id": "f1", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": -10.0, "y": -10.0, "w": 20.0, "h": 20.0}, "depth": 20.0},
                        {"id": "f2", "op": "chamfer", "distance": 2.0, "angle": 30.0, "target": "f1.top_edges"},
                    ],
                },
                out_dir=td,
            )
            res_45 = occ_builder.build_part_occ(
                {
                    "version": "2.0",
                    "name": "Ang45Box",
                    "unit": "mm",
                    "features": [
                        {"id": "f1", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": -10.0, "y": -10.0, "w": 20.0, "h": 20.0}, "depth": 20.0},
                        {"id": "f2", "op": "chamfer", "distance": 2.0, "angle": 45.0, "target": "f1.top_edges"},
                    ],
                },
                out_dir=td,
            )
            v30 = occ_acceptance.measure_step_geometry(res_30["step"])["volume_mm3"]
            v45 = occ_acceptance.measure_step_geometry(res_45["step"])["volume_mm3"]
            self.assertGreater(v30 - v45, 50.0)

            # Negative control: distance2 <= 0 must be rejected by Schema v2
            with self.assertRaises(schema.SchemaError):
                schema.validate_instruction(
                    {
                        "version": "2.0",
                        "name": "BadChamfer",
                        "unit": "mm",
                        "features": [
                            {"id": "f1", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10}, "depth": 10},
                            {"id": "f2", "op": "chamfer", "distance": 1.0, "distance2": -2.0, "target": "f1.top_edges"},
                        ],
                    }
                )

            # Circular pattern of lofted bosses
            res_pat = occ_builder.build_part_occ(
                {
                    "version": "2.0",
                    "name": "PatLoftDisk",
                    "unit": "mm",
                    "features": [
                        {"id": "base", "op": "extrude", "plane": "front", "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 40.0}, "depth": 8.0},
                        {
                            "id": "lug_loft",
                            "op": "loft",
                            "mode": "add",
                            "sections": [
                                {"plane": "front", "offset": 8.0, "profile": {"type": "circle", "cx": 26.0, "cy": 0.0, "r": 6.0}},
                                {"plane": "front", "offset": 20.0, "profile": {"type": "circle", "cx": 26.0, "cy": 0.0, "r": 3.0}},
                            ],
                        },
                        {"id": "pat", "op": "pattern", "type": "circular", "source": "lug_loft", "count": 4, "axis": "z", "center": [0.0, 0.0], "angle": 360.0},
                    ],
                },
                out_dir=td,
            )
            m_pat = occ_acceptance.measure_step_geometry(res_pat["step"])
            expected_vol = math.pi * 40.0**2 * 8.0 + 4.0 * (math.pi * 12.0 / 3.0) * (6.0**2 + 6.0 * 3.0 + 3.0**2)
            self.assertEqual(m_pat["body_count"], 1)
            self.assertEqual(res_pat["warnings"], [])
            self.assertAlmostEqual(m_pat["volume_mm3"], expected_vol, delta=5.0)

    def test_4_five_new_textbook_cots_families_and_negative_rejection(self):
        self.assertGreaterEqual(len(cots_standard_parts.COTS_FAMILIES), 12)
        with tempfile.TemporaryDirectory(prefix="aimr_v140_cots_") as tmp_ws:
            old_ws = os.environ.get("AIMR_USER_WORKSPACE")
            os.environ["AIMR_USER_WORKSPACE"] = tmp_ws
            try:
                cases = [
                    ("spur_gear", {"module_mm": 2.0, "teeth": 20, "face_width_mm": 16.0, "bore_d_mm": 14.0, "keyway": True}, [44.0, 44.0, 16.0]),
                    ("double_end_stud", {"spec": "M12", "length_mm": 50.0}, [12.0, 12.0, 50.0]),
                    ("dowel_pin", {"spec": "8", "length_mm": 30.0}, [8.0, 8.0, 30.0]),
                    ("bore_circlip", {"spec": "47"}, None),
                    ("o_ring", {"spec": "25x2.65"}, [30.3, 30.3, 2.65]),
                ]
                for fam, kw, exp_dims in cases:
                    res, is_err = _call_tool(
                        "generate_cots_standard_part",
                        {"family": fam, "build_step": True, "out_dir": tmp_ws, **kw},
                    )
                    self.assertFalse(is_err, f"{fam}: {res}")
                    self.assertTrue(res["ok"])
                    step_p = res["build"]["step_path"]
                    meas = occ_acceptance.measure_step_geometry(step_p)
                    self.assertEqual(meas["body_count"], 1, fam)
                    self.assertEqual(res["build"].get("warnings") or [], [], fam)
                    if exp_dims is not None:
                        got = sorted(meas["dims_mm"])
                        for g, e in zip(got, sorted(exp_dims)):
                            self.assertAlmostEqual(g, e, delta=0.15, msg=f"{fam} dims {got} vs {exp_dims}")

                # Negative control: invalid teeth count or unknown circlip spec must fail cleanly
                with self.assertRaises(ValueError):
                    cots_standard_parts.generate_cots_part("spur_gear", "m2z3")
                with self.assertRaises(ValueError):
                    cots_standard_parts.generate_cots_part("bore_circlip", "9999")
            finally:
                if old_ws is None:
                    os.environ.pop("AIMR_USER_WORKSPACE", None)
                else:
                    os.environ["AIMR_USER_WORKSPACE"] = old_ws

    def test_5_c3d10_fea_surface_and_internal_cavity_pressure_loads(self):
        with tempfile.TemporaryDirectory(prefix="aimr_v140_fea_") as tmp_ws:
            old_ws = os.environ.get("AIMR_USER_WORKSPACE")
            os.environ["AIMR_USER_WORKSPACE"] = tmp_ws
            try:
                # 5a. Lame thick-walled hollow cylinder (Ri=15, Ro=25, H=50, p=10 MPa)
                cyl_built, _ = _call_tool(
                    "occ_build_part",
                    {
                        "out_dir": tmp_ws,
                        "instruction": {
                            "version": "2.0",
                            "name": "LameVessel",
                            "unit": "mm",
                            "features": [
                                {"id": "outer", "op": "extrude", "plane": "front", "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 25.0}, "depth": 50.0},
                                {"id": "bore", "op": "hole", "on": "outer.top", "positions": [[0.0, 0.0]], "diameter": 30.0, "through": True},
                            ],
                        },
                    },
                )
                fea_int, is_err = _call_tool(
                    "run_fea_c3d10",
                    {
                        "step_path": cyl_built["step_path"],
                        "fixed_face": "z_min",
                        "pressure_mpa": 10.0,
                        "pressure_region": "internal_cavities",
                        "material": "45_QT",
                        "h_max_mm": 8.0,
                        "n_modes": 1,
                    },
                )
                self.assertFalse(is_err, fea_int)
                self.assertTrue(fea_int["ok"])
                exact_area = 2.0 * math.pi * 15.0 * 50.0
                self.assertAlmostEqual(fea_int["pressure_load"]["wetted_area_mm2"], exact_area, delta=exact_area * 0.02)
                self.assertLess(fea_int["results"]["equilibrium_rel_err"], 1e-8)
                self.assertGreater(fea_int["results"]["engineering_vm_mpa"], 20.0)
                self.assertLess(fea_int["results"]["engineering_vm_mpa"], 34.0)

                # 5b. radial_bore mode with explicit bore_radius_mm=15.0
                fea_bore, b_err = _call_tool(
                    "run_fea_c3d10",
                    {
                        "step_path": cyl_built["step_path"],
                        "fixed_face": "z_min",
                        "pressure_mpa": 10.0,
                        "pressure_region": "radial_bore",
                        "bore_axis": "z",
                        "bore_radius_mm": 15.0,
                        "material": "45_QT",
                        "h_max_mm": 8.5,
                        "n_modes": 0,
                    },
                )
                self.assertFalse(b_err, fea_bore)
                self.assertAlmostEqual(fea_bore["pressure_load"]["wetted_area_mm2"], exact_area, delta=exact_area * 0.02)
                self.assertLess(fea_bore["results"]["equilibrium_rel_err"], 1e-8)

                # 5c. Planar face compression patch test (20x20x20 solid box, p=10 MPa on z_max -> Fz=-4000 N)
                box_built, _ = _call_tool(
                    "occ_build_part",
                    {
                        "out_dir": tmp_ws,
                        "instruction": {
                            "version": "2.0",
                            "name": "SolidPatchBox",
                            "unit": "mm",
                            "features": [
                                {"id": "b", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": 20.0, "h": 20.0}, "depth": 20.0},
                            ],
                        },
                    },
                )
                fea_face, f_err = _call_tool(
                    "run_fea_c3d10",
                    {
                        "step_path": box_built["step_path"],
                        "fixed_face": "z_min",
                        "pressure_mpa": 10.0,
                        "pressure_region": "face",
                        "pressure_face": "z_max",
                        "material": "45_QT",
                        "h_max_mm": 8.0,
                        "n_modes": 0,
                    },
                )
                self.assertFalse(f_err, fea_face)
                self.assertAlmostEqual(fea_face["pressure_load"]["wetted_area_mm2"], 400.0, delta=0.5)
                self.assertAlmostEqual(fea_face["pressure_load"]["pressure_force_sum_n"][2], -4000.0, delta=1.0)
                self.assertLess(fea_face["results"]["equilibrium_rel_err"], 1e-8)

                # 5d. Negative control: internal_cavities on a solid cavity-free box MUST fail cleanly!
                fea_neg, neg_err = _call_tool(
                    "run_fea_c3d10",
                    {
                        "step_path": box_built["step_path"],
                        "fixed_face": "z_min",
                        "pressure_mpa": 10.0,
                        "pressure_region": "internal_cavities",
                        "material": "45_QT",
                        "h_max_mm": 8.0,
                        "n_modes": 0,
                    },
                )
                self.assertTrue(neg_err)
                self.assertFalse(fea_neg["ok"])
            finally:
                if old_ws is None:
                    os.environ.pop("AIMR_USER_WORKSPACE", None)
                else:
                    os.environ["AIMR_USER_WORKSPACE"] = old_ws

    def test_6_fea_6strategy_mesh_fallback_and_plc_diagnostic(self):
        from unittest.mock import patch
        import gmsh
        from core import workbench_fea_engine as fea_engine

        with tempfile.TemporaryDirectory(prefix="aimr_v141_fea_fallback_") as td:
            res_box = occ_builder.build_part_occ(
                {
                    "version": "2.0",
                    "name": "FallbackBox",
                    "unit": "mm",
                    "features": [
                        {"id": "b", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0.0, "y": 0.0, "w": 20.0, "h": 20.0}, "depth": 20.0},
                    ],
                },
                out_dir=td,
            )
            step_path = res_box["step"]

            # 6a. First two strategies fail -> 3rd strategy (MeshAdapt 2D + linear_then_elevate + setOrder(2)) recovers cleanly!
            real_generate = gmsh.model.mesh.generate
            real_set_order = gmsh.model.mesh.setOrder
            attempts = {"gen": 0, "set_order": 0}

            def flaky_generate(dim=3):
                attempts["gen"] += 1
                if attempts["gen"] <= 2:
                    raise Exception("PLC Error: A segment and a facet intersect at point (1, 2, 3)")
                return real_generate(dim)

            def spy_set_order(order):
                attempts["set_order"] += 1
                return real_set_order(order)

            with patch.object(gmsh.model.mesh, "generate", side_effect=flaky_generate), \
                 patch.object(gmsh.model.mesh, "setOrder", side_effect=spy_set_order):
                mesh = fea_engine.mesh_geometry_in_memory(step_path, h_max_mm=10.0, curvature_pts=10)
            self.assertEqual(attempts["gen"], 3)
            self.assertEqual(attempts["set_order"], 1)
            self.assertGreater(len(mesh["nodes"]), 10)
            self.assertGreater(len(mesh["tets"]), 0)

            # 6b. All 6 strategies fail with PLC Error -> actionable Chinese diagnostic naming strategies & tangent-seam fix!
            fail_calls = {"gen": 0}

            def always_plc(dim=3):
                fail_calls["gen"] += 1
                raise Exception("PLC Error: A segment and a facet intersect at point (0, 0, 10)")

            with patch.object(gmsh.model.mesh, "generate", side_effect=always_plc):
                with self.assertRaises(RuntimeError) as ctx:
                    fea_engine.mesh_geometry_in_memory(step_path, h_max_mm=10.0, curvature_pts=10)
            self.assertEqual(fail_calls["gen"], 6)
            err_text = str(ctx.exception)
            self.assertIn("6 种策略", err_text)
            self.assertIn("PLC Error", err_text)
            self.assertIn("0.5–1.0 mm", err_text)

    def test_7_drawing_audit_multi_position_datum_hole_subfeatures(self):
        from core import drawing_audit

        sources = [{"id": "S1", "path": "drawing.png", "sha256": "a" * 64}]
        audit_doc = {
            "version": 1,
            "id": "flange_hole_audit_v141",
            "scope": "complete_part",
            "sources": sources,
            "views": [{"id": "FRONT", "label": "Front", "reviewed": True}],
            "dimensions": [
                {"id": "d_bolt", "kind": "given", "value_mm": 14.0, "unit": "mm", "view": "FRONT", "evidence": "2x dia 14"},
            ],
            "equations": [],
            "requirements": [
                {
                    "id": "REQ_BOLTS",
                    "view": "FRONT",
                    "evidence": "2x flange bolt holes",
                    "dimensions": ["d_bolt"],
                    "feature_ids": ["F_BASE", "F_BOLTS"],
                    "check_ids": ["CHK_BOLTS"],
                    "check_bindings": [{"check_id": "CHK_BOLTS", "field": ["radius_mm"], "expression": "d_bolt / 2"}],
                }
            ],
        }
        instruction = {
            "version": "2.0",
            "name": "FlangeHoleAuditTest",
            "unit": "mm",
            "features": [
                {"id": "F_BASE", "op": "extrude"},
                {"id": "F_BOLTS", "op": "hole", "positions": [[20.0, 0.0], [-20.0, 0.0]]},
            ],
        }
        spec = {
            "sources": sources,
            "checks": [
                {"id": "CHK_BOLTS", "metric": "cylinder_group", "critical": True, "radius_mm": 7.0},
            ],
        }
        passed_checks = [{"id": "CHK_BOLTS", "status": "passed", "critical": True}]

        # Positive: all N expanded sub-features (_1, _2) exist in reopened native tree
        res_ok = drawing_audit.verify(
            audit_doc, instruction, spec, passed_checks, ["F_BASE[Extrusion]", "F_BOLTS_1[ICE]", "F_BOLTS_2[ICE]"]
        )
        self.assertTrue(res_ok["geometry_verified"], res_ok)

        # Negative: missing _2 must fail with MISSING_NATIVE_FEATURE (never accept partial holes!)
        res_partial = drawing_audit.verify(
            audit_doc, instruction, spec, passed_checks, ["F_BASE[Extrusion]", "F_BOLTS_1[ICE]"]
        )
        self.assertFalse(res_partial["geometry_verified"])
        self.assertIn("MISSING_NATIVE_FEATURE", res_partial["requirements"][0]["issues"])


if __name__ == "__main__":
    unittest.main()
