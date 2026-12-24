"""R8.1–R8.4 Comprehensive Offline Tests (Hole Arrays, Unified AI Config, Drawing Completeness & Provenance, Delivery Consistency)."""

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

import run_web  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from core import (  # noqa: E402
    ai_protocol,
    drawing_planner,
    factory_release_pack,
    occ_acceptance,
    occ_builder,
    part_intake,
    part_task,
    project_store,
    workbench_ai_settings,
    workbench_drawings,
    workbench_language_design as lang,
    workbench_open_domain,
)


class _FakeHTTPResponse:
    def __init__(self, body: bytes, content_type: str = "application/json"):
        self._buf = io.BytesIO(body)
        self.headers = {"Content-Type": content_type}

    def read(self, n=-1):
        return self._buf.read(n)

    def readline(self, n=-1):
        return self._buf.readline(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestR8Upgrades(unittest.TestCase):
    # ------------------------------------------------------------------
    # R8.1: Ordinary hole groups, arrays & blueprint extraction
    # ------------------------------------------------------------------
    def test_r81_extracts_rect_grid_linear_array_counterbore_and_blueprint_groups(self):
        r_grid = occ_acceptance.extract_geometric_requirements(
            "做一个安装板 X 从 0 到 120，Y 从 0 到 70，Z 从 0 到 10；四角有 4 个 Ø8 通孔，横向孔距 96，纵向孔距 48。"
        )
        self.assertEqual(len(r_grid["expected_holes"]), 1)
        g = r_grid["expected_holes"][0]
        self.assertEqual(g["group_kind"], "rect_grid")
        self.assertEqual((g["count"], g["pitch_x_mm"], g["pitch_y_mm"], g["diameter_mm"]), (4, 96.0, 48.0, 8.0))

        r_lin = occ_acceptance.extract_geometric_requirements(
            "矩形条板沿 X 方向阵列 5 个 Ø6 盲孔深 8，间距 20。"
        )
        self.assertEqual(r_lin["expected_holes"][0]["group_kind"], "linear_array")
        self.assertEqual(r_lin["expected_holes"][0]["count"], 5)
        self.assertEqual(r_lin["expected_holes"][0]["pitch_mm"], 20.0)
        self.assertEqual(r_lin["expected_holes"][0]["array_axis"], "x")

        r_grp = occ_acceptance.extract_geometric_requirements("顶面打 6×Ø10 通孔。")
        self.assertEqual(r_grp["expected_holes"][0]["group_kind"], "hole_group")
        self.assertEqual(r_grp["expected_holes"][0]["count"], 6)

        bp = {
            "overall_bbox_mm": [120, 70, 10],
            "features_plan": [
                {"id": "H1", "op": "hole", "description": "四角 4×Ø8 通孔，横向孔距 96，纵向孔距 48", "sketch_notes": "Z 轴贯通"},
            ],
        }
        greq = drawing_planner.blueprint_to_geometry_requirements(bp)
        self.assertIsNotNone(greq)
        self.assertEqual(greq["expected_holes"][0]["group_kind"], "rect_grid")
        self.assertEqual(greq["expected_holes"][0]["count"], 4)

    # ------------------------------------------------------------------
    # R8.2: Unified AI config across ALL routes + runtime bug fixes
    # ------------------------------------------------------------------
    def test_r82_ollama_zero_key_and_custom_base_url_unified_across_all_entrypoints(self):
        with tempfile.TemporaryDirectory(prefix="aimr_r82_") as td:
            td_p = Path(td)
            store = workbench_ai_settings.AISettings(td_p / "ai.bin")
            tasks = part_task.TaskStore(td_p / "tasks")

            # 1. Save zero-key Ollama profile with custom loopback URL and fallback models
            prof = store.save("ollama", "qwen2.5vl:7b", None, base_url="http://127.0.0.1:11434", fallback_models=["llava:13b"])
            self.assertEqual(prof.provider, "ollama")
            self.assertEqual(prof.base_url, "http://127.0.0.1:11434/v1/chat/completions")

            # Verify open_domain._default_workbench_ai_caller works with zero-key Ollama & passes base_url/fallbacks
            captured_od = {}

            def _fake_complete_text(provider, model, auth, system, msg, **kw):
                captured_od.update(provider=provider, model=model, auth=auth, kw=kw)
                return {"ok": True}

            with patch.object(workbench_ai_settings, "AISettings", return_value=store), \
                    patch.object(part_intake, "complete_text_json", side_effect=_fake_complete_text):
                res, tag = workbench_open_domain._default_workbench_ai_caller("sys", "msg")
            self.assertEqual(res, {"ok": True})
            self.assertEqual(captured_od["provider"], "ollama")
            self.assertEqual(captured_od["kw"]["base_url"], "http://127.0.0.1:11434/v1/chat/completions")
            self.assertEqual(captured_od["kw"]["fallback_models"], ["llava:13b"])

            # Verify part_intake._complete_single omits Authorization header when key=="" AND catches JSON {"error": ...}
            seen_headers = []

            class _ErrOpener:
                def open(self, req, timeout=20):
                    seen_headers.append(dict(req.header_items()))
                    return _FakeHTTPResponse(json.dumps({"error": {"code": "rate_limit_exceeded", "message": "busy"}}).encode("utf-8"))

            with patch.object(part_intake, "build_opener", return_value=_ErrOpener()):
                with self.assertRaises(part_intake.ProviderError) as ctx:
                    part_intake._complete_single("ollama", "qwen2.5:7b", "", "sys", "hi", endpoint="http://127.0.0.1:11434/v1/chat/completions")
            self.assertEqual(ctx.exception.code, "rate_limit")
            self.assertNotIn("Authorization", seen_headers[0])

            # 2. Save custom gateway profile and verify HTTP routes hydrate base_url + fallback_models
            #    AND block custom host switch key exfiltration!
            store.save(
                "custom", "my-model", "Bearer sk-custom-secret-999",
                base_url="https://relay-a.example.com/v1",
                fallback_models=["backup-model"],
            )
            hdrs = {"X-AIMR-AI-Settings": "1", "Origin": "http://127.0.0.1:8621"}
            with patch.object(run_web, "_AI_SETTINGS", store), patch.object(run_web, "_TASKS", tasks):
                client = TestClient(run_web.app, base_url="http://127.0.0.1:8621", client=("127.0.0.1", 5052))
                env_res = client.get("/api/workbench/environment", headers=hdrs)
                self.assertEqual(env_res.status_code, 200)
                self.assertEqual(env_res.json()["ai"]["base_url"], "https://relay-a.example.com/v1/chat/completions")
                self.assertEqual(env_res.json()["ai"]["fallback_models"], ["backup-model"])

                # Attempting to hijack saved key to a different custom host via /api/llm MUST fail 422!
                hijack = client.post(
                    "/api/llm",
                    json={"text": "做一个安装板", "provider": "custom", "model": "my-model", "base_url": "https://evil-b.example.com/v1"},
                    headers=hdrs,
                )
                self.assertEqual(hijack.status_code, 422)

                # Part-task intake with saved custom profile forwards base_url & fallback_models cleanly!
                intake_seen = {}

                def _fake_rec(sentence, provider, model, auth, *, base_url=None, fallback_models=None):
                    intake_seen.update(provider=provider, model=model, auth=auth, base_url=base_url, fallbacks=fallback_models)
                    return part_task.PLATE

                with patch.object(part_intake, "recommend_family", side_effect=_fake_rec):
                    r_in = client.post(
                        "/api/part-tasks",
                        json={"text": "给小设备做个底座，长120毫米，宽70毫米。", "provider": "custom", "model": "my-model"},
                        headers=hdrs,
                    )
                self.assertEqual(r_in.status_code, 200, r_in.text)
                self.assertEqual(intake_seen["base_url"], "https://relay-a.example.com/v1/chat/completions")
                self.assertEqual(intake_seen["fallbacks"], ["backup-model"])

    # ------------------------------------------------------------------
    # R8.3: Drawing dimension completeness & parameter provenance ledger
    # ------------------------------------------------------------------
    def test_r83_drawing_completeness_and_parameter_provenance_management(self):
        # 1. Missing primary dimension in Stage-1 blueprint blocks modeling cleanly
        bp_missing = drawing_planner.normalize_blueprint({
            "part_name": "缺板厚零件",
            "unit": "mm",
            "missing_dimensions": ["底板总厚度未标注"],
            "view_chains": [
                {"axis": "X", "view": "主视", "segments": [100], "rule": "direct"},
                {"axis": "Y", "view": "俯视", "segments": [60], "rule": "direct"},
            ],
            "overall_bbox_mm": None,
            "features_plan": [],
        })
        comp = bp_missing["dimension_completeness"]
        self.assertFalse(comp["complete"])
        self.assertGreaterEqual(comp["missing_count"], 1)
        self.assertTrue(any("底板总厚度" in m for m in comp["missing_dimensions"]))

        # Verify plan_from_drawing pauses with DRAWING_DIMENSION_MISSING instead of guessing!
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), "white").save(buf, "PNG")
        with patch.object(drawing_planner, "extract_drawing_blueprint", return_value=bp_missing):
            planned = drawing_planner.plan_from_drawing(
                buf.getvalue(), provider="discovery", model="qwen3.8-27b", authorization="Bearer sk-test"
            )
        self.assertFalse(planned["l1_ok"])
        self.assertEqual(planned["instruction"]["features"], [])
        self.assertEqual(planned["l1_issues"][0]["code"], "DRAWING_DIMENSION_MISSING")
        self.assertFalse(planned["dimension_completeness"]["complete"])

        # 2. ai_protocol blocks inferred_dimensions & ai_inferred parameter_provenance
        proto = ai_protocol.run_modeling_protocol({
            "version": "2.0",
            "unit": "mm",
            "name": "GuessedPlate",
            "inferred_dimensions": ["板厚未标注，猜测 10 mm"],
            "features": [{"id": "B1", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 10}],
        })
        self.assertEqual(proto["status"], "clarify_required")
        self.assertTrue(any(b["code"] == "ai_inferred_dimension" for b in proto["clarify_blockers"]))

        card = ai_protocol.build_spec_confirmation_card(
            {
                "version": "2.0",
                "unit": "mm",
                "name": "InferredCard",
                "parameter_provenance": [{"parameter": "thickness", "value": 10, "origin": "ai_inferred"}],
                "features": [],
            },
            {"l1_ok": True, "compliance_ok": True, "schema_errors": []},
        )
        self.assertFalse(card["ready_to_build"])
        self.assertEqual(card["provenance"]["parameter_counts"]["ai_inferred"], 1)

        # 3. Language design tracks canonical provenance & revision trail across turns
        with tempfile.TemporaryDirectory(prefix="aimr_r83_lang_") as td:
            sdir = Path(td) / "sessions"
            s1 = lang.create_language_session("做一个壁挂悬臂支座，尽量轻一点。", sessions_dir=sdir)
            prov1 = s1["parameter_provenance"]
            self.assertGreater(prov1["missing_count"], 0)
            self.assertFalse(prov1["all_sources_traceable"])
            s2 = lang.answer_clarification(
                s1["session_id"],
                answer_text="承受 180 kg，伸出 85 mm，用 6061 铝合金",
                sessions_dir=sdir,
            )
            prov2 = s2["parameter_provenance"]
            self.assertGreaterEqual(prov2["counts"]["user_explicit"], 3)
            self.assertEqual(prov2["missing_count"], 0)
            self.assertTrue(prov2["all_sources_traceable"])

    # ------------------------------------------------------------------
    # R8.4: Delivery package integrity & SQLite version consistency
    # ------------------------------------------------------------------
    def test_r84_delivery_detects_unlisted_file_sidecar_drift_and_sqlite_tamper(self):
        with tempfile.TemporaryDirectory(prefix="aimr_r84_") as td:
            root = Path(td)
            (root / "output").mkdir(parents=True, exist_ok=True)
            with patch.dict(os.environ, {"AIMR_DATA_DIR": str(root)}, clear=False):
                proj = project_store.create_project("R84一致校验项目", process_type="cnc_machining", project_root=root)
                pid = proj["project_id"]
                instr = {
                    "version": "2.0",
                    "unit": "mm",
                    "name": "R84_Plate",
                    "features": [
                        {"id": "BASE", "op": "extrude", "plane": "front", "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}, "depth": 10},
                        {"id": "H1", "op": "hole", "on": "BASE.top", "positions": [[15, 15], [85, 15], [15, 45], [85, 45]], "diameter": 8, "through": True},
                    ],
                }
                br = occ_builder.build_part_occ(
                    instr,
                    requirements_text="安装板 X 从 0 到 100，Y 从 0 到 60，Z 从 0 到 10；四角 4 个 Ø8 通孔。",
                    project_root=root,
                )
                self.assertTrue(br["accepted"])
                ver = project_store.save_design_version(
                    pid,
                    instr,
                    requirements_text="安装板 X 从 0 到 100，Y 从 0 到 60，Z 从 0 到 10；四角 4 个 Ø8 通孔。",
                    build=br,
                    project_root=root,
                )
                manifest = factory_release_pack.build_version_delivery_package(
                    pid, ver["version"], auto_generate_drawings=True, run_step_brep_dfm=True, project_root=root
                )
                pkg_id = manifest["package_id"]

                # 1. Clean delivery passes both per-package and project-wide R8.4 consistency checks!
                chk_ok = factory_release_pack.verify_release_package_zip(pkg_id, project_root=root)
                self.assertTrue(chk_ok["ok"], chk_ok)
                self.assertTrue(chk_ok["version_consistency"]["checked"])
                self.assertTrue(chk_ok["version_consistency"]["consistent"])
                self.assertTrue(chk_ok["version_consistency"]["sidecar_matched"])
                self.assertTrue(chk_ok["version_consistency"]["sqlite_version_matched"])
                self.assertTrue(chk_ok["version_consistency"]["sqlite_artifact_matched"])

                proj_audit = factory_release_pack.verify_project_delivery_consistency(pid, project_root=root)
                self.assertTrue(proj_audit["ok"])
                self.assertEqual(proj_audit["passed_count"], 1)

                # 2. Inject an unlisted rogue file into the ZIP -> MUST FAIL (unlisted + sidecar + SQLite artifact drift!)
                zp = Path(manifest["zip_path"])
                with zipfile.ZipFile(zp, "a") as zf:
                    zf.writestr("06_DFM_Receipt/SNEAKY_EXTRA.txt", b"unauthorized")
                chk_bad = factory_release_pack.verify_release_package_zip(pkg_id, project_root=root)
                self.assertFalse(chk_bad["ok"])
                self.assertEqual(chk_bad["unlisted_files"], ["06_DFM_Receipt/SNEAKY_EXTRA.txt"])
                self.assertFalse(chk_bad["version_consistency"]["consistent"])
                self.assertFalse(chk_bad["version_consistency"]["sidecar_matched"])
                self.assertFalse(chk_bad["version_consistency"]["sqlite_artifact_matched"])

                proj_audit_bad = factory_release_pack.verify_project_delivery_consistency(pid, project_root=root)
                self.assertFalse(proj_audit_bad["ok"])
                self.assertEqual(proj_audit_bad["failed_count"], 1)


if __name__ == "__main__":
    unittest.main()
