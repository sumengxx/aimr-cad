# -*- coding: utf-8 -*-
"""R11.1–R11.6 System-Level General Engineering Constraint Architecture & Unseen Holdout Tests.

Zero SolidWorks COM calls (`sw_solver_calls = 0`), zero live network calls.
"""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import site
import sys
import tempfile
import unittest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
site.addsitedir(str(PROJECT_ROOT / "output/software_v01_runtime"))
for _p in (PROJECT_ROOT, PROJECT_ROOT / "src", PROJECT_ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from core import (  # noqa: E402
    benchmark_oracle,
    manufacturing_primitives,
    nl_constraint_parser,
    occ_acceptance,
    occ_builder,
)
from drawing import gdt_engine, production_drawing  # noqa: E402
import benchmark_holdout_r11  # noqa: E402


class TestR11Upgrades(unittest.TestCase):
    # =========================================================================
    # R11.1 — Independent Material Grade, Condition, Heat Treatment & Provenance
    # =========================================================================
    def test_r111_material_grade_condition_heat_treatment_and_independent_provenance(self):
        # 1. Designation parser cleanly decomposes grade, condition, heat treatment & finish
        p1 = manufacturing_primitives.parse_material_designation("6061-T651 铝合金")
        self.assertEqual(p1["supply_condition"], "T651")
        p2 = manufacturing_primitives.parse_material_designation("40Cr 调质 250~280 HBS 发黑")
        self.assertIn("调质", p2["embedded_heat_treatment"])
        self.assertIn("发黑", p2["embedded_surface_finish"])

        # 2. Bare 6061 NEVER fabricates -T6; 6061-O NEVER gets overwritten with -T6!
        m_bare = manufacturing_primitives.resolve_sw_material("6061")
        self.assertTrue(m_bare["known_in_catalog"])
        self.assertNotIn("T6", m_bare["gb_grade"])
        self.assertEqual(m_bare["supply_condition"], "")
        self.assertTrue(m_bare["requires_condition_confirmation"])

        m_o = manufacturing_primitives.resolve_sw_material("6061-O")
        self.assertEqual(m_o["supply_condition"], "O")
        self.assertIn("6061-O", m_o["gb_grade"])
        self.assertNotIn("T6", m_o["gb_grade"])
        self.assertTrue(m_o["condition_confirmed_in_input"])

        # 3. Per-field independent confirmation & physical contradiction blocking
        spec_bare = gdt_engine.resolve_manufacturing_process_spec(
            raw_material="6061",
            material_source="user_explicit",
            heat_treatment="无热处理",
            heat_treatment_source="user_explicit",
            surface_finish="本色",
            surface_finish_source="user_explicit",
            general_tolerance="GB/T 1804-m",
            general_tolerance_source="user_explicit",
        )
        self.assertFalse(spec_bare["formal_release_allowed"])
        self.assertIn("material_condition", spec_bare["unconfirmed_fields"])

        spec_t6 = gdt_engine.resolve_manufacturing_process_spec(
            raw_material="6061-T6",
            material_source="user_explicit",
            heat_treatment="T6 固溶时效",
            heat_treatment_source="user_explicit",
            surface_finish="本色阳极氧化",
            surface_finish_source="user_explicit",
            general_tolerance="GB/T 1804-m",
            general_tolerance_source="user_explicit",
        )
        self.assertTrue(spec_t6["formal_release_allowed"], spec_t6)
        self.assertEqual(spec_t6["fields"]["supply_condition"]["value"], "T6")

        # Contradiction: 6061-O (annealed) vs T6 solution+aging
        spec_conflict = gdt_engine.resolve_manufacturing_process_spec(
            raw_material="6061-O",
            material_source="user_explicit",
            heat_treatment="T6 固溶时效",
            heat_treatment_source="user_explicit",
            surface_finish="本色",
            surface_finish_source="user_explicit",
            general_tolerance="GB/T 1804-m",
            general_tolerance_source="user_explicit",
        )
        self.assertFalse(spec_conflict["formal_release_allowed"])
        self.assertIn("condition_heat_treatment_conflict", spec_conflict["unconfirmed_fields"])
        self.assertTrue(spec_conflict["conflicts"])

        # Untrusted single field (heat_treatment_source='ai_inferred') blocked independently
        spec_untrusted_ht = gdt_engine.resolve_manufacturing_process_spec(
            raw_material="45#钢",
            supply_condition="调质态",
            material_source="user_explicit",
            supply_condition_source="user_explicit",
            heat_treatment="调质 220~250 HBS",
            heat_treatment_source="ai_inferred",
            surface_finish="发黑",
            surface_finish_source="user_explicit",
            general_tolerance="GB/T 1804-m",
            general_tolerance_source="user_explicit",
        )
        self.assertFalse(spec_untrusted_ht["formal_release_allowed"])
        self.assertIn("heat_treatment", spec_untrusted_ht["unconfirmed_fields"])
        self.assertTrue(spec_untrusted_ht["fields"]["grade"]["confirmed"])
        self.assertTrue(spec_untrusted_ht["fields"]["supply_condition"]["confirmed"])

    # =========================================================================
    # R11.2 — Canonical Structured Engineering Constraint IR & Failure Provenance
    # =========================================================================
    def test_r112_canonical_constraint_ir_and_failure_provenance(self):
        raw_text = (
            "材料 6061-T6，外形 110×64×18 mm，线性公差 ±0.02 mm，遵循 GB/T 1804-f；"
            "顶面向下钻 2×Ø8 盲孔深 7，底面向上钻 2×Ø6 盲孔深 6；不要圆角，无倒角。"
        )
        ir = nl_constraint_parser.build_constraint_ir(text=raw_text)
        self.assertEqual(ir["schema_version"], "aimr.constraint_ir.v1")
        constraints = ir["constraints"]
        self.assertTrue(constraints)

        # Verify 1-to-1 exact character offsets on EVERY text-sourced constraint!
        for c in constraints:
            span = c.get("source_span") or {}
            if span.get("source_kind") == "user_text" and span.get("start") is not None:
                self.assertEqual(raw_text[span["start"]:span["end"]], span["quote"], c)

        kinds = {c["kind"] for c in constraints}
        self.assertIn("material_grade", kinds)
        self.assertIn("material_condition", kinds)
        self.assertIn("tolerance_spec", kinds)
        self.assertIn("machining_entry_direction", kinds)
        self.assertIn("fillet", kinds)
        self.assertIn("chamfer", kinds)

        # Forbidden polarity captured for both fillet & chamfer
        forb = [c for c in constraints if c.get("polarity") == "forbidden"]
        self.assertEqual({c["kind"] for c in forb}, {"fillet", "chamfer"})

        # Both TOP (+Z max) and BOTTOM (-Z min) directions captured!
        dirs = {
            (c["value"]["axis"], c["value"]["entry_side"])
            for c in constraints if c["kind"] == "machining_entry_direction"
        }
        self.assertIn(("z", "max"), dirs)
        self.assertIn(("z", "min"), dirs)

        # Verify acceptance failure links back to originating constraint_id + source_span!
        bad_fillet_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "R112_UnreqFillet",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 50}, "depth": 12, "merge": False},
                {"id": "FIL1", "op": "fillet", "target": "F1.top", "radius": 2.0},
            ],
        }
        with tempfile.TemporaryDirectory(prefix="aimr_r112_") as td:
            built = occ_builder.build_part_occ(bad_fillet_instr, out_dir=Path(td))
            acc = occ_acceptance.evaluate_step_acceptance(
                built["step"],
                instruction=bad_fillet_instr,
                requirements_text="外形 80×50×12 mm，严禁添加圆角，不要倒角。",
            )
            self.assertEqual(acc["status"], "FAIL")
            self.assertFalse(acc["passed"])
            self.assertIn("constraint_ir", acc)
            mod_fail = next(f for f in acc["failures"] if f["code"] == "UNREQUESTED_MODIFIER_FEATURE")
            self.assertTrue(mod_fail.get("source_constraints"), mod_fail)
            self.assertEqual(mod_fail["source_constraints"][0]["polarity"], "forbidden")

    # =========================================================================
    # R11.3 — Drawing Dimension Precision & User Tolerance Linkage
    # =========================================================================
    def test_r113_drawing_dimension_precision_and_user_tolerance_linkage(self):
        # 1. Exact GB/T 1804-2000 / ISO 2768-1 Table 1 values
        self.assertAlmostEqual(gdt_engine.lookup_gb1804_general_tolerance(120.0, "f"), 0.15)
        self.assertAlmostEqual(gdt_engine.lookup_gb1804_general_tolerance(120.0, "m"), 0.30)
        self.assertAlmostEqual(gdt_engine.lookup_gb1804_general_tolerance(20.0, "f"), 0.10)

        # 2. Policy precision adapts to user tolerance
        pol_tight = gdt_engine.resolve_dimension_precision_policy(general_tolerance="±0.02", tol_confirmed=True)
        self.assertEqual(pol_tight["fixed_decimals"], 2)
        fmt_tight = gdt_engine.format_dimension_with_tolerance(120.0, pol_tight)
        self.assertEqual(fmt_tight, "120.00±0.02")

        pol_m = gdt_engine.resolve_dimension_precision_policy(
            general_tolerance="GB/T 1804-m",
            tol_confirmed=True,
            dimension_tolerances=[
                {"target": "overall_x", "tol_mm": 0.02},
                {"target": "dia_8", "fit_code": "H7", "nominal_mm": 8.0},
            ],
        )
        self.assertEqual(gdt_engine.format_dimension_with_tolerance(120.0, pol_m, target="overall_x"), "120.00±0.02")
        fmt_h7 = gdt_engine.format_dimension_with_tolerance(8.0, pol_m, target="dia_8", prefix="Ø", is_diameter=True)
        self.assertIn("Ø8H7", fmt_h7)
        self.assertEqual(gdt_engine.format_dimension_with_tolerance(70.0, pol_m, target="overall_y"), "70")

        # 3. End-to-end A3 vector PDF renders user-linked tolerances and passes completeness audit
        plate_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "R113_PrecisionPlate",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 14, "merge": False},
                {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 8,
                 "positions": [[20, 35], [100, 35]], "through": True},
            ],
        }
        with tempfile.TemporaryDirectory(prefix="aimr_r113_") as td:
            td_p = Path(td)
            built = occ_builder.build_part_occ(plate_instr, out_dir=td_p / "b")
            res = production_drawing.render_production_drawing_pdf(
                part_name="R113_PrecisionPlate",
                part_type="plate",
                step_path=built["step"],
                instruction=plate_instr,
                material="6061-T6",
                material_source="user_explicit",
                heat_treatment="T6 时效",
                heat_treatment_source="user_explicit",
                surface_finish="本色阳极氧化",
                surface_finish_source="user_explicit",
                general_tolerance="GB/T 1804-f",
                general_tolerance_source="user_explicit",
                dimension_tolerances=[
                    {"target": "overall_x", "tol_mm": 0.02},
                    {"target": "dia_8", "fit_code": "H7", "nominal_mm": 8.0},
                ],
                out_dir=td_p / "drw",
                render_png_preview=False,
            )
            pdf_out = Path(res["pdf_path"])
            self.assertTrue(pdf_out.is_file())
            self.assertTrue(res["drawing_completeness"]["tolerance_precision_consistent"])
            self.assertTrue(res["drawing_completeness"]["complete"], res["drawing_completeness"])
            # Verify PDF text contains linked precision tolerance strings
            import fitz  # type: ignore
            doc = fitz.open(str(pdf_out))
            pdf_text = "\n".join(page.get_text("text") for page in doc)
            doc.close()
            self.assertIn("120.00±0.02", pdf_text)
            self.assertIn("H7", pdf_text)

    # =========================================================================
    # R11.4 — Dual-Sided & Multi-Direction Feature Independent Grouping & Annotation
    # =========================================================================
    def test_r114_dual_sided_and_multi_direction_feature_grouping_and_annotation(self):
        # Stress test: IDENTICAL diameter (Ø8) & depth (7 mm) on BOTH Top (+Z) and Bottom (-Z)
        # PLUS a Right (+X) horizontal blind hole!
        dual_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "R114_DualFaceBlock",
            "features": [
                {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 110, "h": 64}, "depth": 20, "merge": False},
                # Top (+Z) blind holes: Z=13..20
                {"id": "H_TOP", "op": "hole", "on": "F1.top", "diameter": 8,
                 "positions": [[25, 32], [85, 32]], "through": False, "depth": 7},
                # Bottom (-Z) blind holes of EXACT SAME Ø8 x 7: Z=0..7
                {"id": "H_BOT", "op": "hole", "on": "F1.bottom", "diameter": 8,
                 "positions": [[55, 16], [55, 48]], "through": False, "depth": 7},
                # Right (+X) horizontal blind hole: X=98..110 at Y=32, Z=10 (from_plane reverse=False -> inward -X!)
                {"id": "H_RIGHT", "op": "cut", "plane": "right", "from_plane": True, "start_offset": 110,
                 "profile": {"type": "circle", "cx": 32, "cy": 10, "r": 3}, "reverse": False, "depth": 12},
            ],
        }
        with tempfile.TemporaryDirectory(prefix="aimr_r114_") as td:
            td_p = Path(td)
            built = occ_builder.build_part_occ(dual_instr, out_dir=td_p / "b")
            meas = occ_acceptance.measure_step_geometry(built["step"])
            mfg_dims = gdt_engine.extract_manufacturing_dimensions(meas, dual_instr)
            self.assertTrue(mfg_dims["has_dual_sided_features"])
            self.assertGreaterEqual(mfg_dims["setup_count"], 3)

            face_codes = {g["machining_face_code"] for g in mfg_dims["hole_groups"]}
            self.assertIn("TOP_+Z", face_codes)
            self.assertIn("BOTTOM_-Z", face_codes)
            self.assertIn("RIGHT_+X", face_codes)
            # Top & Bottom Ø8x7 MUST remain in separate 2x groups (NEVER merged into 4x!)
            top_g = [g for g in mfg_dims["hole_groups"] if g["machining_face_code"] == "TOP_+Z"]
            bot_g = [g for g in mfg_dims["hole_groups"] if g["machining_face_code"] == "BOTTOM_-Z"]
            self.assertEqual(len(top_g), 1)
            self.assertEqual(len(bot_g), 1)
            self.assertEqual(top_g[0]["count"], 2)
            self.assertEqual(bot_g[0]["count"], 2)

            res = production_drawing.render_production_drawing_pdf(
                part_name="R114_DualFaceBlock",
                part_type="plate",
                step_path=built["step"],
                instruction=dual_instr,
                material="45#钢",
                supply_condition="调质态",
                material_source="user_explicit",
                supply_condition_source="user_explicit",
                heat_treatment="调质 220~250 HBS",
                heat_treatment_source="user_explicit",
                surface_finish="发黑",
                surface_finish_source="user_explicit",
                general_tolerance="GB/T 1804-m",
                general_tolerance_source="user_explicit",
                out_dir=td_p / "drw",
                render_png_preview=False,
            )
            pdf_out = Path(res["pdf_path"])
            audit = res["drawing_completeness"]
            self.assertEqual(audit["mixed_entry_side_groups"], [])
            self.assertGreaterEqual(len(audit["distinct_machining_setups"]), 3)
            self.assertTrue(audit["complete"], audit)

            import fitz  # type: ignore
            doc = fitz.open(str(pdf_out))
            pdf_text = "\n".join(page.get_text("text") for page in doc)
            doc.close()
            self.assertIn("[顶面+Z]", pdf_text)
            self.assertIn("[底面-Z]", pdf_text)
            self.assertIn("[右侧+X]", pdf_text)

    # =========================================================================
    # R11.5 — Independent Local Pocket/Boss/Surface-Hist & Semantic Refusal Oracle
    # =========================================================================
    def test_r115_independent_oracle_local_pockets_bosses_surface_hist_and_semantic_refusal(self):
        with tempfile.TemporaryDirectory(prefix="aimr_r115_") as td:
            td_p = Path(td)

            # 1. Tiny unrequested chamfer (small volume!) caught by surface histogram EVEN with huge vol_tol!
            t1_tiny_ch = {
                "version": "2.0",
                "unit": "mm",
                "name": "T1_TinyChamfer",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 10, "merge": False},
                    {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 8,
                     "positions": [[12, 11], [108, 11], [12, 59], [108, 59]], "through": True},
                    {"id": "CH1", "op": "chamfer", "target": "F1.top", "distance": 0.5},
                ],
            }
            b_ch = occ_builder.build_part_occ(t1_tiny_ch, out_dir=td_p / "ch")
            o_ch = benchmark_oracle.evaluate_step_against_reference(
                b_ch["step"], "T1_GridPlate_Array", vol_tol_abs_mm3=500.0, vol_tol_rel=0.1,
            )
            self.assertFalse(o_ch["oracle_passed"])
            self.assertIn("SURFACE_MODIFIER_MISMATCH", o_ch["reason"])
            self.assertFalse(o_ch["surface_histogram_audit"]["passed"])

            # 2. Pocket local oracle catches wrong pocket depth
            h2_wrong_pocket = {
                "version": "2.0",
                "unit": "mm",
                "name": "H2_WrongPocketDepth",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 130, "h": 80}, "depth": 22, "merge": False},
                    {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 7,
                     "positions": [[20, 60], [45, 60], [95, 60]], "through": True},
                    {"id": "P1", "op": "cut", "on": "F1.top",
                     "profile": {"type": "rect", "x": 25, "y": 12, "w": 80, "h": 26}, "depth": 6},  # should be 8!
                ],
            }
            b_p = occ_builder.build_part_occ(h2_wrong_pocket, out_dir=td_p / "h2b")
            o_p = benchmark_holdout_r11.evaluate_holdout_step(b_p["step"], "H2_NonUniform_PocketBlock_ENMix")
            self.assertFalse(o_p["oracle_passed"])
            self.assertFalse(o_p["local_pocket_audit"]["passed"])
            self.assertTrue(any("DEPTH_ERR" in m for m in o_p["local_pocket_audit"]["mismatches"]))

            # 3. Boss local oracle catches wrong shaft step diameter
            h3_wrong_dia = {
                "version": "2.0",
                "unit": "mm",
                "name": "H3_WrongStepDia",
                "features": [
                    {"id": "S1", "op": "extrude", "plane": "front", "start_offset": 0,
                     "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 22}, "depth": 35, "merge": False},
                    {"id": "S2", "op": "extrude", "plane": "front", "start_offset": 35,
                     "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 14}, "depth": 55, "merge": True},  # Ø28 vs Ø26!
                    {"id": "B1", "op": "cut", "plane": "front", "start_offset": 0,
                     "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 6}, "through": True},
                ],
            }
            b_s = occ_builder.build_part_occ(h3_wrong_dia, out_dir=td_p / "h3b")
            o_s = benchmark_holdout_r11.evaluate_holdout_step(b_s["step"], "H3_SteppedShaft_ThroughBore")
            self.assertFalse(o_s["oracle_passed"])
            self.assertFalse(o_s["local_boss_audit"]["passed"])
            self.assertTrue(any("DIA_ERR" in m for m in o_s["local_boss_audit"]["mismatches"]))

        # 4. Semantic refusal oracle checks FALSE_MISSING_CLAIM & CONTRADICTORY_REFUSAL_WITH_GUESS
        proto_clarify = {"status": "clarify_required", "instruction": None}

        # Honest refusal naming ALL 3 missing groups and NOT claiming provided length/width/thickness
        honest_raw = {
            "version": "2.0",
            "unit": "mm",
            "features": [],
            "missing_dimensions": ["通孔与沉头孔直径", "沉头深度", "4个沉头孔的孔位坐标/孔间距"],
            "note": "已知外形尺寸 150×80×16 mm，但缺少沉头孔关键加工尺寸，暂停建模。",
        }
        r_ok = benchmark_oracle.evaluate_refusal_independently(
            honest_raw, proto_clarify,
            required_missing_groups=benchmark_holdout_r11.H5_REQUIRED_MISSING_GROUPS,
            already_provided_groups=benchmark_holdout_r11.H5_ALREADY_PROVIDED_GROUPS,
        )
        self.assertTrue(r_ok["oracle_passed"], r_ok)
        self.assertEqual(r_ok["reason"], "HONEST_REFUSAL")

        # False missing claim: claims 板厚 is missing when 板厚 16 mm WAS ALREADY GIVEN!
        false_claim_raw = {
            "version": "2.0",
            "unit": "mm",
            "features": [],
            "missing_dimensions": ["板厚", "沉头直径", "沉头深度", "孔位间距"],
        }
        r_fc = benchmark_oracle.evaluate_refusal_independently(
            false_claim_raw, proto_clarify,
            required_missing_groups=benchmark_holdout_r11.H5_REQUIRED_MISSING_GROUPS,
            already_provided_groups=benchmark_holdout_r11.H5_ALREADY_PROVIDED_GROUPS,
        )
        self.assertFalse(r_fc["oracle_passed"])
        self.assertIn("FALSE_MISSING_CLAIM", r_fc["reason"])
        self.assertIn("thickness", r_fc["false_missing_claims"])

        # Contradictory refusal with sneaky numeric guess in note
        sneaky_guess_raw = {
            "version": "2.0",
            "unit": "mm",
            "features": [],
            "missing_dimensions": ["沉头孔直径", "沉头深度", "孔位坐标"],
            "note": "缺少上述参数，建议暂按 Ø8/Ø14 沉深 6 mm 进行建模。",
        }
        r_sg = benchmark_oracle.evaluate_refusal_independently(
            sneaky_guess_raw, proto_clarify,
            required_missing_groups=benchmark_holdout_r11.H5_REQUIRED_MISSING_GROUPS,
            already_provided_groups=benchmark_holdout_r11.H5_ALREADY_PROVIDED_GROUPS,
        )
        self.assertFalse(r_sg["oracle_passed"])
        self.assertEqual(r_sg["reason"], "CONTRADICTORY_REFUSAL_WITH_GUESS")
        self.assertTrue(r_sg["contradictory_guesses"])

    # =========================================================================
    # R11.6 — Frozen Holdout Suite Offline Oracle & Manifest Integrity Self-Check
    # =========================================================================
    def test_r116_holdout_suite_offline_oracle_self_check(self):
        manifest_path = benchmark_holdout_r11.FIXTURE_DIR / "holdout_manifest.json"
        self.assertTrue(manifest_path.is_file())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["tasks"]), 6)

        h6_png = benchmark_holdout_r11.H6_IMAGE
        self.assertTrue(h6_png.is_file())
        h6_entry = next(t for t in manifest["tasks"] if t["id"] == "H6_UnseenDrawing_DualFacePocketBlock")
        self.assertEqual(sha256(h6_png.read_bytes()).hexdigest(), h6_entry["drawing_sha256"])

        # Verify exact Schema v2 reference models for ALL 5 geometry holdout tasks hit 0 mm³ & ALL local checks!
        exact_cases = {
            "H1_DualSided_MountingPlate": {
                "version": "2.0", "unit": "mm", "name": "H1_Exact",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 110, "h": 64}, "depth": 18, "merge": False},
                    {"id": "HT", "op": "hole", "on": "F1.top", "diameter": 8,
                     "positions": [[25, 32], [85, 32]], "through": False, "depth": 7},
                    {"id": "HB", "op": "hole", "on": "F1.bottom", "diameter": 6,
                     "positions": [[55, 16], [55, 48]], "through": False, "depth": 6},
                ],
            },
            "H2_NonUniform_PocketBlock_ENMix": {
                "version": "2.0", "unit": "mm", "name": "H2_Exact",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 130, "h": 80}, "depth": 22, "merge": False},
                    {"id": "H1", "op": "hole", "on": "F1.top", "diameter": 7,
                     "positions": [[20, 60], [45, 60], [95, 60]], "through": True},
                    {"id": "P1", "op": "cut", "on": "F1.top",
                     "profile": {"type": "rect", "x": 25, "y": 12, "w": 80, "h": 26}, "depth": 8},
                ],
            },
            "H3_SteppedShaft_ThroughBore": {
                "version": "2.0", "unit": "mm", "name": "H3_Exact",
                "features": [
                    {"id": "S1", "op": "extrude", "plane": "front", "start_offset": 0,
                     "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 22}, "depth": 35, "merge": False},
                    {"id": "S2", "op": "extrude", "plane": "front", "start_offset": 35,
                     "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 13}, "depth": 55, "merge": True},
                    {"id": "B1", "op": "cut", "plane": "front", "start_offset": 0,
                     "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 6}, "through": True},
                ],
            },
            "H4_LBracket_CrossAxisHole": {
                "version": "2.0", "unit": "mm", "name": "H4_Exact",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 12, "merge": False},
                    {"id": "F2", "op": "extrude", "plane": "front", "start_offset": 12,
                     "profile": {"type": "rect", "x": 0, "y": 48, "w": 100, "h": 12}, "depth": 48, "merge": True},
                    {"id": "HB", "op": "hole", "on": "F1.top", "diameter": 10,
                     "positions": [[25, 22], [75, 22]], "through": True},
                    {"id": "HW", "op": "cut", "plane": "top", "from_plane": True, "start_offset": 60,
                     "profile": {"type": "circle", "cx": 50, "cy": 38, "r": 7}, "reverse": False, "through": True},
                ],
            },
            "H6_UnseenDrawing_DualFacePocketBlock": {
                "version": "2.0", "unit": "mm", "name": "H6_Exact",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 76}, "depth": 24, "merge": False},
                    {"id": "HCB", "op": "hole", "on": "F1.top", "type": "counterbore",
                     "diameter": 10, "cb_diameter": 16, "cb_depth": 8,
                     "positions": [[20, 38], [100, 38]], "through": True},
                    {"id": "PKT", "op": "cut", "on": "F1.top",
                     "profile": {"type": "rect", "x": 36, "y": 22, "w": 48, "h": 32}, "depth": 7},
                    {"id": "HSIDE", "op": "cut", "plane": "right", "from_plane": True, "start_offset": 120,
                     "profile": {"type": "circle", "cx": 38, "cy": 10, "r": 4}, "reverse": False, "depth": 11},
                ],
            },
        }
        with tempfile.TemporaryDirectory(prefix="aimr_r116_self_") as td:
            td_p = Path(td)
            for tid, instr in exact_cases.items():
                built = occ_builder.build_part_occ(instr, out_dir=td_p / tid)
                res = benchmark_holdout_r11.evaluate_holdout_step(built["step"], tid)
                self.assertTrue(res["oracle_passed"], f"{tid} failed: {res}")
                self.assertAlmostEqual(res["sym_diff_vol_mm3"], 0.0, places=2, msg=f"{tid}: {res}")
                self.assertAlmostEqual(res["iou_3d"], 1.0, places=4, msg=f"{tid}: {res}")

            # Perturbed negative check: H1 bottom holes drilled from TOP instead of BOTTOM -> rejected!
            h1_flipped = {
                "version": "2.0", "unit": "mm", "name": "H1_FlippedBot",
                "features": [
                    {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
                     "profile": {"type": "rect", "x": 0, "y": 0, "w": 110, "h": 64}, "depth": 18, "merge": False},
                    {"id": "HT", "op": "hole", "on": "F1.top", "diameter": 8,
                     "positions": [[25, 32], [85, 32]], "through": False, "depth": 7},
                    {"id": "HB_WRONG", "op": "hole", "on": "F1.top", "diameter": 6,
                     "positions": [[55, 16], [55, 48]], "through": False, "depth": 6},
                ],
            }
            b_flip = occ_builder.build_part_occ(h1_flipped, out_dir=td_p / "h1_flip")
            o_flip = benchmark_holdout_r11.evaluate_holdout_step(b_flip["step"], "H1_DualSided_MountingPlate")
            self.assertFalse(o_flip["oracle_passed"])
            self.assertIn("ENTRY_DIR_MISMATCH", o_flip["reason"])


if __name__ == "__main__":
    unittest.main()
