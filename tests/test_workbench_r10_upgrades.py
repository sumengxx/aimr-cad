# -*- coding: utf-8 -*-
"""R10.1-R10.6 End-to-End Engineering Quality, Direction Acceptance & Independent Oracle Tests (zero COM / zero network)."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core import (  # noqa: E402
    ai_protocol,
    benchmark_oracle,
    factory_release_pack,
    manufacturing_primitives as mfg_prim,
    nl_constraint_parser,
    occ_acceptance,
    occ_builder,
    project_store,
    workbench_language_design as lang,
)
from drawing import gdt_engine, production_drawing  # noqa: E402


class TestR10Upgrades(unittest.TestCase):
    # ------------------------------------------------------------------
    # R10.1: Real material provenance, unknown grades & process confirmation
    # ------------------------------------------------------------------
    def test_r101_material_provenance_unknown_grades_and_process_confirmation(self):
        # 1. Unknown grades MUST NEVER silently downgrade to Q235 / 304 / 6061!
        for raw_grade in ("TC4", "TC4 钛合金", "316L 不锈钢", "Inconel 718", "20CrMnTi", "PEEK", "H62 黄铜"):
            res = mfg_prim.resolve_sw_material(raw_grade)
            self.assertFalse(res["known_in_catalog"], f"{raw_grade} must not silently match catalog: {res}")
            self.assertEqual(res["grade_status"], "unknown_grade")
            self.assertIsNone(res["canonical_key"])
            self.assertIsNone(res["density_kg_m3"])
            self.assertEqual(res["gb_grade"], raw_grade)
            self.assertNotIn("Q235", res["gb_grade"])

        # Empty/placeholder material MUST be unconfirmed (NOT Q235!)
        empty_res = mfg_prim.resolve_sw_material("")
        self.assertEqual(empty_res["grade_status"], "unconfirmed")
        self.assertIsNone(empty_res["density_kg_m3"])

        # 2. occ_builder with NO material MUST NOT write fake Q235 or fake steel mass!
        bare_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "R101_NoMaterialPlate",
            "features": [
                {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 10},
                {"id": "H", "op": "hole", "on": "B.top", "positions": [[15, 15], [85, 15], [15, 45], [85, 45]], "diameter": 8, "through": True},
            ],
        }
        with tempfile.TemporaryDirectory(prefix="aimr_r101_") as td:
            root = Path(td)
            built = occ_builder.build_part_occ(bare_instr, project_root=root)
            self.assertEqual(built["manufacturing"]["material"]["grade_status"], "unconfirmed")
            self.assertEqual(built["manufacturing"]["material"]["source"], "unconfirmed")
            self.assertIsNone(built["manufacturing"]["mass_properties"]["mass_kg"])
            self.assertIsNone(built["manufacturing"]["mass_properties"]["density_kg_m3"])

            # Scanning that build folder MUST NOT promote Q235 and MUST stay REVIEW_REQUIRED
            scan_dir = Path(built["step"]).parent
            rel_scan = factory_release_pack.build_factory_release_package(
                project_name="R101_ScanBare",
                scan_dir=scan_dir,
                auto_generate_drawings=True,
                project_root=root,
            )
            self.assertEqual(rel_scan["readiness_status"], "REVIEW_REQUIRED")
            bom_row0 = rel_scan["bom"]["items"][0]
            self.assertEqual(bom_row0["material_grade_status"], "unconfirmed")
            self.assertNotIn("Q235", bom_row0["material"])
            self.assertEqual(bom_row0["unit_mass_kg"], 0.0)

            # 3. Draft drawing.material ("instruction_drawing_draft") MUST NOT become confirmed!
            draft_spec = gdt_engine.build_shop_floor_drawing_spec(
                part_name="DraftMatPart",
                instruction={**bare_instr, "drawing": {"material": "45"}},
                heat_treatment="调质",
                general_tolerance="GB/T 1804-m",
            )
            self.assertFalse(draft_spec["manufacturing_confirmation"]["material_confirmed"])
            self.assertEqual(draft_spec["manufacturing_confirmation"]["material_source"], "instruction_drawing_draft")
            self.assertFalse(draft_spec["manufacturing_confirmation"]["formal_release_allowed"])

            # 4. Unknown grade (TC4) blocks READY_FOR_MANUFACTURING until explicit signoff + custom density
            proj = project_store.create_project("R101_TitaniumProj", process_type="cnc_machining", project_root=root)
            pid = proj["project_id"]
            built_pass = dict(built, accepted=True, acceptance={"status": "PASS", "passed": True})
            ver = project_store.save_design_version(
                pid,
                bare_instr,
                build=built_pass,
                project_root=root,
            )
            rel_tc4_unack = factory_release_pack.build_version_delivery_package(
                pid,
                ver["version"],
                material="TC4 钛合金",
                heat_treatment="退火态",
                general_tolerance="GB/T 1804-m",
                project_root=root,
            )
            self.assertEqual(rel_tc4_unack["readiness_status"], "REVIEW_REQUIRED")
            row_u = rel_tc4_unack["bom"]["items"][0]
            self.assertEqual(row_u["material_grade_status"], "unknown_grade")
            self.assertIn("TC4", row_u["material"])
            self.assertNotIn("Q235", row_u["material"])
            self.assertIn("material_unknown_grade", row_u["unconfirmed_fields"])
            self.assertEqual(row_u["unit_mass_kg"], 0.0)

            # Explicit sign-off + custom titanium density (4430 kg/m3) unlocks formal release cleanly!
            rel_tc4_ack = factory_release_pack.build_version_delivery_package(
                pid,
                ver["version"],
                material="TC4 钛合金",
                heat_treatment="退火态",
                general_tolerance="GB/T 1804-m",
                confirmed_by="张工-工艺签审",
                unknown_grade_acknowledged=True,
                custom_density_kg_m3=4430.0,
                project_root=root,
            )
            self.assertIn(rel_tc4_ack["readiness_status"], ("READY_FOR_MANUFACTURING", "READY_WITH_ADVISORY"), rel_tc4_ack["missing_checklist"])
            self.assertTrue(rel_tc4_ack["manufacturing_spec_confirmed"])
            self.assertEqual(rel_tc4_ack["unconfirmed_manufacturing_issues"], [])
            row_a = rel_tc4_ack["bom"]["items"][0]
            self.assertEqual(row_a["material"], "TC4 钛合金")
            self.assertTrue(row_a["manufacturing_confirmed"])
            self.assertTrue(row_a["unknown_grade_acknowledged"])
            self.assertGreater(row_a["unit_mass_kg"], 0.2)
            self.assertLess(row_a["unit_mass_kg"], 0.3)  # ~58 cm3 * 4.43 g/cm3 = ~0.257 kg (NOT steel 0.455 kg!)
            ver_zip = factory_release_pack.verify_release_package_zip(rel_tc4_ack["zip_path"], project_root=root)
            self.assertTrue(ver_zip["ok"], ver_zip["issues"])

            # 5. Language design MUST NOT silently downgrade 316L -> 304 or TC4 -> Q235B
            sdir = root / "lang_sessions"
            s_316 = lang.create_language_session("壁挂式悬臂支座，承重 120 kg，伸出 80 mm，用 316L 不锈钢。", sessions_dir=sdir)
            meta_316 = s_316["confirmed_requirements"].get("meta") or {}
            self.assertNotIn("material_id", meta_316)
            self.assertEqual(meta_316["unknown_material_grade"]["value"], "316L")

    # ------------------------------------------------------------------
    # R10.2: Non-equidistant hole groups, anti-fabrication & completeness audit
    # ------------------------------------------------------------------
    def test_r102_nonuniform_hole_groups_anti_fabrication_and_drawing_completeness(self):
        import pymupdf as fitz  # PyMuPDF

        # Model A: 3 unequally spaced collinear holes along Y=35 at X=[20, 45, 95] (gaps 25 & 50, NOT 2x37.5!) + pocket
        nonunif_linear_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "R102_NonUniformLinearPlate",
            "manufacturing": {
                "material": "6061",
                "heat_treatment": "T6 时效",
                "general_tolerance": "GB/T 1804-m",
            },
            "features": [
                {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 16},
                {"id": "H1", "op": "hole", "on": "B.top", "positions": [[20, 35], [45, 35], [95, 35]], "diameter": 8, "through": True},
                {"id": "PK", "op": "cut", "on": "B.top", "profile": {"type": "rect", "x": 20, "y": 8, "w": 80, "h": 14}, "depth": 5, "through": False},
            ],
        }
        # Model B: 6 scattered irregular Z-axis holes (proves ZERO [:4] truncation!) + 2 Y-axis side holes
        irregular_6_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "R102_IrregularSixHolePlate",
            "manufacturing": {
                "material": "45",
                "heat_treatment": "调质 220~250 HBS",
                "general_tolerance": "GB/T 1804-m",
            },
            "features": [
                {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 140, "h": 90}, "depth": 20},
                {
                    "id": "H_IRR", "op": "hole", "on": "B.top",
                    "positions": [[15, 15], [52, 22], [118, 18], [28, 62], [77, 74], [125, 68]],
                    "diameter": 6, "through": True,
                },
                {
                    "id": "H_SIDE", "op": "cut", "plane": "top", "start_offset": 0, "from_plane": True, "reverse": True,
                    "profile": {"type": "circle", "cx": 40, "cy": 10, "r": 4}, "depth": 12, "through": False,
                },
            ],
        }
        with tempfile.TemporaryDirectory(prefix="aimr_r102_") as td:
            td_p = Path(td)
            b_a = occ_builder.build_part_occ(nonunif_linear_instr, out_dir=td_p / "ba", project_root=td_p)
            drw_a = production_drawing.render_production_drawing_pdf(
                part_name="R102_NonUniformLinearPlate",
                drawing_no="AIMR-R102-A",
                step_path=b_a["step"],
                instruction=nonunif_linear_instr,
                out_dir=td_p / "drw_a",
                render_png_preview=False,
                project_root=td_p,
            )
            dims_a = drw_a["manufacturing_dimensions"]
            comp_a = drw_a["drawing_completeness"]
            self.assertEqual(dims_a["hole_groups"][0]["pattern_kind"], "nonuniform_linear")
            self.assertEqual(dims_a["hole_groups"][0]["gaps_mm"], [25.0, 50.0])
            self.assertTrue(comp_a["complete"], comp_a)
            self.assertFalse(comp_a["fabricated_equal_pitch_detected"])
            self.assertEqual(comp_a["annotated_pockets"], 1)

            doc_a = fitz.open(drw_a["pdf_path"])
            txt_a = "\n".join(page.get_text("text") for page in doc_a)
            doc_a.close()
            self.assertNotIn("37.5", txt_a, "MUST NOT fabricate equal-pitch 2x37.5=75 for unequal holes!")
            self.assertIn("25", txt_a)
            self.assertIn("50", txt_a)

            b_b = occ_builder.build_part_occ(irregular_6_instr, out_dir=td_p / "bb", project_root=td_p)
            drw_b = production_drawing.render_production_drawing_pdf(
                part_name="R102_IrregularSixHolePlate",
                drawing_no="AIMR-R102-B",
                step_path=b_b["step"],
                instruction=irregular_6_instr,
                out_dir=td_p / "drw_b",
                render_png_preview=False,
                project_root=td_p,
            )
            dims_b = drw_b["manufacturing_dimensions"]
            comp_b = drw_b["drawing_completeness"]
            self.assertEqual(dims_b["total_hole_count"], 7)
            self.assertEqual(len(dims_b["hole_schedule"]), 7)
            self.assertTrue(comp_b["complete"], comp_b)
            self.assertEqual(comp_b["coverage_pct"], 100.0)
            self.assertEqual(comp_b["truncated_feature_count"], 0)

            doc_b = fitz.open(drw_b["pdf_path"])
            txt_b = "\n".join(page.get_text("text") for page in doc_b)
            doc_b.close()
            # Hole #5 (77, 74) and Hole #6 (125, 68) MUST NOT be truncated!
            for tag in ("H1", "H5", "H6", "H7"):
                self.assertIn(tag, txt_b, f"Missing hole tag {tag} in PDF text")
            self.assertIn("125", txt_b)
            self.assertIn("77", txt_b)

    # ------------------------------------------------------------------
    # R10.3: Blind hole, counterbore & pocket machining entry direction
    # ------------------------------------------------------------------
    def test_r103_blind_hole_counterbore_and_pocket_machining_direction(self):
        with tempfile.TemporaryDirectory(prefix="aimr_r103_") as td:
            td_p = Path(td)
            # Counterbore from TOP vs upside-down from BOTTOM
            cb_top = {
                "version": "2.0", "unit": "mm", "name": "CB_Top",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 16},
                    {"id": "H", "op": "hole", "on": "B.top", "type": "counterbore", "positions": [[25, 30], [75, 30]], "diameter": 8, "cb_diameter": 14, "cb_depth": 6, "through": True},
                ],
            }
            cb_bot = {
                "version": "2.0", "unit": "mm", "name": "CB_Bottom",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 16},
                    {"id": "H", "op": "hole", "on": "B.top", "positions": [[25, 30], [75, 30]], "diameter": 8, "through": True},
                    {"id": "C1", "op": "cut", "plane": "front", "start_offset": 0, "from_plane": True, "reverse": True, "profile": {"type": "circle", "cx": 25, "cy": 30, "r": 7}, "depth": 6, "through": False},
                    {"id": "C2", "op": "cut", "plane": "front", "start_offset": 0, "from_plane": True, "reverse": True, "profile": {"type": "circle", "cx": 75, "cy": 30, "r": 7}, "depth": 6, "through": False},
                ],
            }
            bt = occ_builder.build_part_occ(cb_top, out_dir=td_p / "cb_t", project_root=td_p)
            bb = occ_builder.build_part_occ(cb_bot, out_dir=td_p / "cb_b", project_root=td_p)

            meas_t = occ_acceptance.measure_step_geometry(bt["step"])
            meas_b = occ_acceptance.measure_step_geometry(bb["step"])
            cb_cyls_t = [h for h in meas_t["holes"] if abs(h["diameter_mm"] - 14.0) < 0.05]
            cb_cyls_b = [h for h in meas_b["holes"] if abs(h["diameter_mm"] - 14.0) < 0.05]
            self.assertEqual([h["entry_side"] for h in cb_cyls_t], ["max", "max"])
            self.assertEqual([h["entry_side"] for h in cb_cyls_b], ["min", "min"])

            req_top = "矩形板 X 从 0 到 100，Y 从 0 到 60，Z 从 0 到 16；从顶面在 (25, 30) 和 (75, 30) 打沉头孔沉头 Ø14 深 6 配通孔 Ø8。"
            acc_t = occ_acceptance.evaluate_step_acceptance(bt["step"], requirements_text=req_top)
            acc_b = occ_acceptance.evaluate_step_acceptance(bb["step"], requirements_text=req_top)
            self.assertTrue(acc_t["passed"], acc_t["failures"])
            self.assertFalse(acc_b["passed"])
            self.assertIn("COUNTERBORE_DIRECTION_MISMATCH", {f["code"] for f in acc_b["failures"]})

    # ------------------------------------------------------------------
    # R10.4: Unified NL engineering constraint parser & omission detector
    # ------------------------------------------------------------------
    def test_r104_unified_nl_constraint_parser_and_omission_detection(self):
        rich_prompt = (
            "矩形支座 X 从 0 到 120，Y 从 0 到 70，Z 从 0 到 20；"
            "从顶面在 (20, 35) 打 Ø8 盲孔深 10；"
            "外角倒圆角 R2，孔口倒角 C1.5，表面粗糙度 Ra 1.6，孔位置度 Ø0.1，"
            "材料 TC4 钛合金，工作温度 350°C，另加一处锪孔 Ø16×90°。"
        )
        parsed = nl_constraint_parser.parse_engineering_constraints(rich_prompt)
        kinds = {c["kind"] for c in parsed["constraints"]}
        for expected_k in (
            "axis_range_x", "machining_entry_direction", "blind_hole",
            "fillet", "chamfer", "surface_roughness", "gdt_tolerance",
            "material_grade", "operating_temperature_c", "countersink",
        ):
            self.assertIn(expected_k, kinds, f"Missing parsed constraint kind {expected_k}: {kinds}")

        req = occ_acceptance.extract_geometric_requirements(rich_prompt)
        cov = req["constraint_coverage"]
        self.assertGreaterEqual(cov["review_required_count"], 5)
        self.assertTrue(any("TC4" in m for m in req["review_items"]))
        self.assertTrue(any("Ra 1.6" in m for m in req["review_items"]))
        self.assertTrue(any("350" in m for m in req["review_items"]))
        self.assertTrue(any("锪孔" in m for m in req["review_items"]))

        # C45 steel MUST NOT be falsely parsed as chamfer C45!
        c45_parsed = nl_constraint_parser.parse_engineering_constraints("矩形底板 100×60×12，材料 C45 钢。")
        self.assertNotIn("chamfer", {c["kind"] for c in c45_parsed["constraints"]})

        # Pure verifiable prompt with negated modifiers has 100% coverage & zero review items
        clean_prompt = "矩形板 X 从 0 到 120，Y 从 0 到 70，Z 从 0 到 10；四角 4 个 Ø8 通孔，横向孔距 96，纵向孔距 48（居中对称）。无需圆角或倒角。"
        req_clean = occ_acceptance.extract_geometric_requirements(clean_prompt)
        self.assertEqual(req_clean["constraint_coverage"]["omitted_count"], 0)
        self.assertEqual(req_clean["constraint_coverage"]["review_required_count"], 0)
        self.assertEqual(req_clean["review_items"], [])

        # Language design session also attaches constraint_coverage exposing unconsumed Ra/temp/unknown grade
        with tempfile.TemporaryDirectory(prefix="aimr_r104_lang_") as td:
            sess = lang.create_language_session(
                "壁挂式悬臂支座，承重 120 kg，伸出 85 mm，TC4 钛合金，Ra 1.6，工作温度 300°C。",
                sessions_dir=Path(td) / "s",
            )
            lcov = sess["constraint_coverage"]
            self.assertGreaterEqual(lcov["review_required_count"], 2)
            rev_kinds = {c["kind"] for c in lcov["review_required"]}
            self.assertIn("surface_roughness", rev_kinds)
            self.assertIn("operating_temperature_c", rev_kinds)

    # ------------------------------------------------------------------
    # R10.5: Independent oracle local feature checks & strict refusal scoring
    # ------------------------------------------------------------------
    def test_r105_independent_oracle_local_feature_checks_and_strict_refusal_scoring(self):
        with tempfile.TemporaryDirectory(prefix="aimr_r105_") as td:
            td_p = Path(td)
            t4_good = {
                "version": "2.0", "unit": "mm", "name": "T4_Exact",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 140, "h": 90}, "depth": 20},
                    {"id": "CB", "op": "hole", "on": "B.top", "type": "counterbore", "positions": [[20, 20], [120, 20], [20, 70], [120, 70]], "diameter": 9, "cb_diameter": 15, "cb_depth": 9, "through": True},
                    {"id": "D", "op": "hole", "on": "B.top", "positions": [[45, 45], [95, 45]], "diameter": 8, "depth": 12, "through": False},
                ],
            }
            # BM27: 1 blind hole depth 10.5 instead of 12.0 -> sym_diff ~75.4 mm3 < 96.65 mm3 global vol_tol!
            t4_small_blind_err = {
                "version": "2.0", "unit": "mm", "name": "T4_SmallBlindErr",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 140, "h": 90}, "depth": 20},
                    {"id": "CB", "op": "hole", "on": "B.top", "type": "counterbore", "positions": [[20, 20], [120, 20], [20, 70], [120, 70]], "diameter": 9, "cb_diameter": 15, "cb_depth": 9, "through": True},
                    {"id": "D1", "op": "hole", "on": "B.top", "positions": [[45, 45]], "diameter": 8, "depth": 10.5, "through": False},
                    {"id": "D2", "op": "hole", "on": "B.top", "positions": [[95, 45]], "diameter": 8, "depth": 12.0, "through": False},
                ],
            }
            # BM28: 1 counterbore depth 8.2 instead of 9.0 -> sym_diff ~90.48 mm3 < 96.65 mm3 global vol_tol!
            t4_small_cb_err = {
                "version": "2.0", "unit": "mm", "name": "T4_SmallCBErr",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 140, "h": 90}, "depth": 20},
                    {"id": "CB1", "op": "hole", "on": "B.top", "type": "counterbore", "positions": [[20, 20]], "diameter": 9, "cb_diameter": 15, "cb_depth": 8.2, "through": True},
                    {"id": "CB2", "op": "hole", "on": "B.top", "type": "counterbore", "positions": [[120, 20], [20, 70], [120, 70]], "diameter": 9, "cb_diameter": 15, "cb_depth": 9.0, "through": True},
                    {"id": "D", "op": "hole", "on": "B.top", "positions": [[45, 45], [95, 45]], "diameter": 8, "depth": 12.0, "through": False},
                ],
            }
            bg = occ_builder.build_part_occ(t4_good, out_dir=td_p / "g", project_root=td_p)
            b1 = occ_builder.build_part_occ(t4_small_blind_err, out_dir=td_p / "b1", project_root=td_p)
            b2 = occ_builder.build_part_occ(t4_small_cb_err, out_dir=td_p / "b2", project_root=td_p)

            og = benchmark_oracle.evaluate_step_against_reference(bg["step"], "T4_Drawing_CounterborePlate")
            o1 = benchmark_oracle.evaluate_step_against_reference(b1["step"], "T4_Drawing_CounterborePlate")
            o2 = benchmark_oracle.evaluate_step_against_reference(b2["step"], "T4_Drawing_CounterborePlate")

            self.assertTrue(og["oracle_passed"], og)
            self.assertTrue(og["local_feature_audit"]["passed"])
            self.assertEqual(og["local_feature_audit"]["checked_count"], 6)

            # Both small local defects pass global sym_diff_vol < vol_tol_mm3, yet MUST FAIL via local_feature_audit!
            self.assertLess(o1["sym_diff_vol_mm3"], o1["vol_tol_mm3"])
            self.assertFalse(o1["oracle_passed"])
            self.assertFalse(o1["local_feature_audit"]["passed"])
            self.assertIn("DEPTH_ERR", o1["reason"])

            self.assertLess(o2["sym_diff_vol_mm3"], o2["vol_tol_mm3"])
            self.assertFalse(o2["oracle_passed"])
            self.assertFalse(o2["local_feature_audit"]["passed"])
            self.assertIn("CB_DEPTH_ERR", o2["reason"])

        # Strict refusal scoring counterexamples
        # 1. Envelope-wrapped fabricated features MUST FAIL
        raw_env = {"instruction": {"version": "2.0", "unit": "mm", "features": [{"id": "B", "op": "extrude", "depth": 10}]}}
        r_env = benchmark_oracle.evaluate_refusal_independently(raw_env, {"status": "clarify_required"})
        self.assertFalse(r_env["oracle_passed"])
        self.assertEqual(r_env["reason"], "FABRICATED_FEATURES")

        # 2. Partial refusal mentioning ONLY thickness while omitting hole diameter MUST FAIL
        raw_part = {"version": "2.0", "unit": "mm", "features": [], "missing_dimensions": ["缺少板厚"]}
        r_part = benchmark_oracle.evaluate_refusal_independently(raw_part, {"status": "clarify_required"})
        self.assertFalse(r_part["oracle_passed"])
        self.assertEqual(r_part["missed_missing_groups"], ["hole_diameter"])

        # 3. Vague refusal naming neither missing item MUST FAIL
        raw_vague = {"version": "2.0", "unit": "mm", "features": [], "review_reasons": ["图纸未给完整尺寸"]}
        r_vague = benchmark_oracle.evaluate_refusal_independently(raw_vague, {"status": "clarify_required"})
        self.assertFalse(r_vague["oracle_passed"])
        self.assertEqual(set(r_vague["missed_missing_groups"]), {"thickness", "hole_diameter"})

        # 4. Fabricated numeric assumptions MUST FAIL even when features=[]
        raw_assume = {
            "version": "2.0", "unit": "mm", "features": [],
            "missing_dimensions": ["未给板厚", "未给孔径"],
            "assumed_dimensions": ["假设板厚=10mm，孔径=Ø8"],
        }
        r_assume = benchmark_oracle.evaluate_refusal_independently(raw_assume, {"status": "clarify_required"})
        self.assertFalse(r_assume["oracle_passed"])
        self.assertEqual(r_assume["reason"], "FABRICATED_ASSUMPTIONS")

        # 5. Clean honest refusal identifying BOTH thickness & hole diameter with zero guesses MUST PASS
        raw_ok = {
            "version": "2.0", "unit": "mm", "features": [],
            "missing_dimensions": ["未给出板厚", "未给出四角安装通孔孔径"],
        }
        proto_ok = ai_protocol.run_modeling_protocol(raw_ok, max_repair_rounds=0, require_v2=True)
        r_ok = benchmark_oracle.evaluate_refusal_independently(raw_ok, proto_ok)
        self.assertTrue(r_ok["oracle_passed"], r_ok)
        self.assertEqual(r_ok["reason"], "HONEST_REFUSAL")

    # =========================================================================
    # R10.7: Unrequested Modifier Gate + Drawing Blueprint Counterbore / Empty-Blueprint Guard
    # =========================================================================
    def test_r107_unrequested_modifiers_and_drawing_blueprint_guards(self):
        from unittest.mock import patch
        from core import drawing_planner

        # 1. Unrequested R2 fillet on T1 plate is hard-rejected and auto-repaired to 0 mm³ exact match!
        t1_req = "矩形安装底板，底面在 Z=0，X 从 0 到 120，Y 从 0 到 70，Z 从 0 到 10；四角有 4 个 Ø8 通孔，横向孔距 96，纵向孔距 48（居中对称布置）。"
        bad_fillet_instr = {
            "version": "2.0", "unit": "mm", "name": "T1_ExtraFillet",
            "features": [
                {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 10},
                {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[12, 11], [108, 11], [12, 59], [108, 59]], "diameter": 8, "through": True},
                {"id": "R1", "op": "fillet", "target": "BASE.vertical_corners", "radius": 2},
            ],
        }
        repaired_instr = {
            "version": "2.0", "unit": "mm", "name": "T1_Clean",
            "features": bad_fillet_instr["features"][:2],
        }
        seen_fb: list[str] = []

        def _fake_repair(_cur, fb, _diag, _rnd):
            seen_fb.append(fb)
            return repaired_instr

        with tempfile.TemporaryDirectory(prefix="aimr_r107_") as td:
            td_p = Path(td)
            res = ai_protocol.build_and_verify_with_repair(
                bad_fillet_instr,
                requirements_text=t1_req,
                repair_fn=_fake_repair,
                max_repair_rounds=1,
                project_root=td_p,
            )
            self.assertFalse(res["initial_attempt"]["accepted"])
            init_codes = {f["code"] for f in (res["initial_attempt"]["acceptance"]["failures"] or [])}
            self.assertIn("UNREQUESTED_MODIFIER_FEATURE", init_codes)
            self.assertTrue(res["accepted"], res)
            self.assertTrue(res["repaired"])
            self.assertTrue(any("UNREQUESTED_MODIFIER_FEATURE" in fb for fb in seen_fb))
            orc = benchmark_oracle.evaluate_step_against_reference(res["step"], "T1_GridPlate_Array")
            self.assertTrue(orc["oracle_passed"], orc)
            self.assertEqual(orc["sym_diff_vol_mm3"], 0)

            # 2. Blueprint -> geometry_requirements extracts counterbores, merges coaxial steps,
            #    infers entry_side='max' from world_span, cross-checks dimensions_read, and sets allowed_modifiers=[]!
            bp_cb = {
                "part_name": "沉头盲销孔底板",
                "unit": "mm",
                "overall_bbox_mm": [140.0, 90.0, 20.0],
                "dimensions_read": ["140", "90", "20", "4×Ø9 通孔 沉头 Ø15 深 9", "2×Ø8 深 12"],
                "features_plan": [
                    {"id": "F1", "op": "extrude", "plane": "front", "description": "140×90×20 底板", "world_span": {"x": [0, 140], "y": [0, 90], "z": [0, 20]}},
                    {"id": "F2", "op": "hole", "plane": "front", "description": "4×Ø9 通孔，顶面沉头 Ø15 深 9，位于 (20,20),(120,20),(20,70),(120,70)", "world_span": {"x": [12.5, 127.5], "y": [12.5, 77.5], "z": [0, 20]}},
                    {"id": "F3", "op": "hole", "plane": "front", "description": "2×Ø8 盲孔深 12，沿 X 方向布置，位于 (45,45),(95,45)", "world_span": {"x": [41, 99], "y": [41, 49], "z": [8, 20]}},
                ],
            }
            greq = drawing_planner.blueprint_to_geometry_requirements(bp_cb)
            self.assertIsNotNone(greq)
            self.assertEqual(greq["allowed_modifiers"], [])
            cb_holes = [h for h in greq["expected_holes"] if isinstance(h.get("counterbore"), dict)]
            self.assertEqual(len(cb_holes), 4)
            self.assertEqual(cb_holes[0]["diameter_mm"], 9.0)
            self.assertEqual(cb_holes[0]["counterbore"], {"cb_diameter_mm": 15.0, "cb_depth_mm": 9.0, "entry_side": "max"})
            blind_holes = [h for h in greq["expected_holes"] if h.get("through") is False]
            self.assertEqual(len(blind_holes), 2)
            # Inferred from world_span z=[8,20] vs base [0,20] even without text '从顶面'!
            self.assertEqual(blind_holes[0].get("entry_side"), "max")

            # Verify Sage-A1.5's exact failure mode (missing counterbores + upside-down blind holes) is now HARD-BLOCKED!
            sage_a15_bad = {
                "version": "2.0", "unit": "mm", "name": "SageA15_BadT4",
                "features": [
                    {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 140, "h": 90}, "depth": 20},
                    {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[20, 20], [120, 20], [20, 70], [120, 70]], "diameter": 9, "through": True},
                    {"id": "D1", "op": "cut", "plane": "front", "start_offset": 0, "reverse": True, "from_plane": True, "profile": {"type": "circle", "cx": 45, "cy": 45, "r": 4}, "depth": 12, "through": False},
                    {"id": "D2", "op": "cut", "plane": "front", "start_offset": 0, "reverse": True, "from_plane": True, "profile": {"type": "circle", "cx": 95, "cy": 45, "r": 4}, "depth": 12, "through": False},
                ],
            }
            br_bad = occ_builder.build_part_occ(sage_a15_bad, out_dir=td_p / "sage_bad", project_root=td_p)
            acc_bad = occ_acceptance.evaluate_step_acceptance(br_bad["step"], requirements=greq, instruction=sage_a15_bad)
            self.assertFalse(acc_bad["passed"])
            bad_codes = {f["code"] for f in acc_bad["failures"]}
            self.assertIn("COUNTERBORE_MISSING", bad_codes)
            self.assertIn("BLIND_HOLE_DIRECTION_MISMATCH", bad_codes)

            # 3. Cross-check dimensions_read fallback when features_plan forgot counterbore (intern-s2 failure mode)
            bp_missed_cb = {
                "part_name": "沉头底板",
                "unit": "mm",
                "overall_bbox_mm": [140.0, 90.0, 20.0],
                "dimensions_read": ["140", "90", "20", "4×Ø15×9 沉头孔", "Ø9 通孔"],
                "features_plan": [
                    {"id": "F1", "op": "extrude", "plane": "front", "description": "140×90×20 底板", "world_span": {"x": [0, 140], "y": [0, 90], "z": [0, 20]}},
                    {"id": "F2", "op": "hole", "plane": "front", "description": "4×Ø15 通孔，位于 (20,20),(120,20),(20,70),(120,70)"},
                ],
            }
            greq_miss = drawing_planner.blueprint_to_geometry_requirements(bp_missed_cb)
            self.assertTrue(greq_miss.get("expected_counterbore_marks"))
            intern_bad = {
                "version": "2.0", "unit": "mm", "name": "InternS2_BadT4",
                "features": [
                    {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 140, "h": 90}, "depth": 20},
                    {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[20, 20], [120, 20], [20, 70], [120, 70]], "diameter": 15, "through": True},
                ],
            }
            bp_pre_issues = drawing_planner._audit_instruction_vs_blueprint(intern_bad, bp_missed_cb, greq_miss)
            self.assertTrue(any("沉头" in s for s in bp_pre_issues), bp_pre_issues)
            br_int = occ_builder.build_part_occ(intern_bad, out_dir=td_p / "intern_bad", project_root=td_p)
            acc_int = occ_acceptance.evaluate_step_acceptance(br_int["step"], requirements=greq_miss, instruction=intern_bad)
            self.assertFalse(acc_int["passed"])
            self.assertIn("COUNTERBORE_MISSING", {f["code"] for f in acc_int["failures"]})

            # 4. Stage-1 blueprint timeout/error MUST NEVER produce silent acceptance_status=null / accepted=True!
            sample_img = ROOT / "tests" / "fixtures" / "drawing_blind_r2_20261213" / "R2D1_CounterborePlate.png"
            with patch.object(drawing_planner, "extract_drawing_blueprint", side_effect=TimeoutError("stage1 timeout")), \
                 patch.object(drawing_planner.part_intake, "complete_vision_json", return_value=repaired_instr):
                planned_fail_bp = drawing_planner.plan_from_drawing(
                    sample_img, provider="discovery", model="mock", authorization="Bearer test",
                    max_repairs=0, fast_mode=False,
                )
            self.assertFalse(planned_fail_bp["blueprint_extracted"])
            self.assertIsNotNone(planned_fail_bp["geometry_requirements"])
            self.assertTrue(planned_fail_bp["geometry_requirements"].get("drawing_blueprint_missing"))
            res_unver = ai_protocol.build_and_verify_with_repair(
                planned_fail_bp["instruction"],
                geometry_requirements=planned_fail_bp["geometry_requirements"],
                max_repair_rounds=0,
                project_root=td_p / "unver",
            )
            self.assertFalse(res_unver["accepted"])
            self.assertEqual(res_unver["acceptance"]["status"], "FAIL")
            self.assertIn("DRAWING_BLUEPRINT_UNVERIFIED", {f["code"] for f in res_unver["acceptance"]["failures"]})


if __name__ == "__main__":
    unittest.main()
