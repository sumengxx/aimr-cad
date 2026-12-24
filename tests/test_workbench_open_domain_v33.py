"""Zero-COM regression suite for Level 1 Open-Domain v3.3.0 upgrades:
  1. GB/T 1095-2003 flat key table/check & GB 50017 fillet weld closed-form mechanics.
  2. 3 new single-part open-domain archetypes (motor_mount_l_plate, twin_rib_gusset_bracket,
     stepped_gear_blank_hub with GB/T 1095 keyway).
  3. 3 new multi-part open-domain assembly compilers (clevis_pin_hinge_assembly ±45°,
     motor_coupling_shaft_assembly 360°, linear_rail_slider_assembly linear Z stroke).
  4. AI multi-part assembly synthesis (Engine A) with strict Schema v2 + GB + kinematic gate
     and zero-quota local resilience fallback.
  5. End-to-end L1 routing non-collision, promote primary part of assembly to L2, M5 report/ZIP,
     and FastAPI REST round-trip.
"""

from __future__ import annotations

import json
from pathlib import Path
import site
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from fastapi.testclient import TestClient

import run_web
from assembly.kinematic_schema import validate_kinematic_spec
from core import engineering_materials as matlib
from core import workbench_case_design as case_design
from core import workbench_case_library as case_lib
from core import workbench_language_design as wld
from core import workbench_open_domain as open_domain
from core.schema import validate_instruction
from validation.engine import validate_compliance


class TestGB1095KeyAndFilletWeld(unittest.TestCase):
    def test_lookup_gb1095_standard_sizes(self):
        k20 = matlib.lookup_gb1095_key(20.0)
        self.assertTrue(k20["found"])
        self.assertEqual((k20["b_mm"], k20["h_mm"], k20["t1_shaft_mm"], k20["t2_hub_mm"]), (6.0, 6.0, 3.5, 2.8))
        k28 = matlib.lookup_gb1095_key(28.0)
        self.assertEqual((k28["b_mm"], k28["h_mm"], k28["t1_shaft_mm"], k28["t2_hub_mm"]), (8.0, 7.0, 4.0, 3.3))
        self.assertFalse(matlib.lookup_gb1095_key(4.0)["found"])
        self.assertFalse(matlib.lookup_gb1095_key(150.0)["found"])

    def test_check_flat_key_pass_and_overload_fail(self):
        ok = matlib.check_flat_key(28.0, 44.0, 120.0, hub_material_yield_mpa=355.0, key_type="A", min_sf=1.8)
        self.assertTrue(ok["applicable"])
        self.assertTrue(ok["passed"])
        self.assertGreater(ok["safety_factor"], 1.8)
        self.assertEqual(ok["key_spec"], "GB/T 1095 A8×7")

        fail = matlib.check_flat_key(12.0, 16.0, 220.0, hub_material_yield_mpa=235.0, key_type="A", min_sf=2.0)
        self.assertTrue(fail["applicable"])
        self.assertFalse(fail["passed"])
        self.assertLess(fail["safety_factor"], 2.0)

        oor = matlib.check_flat_key(3.0, 12.0, 10.0)
        self.assertFalse(oor["applicable"])
        self.assertFalse(oor["passed"])

    def test_check_fillet_weld_pass_and_overload_fail(self):
        ok = matlib.check_fillet_weld(
            8.0, 220.0, shear_force_n=6000.0, bending_moment_nmm=450000.0,
            section_arm_mm=80.0, electrode_yield_mpa=235.0, min_sf=2.0,
        )
        self.assertAlmostEqual(ok["throat_mm"], 5.6, places=2)
        self.assertTrue(ok["passed"])
        self.assertGreater(ok["safety_factor"], 2.0)

        fail = matlib.check_fillet_weld(
            3.0, 30.0, shear_force_n=25000.0, bending_moment_nmm=800000.0,
            section_arm_mm=20.0, electrode_yield_mpa=235.0, min_sf=2.0,
        )
        self.assertFalse(fail["passed"])
        self.assertLess(fail["safety_factor"], 2.0)


