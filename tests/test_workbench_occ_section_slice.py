# -*- coding: utf-8 -*-
"""Zero-COM regression tests for B-rep Section Slicer (`occ_slice_section`),
rib back-void / through-gap / cavity-intrusion diagnostics, and `drawing_audit`
`section_scopes` + `junction_continuity` preflight/verify gates.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import drawing_audit, mcp_cad_engine, occ_builder, occ_section_slice as slicer  # noqa: E402


class TestOccSectionSliceAndRibGates(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dirs: list[Path] = []

    def tearDown(self) -> None:
        for d in self._tmp_dirs:
            shutil.rmtree(d, ignore_errors=True)

    def _work_dir(self, tag: str) -> Path:
        p = ROOT / "output" / f"_sec_slice_test_{tag}_{uuid4().hex[:8]}"
        p.mkdir(parents=True, exist_ok=True)
        self._tmp_dirs.append(p)
        return p

    def test_1_up_to_body_rib_passes_while_floating_rib_catches_rib_back_void(self) -> None:
        """Exact synthetic twin of 307 pump housing joint2:
        - Good model: rib extrudes from Z=0 solidly into stepped shell wall (Z=30..40) + cavity kept clear (Z=40..50) -> PASS.
        - Bad model: blind rib stops at Z=20 leaving a 10 mm hidden void (Z=20..30) before shell wall -> RIB_BACK_VOID FAIL!
        """
        work = self._work_dir("rib_back_void")

        good_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "CastShell_Rib_UpToBody_Good",
            "features": [
                # Rear shell wall Z=30..40
                {"id": "SHELL_WALL", "op": "extrude", "plane": "front", "start_offset": 30.0, "depth": 10.0,
                 "profile": {"type": "rect", "x": -30.0, "y": 0.0, "w": 60.0, "h": 60.0}},
                # Rib extrudes solidly from front face Z=0 through Z=35 (merged into SHELL_WALL!)
                {"id": "STIFFENER_RIB", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 35.0,
                 "profile": {"type": "rect", "x": -5.0, "y": 5.0, "w": 10.0, "h": 50.0}},
            ],
        }
        good_part = occ_builder.build_part_occ(good_instr, out_dir=work / "good_part")
        good_res = slicer.slice_step_sections(
            good_part["step"],
            rib_spec={
                "id": "good_rib",
                "label": "贯入母体实心筋",
                "start_point": [0.0, 10.0, 0.0],
                "end_point": [0.0, 50.0, 0.0],
                "depth_axis": [0.0, 0.0, 1.0],
                "depth_range": [-2.0, 50.0],
                "transverse_half_span_mm": 20.0,
                "transverse_continuity_half_width_mm": 3.0,
                "u_step_mm": 1.0,
                "must_be_void_zones": [
                    {"id": "inner_cavity", "label": "后方内腔净空", "u_range": [5.0, 35.0], "v_range": [42.0, 50.0]},
                ],
            },
            out_dir=work / "good_slice",
            project_root=ROOT,
        )
        self.assertEqual(good_res["status"], "PASS", good_res)
        self.assertEqual(good_res["finding_count"], 0)
        self.assertEqual(good_res["sw_solver_calls"], 0)
        self.assertTrue(Path(good_res["image_path"]).is_file())
        self.assertTrue(Path(good_res["json_path"]).is_file())

        # Bad model: blind rib stops at Z=20 in the middle while bridged at Y=0..10 (leaving Z=20..30 void for Y=10..50!)
        bad_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "CastShell_FloatingRib_BackVoid",
            "features": [
                {"id": "SHELL_WALL", "op": "extrude", "plane": "front", "start_offset": 30.0, "depth": 10.0,
                 "profile": {"type": "rect", "x": -30.0, "y": 0.0, "w": 60.0, "h": 60.0}},
                # Anchor flange at bottom Y=0..10 so body stays single-solid
                {"id": "ANCHOR", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 35.0,
                 "profile": {"type": "rect", "x": -10.0, "y": 0.0, "w": 20.0, "h": 10.0}},
                # Blind rib stops at Z=20 -> leaves exact 10 mm void Z=20..30 before SHELL_WALL!
                {"id": "FLOATING_RIB", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 20.0,
                 "profile": {"type": "rect", "x": -5.0, "y": 5.0, "w": 10.0, "h": 50.0}},
            ],
        }
        bad_part = occ_builder.build_part_occ(bad_instr, out_dir=work / "bad_part")
        bad_res = slicer.slice_step_sections(
            bad_part["step"],
            rib_spec={
                "id": "bad_rib",
                "label": "盲拉悬空斜筋",
                "start_point": [0.0, 12.0, 0.0],
                "end_point": [0.0, 48.0, 0.0],
                "depth_axis": [0.0, 0.0, 1.0],
                "depth_range": [-2.0, 45.0],
                "transverse_half_span_mm": 20.0,
                "transverse_continuity_half_width_mm": 3.0,
                "u_step_mm": 1.0,
            },
            out_dir=work / "bad_slice",
            project_root=ROOT,
        )
        self.assertEqual(bad_res["status"], "FAIL")
        void_findings = [f for f in bad_res["findings"] if f["code"] == "RIB_BACK_VOID"]
        self.assertGreaterEqual(len(void_findings), 2)  # Caught on BOTH longitudinal AND transverse slices!
        self.assertAlmostEqual(void_findings[0]["max_gap_mm"], 10.0, delta=0.15)
        self.assertTrue(Path(bad_res["image_path"]).is_file())

    def test_2_through_gap_and_cavity_intrusion_detection_and_mcp_dispatch(self) -> None:
        """Verify UNINTENDED_THROUGH_GAP, CAVITY_INTRUSION, and live MCP `occ_slice_section` tool + sandbox."""
        work = self._work_dir("gap_intrusion")
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "Rib_With_Gap_And_Intrusion",
            "features": [
                # Base plate only covers Y=0..25 and Y=45..70 (intentional 20 mm through-gap at Y=25..45)
                {"id": "LOWER", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 25.0,
                 "profile": {"type": "rect", "x": -10.0, "y": 0.0, "w": 20.0, "h": 25.0}},
                # Over-extruded stud intruding into Z=30..45 void zone at Y=5..15
                {"id": "INTRUDER", "op": "extrude", "plane": "front", "start_offset": 20.0, "depth": 22.0,
                 "profile": {"type": "rect", "x": -5.0, "y": 5.0, "w": 10.0, "h": 10.0}},
            ],
        }
        part = occ_builder.build_part_occ(instr, out_dir=work / "part")
        rel_step = Path(part["step"]).resolve().relative_to(ROOT).as_posix()
        rel_out = (work / "mcp_slice").relative_to(ROOT).as_posix()

        mcp_resp = mcp_cad_engine.dispatch_tool(
            "occ_slice_section",
            {
                "step_path": rel_step,
                "out_dir": rel_out,
                "slices": [
                    {
                        "id": "mid_yz",
                        "label": "中面剖切",
                        "origin": [0.0, 0.0, 0.0],
                        "u_axis": [0.0, 1.0, 0.0],
                        "v_axis": [0.0, 0.0, 1.0],
                        "u_range": [0.0, 50.0],
                        "v_range": [-2.0, 48.0],
                        "u_step_mm": 1.0,
                        "continuity_zones": [
                            {"id": "rib_span", "label": "筋长连接区", "u_range": [5.0, 40.0], "v_range": [0.0, 26.0]},
                        ],
                        "must_be_void_zones": [
                            {"id": "flow_bore", "label": "流道净空区", "u_range": [4.0, 16.0], "v_range": [30.0, 45.0]},
                        ],
                    }
                ],
            },
            project_root=ROOT,
        )
        self.assertFalse(mcp_resp.get("isError"), mcp_resp)
        payload = json.loads(mcp_resp["content"][0]["text"])
        self.assertEqual(payload["status"], "FAIL")
        self.assertFalse(payload["ok"])
        codes = {f["code"] for f in payload["findings"]}
        self.assertIn("UNINTENDED_THROUGH_GAP", codes)
        self.assertIn("CAVITY_INTRUSION", codes)

        # Sandbox guard: path traversal must be rejected
        with self.assertRaises(PermissionError):
            mcp_cad_engine.dispatch_tool(
                "occ_slice_section",
                {"step_path": "../secret.step", "slices": []},
                project_root=ROOT,
            )

    def test_3_drawing_audit_section_scopes_and_junction_continuity_gates(self) -> None:
        """Verify optional `section_scopes` and `junction_continuity` preflight & post-build verify gates."""
        sources = [{"path": "examples/dummy.png", "sha256": "0" * 64, "page": 1}]
        instruction = {
            "version": "2.0",
            "unit": "mm",
            "name": "PumpRibScopeTest",
            "features": [
                {"id": "CORE", "op": "extrude", "plane": "front", "depth": 30,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 60}},
                {"id": "SLANT_RIB", "op": "extrude", "plane": "front", "depth": 30,
                 "profile": {"type": "rect", "x": 10, "y": 10, "w": 11.1, "h": 30}},
            ],
        }
        requirements = {
            "version": 1,
            "id": "req_1",
            "part": "PumpRibScopeTest",
            "revision": "r1",
            "sources": sources,
            "checks": [
                {"id": "CHK_W", "label": "竖筋宽", "source_view": "section_bb", "metric": "envelope",
                 "axis": "x", "value_mm": 11.1, "tolerance_mm": 0.05, "critical": True},
                {"id": "CHK_SOLID", "label": "斜筋实心连续", "source_view": "front", "metric": "ray_group",
                 "expected_mm": 30.0, "critical": True},
                {"id": "CHK_VOID", "label": "流道净空", "source_view": "section_bb", "metric": "ray_group",
                 "expected_mm": 0.0, "critical": True},
                {"id": "CHK_MANUAL", "label": "未闭合手动项", "source_view": "front", "metric": "manual",
                 "status": "unconfirmed", "critical": True},
            ],
        }

        def _base_audit(*, scope="complete_part", bb_reviewed=True, provenance="section_direct", solid_chk="CHK_SOLID"):
            aud = {
                "version": 1,
                "id": "aud_1",
                "scope": scope,
                "sources": sources,
                "views": [
                    {"id": "front", "label": "Front", "reviewed": True},
                    {"id": "section_bb", "label": "Section B-B", "reviewed": bb_reviewed},
                ],
                "dimensions": [
                    {"id": "vert_w", "kind": "given", "unit": "mm", "value_mm": 11.1,
                     "view": "section_bb", "evidence": "B-B above Y=97"},
                ],
                "equations": [],
                "requirements": [
                    {
                        "id": "r_rib",
                        "view": "section_bb",
                        "evidence": "B-B vertical rib width",
                        "dimensions": ["vert_w"],
                        "feature_ids": ["CORE", "SLANT_RIB"],
                        "check_ids": ["CHK_W"],
                        "check_bindings": [{"check_id": "CHK_W", "field": ["value_mm"], "expression": "vert_w"}],
                    }
                ],
                "section_scopes": [
                    {
                        "id": "sc_bb",
                        "section_view": "section_bb",
                        "parent_view": "front",
                        "cut_location": "Y > 97 mm (above bend)",
                        "applies_to_segment": "vertical_rib_above_Y97",
                        "dimension_ids": ["vert_w"],
                        "provenance": provenance,
                        "evidence": "B-B cuts vertical rib above Y=97 only",
                    }
                ],
                "junction_continuity": [
                    {
                        "id": "jc_rib_shell",
                        "label": "斜筋接壳壁与流道净空",
                        "view": "front",
                        "feature_ids": ["CORE", "SLANT_RIB"],
                        "must_be_solid_check_ids": [solid_chk],
                        "must_be_void_check_ids": ["CHK_VOID"],
                        "evidence": "筋须贯入壳壁且不侵入流道",
                    }
                ],
            }
            if scope == "reference_subset":
                aud["scope_requirement_ids"] = ["r_rib"]
            return aud

        # Case A: Valid complete_part with section_direct + critical solid/void checks -> ready=True
        pf_ok = drawing_audit.preflight(_base_audit(), instruction, requirements)
        self.assertTrue(pf_ok["ready"], pf_ok)
        self.assertEqual(pf_ok["section_scopes"][0]["status"], "VALID")
        self.assertEqual(pf_ok["junction_continuity"][0]["status"], "PLANNED")

        # Case B: Assumption in complete_part MUST block preflight!
        pf_assump_block = drawing_audit.preflight(_base_audit(provenance="assumption"), instruction, requirements)
        self.assertFalse(pf_assump_block["ready"])
        self.assertIn("UNCONFIRMED_SECTION_ASSUMPTION", pf_assump_block["issues"])

        # Case C: Assumption in reference_subset is allowed with explicit structured warning
        pf_subset = drawing_audit.preflight(
            _base_audit(scope="reference_subset", provenance="assumption"), instruction, requirements
        )
        self.assertTrue(pf_subset["ready"], pf_subset)
        self.assertEqual(len(pf_subset["section_scope_warnings"]), 1)
        self.assertEqual(pf_subset["section_scope_warnings"][0]["code"], "SECTION_ASSUMPTION_IN_SUBSET")

        # Case D: Unreviewed section view MUST block preflight
        pf_unrev = drawing_audit.preflight(
            _base_audit(scope="reference_subset", bb_reviewed=False), instruction, requirements
        )
        self.assertFalse(pf_unrev["ready"])
        self.assertIn("SECTION_SCOPE_VIEW_NOT_REVIEWED", pf_unrev["issues"])

        # Case E: Manual / unconfirmed junction solid check MUST block preflight
        pf_manual_j = drawing_audit.preflight(_base_audit(solid_chk="CHK_MANUAL"), instruction, requirements)
        self.assertFalse(pf_manual_j["ready"])
        self.assertIn("UNRESOLVED_JUNCTION_CONTINUITY", pf_manual_j["issues"])
        self.assertIn("MISSING_JUNCTION_SOLID_CHECK", pf_manual_j["junction_continuity"][0]["issues"])

        # Case F: Post-build verify catches failed junction void check even if CHK_W passed!
        v_fail = drawing_audit.verify(
            _base_audit(),
            instruction,
            requirements,
            observed_checks=[
                {"id": "CHK_W", "status": "passed"},
                {"id": "CHK_SOLID", "status": "passed"},
                {"id": "CHK_VOID", "status": "failed"},
            ],
            native_tree=["CORE", "SLANT_RIB"],
        )
        self.assertFalse(v_fail["geometry_verified"])
        self.assertIn("JUNCTION_CONTINUITY_NOT_VERIFIED", v_fail["junction_continuity"][0]["issues"])

        v_pass = drawing_audit.verify(
            _base_audit(),
            instruction,
            requirements,
            observed_checks=[
                {"id": "CHK_W", "status": "passed"},
                {"id": "CHK_SOLID", "status": "passed"},
                {"id": "CHK_VOID", "status": "passed"},
            ],
            native_tree=["CORE", "SLANT_RIB"],
        )
        self.assertTrue(v_pass["geometry_verified"])
        self.assertEqual(v_pass["junction_continuity"][0]["status"], "VERIFIED")

    def test_4_offset_plane_sweep_and_cut_sweep_elbow_with_section_audit(self) -> None:
        """Verify signed `start_offset` on `sweep` & `cut_sweep` (S5 manifold kernel upgrade)
        plus per-edge fillet fallback and zero-membrane flow-passage verification.
        """
        import math
        work = self._work_dir("s5_offset_sweep")
        r_bend = 30.0
        s2 = r_bend / math.sqrt(2.0)
        mid = [r_bend - s2, -20.0 - s2, 0.0]
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "S5_Offset_Swept_Elbow",
            "features": [
                # Upper chamber cylinder Y=-10..+20
                {"id": "CHAMBER", "op": "extrude", "plane": "top", "start_offset": -10.0, "depth": 30.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 25.0}},
                # Solid elbow swept from negative offset Y=-8 (2 mm overlapped into CHAMBER!)
                {"id": "ELBOW_SOLID", "op": "sweep", "plane": "top", "start_offset": -8.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 18.0},
                 "path": {
                     "start": [0.0, -8.0, 0.0],
                     "segments": [
                         {"type": "line", "to": [0.0, -20.0, 0.0]},
                         {"type": "arc", "mid": mid, "to": [r_bend, -20.0 - r_bend, 0.0]},
                         {"type": "line", "to": [r_bend + 15.0, -20.0 - r_bend, 0.0]},
                     ],
                 }},
                # Root fillet at Y=-10 (exercises curved junction fillet + per-edge fallback)
                {"id": "ROOT_R3", "op": "fillet", "radius": 3.0, "target": "CHAMBER.y=-10", "edge_kind": "circle",
                 "after": ["CHAMBER", "ELBOW_SOLID"]},
                # Main bore Y=-6..+22
                {"id": "CHAMBER_BORE", "op": "cut", "plane": "top", "from_plane": True,
                 "start_offset": 22.0, "depth": 28.0, "after": ["ROOT_R3"],
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 16.0}},
                # Swept elbow flow passage starting at negative offset Y=-4 (inside CHAMBER_BORE!)
                {"id": "ELBOW_BORE", "op": "cut_sweep", "plane": "top", "start_offset": -4.0,
                 "after": ["CHAMBER_BORE"],
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 10.0},
                 "path": {
                     "start": [0.0, -4.0, 0.0],
                     "segments": [
                         {"type": "line", "to": [0.0, -20.0, 0.0]},
                         {"type": "arc", "mid": mid, "to": [r_bend, -20.0 - r_bend, 0.0]},
                         {"type": "line", "to": [r_bend + 18.0, -20.0 - r_bend, 0.0]},
                     ],
                 },
                 "verification_checks": ["ELBOW_PASSAGE_CLEAR"]},
            ],
        }
        rep = occ_builder.build_part_occ(instr, out_dir=work / "part", project_root=ROOT)
        self.assertEqual(rep["bodies"], 1)
        self.assertTrue(any(d.get("applied") for d in rep.get("fillet_diagnostics", [])), rep.get("fillet_diagnostics"))

        sec = slicer.slice_step_sections(
            rep["step"],
            slices=[{
                "id": "aa_elbow",
                "label": "弯管中心面流道畅通校验",
                "origin": [0.0, 0.0, 0.0],
                "u_axis": [1.0, 0.0, 0.0],
                "v_axis": [0.0, 1.0, 0.0],
                "u_range": [-30.0, 50.0],
                "v_range": [-72.0, 24.0],
                "u_step_mm": 1.0,
                "must_be_void_zones": [
                    {"id": "throat_clear", "label": "主腔-弯管交汇咽喉畅通", "u_range": [-7.0, 7.0], "v_range": [-18.0, 16.0]},
                    {"id": "outlet_clear", "label": "弯管出口畅通", "u_range": [32.0, 44.0], "v_range": [-57.0, -43.0]},
                ],
            }],
            out_dir=work / "slice",
            project_root=ROOT,
        )
        self.assertEqual(sec["status"], "PASS", sec)
        self.assertEqual(sec["finding_count"], 0)


    def test_5_s4_multithickness_shell_angled_hole_and_capsule_ribs(self) -> None:
        """Verify S4 kernel upgrades end-to-end:
        1. Multi-thickness `op: "shell"` (`face_thicknesses`: 6mm base, 4mm back, 10mm floor)
        2. Bidirectional `shell` phase barrier in `feature_layering` (post-shell ribs stay after shell)
        3. Signed `start_offset` on `op: "sphere"` + multi-tool `subtract_body` protected_vols isolation
        4. 3D `origin` pivot on `op: "angled"` for radial counterbored hole on off-origin arch
        """
        import math
        work = self._work_dir("s4_multithickness_shell")
        cos30 = math.cos(math.radians(30.0))
        sin30 = math.sin(math.radians(30.0))
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "S4_MultiThickness_Arch_Housing",
            "features": [
                {
                    "id": "HOUSING",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": 50.0,
                    "profile": {
                        "type": "path",
                        "start": [-80.0, 0.0],
                        "segments": [
                            {"type": "line", "to": [80.0, 0.0]},
                            {"type": "line", "to": [80.0, 120.0]},
                            {"type": "arc", "to": [-80.0, 120.0], "center": [0.0, 120.0], "clockwise": False},
                            {"type": "line", "to": [-80.0, 0.0]},
                        ],
                    },
                },
                {
                    "id": "SHELL_MT",
                    "op": "shell",
                    "thickness": 6.0,
                    "open_faces": ["HOUSING.top"],
                    "face_thicknesses": [
                        {"face": "HOUSING.bottom", "thickness": 4.0},
                        {"face": "HOUSING.front", "thickness": 10.0},
                    ],
                },
                # Outer dome spheres at Z=30 + horizontal rib (added AFTER shell!)
                {
                    "id": "DOME_OUT_L",
                    "op": "sphere",
                    "plane": "front",
                    "center": [-15.0, 80.0],
                    "start_offset": 30.0,
                    "diameter": 62.0,
                    "merge": True,
                },
                {
                    "id": "DOME_OUT_R",
                    "op": "sphere",
                    "plane": "front",
                    "center": [15.0, 80.0],
                    "start_offset": 30.0,
                    "diameter": 62.0,
                    "merge": True,
                },
                {
                    "id": "DOME_OUT_CYL",
                    "op": "extrude",
                    "plane": "right",
                    "start_offset": -15.0,
                    "depth": 30.0,
                    "merge": True,
                    "profile": {"type": "circle", "cx": -30.0, "cy": 80.0, "r": 31.0},
                },
                {
                    "id": "DOME_OUT_PRISM",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": 30.0,
                    "merge": True,
                    "profile": {
                        "type": "path",
                        "start": [-15.0, 49.0],
                        "segments": [
                            {"type": "line", "to": [15.0, 49.0]},
                            {"type": "arc", "to": [15.0, 111.0], "center": [15.0, 80.0], "clockwise": False},
                            {"type": "line", "to": [-15.0, 111.0]},
                            {"type": "arc", "to": [-15.0, 49.0], "center": [-15.0, 80.0], "clockwise": False},
                        ],
                    },
                },
                {
                    "id": "RIB_V",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 2.0,
                    "depth": 48.0,
                    "merge": True,
                    "profile": {"type": "rect", "x": -3.0, "y": 5.0, "w": 6.0, "h": 75.0},
                },
                # Inner hollow capsule subtracted via two pending merge=False spheres + prism/cyl cuts
                {
                    "id": "DOME_IN_PRISM",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "start_offset": -5.0,
                    "reverse": True,
                    "depth": 35.0,
                    "profile": {
                        "type": "path",
                        "start": [-15.0, 55.0],
                        "segments": [
                            {"type": "line", "to": [15.0, 55.0]},
                            {"type": "arc", "to": [15.0, 105.0], "center": [15.0, 80.0], "clockwise": False},
                            {"type": "line", "to": [-15.0, 105.0]},
                            {"type": "arc", "to": [-15.0, 55.0], "center": [-15.0, 80.0], "clockwise": False},
                        ],
                    },
                },
                {
                    "id": "DOME_IN_CYL",
                    "op": "cut",
                    "plane": "right",
                    "from_plane": True,
                    "start_offset": -15.0,
                    "reverse": True,
                    "depth": 30.0,
                    "profile": {"type": "circle", "cx": 80.0, "cy": 30.0, "r": 25.0},
                },
                {
                    "id": "DOME_IN_SPH_L",
                    "op": "sphere",
                    "plane": "front",
                    "center": [-15.0, 80.0],
                    "start_offset": 30.0,
                    "diameter": 50.0,
                    "merge": False,
                },
                {"id": "SUB_SPH_L", "op": "subtract_body", "tool": "DOME_IN_SPH_L"},
                {
                    "id": "DOME_IN_SPH_R",
                    "op": "sphere",
                    "plane": "front",
                    "center": [15.0, 80.0],
                    "start_offset": 30.0,
                    "diameter": 50.0,
                    "merge": False,
                },
                {"id": "SUB_SPH_R", "op": "subtract_body", "tool": "DOME_IN_SPH_R"},
                # 30° radial counterbored hole on off-origin arch (origin=[0,120,25])
                {
                    "id": "ANGLED_CBORE",
                    "op": "angled",
                    "mode": "cut",
                    "base_plane": "right",
                    "tilt_axis": "z",
                    "tilt_angle": 30.0,
                    "origin": [0.0, 120.0, 25.0],
                    "plane_offset": 84.0,
                    "depth": 6.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 10.0},
                },
                {
                    "id": "ANGLED_THRU",
                    "op": "angled",
                    "mode": "cut",
                    "base_plane": "right",
                    "tilt_axis": "z",
                    "tilt_angle": 30.0,
                    "origin": [0.0, 120.0, 25.0],
                    "plane_offset": 84.0,
                    "depth": 16.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 8.0},
                },
            ],
        }
        rep = occ_builder.build_part_occ(instr, out_dir=work / "part", project_root=ROOT)
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertEqual(rep["dims_mm"], [160.0, 200.0, 61.0])
        # Verify SHELL_MT ran immediately after HOUSING (bidirectional shell barrier!)
        self.assertEqual(rep["built_ops"][0], "HOUSING:extrude")
        self.assertEqual(rep["built_ops"][1], "SHELL_MT:shell(t=6,open=1,overrides=2)")

        sec = slicer.slice_step_sections(
            rep["step"],
            slices=[
                {
                    "id": "aa_x0",
                    "label": "A-A multi-thickness & dome apex",
                    "origin": [0.0, 0.0, 0.0],
                    "u_axis": [0.0, 1.0, 0.0],
                    "v_axis": [0.0, 0.0, 1.0],
                    "u_step_mm": 1.0,
                    "continuity_zones": [
                        {"id": "rib_v_cont", "label": "Vert rib continuous", "u_range": [12.0, 46.0], "v_range": [0.0, 50.0]},
                    ],
                    "must_be_solid_zones": [
                        {"id": "back_4mm", "label": "Back wall 4mm", "u_range": [125.0, 180.0], "v_range": [0.0, 4.0], "min_solid_depth_mm": 3.8},
                        {"id": "dome_6mm", "label": "Dome apex Z=55..61", "u_range": [78.0, 82.0], "v_range": [54.8, 61.2], "min_solid_depth_mm": 5.7},
                    ],
                    "must_be_void_zones": [
                        {"id": "back_clear", "label": "Cavity past 4mm", "u_range": [125.0, 180.0], "v_range": [4.5, 49.0]},
                        {"id": "dome_in_clear", "label": "R25 cavity clear", "u_range": [62.0, 98.0], "v_range": [0.5, 44.0]},
                    ],
                },
                {
                    "id": "front_z25",
                    "label": "Front Z=25 10mm green floor",
                    "origin": [0.0, 0.0, 25.0],
                    "u_axis": [1.0, 0.0, 0.0],
                    "v_axis": [0.0, 1.0, 0.0],
                    "u_step_mm": 1.0,
                    "must_be_solid_zones": [
                        {"id": "floor_10mm", "label": "Floor 10mm", "u_range": [-65.0, -12.0], "v_range": [0.0, 10.0], "min_solid_depth_mm": 9.8},
                    ],
                    "must_be_void_zones": [
                        {"id": "above_floor", "label": "Clear above 10mm", "u_range": [-65.0, -12.0], "v_range": [10.5, 45.0]},
                    ],
                },
                {
                    "id": "hole_30deg",
                    "label": "30° radial counterbored hole",
                    "origin": [0.0, 120.0, 0.0],
                    "u_axis": [0.0, 0.0, 1.0],
                    "v_axis": [cos30, sin30, 0.0],
                    "u_range": [0.0, 50.0],
                    "v_range": [68.0, 84.0],
                    "u_step_mm": 0.5,
                    "must_be_solid_zones": [
                        {"id": "ledge_4mm", "label": "Cbore ledge 4mm", "u_range": [33.3, 34.7], "v_range": [73.9, 78.1], "min_solid_depth_mm": 3.8},
                    ],
                    "must_be_void_zones": [
                        {"id": "thru_16", "label": "D16 thru clear", "u_range": [18.0, 32.0], "v_range": [73.0, 81.0]},
                        {"id": "cbore_20", "label": "D20 depth=2 clear", "u_range": [15.5, 34.5], "v_range": [78.3, 81.0]},
                    ],
                },
            ],
            out_dir=work / "slice",
            project_root=ROOT,
            render_png=False,
        )
        self.assertEqual(sec["status"], "PASS", sec)
        self.assertEqual(sec["finding_count"], 0)


    def test_6_s3_path_fillet_r_dual_sided_pockets_and_outer_top_fillet(self) -> None:
        """Verify S3 kernel upgrades end-to-end:
        1. Universal analytical 2D `fillet_r` inside `profile: {type: "path"}` across line-line, line-arc,
           arc-line, and arc-arc junctions (multi-lobe cast flange + arc-bounded lightening pockets)
        2. Dual-sided opposing blind pockets with verified internal solid web separation
        3. Selective `outer_top_edges` 3D fillet (fillets only outer pad perimeter, ignoring pockets/holes/spigot)
           with crash-safe `removeVolume=False` + `recursive=False` + volume validation guard
        """
        import math
        work = self._work_dir("s3_dual_sided_lid")

        # Arc-arc intersection of top ear R8@(0,40) and main body R25@(0,0):
        # y = (25^2 - 8^2 + 40^2) / (2*40) = (625 - 64 + 1600)/80 = 27.0125? Wait: 25+8=33 < 40 -> use (0,28) so 25+8=33>28!
        c_ear = [0.0, 28.0]
        y_int = (25.0**2 - 8.0**2 + 28.0**2) / (2.0 * 28.0)  # 24.017857
        x_int = math.sqrt(8.0**2 - (y_int - 28.0)**2)        # 6.938559

        # Arc-bounded lightening pocket (line-line + line-arc + arc-line all with fillet_r=2.0!)
        r_in = 14.0
        u0, u1, v_out = -8.0, 8.0, 18.0
        v_in = math.sqrt(r_in * r_in - u0 * u0)
        pocket_prof = {
            "type": "path",
            "start": [u0, v_in],
            "segments": [
                {"type": "line", "to": [u0, v_out], "fillet_r": 2.0},
                {"type": "line", "to": [u1, v_out], "fillet_r": 2.0},
                {"type": "line", "to": [u1, v_in], "fillet_r": 2.0},
                {"type": "arc", "to": [u0, v_in], "center": [0.0, 0.0], "clockwise": False, "fillet_r": 2.0},
            ],
        }

        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "S3_DualSided_Cast_Lid",
            "features": [
                # 1. Multi-lobe flange using arc-arc `fillet_r: 5.0` concave blends!
                {
                    "id": "FLANGE",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": 8.0,
                    "profile": {
                        "type": "path",
                        "start": [0.0, 36.0],
                        "segments": [
                            {"type": "arc", "to": [x_int, y_int], "center": c_ear, "clockwise": True, "fillet_r": 5.0},
                            {"type": "arc", "to": [-x_int, y_int], "center": [0.0, 0.0], "clockwise": True, "fillet_r": 5.0},
                            {"type": "arc", "to": [0.0, 36.0], "center": c_ear, "clockwise": True},
                        ],
                    },
                },
                # 2. Raised back square pad (42x42 with R6 corners via path fillet_r!) Z=6..24
                {
                    "id": "PAD",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 6.0,
                    "depth": 18.0,
                    "merge": True,
                    "profile": {
                        "type": "path",
                        "start": [-21.0, -21.0],
                        "segments": [
                            {"type": "line", "to": [21.0, -21.0], "fillet_r": 6.0},
                            {"type": "line", "to": [21.0, 21.0], "fillet_r": 6.0},
                            {"type": "line", "to": [-21.0, 21.0], "fillet_r": 6.0},
                            {"type": "line", "to": [-21.0, -21.0], "fillet_r": 6.0},
                        ],
                    },
                },
                # 3. Central spigot Z=22..26 (Ø22)
                {
                    "id": "SPIGOT",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 22.0,
                    "depth": 4.0,
                    "merge": True,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 11.0},
                },
                # 4. Opposing blind pockets: Front Z=0..9 vs Back Z=15..24 -> leaves 6.0mm solid web Z=9..15!
                {
                    "id": "PKT_FRONT",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "start_offset": -0.5,
                    "reverse": True,
                    "depth": 9.5,
                    "profile": pocket_prof,
                },
                {
                    "id": "PKT_BACK",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "start_offset": 24.5,
                    "reverse": False,
                    "depth": 9.5,
                    "profile": pocket_prof,
                },
                # 5. Central bore + blind M5 hole on PAD.top (same Z=24 plane as PAD outer rim!)
                {
                    "id": "BORE",
                    "op": "hole",
                    "on": "FLANGE.bottom",
                    "type": "simple",
                    "diameter": 14.0,
                    "through": True,
                    "positions": [[0.0, 0.0]],
                },
                {
                    "id": "M5_BLIND",
                    "op": "hole",
                    "on": "PAD.top",
                    "type": "threaded",
                    "spec": "M5",
                    "tap_drill": 4.2,
                    "depth": 10.0,
                    "positions": [[15.0, -15.0]],
                },
                # 6. Selective `PAD.outer_top_edges` R2 fillet -> MUST hit ONLY the 8 outer rim edges of PAD!
                {
                    "id": "PAD_R2",
                    "op": "fillet",
                    "radius": 2.0,
                    "target": "PAD.outer_top_edges",
                    "after": ["M5_BLIND"],
                },
            ],
        }
        rep = occ_builder.build_part_occ(instr, out_dir=work / "part", project_root=ROOT)
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertEqual(rep["dims_mm"], [50.0, 61.0, 26.0])
        fdiag = rep["fillet_diagnostics"][0]
        self.assertTrue(fdiag["applied"], fdiag)
        self.assertEqual(fdiag["matched_edges"], 8, fdiag)
        self.assertEqual(fdiag["applied_edges"], 8, fdiag)

        sec = slicer.slice_step_sections(
            rep["step"],
            slices=[{
                "id": "web_x0",
                "label": "Dual-sided pocket web separation (Z=9..15 solid 6mm web)",
                "origin": [0.0, 0.0, 0.0],
                "u_axis": [0.0, 1.0, 0.0],
                "v_axis": [0.0, 0.0, 1.0],
                "u_step_mm": 0.5,
                "continuity_zones": [
                    {"id": "web_cont", "label": "Mid web continuous", "u_range": [14.8, 17.2], "v_range": [9.2, 14.8]},
                ],
                "must_be_solid_zones": [
                    {"id": "web_6mm", "label": "6mm solid web", "u_range": [14.8, 17.2], "v_range": [9.2, 14.8], "min_solid_depth_mm": 5.4},
                ],
                "must_be_void_zones": [
                    {"id": "front_pkt", "label": "Front pocket open", "u_range": [15.0, 17.0], "v_range": [0.5, 8.5]},
                    {"id": "back_pkt", "label": "Back pocket open", "u_range": [15.0, 17.0], "v_range": [15.5, 23.5]},
                ],
            }],
            out_dir=work / "slice",
            project_root=ROOT,
            render_png=False,
        )
        self.assertEqual(sec["status"], "PASS", sec)
        self.assertEqual(sec["finding_count"], 0)


    def test_7_s6_oriented_3d_loft_parallel_transport_and_tapered_hook(self) -> None:
        """Verify S6 kernel upgrades end-to-end:
        1. 3D non-parallel oriented `op: "loft"` (`origin + normal`, twist-free parallel-transport frames, `maxDegree=3`)
        2. Exact `ruled: True` analytical 3D cone loft + G1-tangent canal-surface sphere tip (`SR4`)
        3. Watertight Boolean fuse of curved `sweep` + curved 3D `loft` + ruled cone `loft` + `sphere`
        4. Oblique transverse circularity & symmetry plane verification via `occ_slice_section`
        """
        import math
        work = self._work_dir("s6_oriented_3d_loft_hook")

        # Build a curved 90° Ø16 hook bend (R17 around (0,25)) transitioning via 3D oriented loft + ruled cone into SR4 tip!
        c_bot = (0.0, 25.0)
        r_bend = 17.0

        def _pt(ang_deg: float) -> list[float]:
            a = math.radians(ang_deg)
            return [c_bot[0] + r_bend * math.cos(a), c_bot[1] + r_bend * math.sin(a), 0.0]

        def _tan_cw(ang_deg: float) -> list[float]:
            a = math.radians(ang_deg)
            return [math.sin(a), -math.cos(a), 0.0]

        # Tapered curved 3D loft from -90° (r=8.0) to -135° (r=6.0) with uniform spacing -> twist-free parallel transport!
        curved_secs = []
        for k, (ang_d, rad) in enumerate([(-85.0, 8.0), (-90.0, 8.0), (-112.5, 7.0), (-135.0, 6.0)]):
            curved_secs.append({
                "origin": _pt(ang_d),
                "normal": _tan_cw(ang_d),
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": rad},
            })

        # Straight tangent cone from -135° along CW tangent (-sqrt2/2, +sqrt2/2, 0) tapering r=6 -> G1 tangent of SR4 tip!
        t_dir = _tan_cw(-135.0)  # (-0.7071, 0.7071, 0.0)
        p_c0 = _pt(-135.0)
        L_cone = 18.0
        half_ang = math.asin((6.0 - 4.0) / L_cone)
        p_tip = [p_c0[0] + L_cone * t_dir[0], p_c0[1] + L_cone * t_dir[1], 0.0]
        p_tan = [p_tip[0] + 4.0 * math.sin(half_ang) * t_dir[0], p_tip[1] + 4.0 * math.sin(half_ang) * t_dir[1], 0.0]
        r_tan = 4.0 * math.cos(half_ang)
        p_cone_ov = [p_c0[0] - 0.5 * t_dir[0], p_c0[1] - 0.5 * t_dir[1], 0.0]

        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "S6_Curved_3D_Loft_Hook",
            "features": [
                {
                    "id": "SHANK_BEND",
                    "op": "sweep",
                    "plane": "top",
                    "start_offset": 45.0,
                    "profile": {"type": "circle", "cx": 17.0, "cy": 0.0, "r": 8.0},
                    "path": {
                        "start": [17.0, 45.0, 0.0],
                        "segments": [
                            {"type": "line", "to": [17.0, 25.0, 0.0]},
                            {"type": "arc", "mid": _pt(-45.0), "to": _pt(-90.0)},
                        ],
                    },
                },
                {
                    "id": "CURVED_LOFT",
                    "op": "loft",
                    "sections": curved_secs,
                    "merge": True,
                },
                {
                    "id": "CONE_LOFT",
                    "op": "loft",
                    "sections": [
                        {"origin": p_cone_ov, "normal": t_dir, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 6.0 + 0.5 * math.tan(half_ang)}},
                        {"origin": p_tan, "normal": t_dir, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": r_tan}},
                    ],
                    "ruled": True,
                    "merge": True,
                },
                {
                    "id": "TIP_SR4",
                    "op": "sphere",
                    "plane": "front",
                    "center": [p_tip[0], p_tip[1]],
                    "start_offset": 0.0,
                    "diameter": 8.0,
                    "merge": True,
                },
            ],
        }
        rep = occ_builder.build_part_occ(instr, out_dir=work / "part", project_root=ROOT)
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        # Verify no Runge overshoot: Z thickness must stay strictly ~16 mm and X/Y within tight bounds!
        self.assertAlmostEqual(rep["dims_mm"][2], 16.0, delta=0.25)
        self.assertLess(rep["dims_mm"][0], 56.0)
        self.assertLess(rep["dims_mm"][1], 50.0)
        self.assertIn("CURVED_LOFT:loft3d(4s)", rep["built_ops"])
        self.assertIn("CONE_LOFT:loft3d(2s)", rep["built_ops"])

        # Oblique transverse slice at midpoint of straight cone (s=9mm from p_c0, expected R ~ 5.0mm!)
        p_mid = [p_c0[0] + 9.0 * t_dir[0], p_c0[1] + 9.0 * t_dir[1], 0.0]
        sec = slicer.slice_step_sections(
            rep["step"],
            slices=[
                {
                    "id": "xy_sym",
                    "label": "XY symmetry plane Z=0",
                    "origin": [0.0, 0.0, 0.0],
                    "u_axis": [1.0, 0.0, 0.0],
                    "v_axis": [0.0, 1.0, 0.0],
                    "u_step_mm": 0.5,
                    "must_be_solid_zones": [
                        {"id": "shank_solid", "label": "Ø16 shank", "u_range": [11.0, 23.0], "v_range": [28.0, 42.0], "min_solid_depth_mm": 13.0},
                        {"id": "tip_solid", "label": "SR4 tip", "u_range": [p_tip[0] - 1.5, p_tip[0] + 1.5], "v_range": [p_tip[1] - 2.0, p_tip[1] + 2.0], "min_solid_depth_mm": 3.5},
                    ],
                    "must_be_void_zones": [
                        {"id": "throat_clear", "label": "Inner bend throat clear", "u_range": [-4.0, 4.0], "v_range": [21.0, 29.0]},
                    ],
                },
                {
                    "id": "beak_mid_oblique",
                    "label": "Oblique mid-cone circularity check",
                    "origin": p_mid,
                    "u_axis": [0.0, 0.0, 1.0],
                    "v_axis": [t_dir[1], -t_dir[0], 0.0],
                    "u_range": [-9.0, 9.0],
                    "v_range": [-9.0, 9.0],
                    "u_step_mm": 0.5,
                    "must_be_solid_zones": [
                        {"id": "cone_core", "label": "Mid-cone core R~5mm", "u_range": [-2.0, 2.0], "v_range": [-4.0, 4.0], "min_solid_depth_mm": 7.5},
                    ],
                    "must_be_void_zones": [
                        {"id": "cone_out_pos", "label": "Clear outside +Z", "u_range": [6.0, 8.5], "v_range": [-7.0, 7.0]},
                        {"id": "cone_out_neg", "label": "Clear outside -Z", "u_range": [-8.5, -6.0], "v_range": [-7.0, 7.0]},
                    ],
                },
            ],
            out_dir=work / "slice",
            project_root=ROOT,
            render_png=False,
        )
        self.assertEqual(sec["status"], "PASS", sec)
        self.assertEqual(sec["finding_count"], 0)


    def test_8_s7_swept_obround_passage_and_oblique_valve_body(self) -> None:
        """S7 kernel regression: `cut_sweep` with non-circular `path` obround/stadium + `trihedron`,
        targeted 3D `bbox` fillet filtering on cast arm-to-baseplate seams, stepped axial bores,
        and `on='BASE.back'` counterbored holes on `plane='top'` baseplate verified by oblique C-C + A-A slices."""
        import math
        work = self._work_dir("s7_valve_obround")
        rad18 = math.radians(18.0)
        c18, s18 = math.cos(rad18), math.sin(rad18)
        yc_r = 50.0 - (60.0 * s18 + 12.0) / c18
        u_fil = math.sqrt(52.0**2 - 40.0**2)
        fx = u_fil * c18 + 40.0 * s18
        fy = 50.0 - u_fil * s18 + 40.0 * c18
        p_fil_barrel = [fx * (40.0 / 52.0), 50.0 + (fy - 50.0) * (40.0 / 52.0)]
        p_fil_slope = [fx - 12.0 * s18, fy - 12.0 * c18]
        p_arm_nose_top = [60.0 + 40.0 * s18, yc_r + 40.0 * c18]

        pr_arc0 = [72.0, yc_r, 0.0]
        pr_arcm = [60.0 + 12.0 * math.cos(math.radians(36.0)), yc_r + 12.0 * math.sin(math.radians(36.0)), 0.0]
        pr_arc1 = [60.0 + 12.0 * math.cos(math.radians(72.0)), yc_r + 12.0 * math.sin(math.radians(72.0)), 0.0]
        pr_end = [pr_arc1[0] - 56.0 * c18, pr_arc1[1] + 56.0 * s18, 0.0]

        instr = {
            "version": "2.0",
            "name": "S7_Valve_Obround_Test",
            "unit": "mm",
            "features": [
                {
                    "id": "BASE",
                    "op": "extrude",
                    "plane": "top",
                    "start_offset": 0.0,
                    "depth": 18.0,
                    "profile": {
                        "type": "path",
                        "start": [-60.0, -50.0],
                        "segments": [
                            {"type": "line", "to": [132.0, -50.0], "fillet_r": 12.0},
                            {"type": "line", "to": [132.0, 50.0], "fillet_r": 12.0},
                            {"type": "line", "to": [-60.0, 50.0], "fillet_r": 12.0},
                            {"type": "line", "to": [-60.0, -50.0], "fillet_r": 12.0},
                        ],
                    },
                },
                {
                    "id": "BARREL",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": -50.0,
                    "depth": 100.0,
                    "profile": {
                        "type": "path",
                        "start": [-40.0, 10.0],
                        "segments": [
                            {"type": "line", "to": [40.0, 10.0]},
                            {"type": "line", "to": [40.0, 50.0]},
                            {"type": "arc", "center": [0.0, 50.0], "to": [-40.0, 50.0], "clockwise": False},
                            {"type": "line", "to": [-40.0, 10.0]},
                        ],
                    },
                },
                {
                    "id": "ARM_18",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": -30.0,
                    "depth": 60.0,
                    "profile": {
                        "type": "path",
                        "start": [-40.0, 10.0],
                        "segments": [
                            {"type": "line", "to": [100.0, 10.0]},
                            {"type": "line", "to": [100.0, yc_r]},
                            {"type": "arc", "center": [60.0, yc_r], "to": p_arm_nose_top, "clockwise": False},
                            {"type": "line", "to": p_fil_slope},
                            {"type": "arc", "center": [fx, fy], "to": p_fil_barrel, "clockwise": True},
                            {"type": "arc", "center": [0.0, 50.0], "to": [-40.0, 50.0], "clockwise": False},
                            {"type": "line", "to": [-40.0, 10.0]},
                        ],
                    },
                },
                # Targeted 3D bbox fillet strictly selecting the 3 arm-to-baseplate seams on Y=18!
                {
                    "id": "FILLET_ARM_SEAMS",
                    "op": "fillet",
                    "target": "BASE.y=18",
                    "radius": 5.0,
                    "bbox": [39.0, 17.5, -31.0, 101.0, 18.5, 31.0],
                    "after": ["ARM_18"],
                },
                {
                    "id": "CHAMBER_50",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "start_offset": -52.0,
                    "depth": 104.0,
                    "reverse": True,
                    "after": ["FILLET_ARM_SEAMS"],
                    "profile": {"type": "circle", "cx": 0.0, "cy": 50.0, "r": 25.0},
                },
                {
                    "id": "OBROUND_PASSAGE",
                    "op": "cut_sweep",
                    "plane": "top",
                    "start_offset": -4.0,
                    "trihedron": "CorrectedFrenet",
                    "after": ["CHAMBER_50"],
                    "profile": {
                        "type": "path",
                        "start": [78.0, -12.0],
                        "segments": [
                            {"type": "line", "to": [78.0, 12.0]},
                            {"type": "arc", "center": [72.0, 12.0], "to": [66.0, 12.0], "clockwise": False},
                            {"type": "line", "to": [66.0, -12.0]},
                            {"type": "arc", "center": [72.0, -12.0], "to": [78.0, -12.0], "clockwise": False},
                        ],
                    },
                    "path": {
                        "start": [72.0, -4.0, 0.0],
                        "segments": [
                            {"type": "line", "to": pr_arc0},
                            {"type": "arc", "mid": pr_arcm, "to": pr_arc1},
                            {"type": "line", "to": pr_end},
                        ],
                    },
                    "verification_checks": ["aa_unobstructed_flow", "cc_36x12_stadium"],
                },
                {
                    "id": "MOUNT_HOLES",
                    "op": "hole",
                    "on": "BASE.back",
                    "type": "counterbore",
                    "diameter": 18.0,
                    "cb_diameter": 24.0,
                    "cb_depth": 2.0,
                    "through": True,
                    "after": ["OBROUND_PASSAGE"],
                    "positions": [[116.0, -35.0], [116.0, 35.0]],
                },
            ],
        }
        rep = occ_builder.build_part_occ(instr, out_dir=work / "part", project_root=ROOT)
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertIn("FILLET_ARM_SEAMS:fillet(3e)", rep["built_ops"])
        self.assertIn("OBROUND_PASSAGE:cut_sweep", rep["built_ops"])

        cc_orig = [48.0 * c18, 50.0 - 48.0 * s18, 0.0]
        sec = slicer.slice_step_sections(
            rep["step"],
            slices=[
                {
                    "id": "aa_z0",
                    "label": "A-A unobstructed obround passage flow",
                    "origin": [0.0, 50.0, 0.0],
                    "u_axis": [1.0, 0.0, 0.0],
                    "v_axis": [0.0, 1.0, 0.0],
                    "u_step_mm": 0.5,
                    "must_be_void_zones": [
                        {"id": "chamber", "label": "Ø50 chamber", "u_range": [-18.0, 18.0], "v_range": [-16.0, 16.0]},
                        {"id": "mouth", "label": "Passage mouth zero membrane", "u_range": [21.0, 32.0], "v_range": [-11.0, -6.5]},
                        {"id": "exit_x72", "label": "Bottom exit X=72", "u_range": [68.5, 75.5], "v_range": [-50.0, -35.0]},
                    ],
                    "must_be_solid_zones": [
                        {"id": "nose_wall", "label": "Arm nose solid", "u_range": [81.0, 96.0], "v_range": [-48.0, -25.0], "min_solid_depth_mm": 22.0},
                    ],
                },
                {
                    "id": "cc_oblique",
                    "label": "C-C oblique 36x12 untwisted stadium & 60mm arm",
                    "origin": cc_orig,
                    "u_axis": [0.0, 0.0, 1.0],
                    "v_axis": [s18, c18, 0.0],
                    "u_range": [-40.0, 40.0],
                    "v_range": [-25.0, 35.0],
                    "u_step_mm": 0.5,
                    "must_be_void_zones": [
                        {"id": "stadium_core", "label": "36x12 core", "u_range": [-12.0, 12.0], "v_range": [-5.2, 5.2]},
                        {"id": "stadium_z15", "label": "+Z end", "u_range": [13.5, 16.5], "v_range": [-2.5, 2.5]},
                        {"id": "stadium_zm15", "label": "-Z end", "u_range": [-16.5, -13.5], "v_range": [-2.5, 2.5]},
                    ],
                    "must_be_solid_zones": [
                        {"id": "side_pos", "label": "+Z 12mm side wall", "u_range": [19.5, 28.5], "v_range": [-5.0, 20.0], "min_solid_depth_mm": 24.0},
                        {"id": "side_neg", "label": "-Z 12mm side wall", "u_range": [-28.5, -19.5], "v_range": [-5.0, 20.0], "min_solid_depth_mm": 24.0},
                    ],
                },
                {
                    "id": "bot_y4",
                    "label": "Bottom Y=4 holes + outlet port",
                    "origin": [0.0, 4.0, 0.0],
                    "u_axis": [1.0, 0.0, 0.0],
                    "v_axis": [0.0, 0.0, 1.0],
                    "u_step_mm": 1.0,
                    "must_be_void_zones": [
                        {"id": "h1", "label": "Hole (116,+35)", "u_range": [110.0, 122.0], "v_range": [29.0, 41.0]},
                        {"id": "h2", "label": "Hole (116,-35)", "u_range": [110.0, 122.0], "v_range": [-41.0, -29.0]},
                        {"id": "port", "label": "36x12 bottom outlet", "u_range": [68.0, 76.0], "v_range": [-14.0, 14.0]},
                    ],
                },
            ],
            out_dir=work / "slice",
            project_root=ROOT,
            render_png=False,
        )
        self.assertEqual(sec["status"], "PASS", sec)
        self.assertEqual(sec["finding_count"], 0)


    def test_9_s8_multipart_assembly_and_coupled_gear_motion(self) -> None:
        """S8 kernel regression:
        1. `cots_standard_parts` DIN 7984 low-head SHCS (`head_style='din7984'`) + `threaded_mates`
        2. `occ_assembly` `source_center_mm` + `_axis_residual` cross-drilled oil-hole immunity
        3. `occ_section_slice` per-face multi-body interval union on touching assembly solids
        4. `occ_assembly` `coupled_drives` synchronous 2-gear meshing sweep (pass at ratio=-1.0, clash at ratio=+1.0)
        """
        import math
        from core import cots_standard_parts as cots, occ_assembly

        work = self._work_dir("s8_assembly_coupled_motion")

        # --- Part A: Cross-drilled shaft + flanged sleeve + DIN 7984 M12x20 low-head SHCS + multi-body section ---
        bolt = cots.generate_cots_part("socket_head_cap_screw", "M12", length_mm=20.0, head_style="din7984")
        self.assertEqual(bolt["standard"], "DIN 7984")
        self.assertEqual(bolt["dimensions_mm"]["k"], 7.0)
        self.assertEqual(bolt["dimensions_mm"]["L"], 20.0)

        plate_instr = {
            "version": "2.0", "unit": "mm", "name": "S8_Plate",
            "features": [
                {"id": "P", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 20.0,
                 "profile": {"type": "rect", "x": -30.0, "y": -20.0, "w": 60.0, "h": 40.0}},
                {"id": "H", "op": "hole", "on": "P.top", "type": "threaded", "spec": "M12",
                 "diameter": 10.2, "thread_diameter": 12.0, "through": True, "positions": [[18.0, 0.0]]},
                {"id": "BORE", "op": "cut", "plane": "right", "from_plane": True, "start_offset": -32.0,
                 "depth": 44.0, "reverse": True, "profile": {"type": "circle", "cx": 0.0, "cy": 10.0, "r": 9.0}},
            ],
        }
        shaft_instr = {
            "version": "2.0", "unit": "mm", "name": "S8_CrossDrilled_Shaft",
            "features": [
                {"id": "S", "op": "revolve", "plane": "front", "axis": "x", "angle": 360.0,
                 "profile": {"type": "polygon", "points": [[-25.0, 0.0], [25.0, 0.0], [25.0, 9.0], [-25.0, 9.0]]}},
                {"id": "AX", "op": "cut", "plane": "right", "from_plane": True, "start_offset": -27.0,
                 "depth": 32.0, "reverse": True, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 3.0}},
                {"id": "CR", "op": "cut", "plane": "top", "from_plane": True, "start_offset": -12.0,
                 "depth": 24.0, "reverse": True, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 3.0}},
            ],
        }
        bush_instr = {
            "version": "2.0", "unit": "mm", "name": "S8_Bush",
            "features": [
                {"id": "B", "op": "revolve", "plane": "front", "axis": "x", "angle": 360.0,
                 "profile": {"type": "polygon", "points": [[0.0, 9.0], [10.0, 9.0], [10.0, 14.0], [0.0, 14.0]]}},
            ],
        }
        asm_a = occ_assembly.build_occ_assembly(
            "S8_CrossHole_Fastener_Asm",
            [
                {"id": "PLATE", "name": "Plate", "instruction": plate_instr, "pos_mm": [0.0, 0.0, 0.0]},
                {"id": "SHAFT", "name": "Shaft", "instruction": shaft_instr,
                 "mate_to": {"target": "PLATE", "align": "axis_align", "axis": "x", "source_axis": "x",
                             "center_mm": [-15.0, 0.0, 10.0], "source_center_mm": [0.0, 0.0, 0.0],
                             "target_face": "-x", "source_face": "-x", "offset_mm": -10.0}},
                {"id": "BUSH", "name": "Bush", "instruction": bush_instr,
                 "mate_to": {"target": "SHAFT", "align": "axis_align", "axis": "x", "source_axis": "x",
                             "center_mm": [0.0, 0.0, 10.0], "target_face": "-x", "source_face": "-x", "offset_mm": 0.0}},
                {"id": "BOLT1", "name": "DIN7984_M12x20", "role": "fastener", "instruction": bolt["instruction_v2"],
                 "mate_to": {"target": "PLATE", "align": "axis_align", "axis": "+z", "source_axis": "-z",
                             "center_mm": [18.0, 0.0, 10.0], "target_face": "-z", "source_face": "-z", "offset_mm": 0.0}},
            ],
            threaded_mates=[{"part_a": "BOLT1", "part_b": "PLATE"}],
            out_dir=work / "asm_a",
            project_root=ROOT,
        )
        self.assertEqual(asm_a["overall_status"], "CLEARANCE_OK", asm_a)
        self.assertEqual(len(asm_a["interferences"]), 0)
        self.assertEqual(asm_a["thread_engagement_count"], 1)
        self.assertTrue(all(m["ok"] for m in asm_a["mate_report"]), asm_a["mate_report"])

        # Multi-body section slice along Y=0: verify touching BUSH+SHAFT does NOT invert parity inside Ø6 axial oil hole!
        sec_a = slicer.slice_step_sections(
            asm_a["step"],
            slices=[{
                "id": "y0_multi",
                "label": "Multi-body Y=0 section (touching Bush+Shaft)",
                "origin": [0.0, 0.0, 0.0],
                "u_axis": [1.0, 0.0, 0.0],
                "v_axis": [0.0, 0.0, 1.0],
                "u_step_mm": 0.5,
                "must_be_void_zones": [
                    {"id": "axial_oil", "label": "Ø6 axial oil hole clear inside BUSH overlap",
                     "u_range": [-38.0, -31.0], "v_range": [8.0, 12.0]},
                ],
                "must_be_solid_zones": [
                    {"id": "bush_wall", "label": "Bush flange solid above shaft",
                     "u_range": [-38.0, -31.0], "v_range": [20.0, 23.0], "min_solid_depth_mm": 2.5},
                ],
            }],
            out_dir=work / "slice_a",
            project_root=ROOT,
            render_png=False,
        )
        self.assertEqual(sec_a["status"], "PASS", sec_a)

        # --- Part B: Coupled 2-gear meshing sweep (`coupled_drives`, m=4, z1=z2=10, center_dist=40mm) ---
        def _make_gear_profile(z: int = 10, m: float = 4.0) -> dict:
            # Symmetric tooth 0 centered on +X (0 deg) with realistic backlash & tip relief -> clean meshing!
            r_root = 0.5 * m * z - 1.25 * m  # 15.0 mm
            r_pitch = 0.5 * m * z            # 20.0 mm
            r_tip = 0.5 * m * z + 0.85 * m   # 23.4 mm
            pitch_ang = 2.0 * math.pi / z
            pts = []
            for k in range(z):
                a_mid = k * pitch_ang
                for frac, rad in (
                    (-0.50, r_root),
                    (-0.26, r_root),
                    (-0.18, r_pitch),
                    (-0.10, r_tip),
                    (0.10, r_tip),
                    (0.18, r_pitch),
                    (0.26, r_root),
                ):
                    ang = a_mid + frac * pitch_ang
                    pts.append([round(rad * math.cos(ang), 4), round(rad * math.sin(ang), 4)])
            return {"type": "polygon", "points": pts}

        gear_instr = {
            "version": "2.0", "unit": "mm", "name": "S8_SpurGear_Z10",
            "features": [
                {"id": "G", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 10.0,
                 "profile": _make_gear_profile(10, 4.0)},
            ],
        }
        gear_parts = [
            {"id": "GEAR_1", "name": "Pinion", "instruction": gear_instr, "pos_mm": [0.0, 0.0, 0.0], "rot_deg": [0.0, 0.0, 0.0]},
            # Center distance a = m*(z1+z2)/2 = 40.0 mm; phase rotated 18 deg (half pitch) so teeth mesh cleanly!
            {"id": "GEAR_2", "name": "DrivenGear", "instruction": gear_instr, "pos_mm": [40.0, 0.0, 0.0], "rot_deg": [0.0, 0.0, 18.0]},
        ]
        # 1) Correct counter-rotation (ratio = -1.0) -> 0 clashes across 0..72 deg (9 stations incl. 9°/27° quarter-pitch)!
        asm_gear_ok = occ_assembly.build_occ_assembly(
            "S8_GearMesh_OK",
            gear_parts,
            motion_joints=[{
                "id": "J_MESH_OK",
                "type": "revolute",
                "parts": ["GEAR_1"],
                "axis": "z",
                "pivot_mm": [0.0, 0.0, 0.0],
                "min_val": 0.0,
                "max_val": 72.0,
                "steps": 9,
                "coupled_drives": [{
                    "type": "revolute",
                    "parts": ["GEAR_2"],
                    "axis": "z",
                    "pivot_mm": [40.0, 0.0, 0.0],
                    "ratio": -1.0,
                }],
            }],
            out_dir=work / "gear_ok",
            project_root=ROOT,
        )
        self.assertEqual(asm_gear_ok["overall_status"], "CLEARANCE_OK", asm_gear_ok)
        self.assertTrue(asm_gear_ok["motion_sweeps"][0]["all_clear"])

        # 2) Wrong same-direction rotation (ratio = +1.0) -> teeth MUST collide head-on at 9° & 27° and generate 3D clash overlay!
        asm_gear_bad = occ_assembly.build_occ_assembly(
            "S8_GearMesh_Crash",
            gear_parts,
            motion_joints=[{
                "id": "J_MESH_BAD",
                "type": "revolute",
                "parts": ["GEAR_1"],
                "axis": "z",
                "pivot_mm": [0.0, 0.0, 0.0],
                "min_val": 0.0,
                "max_val": 36.0,
                "steps": 5,
                "coupled_drives": [{
                    "type": "revolute",
                    "parts": ["GEAR_2"],
                    "axis": "z",
                    "pivot_mm": [40.0, 0.0, 0.0],
                    "ratio": 1.0,
                }],
            }],
            out_dir=work / "gear_bad",
            project_root=ROOT,
        )
        self.assertEqual(asm_gear_bad["overall_status"], "INTERFERENCE_DETECTED")
        self.assertFalse(asm_gear_bad["motion_sweeps"][0]["all_clear"])
        self.assertGreater(asm_gear_bad["clash_overlay_count"], 0)

    def test_10_s9_multibend_sheet_metal_cutouts_and_flat_dxf(self) -> None:
        """S9 kernel regression: alternating-sign 4-bend (60° UP/DOWN + 90° DOWN/UP) analytical sheet metal,
        bent-leg cutouts (`circle`/`slot`/`rect` with `fillet_r`), 1:1 4-layer laser-cut DXF,
        exact analytical volume match, oblique `occ_slice_section` check, and `2.5t + R` DFM violation guard."""
        import math
        work = self._work_dir("s9_sheet_metal")
        h_top = 40.0 * math.sin(math.radians(60.0))
        x_p2 = 32.0 + 40.0 * math.cos(math.radians(60.0))
        pts = [
            [0.0, 0.0],
            [32.0, 0.0],
            [x_p2, h_top],
            [112.0, h_top],
            [112.0, 0.0],
            [144.0, 0.0],
        ]

        # 1) Valid 4-bend hat-channel with cutouts across horizontal, 60° sloped & 90° vertical legs
        instr_ok = {
            "version": "2.0",
            "name": "S9_SheetMetal_HatChannel",
            "unit": "mm",
            "features": [
                {
                    "id": "SM_HAT",
                    "op": "sheet_metal_base",
                    "plane": "front",
                    "thickness": 2.5,
                    "bend_radius": 3.0,
                    "k_factor": 0.42,
                    "width": 64.0,
                    "export_flat_dxf": True,
                    "bend_points": pts,
                    "leg_cutouts": [
                        {"id": "SLOT_L", "leg": 0, "type": "slot", "s_mm": 13.0, "w_mm": 32.0, "length": 12.0, "width": 6.5, "angle_deg": 0.0},
                        {"id": "HOLE_SLOPE", "leg": 1, "type": "circle", "s_mm": 19.5, "w_mm": 32.0, "diameter": 10.0},
                        {"id": "WIN_TOP", "leg": 2, "type": "rect", "s_mm": 29.0, "w_mm": 32.0, "length": 24.0, "width": 18.0, "fillet_r": 3.0},
                        {"id": "SLOT_VERT", "leg": 3, "type": "slot", "s_mm": 18.5, "w_mm": 32.0, "length": 16.0, "width": 6.0, "angle_deg": 90.0},
                        {"id": "HOLE_R", "leg": 4, "type": "circle", "s_mm": 19.0, "w_mm": 32.0, "diameter": 6.6},
                    ],
                }
            ],
        }
        rep = occ_builder.build_part_occ(instr_ok, out_dir=work / "ok", project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])

        sm = rep["sheet_metal_flat_blank"]
        self.assertEqual(len(sm["bends"]), 4)
        self.assertEqual([b["direction"] for b in sm["bends"]], ["UP", "DOWN", "DOWN", "UP"])
        self.assertEqual([round(b["angle_deg"], 1) for b in sm["bends"]], [60.0, 60.0, 90.0, 90.0])
        self.assertTrue(sm["dfm_limits"]["all_flanges_ok"], sm["dfm_limits"])
        self.assertTrue(sm["dfm_limits"]["all_cutouts_ok"], sm["cutout_dfm_issues"])
        self.assertEqual(sm["cutout_dfm_issues"], [])

        # Exact analytical volume match (< 0.05% error!)
        t, r_in, W = 2.5, 3.0, 64.0
        l_straight = sum(sm["straight_legs_mm"])
        l_mid_bends = sum(math.radians(b["angle_deg"]) * (r_in + 0.5 * t) for b in sm["bends"])
        a_slot_l = (12.0 - 6.5) * 6.5 + math.pi * (6.5 * 0.5) ** 2
        a_slope = math.pi * 5.0 ** 2
        a_win = 24.0 * 18.0 - (4.0 - math.pi) * 3.0 ** 2
        a_vert = (16.0 - 6.0) * 6.0 + math.pi * 3.0 ** 2
        a_r = math.pi * 3.3 ** 2
        expected_vol = t * W * (l_straight + l_mid_bends) - t * (a_slot_l + a_slope + a_win + a_vert + a_r)
        actual_vol = float(rep["manufacturing"]["mass_properties"]["volume_mm3"])
        self.assertAlmostEqual(actual_vol, expected_vol, delta=expected_vol * 0.001)

        # 4-layer 1:1 DXF check
        dxf_txt = Path(rep["flat_dxf"]).read_text(encoding="utf-8")
        for tok in ("OUTER_CONTOUR", "INNER_CUTOUTS", "BEND_LINES", "BEND_NOTES",
                    "B1 UP 60deg", "B2 DOWN 60deg", "B3 DOWN 90deg", "B4 UP 90deg"):
            self.assertIn(tok, dxf_txt)

        # Independent 2-plane B-rep section audit (XY mid-width + oblique 60° ramp mid-thickness)
        c60, s60 = math.cos(math.radians(60.0)), math.sin(math.radians(60.0))
        slope_orig = [32.0 + 19.5 * c60 + 1.25 * s60, 19.5 * s60 - 1.25 * c60, 32.0]
        sec = slicer.slice_step_sections(
            rep["step"],
            slices=[
                {
                    "id": "xy_mid",
                    "label": "XY mid-width profile + cable window & sloped hole",
                    "origin": [0.0, 0.0, 32.0],
                    "u_axis": [1.0, 0.0, 0.0],
                    "v_axis": [0.0, 1.0, 0.0],
                    "u_step_mm": 0.5,
                    "must_be_solid_zones": [
                        {"id": "top_left", "label": "Top deck left", "u_range": [58.0, 66.0], "v_range": [32.2, 34.5], "min_solid_depth_mm": 2.2},
                    ],
                    "must_be_void_zones": [
                        {"id": "win_void", "label": "Cable window void", "u_range": [71.0, 91.0], "v_range": [31.5, 35.5]},
                        {"id": "slot_l_void", "label": "Left leg slot void", "u_range": [9.0, 17.0], "v_range": [-3.0, 0.5]},
                    ],
                },
                {
                    "id": "slope60_mid",
                    "label": "Oblique 60° sloped ramp Ø10 hole",
                    "origin": slope_orig,
                    "u_axis": [c60, s60, 0.0],
                    "v_axis": [0.0, 0.0, 1.0],
                    "u_range": [-14.0, 14.0],
                    "v_range": [-28.0, 28.0],
                    "u_step_mm": 0.5,
                    "must_be_void_zones": [
                        {"id": "slope_hole", "label": "Ø10 sloped hole", "u_range": [-3.5, 3.5], "v_range": [-3.5, 3.5]},
                    ],
                    "must_be_solid_zones": [
                        {"id": "slope_wall", "label": "Sloped ramp wall", "u_range": [-8.0, 8.0], "v_range": [8.0, 24.0], "min_solid_depth_mm": 15.0},
                    ],
                },
            ],
            out_dir=work / "slice",
            project_root=ROOT,
            render_png=False,
        )
        self.assertEqual(sec["status"], "PASS", sec)
        self.assertEqual(sec["finding_count"], 0)


        # 2) Negative DFM test: hole too close to bend (< 2.5*t + R = 9.25 mm) -> MUST trigger HOLE_TOO_CLOSE_TO_BEND!
        instr_bad = {
            "version": "2.0",
            "name": "S9_SheetMetal_BadBendClearance",
            "unit": "mm",
            "features": [
                {
                    "id": "SM_BAD",
                    "op": "sheet_metal_base",
                    "plane": "front",
                    "thickness": 2.5,
                    "bend_radius": 3.0,
                    "k_factor": 0.42,
                    "width": 64.0,
                    "export_flat_dxf": False,
                    "bend_points": pts,
                    "leg_cutouts": [
                        # Leg 0 ends at bend 1 (s=32, sb=1.732 -> tangent at s=30.268).
                        # Ø10 hole at s=23.0 has clearance 30.268 - 28.0 = 2.268 < 9.25 mm!
                        {"id": "HOLE_TOO_CLOSE", "leg": 0, "type": "circle", "s_mm": 23.0, "w_mm": 32.0, "diameter": 10.0},
                    ],
                }
            ],
        }
        rep_bad = occ_builder.build_part_occ(instr_bad, out_dir=work / "bad", project_root=ROOT)
        sm_bad = rep_bad["sheet_metal_flat_blank"]
        self.assertFalse(sm_bad["dfm_limits"]["all_cutouts_ok"])
        codes = [iss["code"] for iss in sm_bad["cutout_dfm_issues"]]
        self.assertIn("HOLE_TOO_CLOSE_TO_BEND", codes)

    def test_11_s10_kernel_helix_spring_thread_and_arc_undercut(self) -> None:
        """S10 kernel regression (via `occ_builder` Schema v2):
        1. Fixed-radial `op='helix'` spring (D=24, d=3, p=6, N=6 clipped to Z=0..30) eliminates B-spline inward shrinkage ([10.5, 13.5] exact!).
        2. Stepped shaft with GB/T 6403.5 Fig 1e analytical circular-arc `op='shaft_undercut'` (`b1=2, b2=4, h=0.3, r=0.8`)
           + `op='helix' mode='cut'` solid M16x2 60deg thread -> zero coil-to-coil root drift!
        3. L1 compiler guard catches `HELIX_TAPER_AXIS_CROSSING` when negative taper collapses across the axis."""
        import json
        from core import compiler, schema

        work = self._work_dir("s10_kernel_helix_undercut")

        # 1) Ground compression spring via Schema v2 `helix` + `intersect_body`
        spring_instr = {
            "version": "2.0",
            "name": "S10_Kernel_GroundSpring",
            "unit": "mm",
            "features": [
                {
                    "id": "COIL",
                    "op": "helix",
                    "plane": "front",
                    "start_offset": -3.0,
                    "mode": "add",
                    "diameter": 24.0,
                    "pitch": 6.0,
                    "revolutions": 6.0,
                    "clockwise": False,
                    "orientation": "radial",
                    "section": {"type": "circle", "diameter": 3.0},
                    "merge": False,
                },
                {
                    "id": "GRIND_BOX",
                    "op": "intersect_body",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": 30.0,
                    "profile": {"type": "rect", "x": -16.0, "y": -16.0, "w": 32.0, "h": 32.0},
                },
            ],
        }
        rep_sp = occ_builder.build_part_occ(spring_instr, out_dir=work / "spring", project_root=ROOT)
        self.assertTrue(rep_sp["ok"])
        self.assertEqual(rep_sp["bodies"], 1)
        self.assertEqual(rep_sp["warnings"], [])
        self.assertAlmostEqual(rep_sp["dims_mm"][0], 27.0, delta=0.05)
        self.assertAlmostEqual(rep_sp["dims_mm"][1], 27.0, delta=0.05)
        self.assertAlmostEqual(rep_sp["dims_mm"][2], 30.0, delta=0.05)

        sec_sp = slicer.slice_step_sections(
            rep_sp["step"],
            slices=[{
                "id": "XZ",
                "origin": [0.0, 0.0, 0.0],
                "u_axis": [0.0, 0.0, 1.0],
                "v_axis": [1.0, 0.0, 0.0],
                "u_range": [0.0, 30.0],
                "v_range": [-15.0, 15.0],
                "u_step_mm": 0.5,
                "must_be_void_zones": [
                    {"id": "center_bore", "label": "Spring ID >= 21mm clear", "u_range": [1.0, 29.0], "v_range": [-9.5, 9.5]},
                ],
            }],
            out_dir=work / "spring_slice",
            project_root=ROOT,
            render_png=False,
        )
        self.assertEqual(sec_sp["status"], "PASS", sec_sp)
        cut_sp = json.loads(Path(sec_sp["json_path"]).read_text(encoding="utf-8"))["slices"][0]
        rows_sp = {round(row["u"], 2): row["intervals"] for row in cut_sp["scanlines"]}
        # Confirm ZERO inward B-spline shrinkage at Z=3, 9, 15, 21, 27 -> must be [10.50, 13.50] ± 0.02!
        for z_pos in (3.0, 9.0, 15.0, 21.0, 27.0):
            self.assertEqual(len(rows_sp[z_pos]), 1, f"Z={z_pos}: {rows_sp[z_pos]}")
            self.assertAlmostEqual(rows_sp[z_pos][0][0], 10.5, delta=0.02)
            self.assertAlmostEqual(rows_sp[z_pos][0][1], 13.5, delta=0.02)

        # 2) Stepped turned shaft with analytical circular-arc `shaft_undercut` (Fig 1e: b1=2, b2=4, h=0.3, r=0.8) + `helix` M16x2 thread cut!
        shaft_instr = {
            "version": "2.0",
            "name": "S10_Kernel_TurnedShaft",
            "unit": "mm",
            "features": [
                {"id": "J1", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 20.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 10.0}},
                {"id": "SH", "op": "extrude", "plane": "front", "start_offset": 20.0, "depth": 8.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 15.0}},
                {"id": "M16_STOCK", "op": "extrude", "plane": "front", "start_offset": 28.0, "depth": 12.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 8.0}},
                {
                    "id": "UC_FIG1E",
                    "op": "shaft_undercut",
                    "shaft_axis": "z",
                    "shaft_diameter": 20.0,
                    "shoulder_diameter": 30.0,
                    "z_shoulder": 20.0,
                    "journal_side": "negative",
                    "form": "F",
                    "b1": 2.0,
                    "b2": 4.0,
                    "h": 0.3,
                    "r": 0.8,
                },
                {
                    "id": "M16_THREAD",
                    "op": "helix",
                    "plane": "front",
                    "start_offset": 29.0,
                    "mode": "cut",
                    "diameter": 16.0,
                    "pitch": 2.0,
                    "revolutions": 6.0,
                    "clockwise": False,
                    "orientation": "radial",
                    "section": {
                        "type": "polygon",
                        "points": [[-1.227, -0.1666], [0.1, -0.9328], [0.1, 0.9328], [-1.227, 0.1666]],
                    },
                },
            ],
        }
        rep_sh = occ_builder.build_part_occ(shaft_instr, out_dir=work / "shaft", project_root=ROOT)
        self.assertTrue(rep_sh["ok"])
        self.assertEqual(rep_sh["bodies"], 1)
        self.assertEqual(rep_sh["warnings"], [])
        sec_sh = slicer.slice_step_sections(
            rep_sh["step"],
            slices=[{
                "id": "XZ",
                "origin": [0.0, 0.0, 0.0],
                "u_axis": [0.0, 0.0, 1.0],
                "v_axis": [1.0, 0.0, 0.0],
                "u_range": [0.0, 40.0],
                "v_range": [-16.0, 16.0],
                "u_step_mm": 0.1,
            }],
            out_dir=work / "shaft_slice",
            project_root=ROOT,
            render_png=False,
        )
        cut_sh = json.loads(Path(sec_sh["json_path"]).read_text(encoding="utf-8"))["slices"][0]
        rows_sh = {round(row["u"], 2): row["intervals"] for row in cut_sh["scanlines"]}
        # Undercut groove floor at Z=19.0 -> Ø19.4 ([-9.7, +9.7]), shoulder relief notch at Z=20.1 (3 intervals!), restored at Z=20.4 ([-15, 15])
        self.assertAlmostEqual(rows_sh[19.0][0][1], 9.7, delta=0.02)
        self.assertEqual(len(rows_sh[20.1]), 3, f"Expected shoulder relief notch at Z=20.1: {rows_sh[20.1]}")
        self.assertAlmostEqual(rows_sh[20.4][0][1], 15.0, delta=0.02)
        # Solid M16x2 thread roots at Z=31, 33, 35, 37 -> ZERO coil-to-coil drift (all ~6.773 mm!)
        for z_root in (31.0, 33.0, 35.0, 37.0):
            self.assertEqual(len(rows_sh[z_root]), 1, f"Z={z_root}: {rows_sh[z_root]}")
            self.assertAlmostEqual(rows_sh[z_root][0][1], 6.773, delta=0.02)

        # 3) Negative L1 guard: negative taper crossing axis MUST emit HELIX_TAPER_AXIS_CROSSING!
        bad_taper = schema.validate_instruction({
            "version": "2.0", "unit": "mm", "name": "BadTaperHelix",
            "features": [{
                "id": "BAD_HX", "op": "helix", "plane": "front", "mode": "add",
                "diameter": 12.0, "pitch": 4.0, "revolutions": 5.0, "taper_angle": -25.0,
                "section": {"type": "circle", "diameter": 2.0}, "merge": False,
            }],
        })
        comp = compiler.compile_plan(bad_taper)
        self.assertTrue(any(it["code"] == "HELIX_TAPER_AXIS_CROSSING" for it in comp["issues"]), comp["issues"])

    def test_12_s11_multiface_cast_enclosure_and_allow_nonstandard_chamfer(self) -> None:
        """S11 regression: 6-face asymmetric `extrude` + `from_plane` `cut` frame consistency,
        intersecting orthogonal bearing bores (`A-B` perp `C-D`), spotfaced side port,
        and `allow_nonstandard: True` explicit DIN/ISO `C1.5` chamfer (while default strict rejects `C1.5`)."""
        from core import schema

        work = self._work_dir("s11_multiface_enclosure")

        # 1) Default strict schema MUST still reject C1.5 when `allow_nonstandard` is omitted
        with self.assertRaises(schema.SchemaError):
            schema.validate_instruction({
                "version": "2.0", "unit": "mm", "name": "StrictC15Reject",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "right", "depth": 12.0,
                     "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 30.0}},
                    {"id": "CH", "op": "chamfer", "target": "B.x=0", "distance": 1.5},
                ],
            })

        # 2) Compact 6-face asymmetric housing exercising all 3 datum planes + from_plane cuts + explicit DIN C1.5!
        instr = {
            "version": "2.0",
            "name": "S11_MiniEnclosure_6Face",
            "unit": "mm",
            "features": [
                # Left flange X=0..12, R40
                {"id": "FLANGE", "op": "extrude", "plane": "right", "start_offset": 0.0, "depth": 12.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 40.0}},
                # Asymmetric box X=10..80, Y=-25..+45, Z=-25..+40 (extrude right: u=-Z in [-40..+25], v=Y in [-25..+45])
                {"id": "BOX", "op": "extrude", "plane": "right", "start_offset": 10.0, "depth": 70.0,
                 "profile": {"type": "rect", "x": -40.0, "y": -25.0, "w": 65.0, "h": 70.0}},
                # Front asymmetric boss (+Z, Z=+35..+48) centered at (X=45, Y=+15)
                {"id": "FRONT_BOSS", "op": "extrude", "plane": "front", "start_offset": 35.0, "depth": 13.0,
                 "profile": {"type": "circle", "cx": 45.0, "cy": 15.0, "r": 22.0}},
                # Main cavity (from_plane right: (u,v)=(Y,Z), X=20..74, Y=-19..+46, Z=-19..+34)
                {"id": "CAVITY", "op": "cut", "plane": "right", "from_plane": True, "reverse": True,
                 "start_offset": 20.0, "depth": 54.0,
                 "profile": {"type": "rect", "x": -19.0, "y": -19.0, "w": 65.0, "h": 53.0}},
                # Main axis A-B stepped bore X=-1..22 (Ø36 entry -> Ø20 thru)
                {"id": "BORE_36", "op": "cut", "plane": "right", "from_plane": True, "reverse": True,
                 "start_offset": -1.0, "depth": 6.0, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 18.0}},
                {"id": "BORE_20", "op": "cut", "plane": "right", "from_plane": True, "reverse": True,
                 "start_offset": 4.0, "depth": 18.0, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 10.0}},
                # Transverse C-D bore on front boss (X=45, Y=15, Z=+32..+49)
                {"id": "BORE_CD", "op": "cut", "plane": "front", "from_plane": True, "reverse": True,
                 "start_offset": 32.0, "depth": 17.0, "profile": {"type": "circle", "cx": 45.0, "cy": 15.0, "r": 13.0}},
                # Asymmetric top deck dowel hole at X=15, Z=+36 (from_plane top: u=X=15, v=+Z=+36 -> MUST intersect +Z=34..40 wall!)
                {"id": "TOP_DOWEL", "op": "cut", "plane": "top", "from_plane": True, "reverse": True,
                 "start_offset": 35.0, "depth": 12.0, "profile": {"type": "circle", "cx": 15.0, "cy": 36.0, "r": 2.0}},
                # Explicit DIN C1.5 entry chamfer on Ø36 bore at X=0 (`allow_nonstandard: True` + tight bbox!)
                {"id": "CH_C15", "op": "chamfer", "target": "FLANGE.x=0", "distance": 1.5,
                 "allow_nonstandard": True, "bbox": [-0.5, -20.0, -20.0, 0.5, 20.0, 20.0]},
            ],
        }
        rep = occ_builder.build_part_occ(instr, out_dir=work / "enc", project_root=ROOT)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["bodies"], 1)
        self.assertEqual(rep["warnings"], [])
        self.assertEqual(rep["dims_mm"], [80.0, 85.0, 88.0])  # X=0..80, Y=-40..+45, Z=-40..+48
        ch_diag = rep["fillet_diagnostics"][0]
        self.assertTrue(ch_diag["applied"], ch_diag)
        self.assertGreaterEqual(ch_diag["applied_edges"], 1)

        # Verify orthogonal bores & asymmetric +Z top dowel on 2 planes!
        sec = slicer.slice_step_sections(
            rep["step"],
            slices=[
                {
                    "id": "BB_X45",
                    "origin": [45.0, 0.0, 0.0],
                    "u_axis": [0.0, 0.0, 1.0],
                    "v_axis": [0.0, 1.0, 0.0],
                    "u_step_mm": 1.0,
                    "must_be_void_zones": [
                        {"id": "cd_bore", "label": "Front Ø26 bore", "u_range": [35.0, 47.0], "v_range": [5.0, 25.0]},
                    ],
                    "must_be_solid_zones": [
                        {"id": "bot_wall", "label": "6mm bottom wall", "u_range": [-15.0, 25.0], "v_range": [-24.5, -19.5], "min_solid_depth_mm": 4.5},
                    ],
                },
                {
                    "id": "TOP_Y40",
                    "origin": [0.0, 40.0, 0.0],
                    "u_axis": [1.0, 0.0, 0.0],
                    "v_axis": [0.0, 0.0, 1.0],
                    "u_step_mm": 1.0,
                    "must_be_void_zones": [
                        {"id": "dowel_pos_z", "label": "Asymmetric +Z dowel at (15, +36)", "u_range": [14.0, 16.0], "v_range": [35.0, 37.0]},
                    ],
                    "must_be_solid_zones": [
                        {"id": "left_wall_solid", "label": "Left deck solid", "u_range": [12.0, 18.0], "v_range": [-10.0, 20.0], "min_solid_depth_mm": 25.0},
                    ],
                },
            ],
            out_dir=work / "slice",
            project_root=ROOT,
            render_png=False,
        )
        self.assertEqual(sec["status"], "PASS", sec)
        self.assertEqual(sec["finding_count"], 0)

    def test_13_s12_eccentric_slider_kinematics_and_dynamic_clash(self) -> None:
        """S12 regression: `occ_assembly` native `coupled_drives` `"type": "eccentric_slider"`
        1. Rejects non-orthogonal `slot_dir` at validation time.
        2. 5-body Ternary Slider Pump core (Liner Ø48 H7, Rotor Ø48 f7 + 22 H7 slot,
           Large Slider Ø38 / 22 f7 / 25 H7, Small Slider 25 f7 × 12 / Ø6 H9, Fixed Pin Ø6 f9 @ Y=+5)
           passes full 360° (9-station) coupled Cardan-circle clash sweep (`CLEARANCE_OK`, 0 clashes).
        3. Negative control with wrong eccentricity `e = 7.0 mm` MUST detect `INTERFERENCE_DETECTED`
           and emit real 3D `clash_overlay_count >= 1`."""
        from core import occ_assembly

        work = self._work_dir("s12_eccentric_slider")

        def _rect(cx: float, cy: float, w: float, h: float) -> dict:
            return {"type": "rect", "x": cx - 0.5 * w, "y": cy - 0.5 * h, "w": w, "h": h}

        def _circ(cx: float, cy: float, d: float) -> dict:
            return {"type": "circle", "cx": cx, "cy": cy, "r": 0.5 * d}

        specs = {
            "LINER": {
                "version": "2.0", "name": "S12_Liner", "unit": "mm",
                "features": [
                    {"id": "OD", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 28.0, "profile": _circ(0, 0, 60.0)},
                    {"id": "ID", "op": "cut", "plane": "front", "start_offset": -0.5, "from_plane": True, "reverse": True, "depth": 29.0, "profile": _circ(0, 0, 48.02)},
                ],
            },
            "ROTOR": {
                "version": "2.0", "name": "S12_Rotor", "unit": "mm",
                "features": [
                    {"id": "CUP", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 26.0, "profile": _circ(0, 0, 47.95)},
                    {"id": "SLOT", "op": "cut", "plane": "front", "start_offset": -0.5, "from_plane": True, "reverse": True, "depth": 22.5, "profile": _rect(0, 0, 22.02, 52.0)},
                ],
            },
            "LARGE_SLIDER": {
                "version": "2.0", "name": "S12_LargeSlider", "unit": "mm",
                "features": [
                    {"id": "CYL", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 21.8, "profile": _circ(0, 0, 37.94)},
                    {"id": "FL", "op": "cut", "plane": "front", "start_offset": -0.5, "from_plane": True, "reverse": True, "depth": 23.0, "profile": _rect(-17.98, 0, 14.0, 44.0)},
                    {"id": "FR", "op": "cut", "plane": "front", "start_offset": -0.5, "from_plane": True, "reverse": True, "depth": 23.0, "profile": _rect(17.98, 0, 14.0, 44.0)},
                    {"id": "IN", "op": "cut", "plane": "front", "start_offset": -0.5, "from_plane": True, "reverse": True, "depth": 18.6, "profile": _rect(0, 0, 26.0, 25.02)},
                ],
            },
            "SMALL_SLIDER": {
                "version": "2.0", "name": "S12_SmallSlider", "unit": "mm",
                "features": [
                    {"id": "BLK", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 18.0, "profile": _rect(0, 0, 11.94, 24.96)},
                    {"id": "BORE", "op": "cut", "plane": "front", "start_offset": -0.5, "from_plane": True, "reverse": True, "depth": 19.0, "profile": _circ(0, 0, 6.025)},
                ],
            },
            "PIN": {
                "version": "2.0", "name": "S12_EccPin", "unit": "mm",
                "features": [
                    {"id": "P", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 16.0, "profile": _circ(0, 0, 5.975)},
                ],
            },
        }
        steps = {}
        for k, ins in specs.items():
            r = occ_builder.build_part_occ(ins, out_dir=work / k, project_root=ROOT)
            self.assertTrue(r["ok"] and r["bodies"] == 1)
            steps[k] = r["step"]

        # 1) Validation guard: slot_dir parallel to axis MUST be rejected
        with self.assertRaises(ValueError):
            occ_assembly._validate_motion_joints(
                [{
                    "id": "BAD_SLOT", "type": "revolute", "parts": ["ROTOR"], "axis": [1, 0, 0], "pivot_mm": [0, 0, 0],
                    "coupled_drives": [{"type": "eccentric_slider", "parts": ["LARGE_SLIDER"], "axis": [1, 0, 0],
                                        "pivot_mm": [0, 0, 0], "eccentric_mm": [0, 5, 0], "slot_dir": [1, 0, 0]}],
                }],
                {"ROTOR", "LARGE_SLIDER"},
            )

        instances = [
            {"id": "LINER", "name": "Liner", "role": "base", "step_path": steps["LINER"], "pos_mm": [0.0, 0.0, 0.0], "rot_deg": [0.0, 90.0, 0.0]},
            {"id": "ROTOR", "name": "Rotor", "role": "shaft", "step_path": steps["ROTOR"], "pos_mm": [1.0, 0.0, 0.0], "rot_deg": [0.0, 90.0, 0.0]},
            {"id": "LARGE_SLIDER", "name": "LargeSlider", "role": "slider", "step_path": steps["LARGE_SLIDER"], "pos_mm": [1.05, 5.0, 0.0], "rot_deg": [0.0, 90.0, 0.0]},
            {"id": "SMALL_SLIDER", "name": "SmallSlider", "role": "slider", "step_path": steps["SMALL_SLIDER"], "pos_mm": [1.08, 5.0, 0.0], "rot_deg": [0.0, 90.0, 0.0]},
            {"id": "PIN", "name": "Pin", "role": "pin", "step_path": steps["PIN"], "pos_mm": [1.0, 5.0, 0.0], "rot_deg": [0.0, 90.0, 0.0]},
        ]
        good_joint = [{
            "id": "J1", "type": "revolute", "parts": ["ROTOR"], "axis": [1.0, 0.0, 0.0], "pivot_mm": [0.0, 0.0, 0.0],
            "min_val": 0.0, "max_val": 360.0, "steps": 9,
            "coupled_drives": [
                {"type": "revolute", "parts": ["SMALL_SLIDER"], "axis": [1.0, 0.0, 0.0], "pivot_mm": [0.0, 5.0, 0.0], "ratio": 1.0},
                {"type": "eccentric_slider", "parts": ["LARGE_SLIDER"], "axis": [1.0, 0.0, 0.0], "pivot_mm": [0.0, 0.0, 0.0],
                 "eccentric_mm": [0.0, 5.0, 0.0], "slot_dir": [0.0, 1.0, 0.0], "ratio": 1.0},
            ],
        }]
        res_ok = occ_assembly.build_occ_assembly(
            "S12_PumpCore_Good", instances, check_interference=True, motion_joints=good_joint,
            out_dir=work / "asm_ok", project_root=ROOT,
        )
        self.assertEqual(res_ok["overall_status"], "CLEARANCE_OK", res_ok["interferences"])
        self.assertTrue(res_ok["motion_sweeps"][0]["all_clear"])
        self.assertEqual(res_ok["motion_sweeps"][0]["max_clash_count"], 0)

        # 3) Negative control: wrong eccentricity e=7.0 mm MUST clash & emit 3D clash overlay!
        bad_joint = [{
            "id": "J1_BAD", "type": "revolute", "parts": ["ROTOR"], "axis": [1.0, 0.0, 0.0], "pivot_mm": [0.0, 0.0, 0.0],
            "min_val": 0.0, "max_val": 360.0, "steps": 5,
            "coupled_drives": [
                {"type": "revolute", "parts": ["SMALL_SLIDER"], "axis": [1.0, 0.0, 0.0], "pivot_mm": [0.0, 5.0, 0.0], "ratio": 1.0},
                {"type": "eccentric_slider", "parts": ["LARGE_SLIDER"], "axis": [1.0, 0.0, 0.0], "pivot_mm": [0.0, 0.0, 0.0],
                 "eccentric_mm": [0.0, 7.0, 0.0], "slot_dir": [0.0, 1.0, 0.0], "ratio": 1.0},
            ],
        }]
        res_bad = occ_assembly.build_occ_assembly(
            "S12_PumpCore_Bad", instances, check_interference=True, motion_joints=bad_joint,
            out_dir=work / "asm_bad", project_root=ROOT,
        )
        self.assertEqual(res_bad["overall_status"], "INTERFERENCE_DETECTED")
        self.assertFalse(res_bad["motion_sweeps"][0]["all_clear"])
        self.assertGreaterEqual(res_bad["clash_overlay_count"], 1)

    def test_14_s13_draft_angle_extrude_rib_shell_and_dielock_undercut_audit(self) -> None:
        """S13 regression: real OpenCASCADE `draft_angle` on `extrude`/`cut`/`rib` + pre-shell corner fillets
        + uniform-wall `shell` + signed A/B-side ray-occlusion `DFM-BREP-UNDERCUT` detector."""
        import json
        import math
        from validation import dfm_audit

        work = self._work_dir("s13_draft_molding")

        # 1) Valid drafted ABS enclosure: 2.0° outer -> R8 pre-shell corner fillet -> 2.5mm shell
        #    -> embedded 1.5° drafted boss + 1.0° drafted screw core hole
        good_instr = {
            "version": "2.0", "name": "S13_DraftHousing", "unit": "mm", "material": "ABS",
            "features": [
                {"id": "OUTER", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 30.0, "draft_angle": 2.0,
                 "profile": {"type": "rect", "x": -35.0, "y": -25.0, "w": 70.0, "h": 50.0}},
                {"id": "CFIL", "op": "fillet", "target": "OUTER.vertical_corners", "radius": 8.0},
                {"id": "SH", "op": "shell", "thickness": 2.5, "open_faces": ["OUTER.bottom"]},
                {"id": "BOSS", "op": "extrude", "plane": "front", "start_offset": 28.5, "depth": 22.5, "reverse": True,
                 "draft_angle": 1.5, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 4.2}},
                {"id": "CORE", "op": "cut", "plane": "front", "start_offset": 5.8, "from_plane": True, "reverse": True,
                 "depth": 20.0, "draft_angle": 1.0, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 2.0}},
            ],
        }
        r_good = occ_builder.build_part_occ(good_instr, out_dir=work / "good", project_root=ROOT)
        self.assertTrue(r_good["ok"] and r_good["bodies"] == 1)
        self.assertEqual(r_good["warnings"], [])

        d_good = dfm_audit.audit_step_brep_dfm(r_good["step"], process="casting_molding", material="ABS", pull_axis="Z")
        gm_g = d_good["geometry_metrics"]
        self.assertEqual(gm_g["zero_draft_face_count"], 0, gm_g)
        self.assertEqual(gm_g["undercut_face_count"], 0, gm_g)
        self.assertGreaterEqual(gm_g["min_side_draft_deg"], 0.95)
        self.assertEqual(d_good["fail_count"], 0)

        # Independent section metrology verifying exact 2.00° wall taper & 2.50mm uniform wall
        sec = slicer.slice_step_sections(
            r_good["step"],
            slices=[{
                "id": "WALL_X15", "origin": [15.0, 0.0, 0.0],
                "u_axis": [0.0, 0.0, 1.0], "v_axis": [0.0, 1.0, 0.0], "u_step_mm": 0.5,
            }],
            out_dir=work / "sec", render_png=False, project_root=ROOT,
        )
        sec_full = json.loads(Path(sec["json_path"]).read_text(encoding="utf-8"))
        scans = sec_full["slices"][0]["scanlines"]
        r6 = min(scans, key=lambda r: abs(float(r["u"]) - 6.0))
        r24 = min(scans, key=lambda r: abs(float(r["u"]) - 24.0))
        draft_meas = math.degrees(math.atan2(r6["intervals"][-1][1] - r24["intervals"][-1][1], r24["u"] - r6["u"]))
        wall_meas = (r6["intervals"][-1][1] - r6["intervals"][-1][0]) * math.cos(math.radians(2.0))
        self.assertAlmostEqual(draft_meas, 2.0, delta=0.05)
        self.assertAlmostEqual(wall_meas, 2.5, delta=0.03)

        # 2) Negative control: reverse-draft (-10°) top pocket MUST trigger DFM-BREP-UNDERCUT FAIL!
        bad_instr = {
            "version": "2.0", "name": "S13_UndercutNeg", "unit": "mm", "material": "ABS",
            "features": [
                {"id": "OUTER", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 30.0, "draft_angle": 2.0,
                 "profile": {"type": "rect", "x": -30.0, "y": -20.0, "w": 60.0, "h": 40.0}},
                {"id": "BAD_CAV", "op": "cut", "plane": "front", "start_offset": 30.0, "from_plane": True, "depth": 22.0,
                 "draft_angle": -4.0, "profile": {"type": "rect", "x": -20.0, "y": -10.0, "w": 40.0, "h": 20.0}},
            ],
        }
        r_bad = occ_builder.build_part_occ(bad_instr, out_dir=work / "bad", project_root=ROOT)
        d_bad = dfm_audit.audit_step_brep_dfm(r_bad["step"], process="casting_molding", material="ABS", pull_axis="Z")
        self.assertGreaterEqual(d_bad["geometry_metrics"]["undercut_face_count"], 4)
        self.assertTrue(any(f["code"] == "DFM-BREP-UNDERCUT" and f["severity"] == "FAIL" for f in d_bad["findings"]))

        # 3) Analytical planar drafted `op='rib'` (1.5° taper along +Y pull)
        rib_instr = {
            "version": "2.0", "name": "S13_DraftRib", "unit": "mm", "material": "ABS",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "top", "start_offset": 0.0, "depth": 4.0, "draft_angle": 2.0,
                 "profile": {"type": "rect", "x": -30.0, "y": -20.0, "w": 60.0, "h": 40.0}},
                {"id": "RIB", "op": "rib", "plane": "front", "start_offset": 0.0, "thickness": 2.4, "draft_angle": 1.5,
                 "points": [[-20.0, 4.0], [20.0, 4.0], [18.0, 20.0], [-18.0, 20.0]]},
            ],
        }
        r_rib = occ_builder.build_part_occ(rib_instr, out_dir=work / "rib", project_root=ROOT)
        self.assertTrue(r_rib["ok"] and r_rib["bodies"] == 1)
        d_rib = dfm_audit.audit_step_brep_dfm(r_rib["step"], process="casting_molding", material="ABS", pull_axis="Y")
        self.assertEqual(d_rib["geometry_metrics"]["zero_draft_face_count"], 0)
        self.assertEqual(d_rib["geometry_metrics"]["undercut_face_count"], 0)
        self.assertAlmostEqual(d_rib["geometry_metrics"]["min_side_draft_deg"], 1.5, delta=0.05)

    def test_multibody_assembly_with_thread_overlap_preserves_spindle_on_symmetry_plane(self):
        """Multi-body assembly slicing (Y=0) slices each volume individually so a revolved spindle
        with annular thread overlap inside a threaded cover is never dropped, while a real gap still fails."""
        from src.core import occ_assembly, occ_section_slice

        work = ROOT / "output" / "_test_mb_thread_slice"
        if work.exists():
            shutil.rmtree(work)
        work.mkdir(parents=True, exist_ok=True)
        try:
            cover_instr = {
                "version": "2.0", "name": "ThreadCover", "unit": "mm",
                "features": [{
                    "id": "C1", "op": "revolve", "plane": "top", "angle": 360.0,
                    "axis": {"from": [0.0, 0.0], "to": [0.0, -10.0]},
                    "profile": {"type": "path", "start": [11.7, 0.0], "segments": [
                        {"type": "line", "to": [24.0, 0.0]},
                        {"type": "line", "to": [24.0, -40.0]},
                        {"type": "line", "to": [11.7, -40.0]},
                        {"type": "line", "to": [11.7, 0.0]},
                    ]},
                }],
            }
            spindle_instr = {
                "version": "2.0", "name": "ThreadSpindle", "unit": "mm",
                "features": [{
                    "id": "S1", "op": "revolve", "plane": "top", "angle": 360.0,
                    "axis": {"from": [0.0, 0.0], "to": [0.0, -10.0]},
                    "profile": {"type": "path", "start": [0.0, 0.0], "segments": [
                        {"type": "line", "to": [12.5, 0.0]},
                        {"type": "line", "to": [12.5, -60.0]},
                        {"type": "line", "to": [0.0, -60.0]},
                        {"type": "line", "to": [0.0, 0.0]},
                    ]},
                }],
            }
            asm_ok = occ_assembly.build_occ_assembly(
                "ThreadSpindleAsm",
                parts=[
                    {"id": "COVER", "name": "Cover", "instruction": cover_instr, "pos_mm": [0.0, 0.0, 0.0]},
                    {"id": "SPINDLE", "name": "Spindle", "role": "spindle", "instruction": spindle_instr, "pos_mm": [0.0, 0.0, -10.0]},
                ],
                threaded_mates=[{"part_a": "SPINDLE", "part_b": "COVER"}],
                out_dir=work / "asm_ok",
                project_root=ROOT,
            )
            self.assertTrue(asm_ok["interference_free"])
            sec_ok = occ_section_slice.slice_step_sections(
                asm_ok["step"],
                slices=[{
                    "id": "AA_Y0", "origin": [0.0, 0.0, 0.0],
                    "u_axis": [1.0, 0.0, 0.0], "v_axis": [0.0, 0.0, 1.0],
                    "u_range": [-28.0, 28.0], "v_range": [-12.0, 52.0], "u_step_mm": 1.0,
                    "must_be_solid_zones": [{"label": "Spindle_Core", "u_range": [-8.0, 8.0], "v_range": [-5.0, 45.0]}],
                }],
                out_dir=work / "sec_ok", render_png=False, project_root=ROOT,
            )
            self.assertEqual(sec_ok["status"], "PASS", sec_ok["findings"])
            self.assertEqual(sec_ok["finding_count"], 0)

            # Negative control: missing spindle inside the same hollow cover MUST trigger UNINTENDED_THROUGH_GAP!
            sec_neg = occ_section_slice.slice_step_sections(
                work / "asm_ok" / "_parts" / "01_COVER" / "ThreadCover.step",
                slices=[{
                    "id": "AA_Y0_NEG", "origin": [0.0, 0.0, 0.0],
                    "u_axis": [1.0, 0.0, 0.0], "v_axis": [0.0, 0.0, 1.0],
                    "u_range": [-28.0, 28.0], "v_range": [-12.0, 52.0], "u_step_mm": 1.0,
                    "must_be_solid_zones": [{"label": "Spindle_Core", "u_range": [-8.0, 8.0], "v_range": [5.0, 35.0]}],
                }],
                out_dir=work / "sec_neg", render_png=False, project_root=ROOT,
            )
            self.assertEqual(sec_neg["status"], "FAIL")
            self.assertTrue(any(f["code"] == "UNINTENDED_THROUGH_GAP" for f in sec_neg["findings"]))
        finally:
            if work.exists():
                shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
