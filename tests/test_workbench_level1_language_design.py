"""Zero-COM automated tests for Level 1 (M5) Language-Driven Engineering Design."""

from __future__ import annotations

import hashlib
import json
import site
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from fastapi.testclient import TestClient

from core import workbench_case_design as case_design
from core import workbench_language_design as wld
import run_web


def _fake_part_builder(instr: dict, out_dir: Path, draw_part: bool = False) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = str(instr.get("name") or "part")
    sldprt = out_dir / f"{stem}.SLDPRT"
    stl = out_dir / f"{stem}.STL"
    views = out_dir / f"{stem}_views.png"
    sldprt.write_bytes(b"FAKE_SLDPRT_" + stem.encode("utf-8"))
    stl.write_bytes(b"solid fake\nendsolid fake\n")
    views.write_bytes(b"\x89PNG\r\n\x1a\nFAKE_PNG")
    slddrw = ""
    if draw_part:
        slddrw_p = out_dir / f"{stem}.SLDDRW"
        slddrw_p.write_bytes(b"FAKE_GB_A4_SLDDRW")
        slddrw = str(slddrw_p)
    return {
        "ok": True,
        "sldprt": str(sldprt),
        "stl": str(stl),
        "views_sheet": str(views),
        "slddrw": slddrw,
        "dims_mm": [105.0, 96.0, 90.0],
        "bodies": 1,
        "volume_mm3": 103400.0,
        "warnings": [],
        "elapsed_s": 0.42,
    }


def _fake_asm_runner(spec: dict, out_dir: Path, *, source_dirs=None, draw_assembly: bool = True) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    sldasm = out_dir / "assembly.SLDASM"
    views = out_dir / "assembly_views.png"
    zpath = out_dir / "assembly.zip"
    sldasm.write_bytes(b"FAKE_SLDASM_3PART")
    views.write_bytes(b"\x89PNG\r\n\x1a\nFAKE_ASM_PNG")
    zpath.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    slddrw = ""
    if draw_assembly:
        slddrw_p = out_dir / "assembly.SLDDRW"
        slddrw_p.write_bytes(b"FAKE_GB_A3_ASM_SLDDRW")
        slddrw = str(slddrw_p)
    return {
        "ok": True,
        "sldasm": str(sldasm),
        "views_sheet": str(views),
        "slddrw": slddrw,
        "zip": str(zpath),
        "dims_mm": [190.0, 102.0, 125.0],
        "mate_count": 4,
        "motion_pose_count": 9,
        "motion_max_pos_err_mm": 0.0,
        "interference_count": 0,
        "reopen_verified": True,
        "warnings": [],
        "elapsed_s": 1.25,
    }


