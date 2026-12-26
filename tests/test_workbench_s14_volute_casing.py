# -*- coding: utf-8 -*-
"""Zero-COM regression tests for S14 Centrifugal Pump Volute Casing & Subtractive 3D Loft.

100% self-contained (zero dependency on gitignored `output/` directories) so GitHub Actions CI
runs identically on Linux and Windows.
"""

from __future__ import annotations

import math
from pathlib import Path
import sys
import tempfile
import unittest
from typing import Any

import gmsh

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from core import feature_layering, occ_builder, occ_section_slice, schema  # noqa: E402

R_IMP = 47.0
T_WALL = 6.5
THETA_START = 42.0
THETA_END = 360.0
R_IN_START = 7.5
R_IN_THROAT = 17.0
R_IN_DISCHARGE = 20.0


def _volute_station(th_deg: float) -> tuple[float, float, float, float, float, float]:
    u = max(0.0, min(1.0, (th_deg - THETA_START) / (THETA_END - THETA_START)))
    r_in = math.sqrt(R_IN_START ** 2 + (R_IN_THROAT ** 2 - R_IN_START ** 2) * u)
    rc = (R_IMP - 2.0) + r_in
    rad = math.radians(th_deg)
    c, s = math.cos(rad), math.sin(rad)
    du_drad = 180.0 / (math.pi * (THETA_END - THETA_START))
    dr_drad = 0.5 * (R_IN_THROAT ** 2 - R_IN_START ** 2) * du_drad / max(r_in, 1e-6)
    dx_drad = dr_drad * c - rc * s
    dy_drad = dr_drad * s + rc * c
    tl = math.hypot(dx_drad, dy_drad) or 1.0
    return rc, r_in, rc * c, rc * s, dx_drad / tl, dy_drad / tl


def _make_unified_volute_diffuser_sections(
    *,
    radius_offset: float,
    x_exit: float = 78.0,
    x_p1: float = 74.5,
    end_y: float = 72.0,
    step_mm: float = 12.0,
) -> list[dict[str, Any]]:
    dense_spiral: list[tuple[float, float, float, float, float]] = []
    for k in range(401):
        th = THETA_START + (THETA_END - THETA_START) * (k / 400.0)
        _rc, r_in, cx, cy, tx, ty = _volute_station(th)
        dense_spiral.append((cx, cy, tx, ty, r_in))

    _rc_e, _r_e, cx_e, cy_e, tx_e, ty_e = _volute_station(THETA_END)
    p0 = (cx_e, cy_e)
    p1 = (0.5 * (cx_e + 20.0 * tx_e) + 0.5 * x_p1, 22.0)
    p2 = (x_exit, 46.0)
    p3 = (x_exit, end_y)
    dense_bend: list[tuple[float, float, float, float, float]] = []
    for k in range(1, 201):
        t = k / 200.0
        mt = 1.0 - t
        x = mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
        y = mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
        dx = 3 * mt**2 * (p1[0] - p0[0]) + 6 * mt * t * (p2[0] - p1[0]) + 3 * t**2 * (p3[0] - p2[0])
        dy = 3 * mt**2 * (p1[1] - p0[1]) + 6 * mt * t * (p2[1] - p1[1]) + 3 * t**2 * (p3[1] - p2[1])
        dl = math.hypot(dx, dy) or 1.0
        r_in = R_IN_THROAT + (R_IN_DISCHARGE - R_IN_THROAT) * max(0.0, min(1.0, y / 120.0))
        dense_bend.append((x, y, dx / dl, dy / dl, r_in))

    dense = dense_spiral + dense_bend
    cum = [0.0]
    for k in range(1, len(dense)):
        cum.append(cum[-1] + math.hypot(dense[k][0] - dense[k - 1][0], dense[k][1] - dense[k - 1][1]))
    total_len = cum[-1]
    n_pts = max(12, min(50, int(round(total_len / step_mm)) + 1))
    secs: list[dict[str, Any]] = []
    for i in range(n_pts):
        target_s = total_len * (i / (n_pts - 1))
        idx = 0
        while idx < len(cum) - 1 and cum[idx] < target_s:
            idx += 1
        x, y, tx, ty, r_in = dense[idx]
        secs.append({
            "origin": [round(x, 4), round(y, 4), 0.0],
            "normal": [round(tx, 6), round(ty, 6), 0.0],
            "u_axis": [0.0, 0.0, 1.0],
            "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(r_in + radius_offset, 4)},
        })
    return secs


