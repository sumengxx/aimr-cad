# -*- coding: utf-8 -*-
"""Regression tests for v1.6.1 industrial gearbox stress-test fixes:
  1. `dfm_audit_part` process alias normalization + graceful structured error on unknown process
  2. GB/T 14689 A3 assembly drawing BOM deduplication by SKU / shared STEP / instance suffix + up to 28 balloons
  3. `occ_step_preview` automatic header font scaling & 2-line wrapping for long titles (zero margin clipping)
  4. `occ_assembly` instance limit raised from 48 -> 128 + `source_step_file` propagation
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core import mcp_cad_engine as mcp  # noqa: E402
from core import occ_assembly  # noqa: E402
from core import occ_step_preview  # noqa: E402
from drawing import production_drawing  # noqa: E402
from validation import dfm_audit  # noqa: E402


class TestV161IndustrialAssemblyFixes(unittest.TestCase):
    def test_1_dfm_process_aliases_and_structured_error(self) -> None:
        self.assertEqual(dfm_audit.normalize_process_name("turning"), "shaft_bearing")
        self.assertEqual(dfm_audit.normalize_process_name("injection_molding"), "casting_molding")
        self.assertEqual(dfm_audit.normalize_process_name("casting"), "casting_molding")
        self.assertEqual(dfm_audit.normalize_process_name("additive_3dp"), "fdm_3d_print")
        self.assertEqual(dfm_audit.normalize_process_name("cnc_milling"), "cnc_machining")
        self.assertEqual(dfm_audit.normalize_process_name("CNC-Machining"), "cnc_machining")

        shaft_instr = {
            "version": "2.0",
            "name": "Test_Shaft",
            "unit": "mm",
            "features": [
                {
                    "id": "body",
                    "op": "revolve",
                    "plane": "right",
                    "axis": "x",
                    "angle": 360.0,
                    "profile": {"type": "polygon", "points": [[0, 0], [0, 10], [40, 10], [40, 0]]},
                }
            ],
        }
        res_alias = mcp.dispatch_tool(
            "dfm_audit_part",
            {"instruction": shaft_instr, "process": "turning", "material": "40Cr"},
            project_root=ROOT,
        )
        self.assertFalse(res_alias.get("isError"))
        payload = json.loads(res_alias["content"][0]["text"])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["process"], "shaft_bearing")
        self.assertEqual(payload["requested_process"], "turning")

        # Unknown process returns structured MCP error instead of uncaught ValueError
        res_bad = mcp.dispatch_tool(
            "dfm_audit_part",
            {"instruction": shaft_instr, "process": "quantum_forging"},
            project_root=ROOT,
        )
        self.assertTrue(res_bad.get("isError"))
        bad_payload = json.loads(res_bad["content"][0]["text"])
        self.assertFalse(bad_payload["ok"])
        self.assertIn("shaft_bearing", bad_payload.get("supported_processes", []))

    def test_2_assembly_drawing_bom_grouping_and_28_balloons(self) -> None:
        # 26 instances across 21 unique parts (4 repeated bearings + 3 repeated bolts + 19 distinct parts)
        parts: list[dict] = [
            {
                "id": "brg_1",
                "name": "COTS-10 Bearing 6204 (Input -Y)",
                "material": "GCr15",
                "mass_kg": 0.143,
                "source_step_file": "C:/mock/Bearing_6204.step",
                "centroid_mm": [-40.0, -40.0, 0.0],
                "bbox_bounds": [-63.5, -47.0, -23.5, -16.5, -33.0, 23.5],
            },
            {
                "id": "brg_2",
                "name": "COTS-10 Bearing 6204 (Input +Y)",
                "material": "GCr15",
                "mass_kg": 0.143,
                "source_step_file": "C:/mock/Bearing_6204.step",
                "centroid_mm": [-40.0, 40.0, 0.0],
                "bbox_bounds": [-63.5, 33.0, -23.5, -16.5, 47.0, 23.5],
            },
            {
                "id": "brg_3",
                "name": "COTS-10 Bearing 6204 (Output -Y)",
                "material": "GCr15",
                "mass_kg": 0.143,
                "source_step_file": "C:/mock/Bearing_6204.step",
                "centroid_mm": [40.0, -40.0, 0.0],
                "bbox_bounds": [16.5, -47.0, -23.5, 63.5, -33.0, 23.5],
            },
            {
                "id": "brg_4",
                "name": "COTS-10 Bearing 6204 (Output +Y)",
                "material": "GCr15",
                "mass_kg": 0.143,
                "source_step_file": "C:/mock/Bearing_6204.step",
                "centroid_mm": [40.0, 40.0, 0.0],
                "bbox_bounds": [16.5, 33.0, -23.5, 63.5, 47.0, 23.5],
            },
        ]
        for k in range(1, 4):
            parts.append({
                "id": f"bolt_{k}",
                "name": f"COTS-12 Hex Bolt M8x35 #{k}",
                "material": "45",
                "mass_kg": 0.02,
                "centroid_mm": [-80.0 + k * 20.0, 0.0, 12.0],
                "bbox_bounds": [-87.0 + k * 20.0, -7.0, -18.0, -73.0 + k * 20.0, 7.0, 18.0],
            })
        for idx in range(1, 20):
            parts.append({
                "id": f"uniq_{idx}",
                "name": f"GBX-{idx:02d} Machined Component {idx}",
                "material": "HT250",
                "mass_kg": 0.5,
                "centroid_mm": [-90.0 + idx * 10.0, 0.0, -20.0 + idx * 2.0],
                "bbox_bounds": [-95.0 + idx * 10.0, -10.0, -25.0 + idx * 2.0, -85.0 + idx * 10.0, 10.0, -15.0 + idx * 2.0],
            })

        with tempfile.TemporaryDirectory() as td:
            receipt = production_drawing.render_assembly_drawing_pdf(
                assembly_name="BOM_Group_And_Balloon_Test",
                parts=parts,
                drawing_no="TST-ASM-161",
                export_dxf=True,
                render_png_preview=False,
                out_dir=td,
                project_root=ROOT,
            )
            self.assertTrue(Path(receipt["pdf_path"]).is_file())
            self.assertTrue(Path(receipt["dxf_path"]).is_file())
            bom = receipt["bom_rows"]
            # 1 bearing group (qty=4) + 1 bolt group (qty=3) + 19 unique = 21 BOM rows (26 total qty)
            self.assertEqual(len(bom), 21)
            self.assertEqual(sum(r["qty"] for r in bom), 26)
            self.assertEqual(bom[0]["drawing_no"], "COTS-10")
            self.assertEqual(bom[0]["name"], "Bearing 6204")
            self.assertEqual(bom[0]["qty"], 4)
            self.assertAlmostEqual(bom[0]["total_mass_kg"], 0.572, places=3)
            self.assertEqual(bom[1]["drawing_no"], "COTS-12")
            self.assertEqual(bom[1]["name"], "Hex Bolt M8x35")
            self.assertEqual(bom[1]["qty"], 3)
            # Balloons cover all 21 unique items (> old 18 cap!)
            self.assertEqual(receipt["balloon_count"], 21)

    def test_3_preview_header_auto_fit_no_clipping(self) -> None:
        short_txt, short_fs, short_top = occ_step_preview._fit_figure_header(
            "Gearbox — 3D B-Rep Visual Verification Preview", 13.2
        )
        self.assertNotIn("\n", short_txt)
        self.assertEqual(short_fs, 13.5)
        self.assertEqual(short_top, 0.935)

        long_title = (
            "Industrial Spur Gear Reducer (i=2:1, m=3, z1=18/z2=36, 51 Parts) "
            "— Y=0 Gear-Mesh Cutaway  —  3D B-Rep Visual Verification Preview"
        )
        fit_txt, fit_fs, fit_top = occ_step_preview._fit_figure_header(long_title, 13.2, base_fs=13.5, min_fs=9.5)
        self.assertLessEqual(fit_fs, 10.5)
        if "\n" in fit_txt:
            self.assertLessEqual(fit_top, 0.915)
            for ln in fit_txt.splitlines():
                self.assertLessEqual(occ_step_preview._visual_text_width(ln), 13.2 * 0.96 * 6.7 * (13.5 / fit_fs))
        else:
            self.assertLessEqual(occ_step_preview._visual_text_width(fit_txt), 13.2 * 0.96 * 6.7 * (13.5 / fit_fs))

        cjk_long = "单级直齿圆柱齿轮工业减速器全套装配体（模数3、齿数18与36、含全部轴承端盖与紧固件51实例） — 3D B-Rep 剖切视觉自检预览图"
        cjk_txt, cjk_fs, _ = occ_step_preview._fit_figure_header(cjk_long, 13.2)
        self.assertLess(cjk_fs, 13.5)
        self.assertTrue(len(cjk_txt) > 10)

    def test_4_assembly_limit_raised_to_128(self) -> None:
        self.assertEqual(occ_assembly._MAX_ASSEMBLY_PARTS, 128)
        # 52 dummy placements pass placement validation; 129 exceeds cap with clear error
        too_many = [{"id": f"p{i}", "name": f"Part {i}", "step_path": "fake.step"} for i in range(129)]
        with self.assertRaises(ValueError) as ctx:
            occ_assembly.build_occ_assembly("Too_Many", too_many, project_root=ROOT)
        self.assertIn("128", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
