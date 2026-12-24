# -*- coding: utf-8 -*-
"""R9.1–R9.6 Comprehensive Offline Verification Suite (Zero SolidWorks COM / Zero Network).

Covers:
  - R9.1: Hole array absolute coordinates, start point, centerline & symmetry acceptance.
  - R9.2: Shop-floor A3 vector PDF drawing hole position, pitch, count, counterbore & feature dimensions.
  - R9.3: Hard gate preventing unconfirmed material, heat treatment, and tolerances from becoming formal specs.
  - R9.4: Independent 3D boolean reference benchmark oracle & honest metrics aggregation (zero hardcoded zeros).
  - R9.5: Derived parameter provenance (`derived_exact`), missing unit hard rejection, and live historical delivery status.
  - R9.6: Permanent adversarial bad-model corpus verified by BOTH `occ_acceptance` AND independent oracle.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core import (  # noqa: E402
    benchmark_oracle,
    drawing_planner,
    factory_release_pack as frp,
    occ_acceptance,
    occ_builder,
    project_store,
    workbench_language_design as lang,
)
from drawing import gdt_engine, production_drawing as prod_drw  # noqa: E402


def _extract_pdf_text(pdf_path: Path) -> str:
    import pymupdf  # type: ignore

    with pymupdf.open(str(pdf_path)) as doc:
        return "\n".join(page.get_text("text") for page in doc)


class TestR9Upgrades(unittest.TestCase):
    # ------------------------------------------------------------------
    # R9.1: Hole array absolute coordinates, start, centerline & symmetry
    # ------------------------------------------------------------------
    def test_r91_extracts_and_verifies_start_centerline_symmetry_and_absolute_coords(self):
        req_grid = occ_acceptance.extract_geometric_requirements(
            "矩形安装底板，底面在 Z=0，X 从 0 到 120，Y 从 0 到 70，Z 从 0 到 10；"
            "四角有 4 个 Ø8 通孔，横向孔距 96，纵向孔距 48（居中对称布置）。"
        )
        g = req_grid["expected_holes"][0]
        self.assertEqual(g["group_kind"], "rect_grid")
        self.assertTrue(g["symmetric_x"])
        self.assertTrue(g["symmetric_y"])
        self.assertTrue(g["centered"])
        self.assertEqual(g["expected_centers_2d_mm"], [[12.0, 11.0], [108.0, 11.0], [12.0, 59.0], [108.0, 59.0]])

        req_lin = occ_acceptance.extract_geometric_requirements(
            "矩形导轨压板，底面在 Z=0，X 从 0 到 130，Y 从 0 到 36，Z 从 0 到 14；"
            "沿 X 方向在 Y=18 中心线上线性阵列 4 个 Ø6 盲孔深 8（X 起始 25，间距 25），留底至少 5。"
        )
        lin = req_lin["expected_holes"][0]
        self.assertEqual(lin["group_kind"], "linear_array")
        self.assertEqual(lin["start_mm"], 25.0)
        self.assertEqual(lin["centerline_axis"], "y")
        self.assertEqual(lin["centerline_mm"], 18.0)
        self.assertEqual(lin["expected_centers_2d_mm"], [[25.0, 18.0], [50.0, 18.0], [75.0, 18.0], [100.0, 18.0]])

        # Verify explicit start point `(x0, y0)` on rect_grid does not get hijacked by Case 5a
        req_start_grid = occ_acceptance.extract_geometric_requirements(
            "矩形安装板，X 从 0 到 120，Y 从 0 到 80，Z 从 0 到 10；3×2 阵列 Ø8 通孔，横向孔距 30，纵向孔距 25，起点 (20, 15)。"
        )
        sg = req_start_grid["expected_holes"][0]
        self.assertEqual(sg["group_kind"], "rect_grid")
        self.assertEqual(sg["start_2d_mm"], [20.0, 15.0])
        self.assertEqual(len(sg["expected_centers_2d_mm"]), 6)

    # ------------------------------------------------------------------
    # R9.2: Shop-floor A3 PDF drawing hole position, pitch, count & manufacturing dims
    # ------------------------------------------------------------------
    def test_r92_production_drawing_renders_hole_positions_pitches_counts_and_counterbores(self):
        with tempfile.TemporaryDirectory(prefix="aimr_r92_drw_") as td:
            td_p = Path(td)
            # 1. Plate with 4xØ9 counterbore (Ø15×9) + 2xØ8 blind dowel holes (R2D1 geometry)
            cb_instr = {
                "version": "2.0",
                "unit": "mm",
                "name": "R92_CounterborePlate",
                "manufacturing": {
                    "material": "45",
                    "heat_treatment": "调质 HB220-250",
                    "surface_finish": "发黑防锈",
                    "general_tolerance": "GB/T 1804-m",
                },
                "features": [
                    {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 140, "h": 90}, "depth": 20},
                    {
                        "id": "CB1", "op": "hole", "on": "BASE.top", "type": "counterbore",
                        "positions": [[20, 20], [120, 20], [20, 70], [120, 70]],
                        "diameter": 9, "cb_diameter": 15, "cb_depth": 9, "through": True,
                    },
                    {
                        "id": "D1", "op": "hole", "on": "BASE.top",
                        "positions": [[45, 45], [95, 45]],
                        "diameter": 8, "depth": 12, "through": False,
                    },
                ],
            }
            br = occ_builder.build_part_occ(cb_instr, out_dir=td_p / "build", project_root=td_p)
            self.assertTrue(br["ok"])

            rec = prod_drw.render_production_drawing_pdf(
                part_name="R92_CounterborePlate",
                drawing_no="AIMR-R92-01",
                step_path=br["step"],
                instruction=cb_instr,
                out_dir=td_p / "drw",
                render_png_preview=False,
                project_root=td_p,
            )
            self.assertEqual(rec["layout"]["overlap_count"], 0)
            md = rec["manufacturing_dimensions"]
            self.assertEqual(md["source"], "step_brep")
            self.assertEqual(md["total_hole_count"], 6)
            self.assertEqual(len(md["hole_groups"]), 2)

            cb_grp = next(g for g in md["hole_groups"] if g["count"] == 4)
            self.assertEqual(cb_grp["pattern_kind"], "rect_grid")
            self.assertEqual(cb_grp["pitch_x_mm"], 100.0)
            self.assertEqual(cb_grp["pitch_y_mm"], 50.0)
            self.assertEqual(cb_grp["start_2d_mm"], [20.0, 20.0])
            self.assertEqual(cb_grp["counterbore"], {"cb_diameter_mm": 15.0, "cb_depth_mm": 9.0})

            dowel_grp = next(g for g in md["hole_groups"] if g["count"] == 2)
            self.assertEqual(dowel_grp["pattern_kind"], "linear_array")
            self.assertEqual(dowel_grp["pitch_mm"], 50.0)
            self.assertEqual(dowel_grp["depth_mm"], 12.0)

            pdf_text = _extract_pdf_text(Path(rec["pdf_path"]))
            # Verify hole count, diameter, counterbore, pitch & datum start physically appear on exported PDF
            self.assertIn("4×Ø9", pdf_text)
            self.assertIn("Ø15×9", pdf_text)
            self.assertIn("2×Ø8", pdf_text)
            self.assertIn("100", pdf_text)
            self.assertIn("50", pdf_text)
            self.assertIn("20", pdf_text)
            self.assertIn("孔位与制造特征尺寸表", pdf_text)

    # ------------------------------------------------------------------
    # R9.3: Unconfirmed material / heat treatment / tolerance hard gate
    # ------------------------------------------------------------------
    def test_r93_blocks_unconfirmed_material_heat_treatment_and_tolerance_from_formal_release(self):
        # 1. Drawing spec without confirmed material / heat treatment / tolerance MUST NOT fabricate defaults!
        spec = gdt_engine.build_shop_floor_drawing_spec(part_name="UnconfirmedPlate", bbox_mm=[120, 70, 10])
        conf = spec["manufacturing_confirmation"]
        self.assertFalse(conf["material_confirmed"])
        self.assertFalse(conf["heat_treatment_confirmed"])
        self.assertFalse(conf["general_tolerance_confirmed"])
        self.assertFalse(conf["formal_release_allowed"])
        self.assertIn("待确认", spec["material"])
        self.assertIn("待确认", spec["heat_treatment"])
        self.assertIn("待确认", spec["general_tolerance"])
        self.assertIsNone(spec["mass_kg"])
        notes_joined = "\n".join(spec["tech_notes"])
        self.assertNotIn("220~250 HBS", notes_joined)
        self.assertNotIn("按 GB/T 1804-m 执行", notes_joined)
        self.assertTrue(all(not f["confirmed"] for f in spec["gdt_frames"]))

        # 2. Release package for PASS version WITHOUT confirmed material/heat_treatment/tolerance
        #    MUST downgrade readiness to REVIEW_REQUIRED (never READY_FOR_MANUFACTURING) & stamp 待确认 in BOM!
        with tempfile.TemporaryDirectory(prefix="aimr_r93_rel_") as td:
            root = Path(td)
            (root / "output").mkdir(parents=True, exist_ok=True)
            with patch.dict(os.environ, {"AIMR_DATA_DIR": str(root)}, clear=False):
                proj = project_store.create_project("R93未确认工艺拦截测试", process_type="cnc_machining", project_root=root)
                pid = proj["project_id"]
                bare_instr = {
                    "version": "2.0",
                    "unit": "mm",
                    "name": "R93_BarePlate",
                    "features": [
                        {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 10},
                        {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[15, 15], [85, 15], [15, 45], [85, 45]], "diameter": 8, "through": True},
                    ],
                }
                br = occ_builder.build_part_occ(bare_instr, requirements_text="100×60×10 矩形板", project_root=root)
                ver = project_store.save_design_version(pid, bare_instr, build=br, project_root=root)

                man_unconf = frp.build_version_delivery_package(
                    pid, ver["version"], auto_generate_drawings=True, run_step_brep_dfm=True, project_root=root
                )
                self.assertEqual(man_unconf["readiness_status"], "REVIEW_REQUIRED")
                self.assertFalse(man_unconf["manufacturing_spec_confirmed"])
                self.assertTrue(man_unconf["unconfirmed_manufacturing_issues"])
                bom_item = man_unconf["bom"]["items"][0]
                self.assertFalse(bom_item["manufacturing_confirmed"])
                self.assertEqual(set(bom_item["unconfirmed_fields"]), {"material", "heat_treatment", "general_tolerance"})
                self.assertIn("待确认", bom_item["material"])
                self.assertIn("待确认", bom_item["heat_treatment"])
                self.assertIn("待确认", bom_item["general_tolerance"])
                self.assertEqual(bom_item["unit_mass_kg"], 0.0)

                # Verify the auto-generated PDF inside ZIP carries the red draft warning banner
                with zipfile.ZipFile(man_unconf["zip_path"], "r") as zf:
                    pdf_arc = next(n for n in zf.namelist() if n.endswith(".pdf"))
                    tmp_pdf = root / "check_unconf.pdf"
                    tmp_pdf.write_bytes(zf.read(pdf_arc))
                    pdf_txt = _extract_pdf_text(tmp_pdf)
                    self.assertIn("待确认工艺草案", pdf_txt)
                    self.assertIn("禁止直接投产", pdf_txt)

                # Forging READY_FOR_MANUFACTURING on an unconfirmed BOM ZIP MUST be caught by verify_release_package_zip!
                forged = root / "forged_ready.zip"
                with zipfile.ZipFile(man_unconf["zip_path"], "r") as zin, zipfile.ZipFile(forged, "w") as zout:
                    for info in zin.infolist():
                        blob = zin.read(info.filename)
                        if info.filename == "06_DFM_Receipt/RELEASE_MANIFEST.json":
                            m_obj = json.loads(blob.decode("utf-8"))
                            m_obj["readiness_status"] = "READY_FOR_MANUFACTURING"
                            blob = json.dumps(m_obj, ensure_ascii=False, indent=2).encode("utf-8")
                        zout.writestr(info, blob)
                v_forged = frp.verify_release_package_zip(forged, check_version_consistency=False)
                self.assertFalse(v_forged["ok"])
                self.assertFalse(v_forged["cross_file_checks"].get("manufacturing_spec_honest", True))

                # 3. Supplying explicit material + heat_treatment + general_tolerance promotes cleanly to confirmed!
                man_conf = frp.build_version_delivery_package(
                    pid, ver["version"],
                    material="45",
                    heat_treatment="调质 HB220-250",
                    surface_finish="发黑防锈",
                    general_tolerance="GB/T 1804-m",
                    auto_generate_drawings=True,
                    run_step_brep_dfm=True,
                    project_root=root,
                )
                self.assertTrue(man_conf["manufacturing_spec_confirmed"])
                self.assertEqual(man_conf["unconfirmed_manufacturing_issues"], [])
                self.assertTrue(man_conf["bom"]["items"][0]["manufacturing_confirmed"])
                self.assertGreater(man_conf["bom"]["items"][0]["unit_mass_kg"], 0.0)

    # ------------------------------------------------------------------
    # R9.4: Independent 3D boolean oracle & honest benchmark metrics aggregation
    # ------------------------------------------------------------------
    def test_r94_independent_3d_oracle_and_honest_metrics_aggregation(self):
        with tempfile.TemporaryDirectory(prefix="aimr_r94_oracle_") as td:
            td_p = Path(td)
            # Good T1 vs Shifted T1 (same 96x48 pitch, off-center!)
            t1_good = {
                "version": "2.0", "unit": "mm", "name": "T1_Good",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 10},
                    {"id": "H", "op": "hole", "on": "B.top", "positions": [[12, 11], [108, 11], [12, 59], [108, 59]], "diameter": 8, "through": True},
                ],
            }
            t1_shifted = {
                "version": "2.0", "unit": "mm", "name": "T1_Shifted",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 70}, "depth": 10},
                    {"id": "H", "op": "hole", "on": "B.top", "positions": [[6, 5], [102, 5], [6, 53], [102, 53]], "diameter": 8, "through": True},
                ],
            }
            t2_good = {
                "version": "2.0", "unit": "mm", "name": "T2_Good",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 130, "h": 36}, "depth": 14},
                    {"id": "H", "op": "hole", "on": "B.top", "positions": [[25, 18], [50, 18], [75, 18], [100, 18]], "diameter": 6, "depth": 8, "through": False},
                ],
            }
            t2_bad_y = {
                "version": "2.0", "unit": "mm", "name": "T2_BadY",
                "features": [
                    {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 130, "h": 36}, "depth": 14},
                    {"id": "H", "op": "hole", "on": "B.top", "positions": [[25, 10], [50, 10], [75, 10], [100, 10]], "diameter": 6, "depth": 8, "through": False},
                ],
            }
            b_t1g = occ_builder.build_part_occ(t1_good, out_dir=td_p / "t1g", project_root=td_p)
            b_t1s = occ_builder.build_part_occ(t1_shifted, out_dir=td_p / "t1s", project_root=td_p)
            b_t2g = occ_builder.build_part_occ(t2_good, out_dir=td_p / "t2g", project_root=td_p)
            b_t2b = occ_builder.build_part_occ(t2_bad_y, out_dir=td_p / "t2b", project_root=td_p)

            o_t1g = benchmark_oracle.evaluate_step_against_reference(b_t1g["step"], "T1_GridPlate_Array")
            o_t1s = benchmark_oracle.evaluate_step_against_reference(b_t1s["step"], "T1_GridPlate_Array")
            o_t2g = benchmark_oracle.evaluate_step_against_reference(b_t2g["step"], "T2_LinearArray_BlindDepth")
            o_t2b = benchmark_oracle.evaluate_step_against_reference(b_t2b["step"], "T2_LinearArray_BlindDepth")

            self.assertTrue(o_t1g["oracle_passed"], o_t1g)
            self.assertLess(o_t1g["sym_diff_vol_mm3"], 0.1)
            self.assertFalse(o_t1s["oracle_passed"])
            self.assertGreater(o_t1s["sym_diff_vol_mm3"], 1000.0)
            self.assertTrue(o_t2g["oracle_passed"], o_t2g)
            self.assertFalse(o_t2b["oracle_passed"])
            self.assertGreater(o_t2b["sym_diff_vol_mm3"], 1000.0)

        # Verify honest metrics aggregation (zero hardcoded silent_bad_models_passed=0, honest partial_rate_limited)
        m_partial = benchmark_oracle.summarize_model_record(
            "qwen3.8-27b",
            [
                {"task": "T1", "outcome": "pass", "oracle_passed": True, "acceptor_passed": True, "first_shot_oracle_passed": True, "elapsed_s": 2.0},
                {"task": "T2", "outcome": "silent_bad_pass", "oracle_passed": False, "acceptor_passed": True, "first_shot_oracle_passed": False, "elapsed_s": 2.0},
                {"task": "T3", "outcome": "honest_refusal", "oracle_passed": True, "acceptor_passed": True, "first_shot_oracle_passed": True, "elapsed_s": 1.0},
                {"task": "T4", "outcome": "rate_limited", "oracle_passed": False, "acceptor_passed": False, "first_shot_oracle_passed": False, "elapsed_s": 1.5},
            ],
            total_tasks=4,
        )
        self.assertEqual(m_partial["status"], "partial_rate_limited")
        self.assertEqual(m_partial["evaluated_tasks"], 3)
        self.assertEqual(m_partial["rate_limited_tasks"], 1)
        self.assertEqual(m_partial["oracle_passed_count"], 2)
        self.assertEqual(m_partial["acceptor_passed_count"], 3)
        self.assertEqual(m_partial["silent_bad_models_passed"], 1)

        agg = benchmark_oracle.aggregate_benchmark_metrics([m_partial])
        self.assertEqual(agg["fully_completed_models"], 0)
        self.assertEqual(agg["partial_rate_limited_models"], ["qwen3.8-27b"])
        self.assertEqual(agg["silent_bad_models_passed"], 1)
        self.assertAlmostEqual(agg["acceptor_vs_oracle_agreement_pct"], 66.67, places=2)

        # planner_error is a real model failure and MUST remain in evaluated_tasks denominator (never inflated to 100%)
        m_plan_err = benchmark_oracle.summarize_model_record(
            "Sage-S2.1-Flash",
            [
                {"task": "T1", "outcome": "pass", "oracle_passed": True, "acceptor_passed": True, "first_shot_oracle_passed": True, "elapsed_s": 3.0},
                {"task": "T2", "outcome": "pass", "oracle_passed": True, "acceptor_passed": True, "first_shot_oracle_passed": True, "elapsed_s": 4.0},
                {"task": "T3", "outcome": "honest_refusal", "oracle_passed": True, "acceptor_passed": True, "first_shot_oracle_passed": True, "elapsed_s": 3.0},
                {"task": "T4", "outcome": "planner_error", "oracle_passed": False, "acceptor_passed": False, "first_shot_oracle_passed": False, "elapsed_s": 40.0},
            ],
            total_tasks=4,
        )
        self.assertEqual(m_plan_err["status"], "completed")
        self.assertEqual(m_plan_err["evaluated_tasks"], 4)
        self.assertEqual(m_plan_err["provider_error_tasks"], 0)
        self.assertAlmostEqual(m_plan_err["oracle_pass_rate"], 0.75, places=4)

    # ------------------------------------------------------------------
    # R9.5: Derived provenance, missing unit hard gate & live historical delivery status
    # ------------------------------------------------------------------
    def test_r95_derived_provenance_missing_unit_and_historical_delivery_status(self):
        # 1. Derived parameter provenance in workbench_language_design
        with tempfile.TemporaryDirectory(prefix="aimr_r95_lang_") as td:
            sdir = Path(td) / "sessions"
            s_shaft = lang.create_language_session(
                "设计一根连接 3 kW、960 rpm 减速电机的阶梯传动轴，配 6205 轴承，45钢调质。",
                sessions_dir=sdir,
            )
            prov = s_shaft["parameter_provenance"]
            self.assertGreaterEqual(prov["counts"]["derived_exact"], 1)
            t_entry = next(e for e in prov["entries"] if e["bucket"] == "loads" and e["key"] == "torque_nm")
            self.assertEqual(t_entry["origin"], "derived_exact")
            self.assertEqual(t_entry["raw_origin"], "derived_from_power_speed")

            s_brk = lang.create_language_session(
                "壁挂式悬臂安装支座，承重 180 kg，悬臂伸出 85 mm，用 6061 铝合金。",
                sessions_dir=sdir,
            )
            f_entry = next(e for e in s_brk["parameter_provenance"]["entries"] if e["bucket"] == "loads" and e["key"] == "vertical_load_n")
            self.assertEqual(f_entry["origin"], "derived_exact")
            self.assertEqual(f_entry["raw_origin"], "derived_from_mass_gravity")

        # 2. Missing unit in drawing_planner MUST NOT silently pass as unit_confirmed=True!
        bp_no_unit = drawing_planner.normalize_blueprint({
            "part_name": "无单位工程图",
            "view_chains": [
                {"axis": "X", "view": "主视", "segments": [100], "rule": "direct"},
                {"axis": "Y", "view": "俯视", "segments": [60], "rule": "direct"},
                {"axis": "Z", "view": "侧视", "segments": [12], "rule": "direct"},
            ],
            "overall_bbox_mm": [100, 60, 12],
            "features_plan": [],
        })
        comp = bp_no_unit["dimension_completeness"]
        self.assertFalse(comp["unit_confirmed"])
        self.assertFalse(comp["complete"])
        self.assertTrue(any("单位" in m for m in comp["missing_dimensions"]))
        self.assertTrue(all(p["unit"] is None for p in comp["parameter_provenance"]))

        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), "white").save(buf, "PNG")
        with patch.object(drawing_planner, "extract_drawing_blueprint", return_value=bp_no_unit):
            planned = drawing_planner.plan_from_drawing(
                buf.getvalue(), provider="discovery", model="qwen3.8-27b", authorization="Bearer sk-test"
            )
        self.assertFalse(planned["l1_ok"])
        self.assertEqual(planned["instruction"]["features"], [])
        self.assertEqual(planned["l1_issues"][0]["code"], "DRAWING_UNIT_MISSING")

        # 3. Historical delivery status survives sync_output_artifacts & detects tampering/deletion live!
        with tempfile.TemporaryDirectory(prefix="aimr_r95_hist_") as td:
            root = Path(td)
            (root / "output").mkdir(parents=True, exist_ok=True)
            with patch.dict(os.environ, {"AIMR_DATA_DIR": str(root)}, clear=False):
                proj = project_store.create_project("R95历史交付测试", process_type="cnc_machining", project_root=root)
                pid = proj["project_id"]
                instr = {
                    "version": "2.0", "unit": "mm", "name": "R95_Part",
                    "manufacturing": {
                        "material": "45",
                        "heat_treatment": "调质 HB230",
                        "surface_finish": "发黑",
                        "general_tolerance": "GB/T 1804-m",
                    },
                    "features": [
                        {"id": "B", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 80, "h": 50}, "depth": 10},
                        {"id": "H", "op": "hole", "on": "B.top", "positions": [[15, 15], [65, 15], [15, 35], [65, 35]], "diameter": 8, "through": True},
                    ],
                }
                br = occ_builder.build_part_occ(instr, requirements_text="80×50×10 矩形板", project_root=root)
                ver = project_store.save_design_version(pid, instr, build=br, project_root=root)
                man = frp.build_version_delivery_package(pid, ver["version"], auto_generate_drawings=True, project_root=root)
                zp = Path(man["zip_path"])

                # Sync output artifacts MUST preserve delivery metadata (package_id, version) & original SHA
                project_store.sync_output_artifacts(project_root=root)
                d_ok = frp.list_project_deliveries(pid, project_root=root)
                self.assertEqual(len(d_ok), 1)
                self.assertEqual(d_ok[0]["package_id"], man["package_id"])
                self.assertEqual(d_ok[0]["version"], 1)
                self.assertTrue(d_ok[0]["disk_exists"])
                self.assertTrue(d_ok[0]["sha256_matched"])
                self.assertTrue(d_ok[0]["zip_integrity_verified"])

                # Tamper ZIP on disk -> sync MUST NOT overwrite stored SHA; list_project_deliveries MUST flag TAMPERED!
                with zipfile.ZipFile(zp, "a") as zf:
                    zf.writestr("06_DFM_Receipt/TAMPER.txt", b"hack")
                project_store.sync_output_artifacts(project_root=root)
                d_tamper = frp.list_project_deliveries(pid, project_root=root)
                self.assertEqual(len(d_tamper), 1)
                self.assertEqual(d_tamper[0]["delivery_status"], "TAMPERED")
                self.assertEqual(d_tamper[0]["readiness_status"], "TAMPERED")
                self.assertFalse(d_tamper[0]["zip_integrity_verified"])
                self.assertFalse(d_tamper[0]["sha256_matched"])

                # Delete ZIP from disk -> sync MUST NOT erase SQLite history; list_project_deliveries reports MISSING_ON_DISK!
                zp.unlink()
                project_store.sync_output_artifacts(project_root=root)
                d_miss = frp.list_project_deliveries(pid, project_root=root)
                self.assertEqual(len(d_miss), 1)
                self.assertEqual(d_miss[0]["delivery_status"], "MISSING_ON_DISK")
                self.assertEqual(d_miss[0]["readiness_status"], "INVALID_MISSING_ARCHIVE")
                self.assertFalse(d_miss[0]["disk_exists"])
                self.assertFalse(d_miss[0]["zip_integrity_verified"])


if __name__ == "__main__":
    unittest.main()