def _build_volute_instruction(*, pinched_tongue: bool = False) -> dict[str, Any]:
    x_exit = 78.0
    x_p1 = 74.5
    r_in_y72 = R_IN_THROAT + (R_IN_DISCHARGE - R_IN_THROAT) * (72.0 / 120.0)
    return {
        "version": "2.0",
        "unit": "mm",
        "name": "S14_Volute_Pinched" if pinched_tongue else "S14_Volute_Test",
        "features": [
            {
                "id": "F01_DRUM",
                "op": "extrude",
                "plane": "front",
                "start_offset": -24.0,
                "depth": 48.0,
                "merge": False,
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 54.5},
            },
            {
                "id": "F02_VOLUTE_OUT",
                "op": "loft",
                "oriented": True,
                "ruled": False,
                "merge": True,
                "sections": _make_unified_volute_diffuser_sections(
                    radius_offset=T_WALL, x_exit=x_exit, x_p1=x_p1, end_y=72.0, step_mm=14.0
                ),
            },
            {
                "id": "F03_DIFFUSER_OUT",
                "op": "loft",
                "oriented": True,
                "ruled": True,
                "merge": True,
                "sections": [
                    {
                        "origin": [x_exit, 71.5, 0.0],
                        "normal": [0.0, 1.0, 0.0],
                        "u_axis": [0.0, 0.0, 1.0],
                        "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(r_in_y72 + T_WALL - 0.02, 4)},
                    },
                    {
                        "origin": [x_exit, 112.0, 0.0],
                        "normal": [0.0, 1.0, 0.0],
                        "u_axis": [0.0, 0.0, 1.0],
                        "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(R_IN_DISCHARGE + T_WALL, 4)},
                    },
                ],
            },
            {
                "id": "F04_SUCTION_NECK",
                "op": "loft",
                "plane": "front",
                "ruled": True,
                "merge": True,
                "sections": [
                    {"offset": 20.0, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 36.0}},
                    {"offset": 56.0, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 33.0}},
                ],
            },
            {
                "id": "F05_SUCTION_RIB_0",
                "op": "rib",
                "plane": "top",
                "start_offset": 0.0,
                "thickness": 6.0,
                "side": "both",
                "points": [[28.0, -54.0], [35.0, -54.0], [53.0, -18.0], [53.0, -12.0], [28.0, -12.0]],
            },
            {
                "id": "F06_SUCTION_RIB_PAT",
                "op": "pattern",
                "type": "circular",
                "source": ["F05_SUCTION_RIB_0"],
                "count": 6,
                "angle": 360.0,
                "axis": "z",
                "center": [0.0, 0.0],
            },
            {
                "id": "F07_VOLUTE_CUT",
                "op": "loft",
                "mode": "cut",
                "oriented": True,
                "ruled": False,
                "sections": _make_unified_volute_diffuser_sections(
                    radius_offset=0.0,
                    x_exit=x_exit,
                    x_p1=(38.0 if pinched_tongue else x_p1),
                    end_y=72.0,
                    step_mm=14.0,
                ),
            },
            {
                "id": "F08_DIFFUSER_CUT",
                "op": "loft",
                "mode": "cut",
                "oriented": True,
                "ruled": True,
                "sections": [
                    {
                        "origin": [x_exit, 71.0, 0.0],
                        "normal": [0.0, 1.0, 0.0],
                        "u_axis": [0.0, 0.0, 1.0],
                        "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(r_in_y72, 4)},
                    },
                    {
                        "origin": [x_exit, 114.0, 0.0],
                        "normal": [0.0, 1.0, 0.0],
                        "u_axis": [0.0, 0.0, 1.0],
                        "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(R_IN_DISCHARGE + 0.1, 4)},
                    },
                ],
            },
            {
                "id": "F09_IMPELLER_CUT",
                "op": "cut",
                "plane": "front",
                "from_plane": True,
                "reverse": True,
                "start_offset": -26.0,
                "depth": 40.0,
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": R_IMP},
            },
            {
                "id": "F10_SUCTION_EYE_CUT",
                "op": "cut",
                "plane": "front",
                "from_plane": True,
                "reverse": True,
                "start_offset": 10.0,
                "depth": 48.0,
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 26.0},
            },
        ],
    }


