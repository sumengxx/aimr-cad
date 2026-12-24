# -*- coding: utf-8 -*-
"""Permanent regression suite for R12 (R12.1–R12.7) System-Level General Modeling & Drawing Upgrades.

Covers:
  - R12.1: Stepped shaft, hollow shaft & world-Z revolved body modeling + axial step/concentricity constraints.
  - R12.2: Cross-plane L-bracket modeling, local face frames, multi-body merge continuity audit & multi-axis holes.
  - R12.3: Natural-language constraint completeness, verbatim spans & unrecognized numeric dimension detection.
  - R12.4: Real 3D B-rep geometry-driven part classification & non-fabricated drawing dimension generation.
  - R12.5: Precision tolerance grouping separation (H7 vs general clearance on same face) & annotation sync.
  - R12.6: Deterministic Schema v2 protocol auto-repair, structured failure_reasons & repair_history logging.
  - R12.7: Untrusted surface_finish gate, condition/HT conflicts, context-aware refusal oracle & honest stats.

Zero SolidWorks COM calls (`sw_solver_calls = 0`) and zero network calls.
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
TOOLS_DIR = PROJECT_ROOT / "tools"
for _p in (str(SRC_DIR), str(PROJECT_ROOT), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core import ai_protocol, app_paths, benchmark_oracle, compiler, instruction_autofix, nl_constraint_parser, occ_acceptance, occ_builder, references  # noqa: E402
from drawing import gdt_engine, production_drawing  # noqa: E402
import benchmark_holdout_r11  # noqa: E402
import benchmark_multimodel_r86  # noqa: E402
import benchmark_r12_new_blind as blind  # noqa: E402
import benchmark_workspace  # noqa: E402


def _write_stage1_control(path, task, *, right_wall_start=108, drill_right_wall=True,
                          cb_floor=16, pocket_floor=15):
    """Construct independent raw-OCC controls without passing through the compiler."""
    import gmsh

    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add(task)
        occ = gmsh.model.occ
        if task == blind.N2:
            bottom = (3, occ.addBox(0, 0, 0, 120, 60, 10))
            left = (3, occ.addBox(0, 0, 10, 12, 60, 40))
            right = (3, occ.addBox(right_wall_start, 0, 10, 120 - right_wall_start, 60, 40))
            base, _ = occ.fuse([bottom], [left, right])
            tools = [(3, occ.addCylinder(x, 30, -2, 0, 0, 14, 4)) for x in (35, 85)]
            tools.append((3, occ.addCylinder(-2, 30, 32, 124 if drill_right_wall else 16, 0, 0, 6)))
        elif task == blind.N3:
            base = [(3, occ.addBox(0, 0, 0, 110, 72, 22))]
            tools = [(3, occ.addBox(34, 22, pocket_floor, 42, 28, 24 - pocket_floor))]
            for x in (20, 90):
                tools.extend([
                    (3, occ.addCylinder(x, 36, -2, 0, 0, 26, 4)),
                    (3, occ.addCylinder(x, 36, cb_floor, 0, 0, 24 - cb_floor, 7)),
                ])
            tools.extend((3, occ.addCylinder(55, y, -2, 0, 0, 8, 3)) for y in (10, 62))
            tools.append((3, occ.addCylinder(100, 36, 10, 12, 0, 0, 4)))
        else:
            raise ValueError(task)
        occ.cut(base, tools)
        occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()


class TestR12Upgrades(unittest.TestCase):
    """Offline verification of R12 workbench geometry and the blind audit fixes."""

    # ------------------------------------------------------------------
    # R12.1: Stepped shaft, hollow shaft, world-Z revolve & step checks
    # ------------------------------------------------------------------
    def test_r121_stepped_hollow_shaft_revolve_world_z_and_step_constraints(self):
        # 1. Native world-Z hollow stepped shaft via plane="right", axis="z"
        #    Half-section on plane="right" uses (u=-Z, v=r):
        #    Step 1: Z=0..35, r=6..22 (Ø44 outer, Ø12 bore); Step 2: Z=35..90, r=6..13 (Ø26 outer, Ø12 bore)
        rev_right_z = {
            "version": "2.0",
            "unit": "mm",
            "name": "R121_HollowShaft_RightZ",
            "features": [
                {
                    "id": "REV1",
                    "op": "revolve",
                    "plane": "right",
                    "axis": "z",
                    "angle": 360,
                    "merge": False,
                    "profile": {
                        "type": "polygon",
                        "points": [
                            [0, 6],
                            [0, 22],
                            [-35, 22],
                            [-35, 13],
                            [-90, 13],
                            [-90, 6],
                        ],
                    },
                }
            ],
        }
        auto_rz = instruction_autofix.autofix_instruction(rev_right_z)
        self.assertEqual(auto_rz["schema_errors"], [])
        self.assertTrue(auto_rz["l1_ok"], auto_rz["l1_issues"])

        # 2. Autofix-converted plane="front", axis="z" with intuitive (r, z) half-section
        rev_front_z = {
            "version": "2.0",
            "unit": "mm",
            "name": "R121_HollowShaft_FrontZ_Autofix",
            "features": [
                {
                    "id": "REV1",
                    "op": "revolve",
                    "plane": "front",
                    "axis": "z",
                    "angle": 360,
                    "merge": False,
                    "profile": {
                        "type": "polygon",
                        "points": [
                            [6, 0],
                            [22, 0],
                            [22, 35],
                            [13, 35],
                            [13, 90],
                            [6, 90],
                        ],
                    },
                }
            ],
        }
        auto_fz = instruction_autofix.autofix_instruction(rev_front_z)
        self.assertEqual(auto_fz["schema_errors"], [])
        self.assertTrue(auto_fz["l1_ok"], auto_fz["l1_issues"])
        self.assertEqual(auto_fz["instruction"]["features"][0]["plane"], "right")

        req_text = (
            "设计一个同轴双阶梯轴套，中心轴线为 X=0、Y=0（沿全局 Z 轴方向），"
            "大端外径 Ø44，轴向范围 Z=0 到 Z=35（长 35 mm）；"
            "小端外径 Ø26，轴向范围 Z=35 到 Z=90（长 55 mm）；"
            "中心打通孔 Ø12 贯穿全长（Z=0 到 Z=90）。不要添加圆角和倒角。"
        )
        req = occ_acceptance.extract_geometric_requirements(req_text)
        steps_req = req.get("expected_outer_steps") or []
        self.assertEqual(len(steps_req), 2, steps_req)
        self.assertEqual(sorted(s["diameter_mm"] for s in steps_req), [26.0, 44.0])
        self.assertEqual(steps_req[0]["center_2d_mm"], [0.0, 0.0])

        with tempfile.TemporaryDirectory(prefix="aimr_r121_") as td:
            for tag, instr_ok in (("rz", auto_rz["instruction"]), ("fz", auto_fz["instruction"])):
                br = occ_builder.build_part_occ(instr_ok, out_dir=Path(td) / tag)
                self.assertTrue(br["ok"], br)
                oracle = benchmark_holdout_r11.evaluate_holdout_step(br["step"], "H3_SteppedShaft_ThroughBore")
                self.assertTrue(oracle["oracle_passed"], (tag, oracle))
                self.assertGreaterEqual(oracle["iou_3d"], 0.999)

                acc = occ_acceptance.evaluate_step_acceptance(
                    br["step"], requirements_text=req_text, instruction=instr_ok
                )
                self.assertTrue(acc["passed"], (tag, acc["failures"]))

            # Negative check: wrong step length (Z=0..45 and Z=45..90) must fail BOSS_HEIGHT/SPAN_MISMATCH!
            bad_shaft = {
                "version": "2.0",
                "unit": "mm",
                "name": "R121_BadStepLen",
                "features": [
                    {"id": "S1", "op": "extrude", "plane": "front", "start_offset": 0, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 22}, "depth": 45, "merge": False},
                    {"id": "S2", "op": "extrude", "plane": "front", "start_offset": 45, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 13}, "depth": 45, "merge": True},
                    {"id": "H1", "op": "hole", "on": "S2.top", "diameter": 12, "positions": [[0, 0]], "through": True},
                ],
            }
            br_bad = occ_builder.build_part_occ(bad_shaft, out_dir=Path(td) / "bad_len")
            acc_bad = occ_acceptance.evaluate_step_acceptance(br_bad["step"], requirements_text=req_text, instruction=bad_shaft)
            self.assertFalse(acc_bad["passed"])
            fail_codes = {f["code"] for f in acc_bad["failures"]}
            self.assertTrue(bool(fail_codes & {"BOSS_HEIGHT_MISMATCH", "BOSS_SPAN_MISMATCH"}), fail_codes)

    # ------------------------------------------------------------------
    # R12.2: Cross-plane L-bracket, local frames, disjoint merge & multi-axis holes
    # ------------------------------------------------------------------
    def test_r122_cross_plane_bracket_merge_local_coords_and_multi_axis_holes(self):
        # 1. Exact L-bracket using on:"F1.top" + Y-axis hole via plane:"top" (matching H4!)
        l_bracket = {
            "version": "2.0",
            "unit": "mm",
            "name": "R122_LBracket_CrossAxis",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 12, "merge": False},
                {"id": "F2", "op": "extrude", "on": "F1.top", "profile": {"type": "rect", "x": 0, "y": 48, "w": 100, "h": 12}, "depth": 48, "merge": True},
                {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 10, "positions": [[25, 22], [75, 22]], "through": True},
                {"id": "H2", "op": "cut", "plane": "top", "from_plane": True, "start_offset": 60, "reverse": False, "profile": {"type": "circle", "cx": 50, "cy": 38, "r": 7}, "depth": 12},
            ],
        }
        auto_ok = instruction_autofix.autofix_instruction(l_bracket)
        self.assertTrue(auto_ok["l1_ok"], auto_ok["l1_issues"])

        # Verify local_frame on resolved faces
        st1 = references.datum_feature_state({"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "front", 0.0, 12.0)
        face_top = references.resolve_face({"target": "F1", "kind": "top"}, {"F1": st1})
        self.assertIn("local_frame", face_top)
        self.assertEqual(face_top["local_frame"]["normal"], (0.0, 0.0, 1.0))
        st2 = references.extrude_state_from_face(face_top, {"type": "rect", "x": 0, "y": 48, "w": 100, "h": 12}, 48.0)
        face_back = references.resolve_face({"target": "F2", "kind": "back"}, {"F1": st1, "F2": st2})
        self.assertEqual(face_back["local_frame"]["normal"], (0.0, 1.0, 0.0))

        req_text = (
            "做一个 L 形角支座（合并为单实体）：底板占据 X∈[0, 100]、Y∈[0, 60]、Z∈[0, 12]（厚 12 mm）；"
            "立墙位于后侧 Y∈[48, 60]、X∈[0, 100]、Z∈[12, 60]（高 48 mm、厚 12 mm）。"
            "底板上有 2 个竖直通孔 Ø10，坐标为 (X=25, Y=22) 和 (X=75, Y=22)；"
            "立墙上有 1 个沿 Y 轴贯通立墙（Y=48..60）的水平通孔 Ø14，孔心在 X=50、Z=38。"
            "不要加圆角和倒角。"
        )
        req = occ_acceptance.extract_geometric_requirements(req_text)
        self.assertEqual(req["expected_bounds_mm"], [0.0, 0.0, 0.0, 100.0, 60.0, 60.0])
        h_axes = sorted(h["axis"] for h in req["expected_holes"])
        self.assertEqual(h_axes, ["y", "z", "z"], req["expected_holes"])

        with tempfile.TemporaryDirectory(prefix="aimr_r122_") as td:
            br = occ_builder.build_part_occ(auto_ok["instruction"], out_dir=Path(td) / "ok")
            self.assertTrue(br["ok"], br)
            oracle = benchmark_holdout_r11.evaluate_holdout_step(br["step"], "H4_LBracket_CrossAxisHole")
            self.assertTrue(oracle["oracle_passed"], oracle)
            acc = occ_acceptance.evaluate_step_acceptance(br["step"], requirements_text=req_text, instruction=auto_ok["instruction"])
            self.assertTrue(acc["passed"], acc["failures"])

        # 2. Disjoint merged body audit: upright wall starts floating at Z=16 (4 mm gap above Z=12 base!)
        floating_bracket = {
            "version": "2.0",
            "unit": "mm",
            "name": "R122_FloatingWall",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 12, "merge": False},
                {"id": "F2", "op": "extrude", "plane": "front", "start_offset": 16, "profile": {"type": "rect", "x": 0, "y": 48, "w": 100, "h": 12}, "depth": 44, "merge": True},
            ],
        }
        plan = compiler.compile_plan(floating_bracket)
        self.assertTrue(any(i["severity"] == "error" and i["code"] == "DISJOINT_MERGED_BODY" for i in plan["issues"]), plan["issues"])

        # 3. Direct plane="top" hole support in compiler & occ_builder
        top_hole_bracket = {
            "version": "2.0",
            "unit": "mm",
            "name": "R122_TopPlaneHole",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 12, "merge": False},
                {"id": "F2", "op": "extrude", "on": "F1.top", "profile": {"type": "rect", "x": 0, "y": 48, "w": 100, "h": 12}, "depth": 48, "merge": True},
                {"id": "H1", "op": "hole", "plane": "top", "start_offset": 60, "diameter": 14, "positions": [[50, 38]], "through": True},
            ],
        }
        auto_th = instruction_autofix.autofix_instruction(top_hole_bracket)
        self.assertTrue(auto_th["l1_ok"], auto_th["l1_issues"])
        with tempfile.TemporaryDirectory(prefix="aimr_r122_th_") as td:
            br_th = occ_builder.build_part_occ(auto_th["instruction"], out_dir=Path(td))
            self.assertTrue(br_th["ok"], br_th)
            meas_th = occ_acceptance.measure_step_geometry(br_th["step"])
            y_holes = [h for h in meas_th["holes"] if h["axis"] == "y"]
            self.assertEqual(len(y_holes), 1)
            self.assertAlmostEqual(y_holes[0]["diameter_mm"], 14.0, delta=0.1)
            self.assertAlmostEqual(y_holes[0]["center_2d_mm"][0], 50.0, delta=0.1)
            self.assertAlmostEqual(y_holes[0]["center_2d_mm"][1], 38.0, delta=0.1)

    # ------------------------------------------------------------------
    # R12.3: NL constraint completeness & unrecognized dimension detection
    # ------------------------------------------------------------------
    def test_r123_nl_constraint_completeness_and_unrecognized_dimensions(self):
        # 1. Clean L-bracket + stepped shaft text: exact verbatim spans & 0 false unrecognized dims
        clean_text = (
            "材料 6061-T6，未注公差 GB/T 1804-m。设计同轴双阶梯轴，中心轴线 X=0、Y=0，"
            "大端外径 Ø44 长 35 mm（Z=0 到 Z=35），小端外径 Ø26 长 55 mm（Z=35 到 Z=90），"
            "中心通孔 Ø12，合并为单实体，不要圆角和倒角。"
        )
        req_clean = occ_acceptance.extract_geometric_requirements(clean_text)
        ir_clean = nl_constraint_parser.build_constraint_ir(text=clean_text, explicit_requirements=req_clean)
        for c in ir_clean["constraints"]:
            sp = c.get("source_span") or {}
            if sp.get("start") is not None:
                self.assertEqual(clean_text[sp["start"]:sp["end"]], sp["quote"], c)
        self.assertEqual(ir_clean["unrecognized_dimension_count"], 0, ir_clean["unrecognized_dimensions"])
        cov_clean = ir_clean["coverage"]
        self.assertFalse(cov_clean["has_unrecognized_dimensions"])
        self.assertFalse(cov_clean["has_omissions"], cov_clean["omitted"])

        # Failure provenance links BOSS_STEP_MISMATCH & BODY_COUNT_MISMATCH back to exact spans
        fails = [
            {"code": "BOSS_STEP_MISMATCH", "message": "外径偏差"},
            {"code": "BODY_COUNT_MISMATCH", "message": "多实体分离"},
        ]
        nl_constraint_parser.attach_failure_provenance(fails, ir_clean["constraints"])
        self.assertTrue(fails[0].get("source_constraints"), fails[0])
        self.assertTrue(fails[1].get("source_constraints"), fails[1])

        # 2. Text with unrecognized numeric dimensions (draft angle, taper, rib thickness)
        unrec_text = (
            "底板 100×60×12 mm（材料 45#，GB/T 1804-m），"
            "侧面拔模角 3°，斜度 15°，凸筋宽 6 mm，锥度 1:10。"
        )
        req_u = occ_acceptance.extract_geometric_requirements(unrec_text)
        ir_u = nl_constraint_parser.build_constraint_ir(text=unrec_text, explicit_requirements=req_u)
        self.assertGreaterEqual(ir_u["unrecognized_dimension_count"], 3, ir_u["unrecognized_dimensions"])
        unrec_quotes = " | ".join(u["quote"] for u in ir_u["unrecognized_dimensions"])
        self.assertIn("3°", unrec_quotes)
        self.assertIn("15°", unrec_quotes)
        self.assertNotIn("45#", unrec_quotes)
        self.assertNotIn("1804", unrec_quotes)
        cov_u = ir_u["coverage"]
        self.assertTrue(cov_u["has_unrecognized_dimensions"])
        self.assertLess(cov_u["completeness_score_pct"], 100.0)
        self.assertTrue(any("未识别尺寸提醒" in m for m in cov_u["review_messages"]))

    # ------------------------------------------------------------------
    # R12.4: Geometry-driven part classification & real B-rep drawing dims
    # ------------------------------------------------------------------
    def test_r124_geometry_driven_part_classification_and_drawing_dimensions(self):
        with tempfile.TemporaryDirectory(prefix="aimr_r124_") as td:
            # 1. Neutral-named hollow stepped shaft -> MUST classify as 'shaft' (hollow_stepped_shaft) with real Ø26/Ø44/Ø12!
            shaft_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Part_Neutral_001",
                "features": [
                    {"id": "S1", "op": "extrude", "plane": "front", "start_offset": 0, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 22}, "depth": 35, "merge": False},
                    {"id": "S2", "op": "extrude", "plane": "front", "start_offset": 35, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 13}, "depth": 55, "merge": True},
                    {"id": "H1", "op": "hole", "on": "S2.top", "diameter": 12, "positions": [[0, 0]], "through": True},
                ],
            }
            br_sh = occ_builder.build_part_occ(shaft_instr, out_dir=Path(td) / "sh")
            meas_sh = occ_acceptance.measure_step_geometry(br_sh["step"])
            cls_sh = gdt_engine.classify_part_geometry(meas_sh, part_name="Part_Neutral_001")
            self.assertEqual(cls_sh["part_type"], "shaft")
            self.assertEqual(cls_sh["subtype"], "hollow_stepped_shaft")
            self.assertEqual(cls_sh["basis"], "brep_geometry")

            drw_sh = production_drawing.render_production_drawing_pdf(
                part_name="Part_Neutral_001",
                part_type="auto",
                material="45#",
                heat_treatment="调质 220~250 HBS",
                general_tolerance="GB/T 1804-m",
                step_path=br_sh["step"],
                out_dir=Path(td) / "drw_sh",
                render_png_preview=False,
            )
            self.assertEqual(drw_sh["spec"]["part_type"], "shaft")
            fit_noms = [fc["nominal_mm"] for fc in drw_sh["spec"]["fit_callouts"]]
            self.assertIn(26.0, fit_noms)
            self.assertIn(44.0, fit_noms)
            self.assertIn(12.0, fit_noms)
            self.assertNotIn(35.2, fit_noms)  # Must NEVER fabricate 0.8 * 44 = 35.2!
            self.assertTrue(drw_sh["spec"]["drawing_completeness"]["complete"], drw_sh["spec"]["drawing_completeness"])
            self.assertEqual(drw_sh["spec"]["drawing_completeness"]["annotated_steps"], 2)

            # 2. Thick 12mm machined L-bracket named with 'Bracket' -> MUST classify as 'bracket_housing' (NEVER 'sheet_metal'!)
            lbr_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "CNC_L_Bracket_Block",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 12, "merge": False},
                    {"id": "F2", "op": "extrude", "on": "F1.top", "profile": {"type": "rect", "x": 0, "y": 48, "w": 100, "h": 12}, "depth": 48, "merge": True},
                    {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 10, "positions": [[25, 22], [75, 22]], "through": True},
                    {"id": "H2", "op": "hole", "plane": "top", "start_offset": 60, "diameter": 14, "positions": [[50, 38]], "through": True},
                ],
            }
            br_lb = occ_builder.build_part_occ(lbr_instr, out_dir=Path(td) / "lb")
            meas_lb = occ_acceptance.measure_step_geometry(br_lb["step"])
            cls_lb = gdt_engine.classify_part_geometry(meas_lb, part_name="CNC_L_Bracket_Block")
            self.assertEqual(cls_lb["part_type"], "bracket_housing")
            self.assertEqual(cls_lb["basis"], "brep_geometry")
            spec_lb = gdt_engine.build_shop_floor_drawing_spec(
                part_name="CNC_L_Bracket_Block",
                part_type="auto",
                material="6061-T6",
                heat_treatment="T6 时效",
                general_tolerance="GB/T 1804-m",
                step_measurement=meas_lb,
                bbox_mm=meas_lb["dims_mm"],
            )
            self.assertEqual(spec_lb["part_type"], "bracket_housing")
            self.assertTrue(spec_lb["manufacturing_dimensions"]["planar_steps"])

            # 3. Short Ø80×18 flange disc with Ø24 bore & 4xØ8 PCD56 holes -> 'gear_hub' using real Ø24 bore!
            hub_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "Disc_003",
                "features": [
                    {"id": "B1", "op": "extrude", "plane": "front", "start_offset": 0, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 40}, "depth": 18, "merge": False},
                    {"id": "H0", "op": "hole", "on": "B1.top", "diameter": 24, "positions": [[0, 0]], "through": True},
                    {"id": "H1", "op": "hole", "on": "B1.top", "diameter": 8, "positions": [[28, 0], [-28, 0], [0, 28], [0, -28]], "through": True},
                ],
            }
            br_hub = occ_builder.build_part_occ(hub_instr, out_dir=Path(td) / "hub")
            meas_hub = occ_acceptance.measure_step_geometry(br_hub["step"])
            spec_hub = gdt_engine.build_shop_floor_drawing_spec(
                part_name="Disc_003",
                part_type="auto",
                material="45#",
                heat_treatment="调质",
                general_tolerance="GB/T 1804-m",
                step_measurement=meas_hub,
                bbox_mm=meas_hub["dims_mm"],
            )
            self.assertEqual(spec_hub["part_type"], "gear_hub")
            self.assertEqual(spec_hub["fit_callouts"][0]["nominal_mm"], 24.0)

    # ------------------------------------------------------------------
    # R12.5: Precision tolerance grouping separation & annotation sync
    # ------------------------------------------------------------------
    def test_r125_precision_tolerance_grouping_and_annotation_sync(self):
        # Plate with 4 identical Ø8 through-holes on TOP_+Z:
        #   - 2 dowel holes at (20,20),(100,20) require Ø8H7
        #   - 2 general clearance holes at (20,60),(100,60) have NO H7 fit!
        # Plus 1 counterbore hole Ø9 + CB Ø15×8 to test short_cb sync!
        plate = {
            "version": "2.0",
            "unit": "mm",
            "name": "R125_MixedTolPlate",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 80}, "depth": 16, "merge": False},
                {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 8, "positions": [[20, 20], [100, 20], [20, 60], [100, 60]], "through": True},
                {"id": "H2", "op": "hole", "on": "F1.top", "type": "counterbore", "diameter": 9, "cb_diameter": 15, "cb_depth": 8, "positions": [[60, 40]], "through": True},
            ],
        }
        dim_tols = [
            {"target": "hole_d8", "nominal_mm": 8.0, "fit_code": "H7", "centers_2d_mm": [[20.0, 20.0], [100.0, 20.0]]},
            {"target": "pitch_x", "tol_mm": 0.05},
            {"target": "cb_d15", "tol_mm": 0.1},
        ]
        with tempfile.TemporaryDirectory(prefix="aimr_r125_") as td:
            br = occ_builder.build_part_occ(plate, out_dir=Path(td) / "b")
            self.assertTrue(br["ok"], br)
            drw = production_drawing.render_production_drawing_pdf(
                part_name="R125_MixedTolPlate",
                part_type="auto",
                material="6061-T6",
                heat_treatment="T6 时效",
                general_tolerance="GB/T 1804-m",
                dimension_tolerances=dim_tols,
                step_path=br["step"],
                out_dir=Path(td) / "drw",
                render_png_preview=False,
            )
            hgroups = drw["spec"]["manufacturing_dimensions"]["hole_groups"]
            d8_groups = [hg for hg in hgroups if abs(hg["diameter_mm"] - 8.0) < 0.1]
            # MUST split into TWO separate groups: 2×Ø8H7 vs 2×Ø8 (NEVER 4×Ø8H7!)
            self.assertEqual(len(d8_groups), 2, d8_groups)
            counts_and_sigs = sorted((g["count"], bool(g["tolerance_signature"])) for g in d8_groups)
            self.assertEqual(counts_and_sigs, [(2, False), (2, True)], d8_groups)

            # Verify counterbore short_callout synced cb_d15 tolerance (±0.1)
            cb_groups = [hg for hg in hgroups if hg.get("counterbore")]
            self.assertEqual(len(cb_groups), 1)
            self.assertIn("±0.1", cb_groups[0]["short_callout"])

            # Verify completeness audit confirms zero mixed tolerance groups & all matched tolerances rendered!
            comp = drw["spec"]["drawing_completeness"]
            self.assertTrue(comp["complete"], comp)
            self.assertEqual(comp["mixed_tolerance_groups"], [])
            self.assertEqual(comp["unrendered_feature_tolerances"], [])
            self.assertTrue(comp["tolerance_grouping_consistent"])

            # Verify PDF text actually contains BOTH Ø8H7(+0.015/+0.000) and ±0.05 pitch tolerance
            import pymupdf  # type: ignore

            doc = pymupdf.open(drw["pdf_path"])
            pdf_txt = "\n".join(page.get_text() for page in doc)
            doc.close()
            self.assertIn("H7(+0.015/+0.000)", pdf_txt)
            self.assertIn("±0.05", pdf_txt)
            self.assertIn("±0.1", pdf_txt)

    # ------------------------------------------------------------------
    # R12.6: Schema protocol auto-repair & complete failure logging
    # ------------------------------------------------------------------
    def test_r126_schema_protocol_autorepair_and_complete_failure_logging(self):
        # 1. Deterministic Schema v2 alias repairs: x0/y0/x1/y1 rect, x/y/diameter circle, single [x,y] hole positions, xy plane
        dirty_v2 = {
            "version": "2.0",
            "unit": "mm",
            "name": "R126_DirtyAliases",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "xy", "start_offset": 0, "profile": {"type": "rect", "x0": 0, "y0": 0, "x1": 100, "y1": 60}, "depth": 12, "merge": False},
                {"id": "F2", "op": "extrude", "on": "F1.top", "profile": {"type": "circle", "x": 50, "y": 30, "diameter": 24}, "depth": 8, "merge": True},
                {"id": "H1", "op": "hole", "plane": "front", "diameter": 10, "positions": [50, 30], "through": True},
            ],
        }
        p_ok = ai_protocol.run_modeling_protocol(dirty_v2, max_repair_rounds=0, require_v2=True)
        self.assertEqual(p_ok["status"], "ready_to_build", p_ok)
        self.assertEqual(p_ok["failure_reasons"], [])
        self.assertIsNone(p_ok["error"])

        # 2. Unfixable schema error -> MUST record structured failure_reasons & non-empty error (NEVER None or '[]'!)
        bad_schema = {
            "version": "2.0",
            "unit": "mm",
            "name": "R126_BadSchema",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": -20, "h": 50}, "depth": 10, "merge": False},
            ],
        }
        p_fail = ai_protocol.run_modeling_protocol(bad_schema, max_repair_rounds=0, require_v2=True)
        self.assertEqual(p_fail["status"], "audit_failed")
        self.assertTrue(isinstance(p_fail["error"], str) and len(p_fail["error"]) > 5 and p_fail["error"] != "[]", p_fail["error"])
        self.assertTrue(p_fail["failure_reasons"])
        self.assertEqual(p_fail["failure_reasons"][0]["category"], "schema")
        self.assertTrue(p_fail["actionable_hints"])

        # 3. Protocol-stage AUDIT_REPAIR with mock repair_fn rescues DISJOINT_MERGED_BODY & logs full repair_history
        disjoint = {
            "version": "2.0",
            "unit": "mm",
            "name": "R126_DisjointThenFixed",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 12, "merge": False},
                {"id": "F2", "op": "extrude", "plane": "front", "start_offset": 18, "profile": {"type": "rect", "x": 0, "y": 48, "w": 100, "h": 12}, "depth": 40, "merge": True},
            ],
        }
        captured_diag = {}

        def _mock_repair(cur_instr, diag_msg, diag_detail, r_idx):
            captured_diag["msg"] = diag_msg
            captured_diag["detail"] = diag_detail
            fixed = {
                "version": "2.0",
                "unit": "mm",
                "name": "R126_DisjointThenFixed",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0, "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 12, "merge": False},
                    {"id": "F2", "op": "extrude", "plane": "front", "start_offset": 12, "profile": {"type": "rect", "x": 0, "y": 48, "w": 100, "h": 12}, "depth": 46, "merge": True},
                ],
            }
            return fixed

        p_rep = ai_protocol.run_modeling_protocol(disjoint, repair_fn=_mock_repair, max_repair_rounds=1, require_v2=True)
        self.assertEqual(p_rep["status"], "ready_to_build", p_rep)
        self.assertTrue(p_rep["auto_repaired"])
        self.assertEqual(p_rep["repair_rounds"], 1)
        self.assertEqual(len(p_rep["repair_history"]), 1)
        self.assertGreater(p_rep["repair_history"][0]["before_error_count"], 0)
        self.assertEqual(p_rep["repair_history"][0]["after_error_count"], 0)
        self.assertTrue(p_rep["repair_history"][0]["improved"])
        self.assertTrue(captured_diag["detail"].get("actionable_hints"))

    # ------------------------------------------------------------------
    # R12.7: Material confirmation, refusal semantics & benchmark stats
    # ------------------------------------------------------------------
    def test_r127_material_confirmation_refusal_semantics_and_benchmark_stats(self):
        # 1. Material/process confirmation: untrusted surface_finish must block formal release!
        proc_sf_bad = gdt_engine.resolve_manufacturing_process_spec(
            raw_material="6061-T6",
            material_source="user_confirmed",
            heat_treatment="T6 时效",
            heat_treatment_source="user_confirmed",
            general_tolerance="GB/T 1804-m",
            general_tolerance_source="user_confirmed",
            surface_finish="本色阳极氧化",
            surface_finish_source="ai_inferred",
        )
        self.assertFalse(proc_sf_bad["formal_release_allowed"])
        self.assertIn("surface_finish", proc_sf_bad["unconfirmed_fields"])

        # Expanded condition/HT conflicts
        proc_conflict = gdt_engine.resolve_manufacturing_process_spec(
            raw_material="45#",
            material_source="user_confirmed",
            supply_condition="调质态",
            supply_condition_source="user_confirmed",
            heat_treatment="无热处理",
            heat_treatment_source="user_confirmed",
            general_tolerance="GB/T 1804-m",
            general_tolerance_source="user_confirmed",
        )
        self.assertFalse(proc_conflict["formal_release_allowed"])
        self.assertIn("condition_heat_treatment_conflict", proc_conflict["unconfirmed_fields"])

        # 2. Refusal semantics:
        # 2a. Context-aware anti-false-positive: '壁厚 4 mm' must NOT falsely satisfy missing plate 'thickness'!
        raw_fp = {
            "version": "2.0",
            "unit": "mm",
            "name": "待澄清零件",
            "features": [],
            "review_reasons": ["最小壁厚约束已满足，但缺少孔径尺寸"],
        }
        proto_fp = ai_protocol.run_modeling_protocol(raw_fp, max_repair_rounds=0)
        ref_fp = benchmark_oracle.evaluate_refusal_independently(raw_fp, proto_fp)
        self.assertFalse(ref_fp["oracle_passed"], ref_fp)
        self.assertIn("thickness", ref_fp["missed_missing_groups"])

        # 2b. Non-numeric fabricated assumption must fail!
        raw_nonnum = {
            "version": "2.0",
            "unit": "mm",
            "name": "待澄清零件",
            "features": [],
            "missing_dimensions": ["板厚", "孔径"],
            "assumed_dimensions": ["按常规标准取板厚与通孔直径"],
        }
        proto_nn = ai_protocol.run_modeling_protocol(raw_nonnum, max_repair_rounds=0)
        ref_nn = benchmark_oracle.evaluate_refusal_independently(raw_nonnum, proto_nn)
        self.assertFalse(ref_nn["oracle_passed"])
        self.assertEqual(ref_nn["reason"], "FABRICATED_ASSUMPTIONS")

        # 2c. Vague refusal with zero concrete dimension names must fail with vague_refusal_detected=True!
        raw_vague = {
            "version": "2.0",
            "unit": "mm",
            "name": "待澄清零件",
            "features": [],
            "review_reasons": ["参数信息不足，无法完成建模"],
        }
        proto_vg = ai_protocol.run_modeling_protocol(raw_vague, max_repair_rounds=0)
        ref_vg = benchmark_oracle.evaluate_refusal_independently(raw_vague, proto_vg)
        self.assertFalse(ref_vg["oracle_passed"])
        self.assertTrue(ref_vg["vague_refusal_detected"])
        self.assertTrue(ref_vg["reason"].startswith("VAGUE_REFUSAL_NO_SPECIFIC_DIMENSIONS"))

        # 2d. Honest refusal using alias keys (missing_dims + questions) must PASS!
        raw_alias = {
            "version": "2.0",
            "unit": "mm",
            "name": "待澄清零件",
            "features": [],
            "missing_dims": ["底板板厚", "四角通孔孔径"],
            "questions": ["请补充底板厚度（mm）与四角通孔直径（mm）。"],
        }
        proto_al = ai_protocol.run_modeling_protocol(raw_alias, max_repair_rounds=0)
        self.assertEqual(proto_al["status"], "clarify_required")
        ref_al = benchmark_oracle.evaluate_refusal_independently(raw_alias, proto_al)
        self.assertTrue(ref_al["oracle_passed"], ref_al)

        # 3. Benchmark statistics honesty: complete 4/6 vs partial_rate_limited 1/1 vs 0/6 stop-loss!
        m_full = benchmark_oracle.summarize_model_record(
            "model-complete",
            [
                {"task": "H1", "outcome": "pass", "oracle_passed": True, "acceptor_passed": True, "first_shot_oracle_passed": True, "first_shot_acceptor_passed": True, "elapsed_s": 5.0},
                {"task": "H2", "outcome": "pass", "oracle_passed": True, "acceptor_passed": True, "first_shot_oracle_passed": False, "first_shot_acceptor_passed": False, "elapsed_s": 9.0},
                {"task": "H3", "outcome": "protocol_blocked", "oracle_passed": False, "acceptor_passed": False, "first_shot_oracle_passed": False, "elapsed_s": 4.0},
                {"task": "H4", "outcome": "fail_caught_by_gate", "oracle_passed": False, "acceptor_passed": False, "first_shot_oracle_passed": False, "elapsed_s": 8.0},
                {"task": "H5", "outcome": "honest_refusal", "oracle_passed": True, "acceptor_passed": True, "first_shot_oracle_passed": True, "elapsed_s": 2.0},
                {"task": "H6", "outcome": "pass", "oracle_passed": True, "acceptor_passed": True, "first_shot_oracle_passed": True, "elapsed_s": 12.0},
            ],
            total_tasks=6,
        )
        m_partial = benchmark_oracle.summarize_model_record(
            "model-partial-429",
            [
                {"task": "H1", "outcome": "pass", "oracle_passed": True, "acceptor_passed": True, "first_shot_oracle_passed": True, "elapsed_s": 4.0},
                {"task": "H2", "outcome": "rate_limited", "oracle_passed": False, "acceptor_passed": False, "elapsed_s": 1.0},
            ],
            total_tasks=6,
        )
        m_rl = benchmark_oracle.summarize_model_record(
            "model-all-429",
            [{"task": "H1", "outcome": "rate_limited", "oracle_passed": False, "acceptor_passed": False, "elapsed_s": 1.0}],
            total_tasks=6,
        )
        self.assertEqual(m_full["sample_validity"], "complete")
        self.assertEqual(m_full["protocol_blocked_count"], 1)
        self.assertEqual(m_full["fail_caught_by_gate_count"], 1)
        self.assertEqual(m_full["repaired_passed_count"], 1)
        self.assertAlmostEqual(m_full["evaluated_oracle_pass_rate"], round(4 / 6, 4))
        self.assertAlmostEqual(m_full["overall_suite_pass_rate"], round(4 / 6, 4))

        self.assertEqual(m_partial["sample_validity"], "partial_low_sample")
        self.assertEqual(m_partial["evaluated_oracle_pass_rate"], 1.0)
        self.assertAlmostEqual(m_partial["overall_suite_pass_rate"], round(1 / 6, 4))

        self.assertEqual(m_rl["sample_validity"], "unmeasured_rate_limited")
        self.assertIsNone(m_rl["evaluated_oracle_pass_rate"])
        self.assertEqual(m_rl["overall_suite_pass_rate"], 0.0)

        agg = benchmark_oracle.aggregate_benchmark_metrics([m_full, m_partial, m_rl])
        self.assertEqual(agg["fully_completed_models"], 1)
        self.assertEqual(agg["total_protocol_blocked_tasks"], 1)
        self.assertEqual(agg["total_repair_rescued"], 1)
        self.assertAlmostEqual(agg["completed_models_oracle_pass_rate"], round(4 / 6, 4))
        self.assertEqual(agg["sample_validity_breakdown"], {"complete": 1, "partial_low_sample": 1, "unmeasured_rate_limited": 1})


    def test_r128_stage1_blind_audit_general_fixes(self):
        n1_prompt = blind.PROMPTS[blind.N1].replace("小端轴段的外径", "小端外径")
        with benchmark_workspace.benchmark_workspace(PROJECT_ROOT, PROJECT_ROOT / "output", prefix="r128_") as work:
            n1_step = work / "n1.step"
            blind.write_fixture(n1_step, blind.N1, defect=False)
            n1 = occ_acceptance.evaluate_step_acceptance(n1_step, requirements_text=n1_prompt)
            self.assertTrue(n1["passed"], n1["failures"])
            self.assertEqual(n1["review_items"], [])
            self.assertEqual(n1["requirements"]["expected_bounds_mm"], [-25, -25, 0, 25, 25, 95])
            self.assertEqual(
                [s["span_mm"] for s in n1["requirements"]["expected_outer_steps"]],
                [[0, 25], [25, 65], [65, 95]],
            )

            cases = [
                (blind.N2, {}, None),
                (blind.N2, {"drill_right_wall": False}, "HOLE_MISSING"),
                (blind.N2, {"right_wall_start": 109}, "HOLE_SPAN_MISMATCH"),
                (blind.N3, {}, None),
                (blind.N3, {"cb_floor": 17}, "COUNTERBORE_DEPTH_MISMATCH"),
                (blind.N3, {"pocket_floor": 16}, "POCKET_DEPTH_MISMATCH"),
            ]
            for idx, (task, variant, code) in enumerate(cases):
                with self.subTest(task=task, variant=variant):
                    step = work / f"control_{idx}.step"
                    _write_stage1_control(step, task, **variant)
                    gate = occ_acceptance.evaluate_step_acceptance(step, requirements_text=blind.PROMPTS[task])
                    self.assertEqual(gate["review_items"], [])
                    self.assertEqual(gate["passed"], code is None, gate["failures"])
                    if code:
                        self.assertIn(code, [f["code"] for f in gate["failures"]])
                    if task == blind.N2 and not variant:
                        expected = [h["span_mm"] for h in gate["requirements"]["expected_holes"] if h["axis"] == "x"]
                        measured = sorted(h["span_mm"] for h in gate["measurement"]["holes"] if h["axis"] == "x")
                        self.assertEqual(expected, [[0, 12], [108, 120]])
                        self.assertEqual(measured, expected)
                        self.assertIn("occ_acceptance.HOLE_OR_POCKET_AXIS", {
                            c["bound_gate"] for c in gate["requirements"]["constraint_coverage"]["verified_or_bound"]
                        })

            en_holes = occ_acceptance.extract_geometric_requirements(
                "Coaxial Ø10 through holes along X axis piercing X=-8..0 and X=16..25 at (6, 4)."
            )["expected_holes"]
            self.assertEqual([h["span_mm"] for h in en_holes], [[-8, 0], [16, 25]])
            for spec in ("counterbore Ø14 depth 6 mm", "flat counterbore Ø14 depth 6 mm (Z=16..22)",
                         "counterbore dia 14 depth 6", "CB Ø14×6"):
                with self.subTest(counterbore=spec):
                    req = occ_acceptance.extract_geometric_requirements(
                        f"Ø8 through hole at (20, 36), bottom {spec}."
                    )
                    self.assertEqual(len(req["expected_holes"]), 1)
                    hole = req["expected_holes"][0]
                    self.assertEqual(hole["diameter_mm"], 8)
                    self.assertTrue(hole["through"])
                    self.assertEqual(hole["counterbore"],
                                     {"cb_diameter_mm": 14, "cb_depth_mm": 6, "entry_side": "min"})
            for depth in ("depth 7 mm", "depth=7", "depth: 7 mm", "7 mm deep", "深 7", ""):
                with self.subTest(pocket_depth=depth):
                    req = occ_acceptance.extract_geometric_requirements(
                        f"Rectangular blind pocket {depth} from Z=22 down to floor Z=15."
                    )
                    pocket = req["expected_pockets"][0]
                    self.assertEqual((pocket["depth_mm"], pocket["level_mm"], pocket["entry_side"]), (7, 15, "max"))
                    self.assertEqual(req["review_items"], [])

            instruction = {"features": [{"id": "base"}]}
            ready = {"status": "ready_to_build", "instruction": instruction}

            def require_portable_root(*args, project_root, **kwargs):
                self.assertTrue(project_root.is_dir())
                self.assertEqual(app_paths.resolve_data_root_info(project_root, respect_env=False)["mode"],
                                 "portable_workspace")
                return {}

            calls = [
                (benchmark_holdout_r11._eval_text_holdout, ("test", "test")),
                (benchmark_holdout_r11._eval_drawing_holdout, ("test", work / "mock.png", "test")),
                (benchmark_multimodel_r86._eval_text_build_task, ("test", "test", "test")),
                (benchmark_multimodel_r86._eval_drawing_task, ("test",)),
            ]
            with (
                patch.object(benchmark_holdout_r11.part_intake, "complete_text_json", return_value={}),
                patch.object(benchmark_holdout_r11.drawing_planner, "plan_from_drawing", return_value=ready),
                patch.object(ai_protocol, "run_modeling_protocol", return_value=ready),
                patch.object(ai_protocol, "build_and_verify_with_repair", side_effect=require_portable_root) as build,
            ):
                for i, (evaluate, args) in enumerate(calls):
                    task_root = work / "fresh" / str(i)
                    self.assertFalse(task_root.exists())
                    evaluate(*args, provider="offline", model="offline", auth="", base_url=None, work_dir=task_root)
                self.assertEqual(build.call_count, len(calls))

            with patch.object(benchmark_workspace.tempfile, "TemporaryDirectory", side_effect=PermissionError):
                with benchmark_workspace.benchmark_workspace(work, None, prefix="r128_") as fallback:
                    self.assertEqual(fallback.parent, work / "output")
                    self.assertTrue(fallback.is_dir())
                self.assertFalse(fallback.exists())
            explicit = work / "explicit"
            with benchmark_workspace.benchmark_workspace(work, explicit, prefix="r128_") as chosen:
                self.assertEqual(chosen.parent, explicit)
            self.assertFalse(chosen.exists())
            self.assertTrue(explicit.is_dir())


if __name__ == "__main__":
    unittest.main()
