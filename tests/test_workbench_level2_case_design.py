"""Zero-COM regression tests for Level 2 (M4) Case-Driven Engineering Design."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from core import engineering_materials as matlib
from core import workbench_case_design as cd
from core import workbench_case_library as lib
import run_web


class TestWorkbenchLevel2CaseDesign(unittest.TestCase):
    def test_engineering_materials_bolts_and_computable_fits(self):
        mats = matlib.list_materials()
        self.assertGreaterEqual(len(mats), 6)
        q235 = matlib.get_material("Q235B")
        self.assertEqual(q235["yield_mpa"], 235.0)
        self.assertTrue(q235["ductile"])
        ht250 = matlib.get_material("HT250")
        self.assertFalse(ht250["ductile"])

        bolt = matlib.check_bolt_group("M8", 4, "8.8", axial_total_n=8000.0, shear_total_n=2000.0, min_sf=1.8)
        self.assertAlmostEqual(bolt["stress_area_mm2"], 36.609, delta=0.1)
        self.assertEqual(bolt["clearance_hole_d_mm"], 9.0)
        self.assertTrue(bolt["passed"])

        # GB/T 1800.2 computable fit H7/h6 on Ø20 mm -> hole [+21, 0], shaft [0, -13] -> clearance [0, +34] um
        fit_ok = matlib.evaluate_hole_shaft_fit(20.0, "H7/h6")
        self.assertTrue(fit_ok["computable"])
        lo, hi = fit_ok["limit_clearance_mm"]["diametral"]
        self.assertAlmostEqual(lo, 0.0, places=6)
        self.assertAlmostEqual(hi, 0.034, places=6)

        # GB/T 1800.1-2020 Table 2 extended shaft fits on Ø20 mm:
        # H7/g6 -> [+7, +41] um (clearance); H7/k6 -> [-15, +19] um (transition); H7/s6 -> [-48, -14] um (interference)
        fit_g6 = matlib.evaluate_hole_shaft_fit(20.0, "H7/g6")
        self.assertTrue(fit_g6["computable"])
        self.assertEqual(fit_g6["classification"], "clearance")
        self.assertAlmostEqual(fit_g6["limit_clearance_mm"]["diametral"][0], 0.007, places=6)
        self.assertAlmostEqual(fit_g6["limit_clearance_mm"]["diametral"][1], 0.041, places=6)

        fit_k6 = matlib.evaluate_hole_shaft_fit(20.0, "H7/k6")
        self.assertTrue(fit_k6["computable"])
        self.assertEqual(fit_k6["classification"], "transition")
        self.assertAlmostEqual(fit_k6["limit_clearance_mm"]["diametral"][0], -0.015, places=6)
        self.assertAlmostEqual(fit_k6["limit_clearance_mm"]["diametral"][1], 0.019, places=6)

        fit_s6 = matlib.evaluate_hole_shaft_fit(20.0, "H7/s6")
        self.assertTrue(fit_s6["computable"])
        self.assertEqual(fit_s6["classification"], "interference")
        self.assertAlmostEqual(fit_s6["limit_clearance_mm"]["diametral"][0], -0.048, places=6)
        self.assertAlmostEqual(fit_s6["limit_clearance_mm"]["diametral"][1], -0.014, places=6)

        # Un-ingested shaft band u6 / hole band P7 must NEVER be fabricated!
        fit_missing = matlib.evaluate_hole_shaft_fit(20.0, "H7/u6")
        self.assertEqual(fit_missing["status"], "not_ingested")
        self.assertFalse(fit_missing["computable"])
        self.assertIn("u6", fit_missing["missing_bands"])

        kt_sharp = matlib.estimate_stress_concentration("stepped_shaft", fillet_r_mm=0.0, section_mm=25.0)
        kt_smooth = matlib.estimate_stress_concentration("stepped_shaft", fillet_r_mm=3.0, section_mm=25.0)
        self.assertGreater(kt_sharp["kt"], kt_smooth["kt"])
        self.assertGreaterEqual(kt_smooth["kt"], 1.15)

        # Volume extraction from core.builder _volume_m3 (in m^3) -> mm^3
        self.assertAlmostEqual(
            cd._extract_report_volume_mm3({"_volume_m3": 0.00013557622529600306}),
            135576.225296,
            places=3,
        )
        self.assertAlmostEqual(
            cd._extract_report_volume_mm3({"execution": {"result": {"volume_m3": 0.00015041668}}}),
            150416.68,
            places=2,
        )

    def test_all_five_builtin_cases_plan_pareto_and_refusal_controls(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            for cid in lib.BUILTIN_CASES:
                plan = cd.create_design_plan({"case_id": cid}, designs_dir=d)
                self.assertEqual(plan["status"], "candidates_ready", cid)
                s = plan["summary"]
                self.assertGreaterEqual(s["feasible_count"], 2, cid)
                self.assertGreaterEqual(s["rejected_count"], 1, f"{cid} should retain refusal control")
                self.assertGreaterEqual(s["pareto_count"], 1, cid)
                self.assertEqual(plan["mechanical_status"], "not_run")
                self.assertFalse(plan["engineering_accepted"])
                for cand in plan["candidates"]:
                    self.assertEqual(cand["geometry_status"], "planned")
                    self.assertEqual(cand["analytical_precheck_status"], "passed")
                    self.assertEqual(cand["mechanical_status"], "not_run")
                    self.assertFalse(cand["engineering_accepted"])
                    if cand["kind"] == "part":
                        self.assertTrue(cand["cad_gate"]["schema_ok"])
                        self.assertTrue(cand["cad_gate"]["compliance_ok"])
                        self.assertTrue(cand["cad_gate"]["l1_ok"])
                    else:
                        self.assertTrue(cand["cad_gate"]["all_ok"])
                        self.assertTrue(cand["cad_gate"]["assembly_spec_ok"])

    def test_applicability_matrix_rejects_mismatched_function_and_out_of_bounds(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            plan = cd.create_design_plan(
                {"function": "torque_transmission_shaft", "material_id": "45_QT"},
                designs_dir=d,
            )
            self.assertEqual(plan["source_case"]["id"], "stepped_drive_shaft")
            excluded = [r for r in plan["applicability_matrix"] if not r["applicable"]]
            self.assertEqual(len(excluded), len(lib.BUILTIN_CASES) - 1)
            self.assertTrue(all(any("FUNCTION_MISMATCH" in msg for msg in r["reasons"]) for r in excluded))

            oob = cd.create_design_plan(
                {"case_id": "coaxial_housing_shaft_assembly", "interface": {"bore_d": 999.0}},
                designs_dir=d,
            )
            self.assertEqual(oob["status"], "no_applicable_case")
            self.assertEqual(oob["candidates"], [])

    def test_frozen_ranking_modes_change_recommendation_deterministically(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            common = {
                "case_id": "cantilever_mount_bracket",
                "material_id": "Q235B",
                "variants": {"plate_t": [8.0, 12.0], "rib_t": [8.0]},
            }
            p_light = cd.create_design_plan({**common, "ranking_mode": "min_mass"}, designs_dir=d)
            p_safe = cd.create_design_plan({**common, "ranking_mode": "max_safety_factor"}, designs_dir=d)
            self.assertEqual(p_light["candidates"][0]["overrides"]["plate_t"], 8.0)
            self.assertEqual(p_safe["candidates"][0]["overrides"]["plate_t"], 12.0)
            md = cd.render_design_report_markdown(p_light)
            self.assertIn("等级 2 工程案例驱动设计报告", md)
            self.assertIn("案例库适用性审查矩阵", md)

    def test_mocked_native_build_measurement_and_external_fea_staleness_gate(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            plan = cd.create_design_plan(
                {
                    "case_id": "cantilever_mount_bracket",
                    "material_id": "Q235B",
                    "variants": {"plate_t": [8.0, 10.0], "rib_t": [8.0]},
                },
                designs_dir=d,
            )
            did = plan["design_id"]
            cid = plan["candidates"][0]["id"]
            est_vol = plan["candidates"][0]["analysis"]["estimated_volume_mm3"]

            rev_counter = {"n": 0}

            def fake_part_builder(instr, out_dir: Path):
                rev_counter["n"] += 1
                out_dir.mkdir(parents=True, exist_ok=True)
                p_file = out_dir / f"{instr['name']}.SLDPRT"
                p_file.write_bytes(f"FAKE_SLDPRT_REV_{rev_counter['n']}".encode("utf-8"))
                v_file = out_dir / "views_sheet.png"
                v_file.write_bytes(b"PNG_FAKE")
                return {
                    "ok": True,
                    "sldprt": str(p_file),
                    "stl": "",
                    "views_sheet": str(v_file),
                    "dims_mm": [101.8, 78.0, 90.0],
                    "bodies": 1,
                    "volume_mm3": est_vol * 1.001,
                    "warnings": [],
                    "elapsed_s": 1.23,
                }

            nb = cd.build_design_candidate(did, cid, designs_dir=d, part_builder=fake_part_builder)
            self.assertTrue(nb["ok"])
            self.assertAlmostEqual(nb["volume_error_pct"], 0.1, delta=0.05)

            # 1) Stale FEA (wrong SHA) -> mechanical_status == stale
            stale = cd.audit_candidate_external_fea(
                did, cid,
                {
                    "id": "fea_old",
                    "scope": "engineering",
                    "native_sha256": "0" * 64,
                    "material_id": "Q235B",
                    "load_signature": plan["load_signature"],
                    "solver_error": 0,
                    "mesh_converged": True,
                    "safety_factor": 3.0,
                },
                designs_dir=d,
            )
            self.assertEqual(stale["mechanical_status"], "stale")
            self.assertFalse(stale["engineering_accepted"])
            self.assertIn("MODEL_VERSION_MISMATCH_STALE", stale["issues"])

            # 2) Benchmark-only scope -> unverified, never engineering_accepted
            bench = cd.audit_candidate_external_fea(
                did, cid,
                {
                    "id": "fea_bench",
                    "scope": "benchmark",
                    "native_sha256": nb["native_sha256"],
                    "material_id": "Q235B",
                    "load_signature": plan["load_signature"],
                    "solver_error": 0,
                    "mesh_converged": True,
                    "safety_factor": 3.0,
                },
                designs_dir=d,
            )
            self.assertEqual(bench["mechanical_status"], "unverified")
            self.assertFalse(bench["engineering_accepted"])

            # 3) Matching engineering FEA -> passed & engineering_accepted
            ok_fea = cd.audit_candidate_external_fea(
                did, cid,
                {
                    "id": "fea_eng_v1",
                    "scope": "engineering",
                    "native_sha256": nb["native_sha256"],
                    "material_id": "Q235B",
                    "load_signature": plan["load_signature"],
                    "solver_error": 0,
                    "mesh_converged": True,
                    "max_stress_mpa": 52.0,
                    "safety_factor": 4.5,
                },
                designs_dir=d,
            )
            self.assertEqual(ok_fea["mechanical_status"], "passed")
            self.assertTrue(ok_fea["engineering_accepted"])

            # 4) Rebuild candidate with new geometry -> auto-invalidates old FEA to stale!
            nb2 = cd.build_design_candidate(did, cid, designs_dir=d, part_builder=fake_part_builder)
            self.assertNotEqual(nb2["native_sha256"], nb["native_sha256"])
            reloaded = cd.load_design_plan(did, designs_dir=d)
            cand_now = next(c for c in reloaded["candidates"] if c["id"] == cid)
            self.assertEqual(cand_now["mechanical_status"], "stale")
            self.assertFalse(cand_now["engineering_accepted"])

            # 5) Assembly candidate zero-COM build check
            asm_plan = cd.create_design_plan({"case_id": "coaxial_housing_shaft_assembly"}, designs_dir=d)
            asm_did = asm_plan["design_id"]
            asm_cid = asm_plan["candidates"][0]["id"]

            def fake_asm_runner(spec, out_dir: Path, *, source_dirs, draw_assembly=False):
                out_dir.mkdir(parents=True, exist_ok=True)
                asm_f = out_dir / "assembly.SLDASM"
                asm_f.write_bytes(b"FAKE_SLDASM")
                drw_f = out_dir / "assembly.slddrw"
                drw_f.write_bytes(b"FAKE_SLDDRW")
                return {
                    "ok": True,
                    "sldasm": str(asm_f),
                    "assembly_sha256": "",
                    "slddrw": str(drw_f) if draw_assembly else "",
                    "views_sheet": "",
                    "zip": "",
                    "dims_mm": [72.0, 72.0, 50.0],
                    "mate_count": 2,
                    "interference_count": 0,
                    "motion_pose_count": 9,
                    "motion_max_pos_err_mm": 0.0,
                    "reopen_verified": True,
                    "warnings": [],
                    "elapsed_s": 2.5,
                }

            asm_nb = cd.build_design_candidate(
                asm_did, asm_cid, draw_assembly=True, designs_dir=d,
                part_builder=fake_part_builder, assembly_runner=fake_asm_runner,
            )
            self.assertTrue(asm_nb["ok"])
            self.assertEqual(asm_nb["mate_count"], 2)
            self.assertEqual(asm_nb["motion_pose_count"], 9)
            self.assertEqual(asm_nb["interference_count"], 0)

    def test_web_api_case_library_custom_registration_plan_and_report_ui(self):
        client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        hdr = {"X-AIMR-AI-Settings": "1", "Origin": "http://127.0.0.1:8621"}

        html = client.get("/").text
        for marker in (
            "navCaseDesign", "caseDesignWorkbench", "advancedSaveCaseBtn",
            "caseBatchBuildBtn", "caseDeliveryZipLink", "caseDrawPart",
            "/workbench-static/case-design.js",
        ):
            self.assertIn(marker, html)

        with tempfile.TemporaryDirectory() as td:
            tmp_root = Path(td)
            with patch.object(lib, "DEFAULT_CUSTOM_CASES_DIR", tmp_root / "cases"), \
                 patch.object(cd, "DEFAULT_DESIGNS_DIR", tmp_root / "designs"):
                r_lib = client.get("/api/workbench/case-library", headers=hdr)
                self.assertEqual(r_lib.status_code, 200)
                snap = r_lib.json()
                self.assertEqual(len(snap["builtin_cases"]), 6)
                self.assertEqual(len(snap["materials"]), 6)
                self.assertGreaterEqual(len(snap["computable_fits"]), 12)

                # Register a custom verified part from Free Part Workshop
                r_reg = client.post(
                    "/api/workbench/case-library/register",
                    headers=hdr,
                    json={
                        "title": "自定义测试支架",
                        "function": "custom_mount",
                        "instruction": {
                            "version": "2.0",
                            "unit": "mm",
                            "name": "自定义测试支架",
                            "features": [
                                {"id": "F1", "op": "extrude", "plane": "front",
                                 "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}, "depth": 10},
                            ],
                        },
                    },
                )
                self.assertEqual(r_reg.status_code, 200, r_reg.text)
                self.assertTrue(r_reg.json()["id"].startswith("custom_"))

                # Create plan, fetch it, download MD & JSON report
                r_plan = client.post(
                    "/api/workbench/case-designs/plan",
                    headers=hdr,
                    json={"case_id": "bolted_flange_coupling", "ranking_mode": "balanced"},
                )
                self.assertEqual(r_plan.status_code, 200, r_plan.text)
                plan = r_plan.json()
                did = plan["design_id"]
                self.assertEqual(plan["status"], "candidates_ready")

                r_list = client.get("/api/workbench/case-designs", headers=hdr)
                self.assertEqual(r_list.status_code, 200)
                self.assertEqual(len(r_list.json()["designs"]), 1)

                r_md = client.get(f"/api/workbench/case-designs/{did}/report?format=md")
                self.assertEqual(r_md.status_code, 200)
                self.assertIn("可行候选方案对比矩阵", r_md.text)

                r_js = client.get(f"/api/workbench/case-designs/{did}/report?format=json")
                self.assertEqual(r_js.status_code, 200)
                self.assertEqual(r_js.json()["design_id"], did)

                r_zip = client.get(f"/api/workbench/case-designs/{did}/delivery-zip")
                self.assertEqual(r_zip.status_code, 200)
                self.assertGreater(len(r_zip.content), 200)

    def test_custom_parametric_sweep_three_part_assembly_batch_and_delivery_zip(self):
        from hashlib import sha256
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cdir = root / "custom_cases"
            ddir = root / "designs"

            rec = lib.register_custom_case(
                {
                    "title": "自定义可参变安装块",
                    "function": "custom_mount_block",
                    "material_id": "6061_T6",
                    "instruction": {
                        "version": "2.0",
                        "unit": "mm",
                        "name": "自定义可参变安装块",
                        "features": [
                            {"id": "F1", "op": "extrude", "plane": "front",
                             "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}, "depth": 10},
                            {"id": "H1", "op": "hole", "type": "simple", "on": "F1.top",
                             "diameter": 10, "positions": [[30, 20]], "through": True},
                        ],
                    },
                },
                custom_dir=cdir,
            )
            keys = [v["key"] for v in rec["parametric_vars"]]
            self.assertIn("F1__depth", keys)
            self.assertIn("F1__w", keys)
            self.assertIn("H1__diameter", keys)

            # Plan parametric sweep over custom registered case (16mm rejected by max_z_mm=12)
            cplan = cd.create_design_plan(
                {
                    "case_id": rec["id"],
                    "material_id": "6061_T6",
                    "variants": {"F1__depth": [8.0, 10.0, 16.0]},
                    "envelope": {"max_x_mm": 80.0, "max_y_mm": 60.0, "max_z_mm": 12.0},
                },
                designs_dir=ddir,
                custom_dir=cdir,
            )
            self.assertEqual(cplan["status"], "candidates_ready")
            self.assertEqual(cplan["summary"]["feasible_count"], 2)
            self.assertEqual(cplan["summary"]["rejected_count"], 1)
            self.assertIn("ENVELOPE_EXCEEDED", cplan["rejected"][0]["failure_codes"])

            def fake_part_builder(instr, out_dir: Path, *, draw_part=False):
                out_dir.mkdir(parents=True, exist_ok=True)
                pf = out_dir / f"{instr['name']}.SLDPRT"
                pf.write_bytes(f"PART_{instr['name']}".encode("utf-8"))
                vf = out_dir / "views_sheet.png"
                vf.write_bytes(b"PNG_VIEWS")
                df = out_dir / f"{instr['name']}.SLDDRW"
                if draw_part:
                    df.write_bytes(b"FAKE_SLDDRW")
                return {
                    "ok": True,
                    "sldprt": str(pf),
                    "stl": "",
                    "views_sheet": str(vf),
                    "slddrw": str(df) if draw_part else "",
                    "pdf": "",
                    "dims_mm": [60.0, 40.0, 10.0],
                    "bodies": 1,
                    "volume_mm3": 22000.0,
                    "warnings": [],
                    "elapsed_s": 0.5,
                }

            batch = cd.build_candidates_batch(
                cplan["design_id"],
                top_k=2,
                draw_part=True,
                designs_dir=ddir,
                part_builder=fake_part_builder,
            )
            self.assertEqual(len(batch["built"]), 2)
            self.assertEqual(len(batch["failed"]), 0)
            self.assertEqual(batch["plan"]["summary"]["native_passed_count"], 2)

            zpath = cd.build_delivery_zip(cplan["design_id"], designs_dir=ddir)
            with ZipFile(zpath, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("design_plan.json", names)
                self.assertIn("design_report.md", names)
                self.assertIn("MANIFEST_SHA256.json", names)
                manifest = __import__("json").loads(zf.read("MANIFEST_SHA256.json").decode("utf-8"))
                self.assertGreaterEqual(len(manifest["files"]), 8)
                for row in manifest["files"]:
                    self.assertEqual(sha256(zf.read(row["path"])).hexdigest(), row["sha256"])

            # 3-part bearing-pedestal-shaft assembly zero-COM end-to-end check
            aplan = cd.create_design_plan({"case_id": "bearing_shaft_support_assembly"}, designs_dir=ddir)
            self.assertEqual(aplan["status"], "candidates_ready")
            self.assertGreaterEqual(aplan["summary"]["feasible_count"], 2)
            self.assertGreaterEqual(aplan["summary"]["rejected_count"], 1)
            c0 = aplan["candidates"][0]
            self.assertEqual(c0["cad_gate"]["part_count"], 3)
            self.assertTrue(c0["cad_gate"]["all_ok"])

            def fake_asm_runner(spec, out_dir: Path, *, source_dirs, draw_assembly=False):
                out_dir.mkdir(parents=True, exist_ok=True)
                af = out_dir / "assembly.SLDASM"
                af.write_bytes(b"FAKE_3PART_ASM")
                df = out_dir / "assembly.slddrw"
                df.write_bytes(b"FAKE_3PART_DRW")
                return {
                    "ok": True,
                    "sldasm": str(af),
                    "assembly_sha256": "",
                    "slddrw": str(df) if draw_assembly else "",
                    "views_sheet": "",
                    "zip": "",
                    "dims_mm": [150.0, 92.0, 74.0],
                    "mate_count": len(spec["mates"]),
                    "interference_count": 0,
                    "motion_pose_count": len(spec["motion_poses"]),
                    "motion_max_pos_err_mm": 0.0,
                    "reopen_verified": True,
                    "warnings": [],
                    "elapsed_s": 1.2,
                }

            nb_asm = cd.build_design_candidate(
                aplan["design_id"],
                c0["id"],
                draw_assembly=True,
                designs_dir=ddir,
                part_builder=fake_part_builder,
                assembly_runner=fake_asm_runner,
            )
            self.assertTrue(nb_asm["ok"])
            self.assertEqual(nb_asm["part_count"], 3)
            self.assertEqual(set(nb_asm["part_builds"].keys()), {"pedestal", "bearing", "shaft"})
            self.assertEqual(nb_asm["mate_count"], 4)
            self.assertEqual(nb_asm["motion_pose_count"], 9)
            z_asm = cd.build_delivery_zip(aplan["design_id"], designs_dir=ddir)
            with ZipFile(z_asm, "r") as zf:
                names = zf.namelist()
                self.assertTrue(any("parts/pedestal_" in n for n in names))
                self.assertTrue(any("parts/bearing_" in n for n in names))
                self.assertTrue(any("parts/shaft_" in n for n in names))


if __name__ == "__main__":
    unittest.main()
