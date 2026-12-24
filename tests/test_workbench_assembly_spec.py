"""Regression coverage for assembly intake, preflight and exported acceptance tasks."""

from collections import Counter
import tempfile
import unittest
from unittest.mock import patch

import run_web
from ai.assembly_spec import preview_assembly_spec, route_assembly_text
from core import part_task, workflow_runner
from fastapi.testclient import TestClient


class AssemblySpecTests(unittest.TestCase):
    def preview(self, **parameters):
        return preview_assembly_spec("cnc_feed_axis", parameters)

    def test_nominal_bom_mates_and_motion_tasks(self):
        preview = self.preview()
        self.assertTrue(preview["valid"])
        spec = preview["spec"]
        self.assertEqual(spec["native_execution"], "not_run")
        self.assertEqual(spec["geometry_source"]["binding"], "nominal_reference")
        self.assertEqual(len(spec["bom"]), 17)
        self.assertEqual([len(group["instances"]) for group in spec["groups"]], [17, 3, 12])
        instances = [item for group in spec["groups"] for item in group["instances"]]
        self.assertEqual(Counter(item["part_id"] for item in instances),
                         {part["part_id"]: part["quantity"] for part in spec["bom"]})
        bolts = next(part for part in spec["bom"] if part["part_id"] == "Socket_Bolt_M6")
        self.assertEqual(bolts["quantities_by_group"], {"stationary": 4, "moving_table": 4})
        ids = {item["id"] for item in instances}
        self.assertEqual(len(ids), 32)
        placements = {item["id"]: item["translation_in_group_mm"] for item in instances}
        self.assertEqual(placements["rail_left"], [-85, 55, 100])
        self.assertEqual(placements["carriage_rr"], [85, 55, 60])
        self.assertEqual(placements["stop_fl"], [-105.5, 57.5, 119.25])
        self.assertEqual(len(spec["mates"]), 5)
        for mate in spec["mates"]:
            self.assertTrue({mate["a"]["instance"], mate["b"]["instance"]} <= ids)
        limit = next(mate for mate in spec["mates"] if mate["type"] == "limit_distance")
        self.assertEqual((limit["min_mm"], limit["max_mm"]), (120, 390))
        parallel = next(mate for mate in spec["mates"] if mate["type"] == "parallel")
        self.assertEqual(parallel["a"]["origin_mm"][1], 0)
        self.assertEqual(parallel["b"]["origin_mm"][1], 110)
        self.assertEqual(spec["derived"]["full_stroke_turns"], 54)
        tasks = {task["id"]: task for task in spec["verification_tasks"]}
        self.assertEqual(tasks["motion_front"]["driver"]["target_angle_deg"], -9720)
        self.assertEqual(tasks["motion_rear"]["driver"]["target_angle_deg"], 9720)
        positions = [row["table_z_mm"] for row in tasks["sample_interference"]["positions"]]
        self.assertEqual(len(set(positions)), 13)
        self.assertEqual((min(positions), max(positions)), (225, 495))

    def test_height_mismatch_blocks_export_but_keeps_bom(self):
        preview = self.preview(nut_center_to_top_mm=26)
        self.assertFalse(preview["valid"])
        self.assertIsNone(preview["spec"])
        height = preview["checks"][0]
        self.assertEqual((height["lhs_mm"], height["rhs_mm"], height["error_mm"]), (85, 86, 1))
        self.assertEqual(len(preview["bom"]), 17)

    def test_travel_limits_and_positive_lead(self):
        bad = self.preview(travel_start_z_mm=125, travel_mid_z_mm=500)
        failures = {check["name"] for check in bad["checks"] if not check["passed"]}
        self.assertEqual(failures, {"travel_order", "carriage_on_rail", "nut_on_thread"})
        for lead in (0, -1, True, "5", float("inf")):
            with self.subTest(lead=lead):
                bad = self.preview(screw_lead_mm=lead)
                self.assertEqual(bad["checks"][0]["name"], "screw_lead_mm")
                self.assertIsNone(bad["spec"])
        with self.assertRaisesRegex(ValueError, "未知装配参数"):
            self.preview(accidental_parameter=1)

    def test_variant_recomputes_motion_and_requires_geometry_binding(self):
        spec = self.preview(screw_lead_mm=8, travel_mid_z_mm=350)["spec"]
        self.assertEqual(spec["geometry_source"]["binding"], "variant_requires_geometry_binding")
        self.assertEqual(spec["native_execution"], "not_run")
        self.assertEqual(spec["derived"]["full_stroke_turns"], 33.75)
        rear = next(task for task in spec["verification_tasks"] if task["id"] == "motion_rear")
        self.assertEqual(rear["driver"]["target_angle_deg"], 6525)
        self.assertEqual(rear["expect"]["return_to_z_mm"], 350)

    def test_text_intake_extracts_named_parameters_and_flags_unmapped_text(self):
        draft = route_assembly_text("生成 CNC 进给轴，导程改为 8 mm")
        self.assertEqual(draft["parameters"], {"screw_lead_mm": 8})
        self.assertFalse(draft["review_required"])
        for sentence in ("打开 CNC 进给轴，行程 400 mm", "挑战 04，导程 5 mm，导程 8 mm"):
            draft = route_assembly_text(sentence)
            self.assertTrue(draft["review_required"])
            self.assertEqual(draft["source_text"], sentence)
            self.assertEqual(draft["parameters"], {})
        self.assertIsNone(route_assembly_text("生成 CNC 进给轴用的法兰"))

    def test_stirling_preflight_reports_missing_dimensions_and_pending_motion(self):
        template = "stirling_crank_flywheel"
        result = preview_assembly_spec(template, {})
        self.assertIsNone(result["spec"])
        self.assertEqual(sum(part["quantity"] for part in result["bom"]), 10)
        self.assertEqual({row["name"] for row in result["checks"] if not row["passed"]},
                         {"cheek_width_mm", "rim_round_mm", "recess_round_mm"})
        self.assertEqual(len(result["mates_plan"]), 4)
        rotation = next(row for row in result["verification_plan"] if row["type"] == "rotation_samples")
        self.assertEqual(rotation["angles_deg"], list(range(0, 361, 30)))
        self.assertEqual(rotation["expected_orbit_radius_mm"], 24)
        fixture = {"cheek_width_mm": 24, "rim_round_mm": 2, "recess_round_mm": 2}
        rejected = preview_assembly_spec(template, fixture | {"rim_round_mm": 7.9, "recess_round_mm": 7.9})
        self.assertIsNone(rejected["spec"])
        self.assertFalse(rejected["checks"][-1]["passed"])
        spec = preview_assembly_spec(template, fixture)["spec"]
        self.assertEqual(spec["native_execution"], "not_run")
        self.assertEqual(spec["geometry_source"]["binding"], "variant_requires_geometry_binding")
        self.assertTrue(all("translation_in_group_mm" not in instance
                            for group in spec["groups"] for instance in group["instances"]))

    def test_http_composer_routes_cnc_and_preserves_parts(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory(dir=workflow_runner.ROOT / "output"))
        store = part_task.TaskStore(scratch)
        self.enterContext(patch.object(run_web, "_TASKS", store))
        client = self.enterContext(TestClient(run_web.app))
        draft = client.post("/api/workbench/intake", json={"text": "挑战 04，丝杠导程 8 mm"})
        self.assertEqual(draft.status_code, 200, draft.text)
        self.assertEqual(draft.json()["kind"], "assembly_template_draft")
        self.assertNotIn("task_id", draft.json())
        preview = client.post("/api/assembly-specs/preview", json={
            key: draft.json()[key] for key in ("template_id", "parameters")
        })
        self.assertEqual(preview.json()["spec"]["derived"]["full_stroke_turns"], 33.75)
        part = client.post("/api/workbench/intake", json={
            "text": "做一块安装板，长120，宽70，横向孔距96，纵向孔距48。",
        })
        self.assertEqual(part.status_code, 200, part.text)
        self.assertEqual(part.json()["question"]["field"], "thickness")
        self.assertEqual(client.get("/api/assembly-specs/templates").json()[0]["id"], "cnc_feed_axis")
        home_html = client.get("/").text
        self.assertIn("支持多页图册按件选页", home_html)
        self.assertIn("斯特林 2-02 装配预检", home_html)
        stirling_preview = client.post("/api/assembly-specs/preview", json={
            "template_id": "stirling_crank_flywheel", "parameters": {},
        })
        self.assertEqual(stirling_preview.status_code, 200)
        self.assertEqual(len(stirling_preview.json()["mates_plan"]), 4)

    def test_cycloidal_reducer_template_nominal_variant_blockers_and_routing(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory(dir=workflow_runner.ROOT / "output"))
        store = part_task.TaskStore(scratch)
        self.enterContext(patch.object(run_web, "_TASKS", store))
        client = self.enterContext(TestClient(run_web.app))
        templates = client.get("/api/assembly-specs/templates")
        self.assertEqual(templates.status_code, 200)
        ids = [item["id"] for item in templates.json()]
        self.assertIn("cycloidal_reducer", ids)

        # 1) Nominal Challenge 05 15:1 twin-disc cycloidal reducer passes all 6 checks
        res = client.post("/api/assembly-specs/preview", json={"template_id": "cycloidal_reducer", "parameters": {}})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertTrue(body["valid"], body["checks"])
        self.assertEqual(len(body["bom"]), 14)
        self.assertEqual(sum(len(g["instances"]) for g in body["groups"]), 43)
        self.assertEqual(len(body["groups"]), 5)
        self.assertEqual(body["derived"]["reduction_ratio"], 15)
        self.assertEqual(body["derived"]["output_angle_per_input_rev_deg"], -24.0)
        self.assertEqual(body["derived"]["disc_motion_hole_d_mm"], 11.3)
        self.assertEqual(body["derived"]["disc_front_z_range_mm"], [13.0, 21.0])
        self.assertEqual(body["derived"]["disc_rear_z_range_mm"], [27.0, 35.0])
        spec = body["spec"]
        self.assertEqual(spec["geometry_source"]["binding"], "nominal_reference")
        self.assertEqual(len(spec["mates"]), 11)
        self.assertEqual(len(spec["verification_tasks"][2]["positions"]), 25)

        # 2) Valid 17:1 variant (pin_count=18) updates ratio & marks variant binding
        var = client.post("/api/assembly-specs/preview", json={
            "template_id": "cycloidal_reducer",
            "parameters": {"pin_count": 18, "pin_pcd_mm": 116},
        })
        self.assertEqual(var.status_code, 200, var.text)
        vbody = var.json()
        self.assertTrue(vbody["valid"], vbody["checks"])
        self.assertEqual(vbody["derived"]["reduction_ratio"], 17)
        self.assertEqual(vbody["spec"]["geometry_source"]["binding"], "variant_requires_geometry_binding")

        # 3) Odd pin_count breaks twin-disc 180-deg symmetry
        odd = client.post("/api/assembly-specs/preview", json={
            "template_id": "cycloidal_reducer", "parameters": {"pin_count": 15},
        }).json()
        self.assertFalse(odd["valid"])
        self.assertIsNone(odd["spec"])
        self.assertFalse(next(c for c in odd["checks"] if c["name"] == "twin_disc_symmetry")["passed"])

        # 4) Excessive eccentricity triggers short-width / undercut failure
        undercut = client.post("/api/assembly-specs/preview", json={
            "template_id": "cycloidal_reducer", "parameters": {"eccentricity_mm": 3.2},
        }).json()
        self.assertFalse(undercut["valid"])
        self.assertFalse(next(c for c in undercut["checks"] if c["name"] == "no_undercut_curvature")["passed"])

        # 5) Thick disc overflows axial cavity
        overflow = client.post("/api/assembly-specs/preview", json={
            "template_id": "cycloidal_reducer", "parameters": {"disc_thickness_mm": 9.0},
        }).json()
        self.assertFalse(overflow["valid"])
        self.assertFalse(next(c for c in overflow["checks"] if c["name"] == "axial_cavity_stackup")["passed"])

        # 6) Text routing recognizes Challenge 05 & extracts parameters
        routed = run_web.assembly_spec.route_assembly_text("做一个双摆线盘针轮减速器，针齿数 18 个，偏心距 1.5 mm")
        self.assertIsNotNone(routed)
        self.assertEqual(routed["template_id"], "cycloidal_reducer")
        self.assertEqual(routed["parameters"]["pin_count"], 18.0)
        self.assertEqual(routed["parameters"]["eccentricity_mm"], 1.5)
        self.assertFalse(routed["review_required"])


if __name__ == "__main__":
    unittest.main()