class Level1LanguageEngineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.sdir = self.root / "sessions"
        self.ddir = self.root / "designs"

    def tearDown(self):
        self._tmp.cleanup()

    def test_servo_cantilever_unit_conversion_and_fine_grid_mass_reduction(self):
        ex = next(e for e in wld.LEVEL1_EXAMPLES if e["id"] == "servo_cantilever_bracket")
        sess = wld.create_language_session(ex["prompt"], sessions_dir=self.sdir)
        self.assertEqual(sess["status"], "ready_to_optimize")
        self.assertEqual(sess["scheme_selection"]["case_id"], "cantilever_mount_bracket")
        self.assertAlmostEqual(sess["confirmed_requirements"]["loads"]["vertical_load_n"]["value"], 1765.2, delta=0.5)
        self.assertEqual(sess["confirmed_requirements"]["meta"]["material_id"]["value"], "6061_T6")
        self.assertEqual(sess["confirmed_requirements"]["interface"]["arm_reach"]["value"], 85.0)
        self.assertEqual(sess["confirmed_requirements"]["limits"]["min_safety_factor"]["value"], 2.0)
        self.assertEqual(sess["confirmed_requirements"]["limits"]["max_deflection_mm"]["value"], 0.5)

        res = wld.run_language_optimization(sess["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir)
        s2 = res["session"]
        self.assertEqual(s2["status"], "optimized")
        self.assertEqual(len(s2["optimization_history"]), 2)
        self.assertLess(s2["final_summary"]["mass_improvement_pct"], -10.0)
        self.assertEqual(s2["mechanical_status"], "not_run")
        self.assertFalse(s2["engineering_accepted"])

    def test_motor_shaft_kw_rpm_to_torque_and_1mm_refinement(self):
        ex = next(e for e in wld.LEVEL1_EXAMPLES if e["id"] == "motor_drive_shaft_kw")
        sess = wld.create_language_session(ex["prompt"], sessions_dir=self.sdir)
        self.assertEqual(sess["status"], "ready_to_optimize")
        self.assertEqual(sess["scheme_selection"]["case_id"], "stepped_drive_shaft")
        # T = 9550 * 3 / 960 = 29.84 N·m
        self.assertAlmostEqual(sess["confirmed_requirements"]["loads"]["torque_nm"]["value"], 29.84, delta=0.05)

        res = wld.run_language_optimization(sess["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir)
        s2 = res["session"]
        self.assertEqual(s2["status"], "optimized")
        self.assertLess(s2["final_summary"]["mass_improvement_pct"], -3.0)

    def test_3part_6206_bearing_shaft_system_and_mocked_native_delivery_zip(self):
        ex = next(e for e in wld.LEVEL1_EXAMPLES if e["id"] == "shaft_bearing_system_6206")
        sess = wld.create_language_session(ex["prompt"], sessions_dir=self.sdir)
        self.assertEqual(sess["scheme_selection"]["case_id"], "bearing_shaft_support_assembly")
        self.assertEqual(sess["confirmed_requirements"]["interface"]["bearing_code"]["value"], "6206")

        res = wld.run_language_optimization(sess["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir)
        s2 = res["session"]
        self.assertEqual(s2["status"], "optimized")
        self.assertLess(s2["final_summary"]["mass_improvement_pct"], 0.0)

        built = wld.build_language_optimal_design(
            s2["session_id"],
            draw_assembly=True,
            sessions_dir=self.sdir,
            designs_dir=self.ddir,
            part_builder=_fake_part_builder,
            assembly_runner=_fake_asm_runner,
        )
        s3 = built["session"]
        self.assertEqual(s3["status"], "verified_native")
        self.assertTrue(s3["native_verification"]["ok"])
        self.assertEqual(s3["native_verification"]["part_count"], 3)
        self.assertEqual(s3["native_verification"]["mate_count"], 4)
        self.assertEqual(s3["mechanical_status"], "not_run")
        self.assertFalse(s3["engineering_accepted"])

        zpath = wld.build_m5_delivery_zip(s3["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir)
        self.assertTrue(zpath.is_file())
        with ZipFile(zpath, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("session.json", names)
            self.assertIn("m5_design_report.md", names)
            self.assertIn("MANIFEST_SHA256.json", names)
            manifest = json.loads(zf.read("MANIFEST_SHA256.json").decode("utf-8"))
            self.assertEqual(manifest["level"], "Level 1 (M5)")
            self.assertEqual(manifest["mechanical_status"], "not_run")
            self.assertFalse(manifest["engineering_accepted"])
            self.assertGreaterEqual(len(manifest["files"]), 3)
            for item in manifest["files"]:
                actual = hashlib.sha256(zf.read(item["path"])).hexdigest()
                self.assertEqual(actual, item["sha256"], f"SHA-256 mismatch on {item['path']}")

    def test_clarification_gate_blocks_premature_optimization_and_records_assumptions(self):
        ex = next(e for e in wld.LEVEL1_EXAMPLES if e["id"] == "incomplete_clarification_demo")
        sess = wld.create_language_session(ex["prompt"], sessions_dir=self.sdir)
        self.assertEqual(sess["status"], "needs_clarification")
        missing_keys = [q["key"] for q in sess["missing_questions"]]
        self.assertEqual(missing_keys, ["vertical_load_n", "arm_reach", "material_id"])

        with self.assertRaises(ValueError):
            wld.run_language_optimization(sess["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir)

        # Partial structured answer + explicit adoption of defaults for remaining
        s2 = wld.answer_clarification(
            sess["session_id"],
            answer_text="载荷 180 kg",
            structured_answers={"interface.arm_reach": "85"},
            confirm_defaults_for_remaining=True,
            sessions_dir=self.sdir,
        )
        self.assertEqual(s2["status"], "ready_to_optimize")
        self.assertEqual(s2["missing_questions"], [])
        self.assertEqual(len(s2["assumptions_confirmed"]), 1)
        self.assertEqual(s2["assumptions_confirmed"][0]["key"], "material_id")
        self.assertEqual(s2["assumptions_confirmed"][0]["origin"], "user_confirmed_assumption")

        res = wld.run_language_optimization(s2["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir)
        self.assertEqual(res["session"]["status"], "optimized")
        built = wld.build_language_optimal_design(
            s2["session_id"],
            draw_part=True,
            sessions_dir=self.sdir,
            designs_dir=self.ddir,
            part_builder=_fake_part_builder,
        )
        self.assertEqual(built["session"]["status"], "verified_native")
        self.assertTrue(built["native_build"]["slddrw_path"].endswith(".SLDDRW"))

    def test_infeasible_physics_control_refuses_silent_relaxation_and_blocks_build(self):
        ex = next(e for e in wld.LEVEL1_EXAMPLES if e["id"] == "infeasible_physics_control")
        sess = wld.create_language_session(ex["prompt"], sessions_dir=self.sdir)
        res = wld.run_language_optimization(sess["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir)
        s2 = res["session"]
        self.assertEqual(s2["status"], "infeasible")
        self.assertIsNone(s2["final_summary"])
        inf = s2["infeasibility_report"]
        self.assertIsNotNone(inf)
        self.assertIn("SAFETY_FACTOR_BELOW_LIMIT", inf["dominant_failure_codes"])
        self.assertIn("MASS_LIMIT_EXCEEDED", inf["dominant_failure_codes"])
        self.assertGreaterEqual(len(inf["relaxation_suggestions"]), 3)

        # Attempting to build an infeasible design must be refused
        with self.assertRaises(ValueError):
            wld.build_language_optimal_design(
                s2["session_id"],
                sessions_dir=self.sdir,
                designs_dir=self.ddir,
                part_builder=_fake_part_builder,
            )

    def test_open_domain_archetypes_optimize_and_promote_to_level2_library(self):
        cdir = self.root / "custom_cases"
        for eid in ("open_u_clevis", "open_pocketed_adapter", "open_pipe_clamp"):
            ex = next(e for e in wld.LEVEL1_EXAMPLES if e["id"] == eid)
            sess = wld.create_language_session(
                ex["prompt"], synthesis_mode="local", sessions_dir=self.sdir, custom_dir=cdir
            )
            self.assertEqual(sess["scheme_selection"]["route_mode"], "open_domain")
            self.assertEqual(sess["scheme_selection"]["case_id"], wld.OPEN_DOMAIN_CASE_ID)
            res = wld.run_language_optimization(
                sess["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir, custom_dir=cdir
            )
            s2 = res["session"]
            self.assertEqual(s2["status"], "optimized")
            self.assertEqual(s2["open_domain_blueprint"]["synthesis_source"], "local_parametric_compiler")
            self.assertLess(s2["final_summary"]["mass_improvement_pct"], -5.0)
            self.assertEqual(s2["mechanical_status"], "not_run")
            self.assertFalse(s2["engineering_accepted"])

            if eid == "open_u_clevis":
                prom = wld.promote_session_to_case_library(
                    s2["session_id"],
                    sessions_dir=self.sdir,
                    designs_dir=self.ddir,
                    custom_dir=cdir,
                    project_root=self.root,
                )
                rec = prom["promoted_case"]
                self.assertIn("id", rec)
                self.assertGreaterEqual(len(rec["parametric_vars"]), 1)
                self.assertEqual(prom["session"]["promoted_case"]["case_id"], rec["id"])

    def test_open_domain_clarification_chip_and_ai_dual_engine_with_429_fallback(self):
        # 1. Incomplete open-domain prompt triggers 3 missing questions
        sess = wld.create_language_session(
            "帮我设计一个U型双耳铰接支座，尽量轻一点",
            synthesis_mode="auto",
            sessions_dir=self.sdir,
        )
        self.assertEqual(sess["status"], "needs_clarification")
        self.assertEqual([q["key"] for q in sess["missing_questions"]], ["design_load_n", "material_id", "length_mm"])

        # Structured chip "120×80 mm" parses cleanly into length_mm=120 & width_mm=80
        s2 = wld.answer_clarification(
            sess["session_id"],
            answer_text="承受 2500 N 拉力",
            structured_answers={"meta.material_id": "45钢调质", "open_domain.length_mm": "120×80 mm"},
            sessions_dir=self.sdir,
        )
        self.assertEqual(s2["status"], "ready_to_optimize")
        self.assertEqual(s2["confirmed_requirements"]["open_domain"]["length_mm"]["value"], 120.0)
        self.assertEqual(s2["confirmed_requirements"]["open_domain"]["width_mm"]["value"], 80.0)

        # 2. AI synthesis succeeds (with 1-retry L1 repair check!)
        calls = {"n": 0}

        def fake_ai_retry(sys_p: str, user_p: str):
            calls["n"] += 1
            if calls["n"] == 1:
                return ({"concept_name": "bad", "base_instruction": {"version": "2.0", "features": []}}, "discovery/test")
            return ({
                "concept_name": "定制光电支架块",
                "design_rationale": "AI 按工况合成一体带孔托架",
                "load_path_model": "plate_bending",
                "critical_span_mm": 70,
                "critical_width_mm": 40,
                "thickness_var_key": "F1__depth",
                "base_instruction": {
                    "version": "2.0", "unit": "mm", "name": "定制托架",
                    "features": [
                        {"id": "F1", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 80}, "depth": 12},
                        {"id": "H1", "op": "hole", "plane": "front", "spec": "M8", "positions": [[15, 15], [105, 15], [15, 65], [105, 65]], "through": True},
                    ],
                },
                "sweep_vars": [{"feature_id": "F1", "field": "depth", "nested": None, "label": "板厚", "bounds": [6, 24], "candidates": [8, 12, 16]}],
            }, "discovery/kimi-k3.1-pro")

        res_ai = wld.run_language_optimization(
            s2["session_id"],
            synthesis_mode="auto",
            ai_caller=fake_ai_retry,
            sessions_dir=self.sdir,
            designs_dir=self.ddir,
        )
        self.assertEqual(calls["n"], 2)
        self.assertEqual(res_ai["session"]["status"], "optimized")
        self.assertEqual(res_ai["session"]["open_domain_blueprint"]["synthesis_source"], "ai_llm")

        # 3. HTTP 429 quota error triggers immediate 1-call seamless fallback to local compiler
        quota_calls = {"n": 0}

        def fake_ai_429(sys_p: str, user_p: str):
            quota_calls["n"] += 1
            raise RuntimeError("HTTP 429 quota exceeded")

        res_fb = wld.run_language_optimization(
            s2["session_id"],
            synthesis_mode="auto",
            ai_caller=fake_ai_429,
            sessions_dir=self.sdir,
            designs_dir=self.ddir,
        )
        self.assertEqual(quota_calls["n"], 1)
        self.assertEqual(res_fb["session"]["status"], "optimized")
        self.assertEqual(res_fb["session"]["open_domain_blueprint"]["synthesis_source"], "local_parametric_compiler")
        self.assertIn("429", res_fb["session"]["open_domain_blueprint"]["ai_fallback_reason"])

    def test_open_domain_infeasible_control_blocks_build(self):
        sess = wld.create_language_session(
            "设计一个U型双耳铰接支座，底板 100×60 mm，承受 90000 N 拉力，Q235B钢，安全系数至少 3.0，总质量不超过 0.3 kg",
            synthesis_mode="local",
            sessions_dir=self.sdir,
        )
        res = wld.run_language_optimization(sess["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir)
        self.assertEqual(res["session"]["status"], "infeasible")
        with self.assertRaises(ValueError):
            wld.build_language_optimal_design(
                sess["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir, part_builder=_fake_part_builder
            )


class Level1FastAPIEndpointTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._orig_sroot = wld.DEFAULT_SESSIONS_DIR
        self._orig_droot = case_design.DEFAULT_DESIGNS_DIR
        wld.DEFAULT_SESSIONS_DIR = self.root / "l1_sessions"
        case_design.DEFAULT_DESIGNS_DIR = self.root / "l2_designs"
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.hdr = {"X-AIMR-AI-Settings": "1", "Origin": "http://127.0.0.1:8621"}

    def tearDown(self):
        wld.DEFAULT_SESSIONS_DIR = self._orig_sroot
        case_design.DEFAULT_DESIGNS_DIR = self._orig_droot
        self._tmp.cleanup()

    def test_workbench_html_contains_level1_ui_hooks(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn("navLanguageDesign", html)
        self.assertIn("languageDesignWorkbench", html)
        self.assertIn("/workbench-static/language-design.js", html)
        self.assertIn("l1RouteMode", html)
        self.assertIn("l1SynthMode", html)
        self.assertIn("l1PromoteCaseBtn", html)
        self.assertIn("l1RunFeaBtn", html)
        self.assertIn("l1FeaRedesignBtn", html)
        self.assertIn("caseRunFeaBtn", html)
        self.assertIn("caseFeaRedesignBtn", html)
        self.assertIn("caseDiskBudgetHint", html)
        self.assertIn("v3.5", html)

    def test_full_rest_lifecycle_clarify_optimize_report_zip_and_infeasible_422(self):
        ex_resp = self.client.get("/api/workbench/language-designs/examples", headers=self.hdr)
        self.assertEqual(ex_resp.status_code, 200)
        self.assertGreaterEqual(len(ex_resp.json()["examples"]), 8)

        # 1. Incomplete prompt -> needs_clarification
        c_resp = self.client.post(
            "/api/workbench/language-designs",
            headers=self.hdr,
            json={"prompt": "帮我做一个壁挂悬臂支架，安装伺服电机，优先轻量化"},
        )
        self.assertEqual(c_resp.status_code, 200)
        sid = c_resp.json()["session"]["session_id"]
        self.assertEqual(c_resp.json()["session"]["status"], "needs_clarification")

        # Premature optimize -> 422
        bad_opt = self.client.post(
            f"/api/workbench/language-designs/{sid}/optimize",
            headers=self.hdr,
            json={"max_rounds": 2, "allow_assumptions": False},
        )
        self.assertEqual(bad_opt.status_code, 422)

        # 2. Clarify -> ready_to_optimize
        cl_resp = self.client.post(
            f"/api/workbench/language-designs/{sid}/clarify",
            headers=self.hdr,
            json={"answer_text": "承重 180 kg，悬臂伸出 85 mm，用 6061 铝合金，安全系数至少 2.0"},
        )
        self.assertEqual(cl_resp.status_code, 200)
        self.assertEqual(cl_resp.json()["session"]["status"], "ready_to_optimize")

        # 3. Optimize -> optimized
        opt_resp = self.client.post(
            f"/api/workbench/language-designs/{sid}/optimize",
            headers=self.hdr,
            json={"max_rounds": 3, "allow_assumptions": False},
        )
        self.assertEqual(opt_resp.status_code, 200)
        opt_data = opt_resp.json()
        self.assertEqual(opt_data["session"]["status"], "optimized")
        self.assertIsNotNone(opt_data["final_plan"])

        # 4. Get session, list sessions, download report (.md & .json) and delivery ZIP
        g_resp = self.client.get(f"/api/workbench/language-designs/{sid}", headers=self.hdr)
        self.assertEqual(g_resp.status_code, 200)
        self.assertEqual(g_resp.json()["session"]["session_id"], sid)

        list_resp = self.client.get("/api/workbench/language-designs", headers=self.hdr)
        self.assertEqual(list_resp.status_code, 200)
        self.assertTrue(any(r["session_id"] == sid for r in list_resp.json()["sessions"]))

        md_resp = self.client.get(f"/api/workbench/language-designs/{sid}/report?format=md")
        self.assertEqual(md_resp.status_code, 200)
        self.assertIn("等级 1 语言驱动工程设计验收报告（M5）", md_resp.text)

        js_resp = self.client.get(f"/api/workbench/language-designs/{sid}/report?format=json")
        self.assertEqual(js_resp.status_code, 200)
        self.assertEqual(js_resp.json()["session_id"], sid)

        zip_resp = self.client.get(f"/api/workbench/language-designs/{sid}/delivery-zip")
        self.assertEqual(zip_resp.status_code, 200)
        self.assertGreater(len(zip_resp.content), 400)

        # 5. Infeasible control -> optimize returns infeasible, build returns 422!
        inf_c = self.client.post(
            "/api/workbench/language-designs",
            headers=self.hdr,
            json={"prompt": "做一个壁挂悬臂支架，Q235B钢，垂直载荷 45000 N，悬臂伸出 140 mm，安全系数至少 3.0，总重不得超过 0.5 kg"},
        )
        inf_sid = inf_c.json()["session"]["session_id"]
        inf_opt = self.client.post(
            f"/api/workbench/language-designs/{inf_sid}/optimize",
            headers=self.hdr,
            json={"max_rounds": 3, "allow_assumptions": False},
        )
        self.assertEqual(inf_opt.status_code, 200)
        self.assertEqual(inf_opt.json()["session"]["status"], "infeasible")
        inf_build = self.client.post(
            f"/api/workbench/language-designs/{inf_sid}/build",
            headers=self.hdr,
            json={"draw_part": True, "draw_assembly": True},
        )
        self.assertEqual(inf_build.status_code, 422)

    def test_open_domain_rest_create_optimize_promote_and_report(self):
        from core import workbench_case_library as case_lib
        orig_cdir = case_lib.DEFAULT_CUSTOM_CASES_DIR
        case_lib.DEFAULT_CUSTOM_CASES_DIR = self.root / "custom_cases_api"
        try:
            c_resp = self.client.post(
                "/api/workbench/language-designs",
                headers=self.hdr,
                json={
                    "prompt": "做一个带减重腔的伺服电机过渡安装板，外形 140×100 mm，四角 M8 通孔，中心 Ø42 定位止口孔，沉槽深 6 mm，承重 150 kg，6061铝合金，安全系数至少 2.0，优先轻量化",
                    "route_mode": "auto",
                    "synthesis_mode": "local",
                },
            )
            self.assertEqual(c_resp.status_code, 200)
            sid = c_resp.json()["session"]["session_id"]
            self.assertEqual(c_resp.json()["session"]["scheme_selection"]["route_mode"], "open_domain")

            o_resp = self.client.post(
                f"/api/workbench/language-designs/{sid}/optimize",
                headers=self.hdr,
                json={"max_rounds": 3, "allow_assumptions": False, "synthesis_mode": "local"},
            )
            self.assertEqual(o_resp.status_code, 200)
            self.assertEqual(o_resp.json()["session"]["status"], "optimized")
            self.assertIsNotNone(o_resp.json()["session"]["open_domain_blueprint"])

            p_resp = self.client.post(
                f"/api/workbench/language-designs/{sid}/promote-case",
                headers=self.hdr,
                json={"title": "伺服减重过渡板_测试沉淀"},
            )
            self.assertEqual(p_resp.status_code, 200)
            self.assertIn("promoted_case", p_resp.json())

            md_resp = self.client.get(f"/api/workbench/language-designs/{sid}/report?format=md")
            self.assertEqual(md_resp.status_code, 200)
            self.assertIn("开放域合成引擎", md_resp.text)
            self.assertIn("已沉淀至等级 2 案例库", md_resp.text)
        finally:
            case_lib.DEFAULT_CUSTOM_CASES_DIR = orig_cdir


if __name__ == "__main__":
    unittest.main()