class TestExpandedSinglePartOpenDomain(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.sdir = Path(self._tmp.name) / "sessions"
        self.ddir = Path(self._tmp.name) / "designs"
        self.cdir = Path(self._tmp.name) / "custom"

    def tearDown(self):
        self._tmp.cleanup()

    def test_motor_mount_l_plate_end_to_end_with_weld_check(self):
        prompt = "设计一个立式步进电机双筋安装座，配 NEMA 23 止口 Ø38.5 mm，承受 1500 N 悬伸载荷，Q235B 钢，优先轻量化。"
        s = wld.create_language_session(prompt, synthesis_mode="local", sessions_dir=self.sdir, custom_dir=self.cdir)
        self.assertEqual(s["scheme_selection"]["case_id"], wld.OPEN_DOMAIN_CASE_ID)
        self.assertEqual(s["scheme_selection"]["archetype_id"], "motor_mount_l_plate")
        self.assertEqual(s["scheme_selection"]["route_kind"], "part")
        self.assertEqual(s["status"], "ready_to_optimize")

        out = wld.run_language_optimization(s["session_id"], max_rounds=2, sessions_dir=self.sdir, designs_dir=self.ddir, custom_dir=self.cdir)
        sess = out["session"]
        self.assertEqual(sess["status"], "optimized")
        self.assertEqual(sess["mechanical_status"], "not_run")
        self.assertFalse(sess["engineering_accepted"])
        self.assertIsNotNone(sess["final_summary"].get("weld_check"))
        self.assertTrue(sess["final_summary"]["weld_check"]["passed"])

        win = out["final_plan"]["candidates"][0]
        v = validate_instruction(win["instruction"])
        self.assertTrue(validate_compliance(v).ok)

    def test_twin_rib_gusset_bracket_end_to_end_with_weld_check(self):
        prompt = "设计一个双肋重型焊接支座，外形 130×96×110 mm，四角 M10 螺栓孔，承受 6000 N 悬臂载荷，45钢调质，安全系数至少 2.0。"
        s = wld.create_language_session(prompt, synthesis_mode="local", sessions_dir=self.sdir, custom_dir=self.cdir)
        self.assertEqual(s["scheme_selection"]["archetype_id"], "twin_rib_gusset_bracket")
        self.assertEqual(s["status"], "ready_to_optimize")

        out = wld.run_language_optimization(s["session_id"], max_rounds=2, sessions_dir=self.sdir, designs_dir=self.ddir, custom_dir=self.cdir)
        self.assertEqual(out["session"]["status"], "optimized")
        self.assertTrue(out["session"]["final_summary"]["weld_check"]["passed"])
        win = out["final_plan"]["candidates"][0]
        self.assertTrue(validate_compliance(validate_instruction(win["instruction"])).ok)

    def test_stepped_gear_blank_hub_end_to_end_with_gb1095_keyway(self):
        prompt = "设计一个带 GB/T 1095 平键槽的阶梯齿轮坯，外径 Ø110 mm，齿宽 24 mm，轴孔 Ø28 mm（H7/k6），传递扭矩 120 N·m，45钢调质，安全系数至少 2.0，优先轻量化。"
        s = wld.create_language_session(prompt, synthesis_mode="local", sessions_dir=self.sdir, custom_dir=self.cdir)
        self.assertEqual(s["scheme_selection"]["archetype_id"], "stepped_gear_blank_hub")
        self.assertEqual(s["status"], "ready_to_optimize")

        out = wld.run_language_optimization(s["session_id"], max_rounds=2, sessions_dir=self.sdir, designs_dir=self.ddir, custom_dir=self.cdir)
        sess = out["session"]
        self.assertEqual(sess["status"], "optimized")
        kc = sess["final_summary"]["key_check"]
        self.assertTrue(kc["applicable"])
        self.assertTrue(kc["passed"])
        self.assertEqual(kc["key_spec"], "GB/T 1095 A8×7")
        self.assertTrue(sess["final_summary"]["fit_check"]["computable"])

        win = out["final_plan"]["candidates"][0]
        feat_ids = [f["id"] for f in win["instruction"]["features"]]
        self.assertIn("C_KEY", feat_ids)
        self.assertTrue(validate_compliance(validate_instruction(win["instruction"])).ok)

        md = wld.render_m5_report_markdown(sess)
        self.assertIn("GB/T 1095 平键校核", md)
        self.assertIn("GB/T 1800 配合校核", md)


class TestOpenDomainMultiPartAssemblies(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.sdir = Path(self._tmp.name) / "sessions"
        self.ddir = Path(self._tmp.name) / "designs"
        self.cdir = Path(self._tmp.name) / "custom"

    def tearDown(self):
        self._tmp.cleanup()

    def test_routing_non_collision_between_builtin_single_and_open_assemblies(self):
        # 1. Existing single-part U-clevis MUST stay single-part u_clevis_bracket!
        r_single = wld._classify_route(
            "设计一个U型气缸双耳铰接支座，底板 100×60 mm、四角 M8 固定孔，立耳中心高 55 mm 各开 Ø16 销轴孔，承受 3000 N 拉力，45钢调质。"
        )
        self.assertEqual(r_single["route_kind"], "part")
        self.assertEqual(r_single["archetype_id"], "u_clevis_bracket")

        # 2. Existing built-in 6206 bearing assembly MUST stay bearing_shaft_support_assembly!
        r_builtin = wld._classify_route(
            "设计一套带 6206 轴承的立式支承座与传动轴 3 件总成，45钢调质，传递扭矩 50 N·m、径向力 3500 N。"
        )
        self.assertEqual(r_builtin["case_id"], "bearing_shaft_support_assembly")
        self.assertEqual(r_builtin["route_mode"], "case_library")

        # 3. Existing cantilever servo bracket MUST stay cantilever_mount_bracket!
        r_cant = wld._classify_route(
            "帮我设计一个壁挂式悬臂安装支座，用来承重 180 kg 的伺服电机，悬臂伸出 85 mm，用 6061 铝合金轻量化。"
        )
        self.assertEqual(r_cant["case_id"], "cantilever_mount_bracket")

    def _run_asm_e2e(self, prompt: str, expected_aid: str, expected_parts: int, expected_mates: int, expected_poses: int):
        s = wld.create_language_session(prompt, synthesis_mode="local", sessions_dir=self.sdir, custom_dir=self.cdir)
        self.assertEqual(s["scheme_selection"]["case_id"], wld.OPEN_DOMAIN_CASE_ID)
        self.assertEqual(s["scheme_selection"]["route_kind"], "assembly")
        self.assertEqual(s["scheme_selection"]["archetype_id"], expected_aid)
        self.assertEqual(s["status"], "ready_to_optimize")

        out = wld.run_language_optimization(s["session_id"], max_rounds=2, sessions_dir=self.sdir, designs_dir=self.ddir, custom_dir=self.cdir)
        sess = out["session"]
        self.assertEqual(sess["status"], "optimized")
        self.assertEqual(sess["open_domain_blueprint"]["kind"], "assembly")
        self.assertEqual(sess["mechanical_status"], "not_run")
        self.assertFalse(sess["engineering_accepted"])

        win = out["final_plan"]["candidates"][0]
        bundle = win["assembly_bundle"]
        self.assertEqual(len(bundle["parts"]), expected_parts)
        for pkey, pinstr in bundle["parts"].items():
            self.assertTrue(validate_compliance(validate_instruction(pinstr)).ok, f"{expected_aid}.{pkey} GB failed")
        tpl = bundle["assembly_template"]
        validate_kinematic_spec(tpl, source_dirs=[], check_files=False)
        self.assertEqual(len(tpl["mates"]), expected_mates)
        self.assertEqual(len(tpl["motion_poses"]), expected_poses)
        # Verify stackup checks are exact
        for sc in tpl.get("stackup_checks") or []:
            diff = abs(sum(sc["lhs_mm"]) - sum(sc["rhs_mm"]))
            self.assertLessEqual(diff, sc["tol_mm"], f"{expected_aid} stackup {sc['name']} diff={diff}")

        # Mock build + M5 Delivery ZIP + promote primary structural part to Level 2
        def fake_part_builder(instr, out_dir, **kwargs):
            out_dir = Path(out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            p = out_dir / f"{instr['name']}.sldprt"
            p.write_bytes(b"FAKE_SLDPRT")
            return {"ok": True, "sldprt": str(p), "volume_mm3": 10000.0}

        def fake_asm_runner(spec_path, out_dir, **kwargs):
            out_dir = Path(out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            asm = out_dir / "assembly.SLDASM"
            asm.write_bytes(b"FAKE_SLDASM")
            z = out_dir / "portable.zip"
            z.write_bytes(b"FAKE_ZIP")
            drw = out_dir / "assembly.SLDDRW"
            drw.write_bytes(b"FAKE_DRW")
            png = out_dir / "views.png"
            png.write_bytes(b"FAKE_PNG")
            return {
                "ok": True,
                "sldasm": str(asm),
                "zip": str(z),
                "slddrw": str(drw),
                "views_sheet": str(png),
                "volume_mm3": win["analysis"]["estimated_volume_mm3"],
                "dims_mm": win["analysis"]["envelope_mm"],
                "part_count": expected_parts,
                "mate_count": expected_mates,
                "motion_pose_count": expected_poses,
                "motion_max_pos_err_mm": 0.0,
                "interference_count": 0,
                "reopen_verified": True,
            }

        built = wld.build_language_optimal_design(
            sess["session_id"],
            sessions_dir=self.sdir,
            designs_dir=self.ddir,
            part_builder=fake_part_builder,
            assembly_runner=fake_asm_runner,
        )
        self.assertEqual(built["session"]["status"], "verified_native")
        self.assertEqual(built["session"]["mechanical_status"], "not_run")
        self.assertEqual(built["native_build"]["interference_count"], 0)

        prom = wld.promote_session_to_case_library(
            sess["session_id"],
            sessions_dir=self.sdir,
            designs_dir=self.ddir,
            custom_dir=self.cdir,
            project_root=Path(self._tmp.name),
        )
        self.assertIsNotNone(prom["session"]["promoted_case"]["promoted_part_key"])
        self.assertGreaterEqual(prom["session"]["promoted_case"]["parametric_var_count"], 1)

        zpath = wld.build_m5_delivery_zip(sess["session_id"], sessions_dir=self.sdir, designs_dir=self.ddir)
        with ZipFile(zpath, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("m5_design_report.md", names)
            self.assertIn("MANIFEST_SHA256.json", names)
            md = zf.read("m5_design_report.md").decode("utf-8")
            self.assertIn("多件总成子件清单", md)
            self.assertIn("运动学与无干涉扫掠", md)
        return out

    def test_clevis_pin_hinge_assembly_3part_swing(self):
        self._run_asm_e2e(
            "设计一套3件式U型双耳铰链机构总成（双耳支座+连杆叉头+销轴），销轴 Ø16 mm，双耳内距 28 mm，H7/g6 间隙配合，承受 4000 N 铰接拉力，45钢调质，优先轻量化。",
            "clevis_pin_hinge_assembly",
            expected_parts=3,
            expected_mates=4,
            expected_poses=7,
        )

    def test_motor_coupling_shaft_assembly_3part_360_with_key(self):
        out = self._run_asm_e2e(
            "设计一套3件式电机座-刚性联轴器-从动轴传动总成，配 NEMA 23 电机止口 Ø38.5 mm，轴径 Ø20 mm，传递扭矩 35 N·m、径向力 800 N，45钢调质，安全系数至少 2.0，优先轻量化。",
            "motor_coupling_shaft_assembly",
            expected_parts=3,
            expected_mates=4,
            expected_poses=9,
        )
        self.assertTrue(out["session"]["final_summary"]["key_check"]["passed"])
        self.assertTrue(out["session"]["final_summary"]["fit_check"]["computable"])

    def test_linear_rail_slider_assembly_2part_stroke(self):
        self._run_asm_e2e(
            "设计一套2件式精密直线导轨与滑块小车移动总成，导轨总长 180 mm，导轨宽 28 mm，有效行程 90 mm，承受 2000 N 垂直工作载荷，45钢调质，优先轻量化。",
            "linear_rail_slider_assembly",
            expected_parts=2,
            expected_mates=2,
            expected_poses=7,
        )

    def test_ai_multi_part_assembly_synthesis_and_quota_fallback(self):
        # 1. Valid mocked 2-part AI assembly blueprint passes all per-part + kinematic gates
        mock_ai_raw = {
            "concept_name": "AI 合成 2 件式定位块与滑块总成",
            "design_rationale": "AI 合成底板与上滑块贴合移动副。",
            "load_path_model": "linear_guideway_bearing",
            "motion_summary": "3 姿态沿 Z 平移",
            "parts": {
                "base_block": {
                    "version": "2.0", "unit": "mm", "name": "base_block",
                    "features": [{"id": "F1", "op": "extrude", "plane": "front",
                                  "profile": {"type": "rect", "x": 0, "y": 0, "w": 60, "h": 20}, "depth": 100}],
                },
                "top_slider": {
                    "version": "2.0", "unit": "mm", "name": "top_slider",
                    "features": [{"id": "F1", "op": "extrude", "plane": "front",
                                  "profile": {"type": "rect", "x": 10, "y": 20, "w": 40, "h": 18}, "depth": 40}],
                },
            },
            "assembly_template": {
                "name": "AI_Slider_Asm",
                "top_assembly": "assembly.SLDASM",
                "top_parts": [
                    {"alias": "base_block_1", "file": "base_block.sldprt", "fixed": True,
                     "pose": [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]},
                    {"alias": "top_slider_1", "file": "top_slider.sldprt", "fixed": False,
                     "pose": [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0.01, 1, 0, 0, 0]},
                ],
                "subassemblies": [],
                "mates": [
                    {"name": "M1_Top", "type": "coincident", "flip": True,
                     "a": {"component": "base_block_1", "kind": "plane", "origin_mm": [30, 20, 50], "axis": [0, 1, 0]},
                     "b": {"component": "top_slider_1", "kind": "plane", "origin_mm": [30, 20, 30], "axis": [0, -1, 0]}},
                ],
                "motion_poses": [
                    {"label": "z10", "driver": "top_slider_1",
                     "targets": {"base_block_1": [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0],
                                 "top_slider_1": [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0.01, 1, 0, 0, 0]},
                     "check_interference": True},
                    {"label": "z40", "driver": "top_slider_1",
                     "targets": {"base_block_1": [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0],
                                 "top_slider_1": [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0.04, 1, 0, 0, 0]},
                     "check_interference": True},
                ],
            },
            "sweep_vars": [{"part_key": "top_slider", "feature_id": "F1", "field": "depth", "bounds": [30, 60], "candidates": [34, 40, 48]}],
        }

        bp_ai = open_domain.synthesize_open_domain_blueprint(
            "设计2件式导轨滑块总成",
            {"loads": {"design_load_n": {"value": 1000.0}}, "meta": {"material_id": {"value": "45_QT"}}},
            archetype_hint="linear_rail_slider_assembly",
            synthesis_mode="ai",
            is_assembly=True,
            ai_caller=lambda _s, _u: (mock_ai_raw, "mock/test-asm-llm"),
        )
        self.assertEqual(bp_ai["synthesis_source"], "ai_llm")
        self.assertEqual(bp_ai["kind"], "assembly")
        rt = open_domain.build_open_domain_case_runtime(bp_ai)
        self.assertEqual(rt["kind"], "assembly")

        # 2. HTTP 429 quota error in auto mode falls back cleanly to local multi-part assembly compiler!
        calls = []
        def quota_fail(_s, _u):
            calls.append(1)
            raise RuntimeError("HTTP 429 quota exceeded")

        bp_fb = open_domain.synthesize_open_domain_blueprint(
            "设计3件式双耳铰链总成",
            {"loads": {"design_load_n": {"value": 3000.0}}, "meta": {"material_id": {"value": "45_QT"}}},
            archetype_hint="clevis_pin_hinge_assembly",
            synthesis_mode="auto",
            is_assembly=True,
            ai_caller=quota_fail,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(bp_fb["synthesis_source"], "local_parametric_compiler")
        self.assertEqual(bp_fb["kind"], "assembly")
        self.assertIn("429", bp_fb["ai_fallback_reason"])


class TestOpenDomainV33FastAPIRoundTrip(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_s = wld.DEFAULT_SESSIONS_DIR
        self._orig_d = case_design.DEFAULT_DESIGNS_DIR
        self._orig_c = case_lib.DEFAULT_CUSTOM_CASES_DIR
        wld.DEFAULT_SESSIONS_DIR = Path(self._tmp.name) / "sessions"
        case_design.DEFAULT_DESIGNS_DIR = Path(self._tmp.name) / "designs"
        case_lib.DEFAULT_CUSTOM_CASES_DIR = Path(self._tmp.name) / "custom"
        self.client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 50000))
        self.hdr = {"X-AIMR-AI-Settings": "1", "Origin": "http://127.0.0.1:8621"}

    def tearDown(self):
        wld.DEFAULT_SESSIONS_DIR = self._orig_s
        case_design.DEFAULT_DESIGNS_DIR = self._orig_d
        case_lib.DEFAULT_CUSTOM_CASES_DIR = self._orig_c
        self._tmp.cleanup()

    def test_rest_open_domain_assembly_and_promote(self):
        ex = self.client.get("/api/workbench/language-designs/examples", headers=self.hdr)
        self.assertEqual(ex.status_code, 200)
        ex_ids = {item["id"] for item in ex.json()["examples"]}
        self.assertTrue({"open_asm_clevis_hinge", "open_asm_motor_coupling", "open_asm_linear_slider", "open_stepped_gear_hub"}.issubset(ex_ids))

        r1 = self.client.post(
            "/api/workbench/language-designs",
            headers=self.hdr,
            json={
                "prompt": "设计一套3件式电机座-刚性联轴器-从动轴传动总成，配 NEMA 23 电机止口 Ø38.5 mm，轴径 Ø20 mm，传递扭矩 35 N·m、径向力 800 N，45钢调质。",
                "synthesis_mode": "local",
            },
        )
        self.assertEqual(r1.status_code, 200)
        sid = r1.json()["session"]["session_id"]
        self.assertEqual(r1.json()["session"]["scheme_selection"]["route_kind"], "assembly")

        r2 = self.client.post(
            f"/api/workbench/language-designs/{sid}/optimize",
            headers=self.hdr,
            json={"max_rounds": 2, "synthesis_mode": "local"},
        )
        self.assertEqual(r2.status_code, 200)
        sess = r2.json()["session"]
        self.assertEqual(sess["status"], "optimized")
        self.assertTrue(sess["final_summary"]["key_check"]["passed"])

        r3 = self.client.post(
            f"/api/workbench/language-designs/{sid}/promote-case",
            headers=self.hdr,
            json={},
        )
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.json()["session"]["promoted_case"]["promoted_part_key"], "motor_mount")

        r4 = self.client.get(f"/api/workbench/language-designs/{sid}/report?format=md", headers=self.hdr)
        self.assertEqual(r4.status_code, 200)
        self.assertIn("GB/T 1095 平键校核", r4.text)
        self.assertIn("多件总成子件清单", r4.text)


if __name__ == "__main__":
    unittest.main()