def _box_zone(zid: str, label: str, u: float, v: float, du: float, dv: float) -> dict[str, Any]:
    return {"id": zid, "label": label, "u_range": [round(u - du, 3), round(u + du, 3)], "v_range": [round(v - dv, 3), round(v + dv, 3)]}


class TestS14VoluteCasingAndSubtractiveLoft(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out_dir = Path(self.tmp.name)

    def test_01_subtractive_loft_schema_layering_and_build(self):
        """Verify `loft(mode='cut')` validates, sorts into LAYER_CUT, rejects sole-cut base, and trims cleanly."""
        bad_sole = {
            "version": "2.0",
            "unit": "mm",
            "name": "BadSoleCutLoft",
            "features": [
                {
                    "id": "F1_CUT_ONLY",
                    "op": "loft",
                    "mode": "cut",
                    "plane": "front",
                    "sections": [
                        {"offset": 0.0, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 8}},
                        {"offset": 20.0, "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 12}},
                    ],
                }
            ],
        }
        with self.assertRaises(Exception):
            schema.validate_instruction(bad_sole)

        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "S14_UnitSubtractiveLoft",
            "features": [
                {
                    "id": "F01_OUTER_BLOCK",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": 40.0,
                    "merge": False,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 25.0},
                },
                {
                    "id": "F02_CONICAL_BORE_CUT",
                    "op": "loft",
                    "mode": "cut",
                    "plane": "front",
                    "ruled": True,
                    "sections": [
                        {"offset": -1.0, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 10.0}},
                        {"offset": 41.0, "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 16.0}},
                    ],
                },
                {
                    "id": "F03_EXT_RIB",
                    "op": "rib",
                    "plane": "top",
                    "start_offset": 0.0,
                    "thickness": 6.0,
                    "side": "both",
                    "points": [[18.0, -35.0], [32.0, -5.0], [18.0, -5.0]],
                },
            ],
        }
        norm = schema.validate_instruction(instr)
        by_id = {f["id"]: f for f in norm["features"]}
        self.assertEqual(feature_layering.feature_layer(by_id["F02_CONICAL_BORE_CUT"], by_id), feature_layering.LAYER_CUT)

        res = occ_builder.build_part_occ(norm, out_dir=self.out_dir / "unit_cut_loft", project_root=REPO_ROOT)
        self.assertTrue(res["ok"])
        self.assertEqual(res["bodies"], 1)
        self.assertEqual(res["warnings"], [])
        vol = float(res["manufacturing"]["mass_properties"]["volume_mm3"])
        self.assertGreater(vol, 55000.0)
        self.assertLess(vol, 65000.0)

    def test_02_c1_chordlength_spiral_loft_zero_runge_overshoot(self):
        """Verify 30+ station 318° curved spiral + diffuser stays inside exact bbox (zero OCCT C2 blowup)."""
        secs = _make_unified_volute_diffuser_sections(radius_offset=T_WALL, step_mm=12.0)
        self.assertGreaterEqual(len(secs), 28)
        self.assertLessEqual(len(secs), 64)
        norm = schema.validate_instruction({
            "version": "2.0",
            "unit": "mm",
            "name": "S14_SpiralOnly",
            "features": [{"id": "F01_SPIRAL", "op": "loft", "oriented": True, "ruled": False, "merge": False, "sections": secs}],
        })
        res = occ_builder.build_part_occ(norm, out_dir=self.out_dir / "spiral_only", project_root=REPO_ROOT)
        self.assertTrue(res["ok"])
        self.assertEqual(res["bodies"], 1)
        self.assertEqual(res["warnings"], [])
        dx, dy, dz = res["dims_mm"]
        self.assertLess(dx, 190.0)
        self.assertLess(dy, 165.0)
        self.assertAlmostEqual(dz, 50.6, delta=2.0)

    def test_03_volute_stepanoff_progression_ribs_and_negative_cutwater_control(self):
        """Verify full volute casing: single solid, Stepanoff expansion, zero rib back-void, pinched-tongue FAIL."""
        norm = schema.validate_instruction(_build_volute_instruction(pinched_tongue=False))
        res = occ_builder.build_part_occ(norm, out_dir=self.out_dir / "volute_ok", project_root=REPO_ROOT)
        self.assertTrue(res["ok"])
        self.assertEqual(res["bodies"], 1)
        self.assertEqual(res["warnings"], [])
        step_path = Path(res["step"])

        # Probe monotonic Stepanoff cross-section growth at 90°, 180°, 270°, 360°
        gmsh.initialize(interruptible=False)
        radii_z: list[float] = []
        walls_r: list[float] = []
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("s14_probe")
            gmsh.model.occ.importShapes(str(step_path))
            gmsh.model.occ.synchronize()
            vols = [t for _d, t in gmsh.model.getEntities(3)]

            def _inside(x: float, y: float, z: float) -> bool:
                return any(bool(gmsh.model.isInside(3, vt, [x, y, z])) for vt in vols)

            for ang_deg in (90, 180, 270, 360):
                rc, _re, _, _, _, _ = _volute_station(float(ang_deg))
                rad = math.radians(ang_deg)
                c, s = math.cos(rad), math.sin(rad)
                z_top = next((0.5 * k for k in range(80) if _inside(rc * c, rc * s, 0.5 * k)), 0.0)
                radii_z.append(z_top)
                r_fl = None
                r_out = None
                prev = False
                for k in range(150):
                    r = 40.0 + 0.5 * k
                    sol = _inside(r * c, r * s, 0.0)
                    if not prev and sol and r_fl is None:
                        r_fl = r
                    if prev and not sol and r_fl is not None:
                        r_out = r - 0.5
                        break
                    prev = sol
                self.assertIsNotNone(r_fl)
                self.assertIsNotNone(r_out)
                walls_r.append(float(r_out - r_fl))
        finally:
            gmsh.finalize()

        self.assertTrue(radii_z[0] < radii_z[1] < radii_z[2] < radii_z[3], f"Non-monotonic volute: {radii_z}")
        for w in walls_r:
            self.assertGreaterEqual(w, 5.0, f"Cast wall too thin: {walls_r}")
            self.assertLessEqual(w, 8.5, f"Cast wall unexpected: {walls_r}")

        st90, st180, st270, st360 = (_volute_station(float(a)) for a in (90, 180, 270, 360))
        z0_slice = {
            "label": "Z=0 Mid-Plane",
            "origin": [0.0, 0.0, 0.0],
            "u_axis": [1.0, 0.0, 0.0],
            "v_axis": [0.0, 1.0, 0.0],
            "u_step_mm": 1.5,
            "must_be_solid_zones": [
                _box_zone("cutwater_y24", "Cutwater Tongue (Y=24)", 48.0, 24.0, 1.5, 2.0),
                _box_zone("cutwater_y36", "Cutwater Tongue (Y=36)", 49.0, 36.0, 1.5, 2.0),
                _box_zone("wall_180", "Outer Wall 180°", -(st180[0] + st180[1] + 3.2), 0.0, 1.5, 2.0),
                _box_zone("wall_360", "Outer Wall 360°", st360[0] + st360[1] + 3.2, 0.0, 1.5, 2.0),
            ],
            "must_be_void_zones": [
                _box_zone("impeller_ctr", "Impeller Center", 0.0, 0.0, 10.0, 10.0),
                _box_zone("vol_90", "Volute 90°", st90[2], st90[3], 3.0, 3.0),
                _box_zone("vol_180", "Volute 180°", st180[2], st180[3], 4.0, 4.0),
                _box_zone("vol_270", "Volute 270°", st270[2], st270[3], 5.0, 5.0),
                _box_zone("vol_360", "Volute 360°", st360[2], st360[3], 5.0, 5.0),
                _box_zone("dis_y90", "Discharge Diffuser", 78.0, 90.0, 5.0, 5.0),
            ],
        }
        y0_rib_slice = {
            "label": "Y=0 Axial Ribs",
            "origin": [0.0, 0.0, 0.0],
            "u_axis": [1.0, 0.0, 0.0],
            "v_axis": [0.0, 0.0, 1.0],
            "u_step_mm": 1.5,
            "must_be_solid_zones": [
                _box_zone("rib_posX", "Suction Rib +X Root", 39.0, 33.0, 1.5, 2.0),
                _box_zone("rib_negX", "Suction Rib -X Root", -39.0, 33.0, 1.5, 2.0),
            ],
            "must_be_void_zones": [
                _box_zone("suction_eye", "Suction Eye", 0.0, 40.0, 8.0, 8.0),
            ],
        }
        sec_ok = occ_section_slice.slice_step_sections(
            step_path,
            slices=[z0_slice, y0_rib_slice],
            out_dir=self.out_dir / "sec_ok",
            render_png=False,
            project_root=REPO_ROOT,
            allowed_out_roots=[self.out_dir],
        )
        self.assertEqual(sec_ok["finding_count"], 0, f"Unexpected section findings: {sec_ok.get('findings')}")

        # Surgical negative control: shifted internal core breaches ONLY the cutwater tongue while outer walls stay intact!
        neg_norm = schema.validate_instruction(_build_volute_instruction(pinched_tongue=True))
        neg_res = occ_builder.build_part_occ(neg_norm, out_dir=self.out_dir / "volute_neg", project_root=REPO_ROOT)
        self.assertEqual(neg_res["bodies"], 1)
        sec_neg = occ_section_slice.slice_step_sections(
            Path(neg_res["step"]),
            slices=[z0_slice],
            out_dir=self.out_dir / "sec_neg",
            render_png=False,
            project_root=REPO_ROOT,
            allowed_out_roots=[self.out_dir],
        )
        neg_zones = {f.get("zone_id") for f in sec_neg.get("findings", [])}
        self.assertTrue(
            bool(neg_zones & {"cutwater_y24", "cutwater_y36"}),
            f"Expected surgical cutwater tongue breach finding, got {sec_neg.get('findings')}",
        )
        self.assertNotIn("wall_180", neg_zones, "Outer volute wall at 180° must remain intact in surgical control!")
        self.assertNotIn("wall_360", neg_zones, "Outer volute wall at 360° must remain intact in surgical control!")

    def test_04_s14_playbook_and_skill_link_hygiene(self):
        playbook = REPO_ROOT / "plugin/skills/cad-drawing-reconstruction/references/shape_playbooks/10_volute_spiral_casings_and_curved_ribs.md"
        skill_md = REPO_ROOT / "plugin/skills/cad-drawing-reconstruction/SKILL.md"
        self.assertTrue(playbook.is_file())
        pb_txt = playbook.read_text(encoding="utf-8")
        self.assertIn("Stepanoff", pb_txt)
        self.assertIn("ChordLength", pb_txt)
        self.assertNotRegex(pb_txt, r"(?i)(\b[a-z]:[\\/]|/users/|/home/)")
        self.assertIn("10_volute_spiral_casings_and_curved_ribs.md", skill_md.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
