"""Zero-COM STEP controls for intersecting passages, spotfaces and A3 schedules."""

from pathlib import Path
import sys
import tempfile
import unittest

import gmsh
import pymupdf as fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from core import occ_acceptance
from drawing import production_drawing


class CastingRegression(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def build(self, make_shape):
        step = self.folder / "sample.step"
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("casting")
            occ = gmsh.model.occ
            stock, cutters = make_shape(occ)
            occ.cut([(3, stock)], [(3, tag) for tag in cutters])
            occ.synchronize()
            gmsh.write(str(step))
        finally:
            gmsh.finalize()
        return step

    def test_flush_spotface_and_breakout_controls(self):
        for depth, offset, should_pass in [(2, 0, True), (3, 0, True), (4, 0, False), (2, 0.2, False)]:
            with self.subTest(depth=depth, offset=offset):
                def shape(occ):
                    stock = occ.addBox(-10, -10, 0, 20, 20, 12)
                    ear = occ.addCylinder(10, 0, 0, 0, 0, 12, 10)
                    stock = occ.fuse([(3, stock)], [(3, ear)])[0][0][1]
                    return stock, [
                        occ.addCylinder(10 + offset, 0, 0, 0, 0, 12, 4),
                        occ.addCylinder(10 + offset, 0, 12-depth, 0, 0, depth, 10),
                    ]
                result = occ_acceptance.evaluate_step_acceptance(self.build(shape), min_wall_mm=1)
                self.assertEqual(result["passed"], should_pass, result["failures"])
                if should_pass:
                    self.assertEqual(result["measurement"]["wall_summary"]["min_hole_to_edge_mm"], 6)
                else:
                    self.assertIn("THIN_EDGE_WALL", {f["code"] for f in result["failures"]})

    def test_parallel_holes_and_separated_depths(self):
        for spacing, split, expected in [(9, False, False), (10.5, False, False), (9, True, True)]:
            with self.subTest(spacing=spacing, split=split):
                def shape(occ):
                    height = 8 if split else 16
                    return occ.addBox(-20, -20, 0, 40, 40, 16), [
                        occ.addCylinder(0, 0, 0, 0, 0, height, 5),
                        occ.addCylinder(spacing, 0, 16-height, 0, 0, height, 5),
                    ]
                result = occ_acceptance.evaluate_step_acceptance(self.build(shape), min_wall_mm=1)
                self.assertEqual(result["passed"], expected)
                if not expected:
                    self.assertIn("THIN_HOLE_LIGAMENT", {f["code"] for f in result["failures"]})

    def test_deep_hole_breaks_through_curved_stock(self):
        for offset in (5.1, 9):
            with self.subTest(offset=offset):
                step = self.build(lambda occ: (
                    occ.addCylinder(0, 0, 0, 0, 0, 12, 10),
                    [occ.addCylinder(offset, 0, 0, 0, 0, 12, 5)],
                ))
                result = occ_acceptance.evaluate_step_acceptance(step)
                self.assertEqual(result["status"], "FAIL")
                self.assertIn("THIN_EDGE_WALL", {f["code"] for f in result["failures"]})

    def test_mixed_axes_and_entry_sides(self):
        step = self.build(lambda occ: (
            occ.addBox(0, 0, 0, 80, 50, 30),
            [occ.addCylinder(15, 15, 0, 0, 0, 8, 3),
             occ.addCylinder(65, 15, 22, 0, 0, 8, 3),
             occ.addCylinder(40, 0, 15, 0, 50, 0, 3)],
        ))
        groups = [
            dict(axis="Z", entry_side="max", count=1, diameter_mm=6, depth_mm=8, positions=[[65, 15]]),
            dict(axis="z", entry_side="min", count=1, diameter_mm=6, depth_mm=8, positions=[[15, 15]]),
            dict(axis="Y", entry_side="through", count=1, diameter_mm=6, through=True),
        ]
        req = {"bbox_mm": [80, 50, 30], "hole_groups": groups}
        result = occ_acceptance.evaluate_step_acceptance(step, requirements=req)
        self.assertEqual(result["status"], "PASS", result["failures"])
        self.assertEqual(len([c for c in result["checks"] if c["id"].startswith("hole_group_")]), 3)
        for text in ("总宽80，总高50，总长30", "总长（X）80，总宽(Y)50，总高(Z)30"):
            result = occ_acceptance.evaluate_step_acceptance(step, requirements_text=text)
            self.assertEqual(result["status"], "PASS", result["review_items"])
        result = occ_acceptance.evaluate_step_acceptance(step, requirements_text="总高51")
        self.assertIn("DIMS_MISMATCH", {f["code"] for f in result["failures"]})
        groups[0]["entry_side"] = "min"
        self.assertEqual(occ_acceptance.evaluate_step_acceptance(step, requirements=req)["status"], "FAIL")

    def test_open_channel_meets_recess_at_both_levels(self):
        def shape(occ):
            return occ.addBox(-30, -30, 0, 60, 60, 30), [
                occ.addCylinder(0, 0, 20, 0, 0, 10, 20),
                occ.addCylinder(0, 0, 12, 0, 0, 8, 15),
                occ.addCylinder(13, 0, 0, 0, 0, 20, 4),
            ]
        result = occ_acceptance.evaluate_step_acceptance(self.build(shape), min_wall_mm=1)
        self.assertTrue(result["passed"], result["failures"])
        self.assertEqual(len(result["measurement"]["channel_junctions"]), 1)

    def test_mirrored_pockets_and_overflow(self):
        def shape(occ):
            stock = occ.addBox(-80, -45, 0, 160, 90, 25)
            cuts = [occ.addBox(x, y, 20, 10, 8, 5) for x in (-35, 25) for y in (-24, 16)]
            cuts.extend(occ.addCylinder(-70 + 10*i, 0, 0, 0, 0, 25, 1 + i*.1) for i in range(15))
            return stock, cuts
        drawing = production_drawing.render_production_drawing_pdf(
            part_name="Mirror", drawing_no="Mirror", step_path=self.build(shape),
            out_dir=self.folder / "drawing", project_root=self.folder, render_png_preview=True,
        )
        audit = drawing["drawing_completeness"]
        self.assertEqual(audit["total_pockets"], 4)
        self.assertEqual(audit["annotated_pockets"], 4)
        self.assertEqual(audit["truncated_feature_count"], 0)
        self.assertGreaterEqual(audit["coverage_pct"], 90)
        self.assertEqual(drawing["layout"]["overlap_count"], 0)
        with fitz.open(drawing["pdf_path"]) as pdf:
            self.assertGreater(len(pdf), 1)
            self.assertEqual(len(pdf), len(drawing["png_pages"]))
            self.assertIn("4×对称", "".join(page.get_text() for page in pdf))

    def test_through_recess_wall_does_not_crash_drawing(self):
        """A through bore bounding an internal pocket floor has depth_mm=None; drawing must not crash."""
        def shape(occ):
            stock = occ.addBox(-30, -30, 0, 60, 60, 40)
            # Through vertical chamber Ø30 + stepped horizontal floor recess -> recess_wall with is_through=True
            c1 = occ.addCylinder(0, 0, 0, 0, 0, 40, 15)
            c2 = occ.addBox(-20, -10, 16, 40, 20, 8)
            return stock, [c1, c2]
        drawing = production_drawing.render_production_drawing_pdf(
            part_name="ThroughRecess", drawing_no="TR01", step_path=self.build(shape),
            out_dir=self.folder / "tr_drawing", project_root=self.folder, render_png_preview=False,
        )
        self.assertTrue(Path(drawing["pdf_path"]).is_file())
        self.assertEqual(drawing["layout"]["overlap_count"], 0)
        self.assertEqual(drawing["drawing_completeness"]["truncated_feature_count"], 0)

    def test_split_housing_half_bore_passes_and_breakout_controls_fail(self):
        """A 180-deg split bearing saddle centered on Z=0 passes with true arch wall, while thin arches and side breakouts fail."""
        def split_saddle(bore_r: float):
            def shape(occ):
                base = occ.addBox(-50, -25, 0, 100, 50, 8)
                arch = occ.addCylinder(0, -25, 0, 0, 50, 0, 30)
                clip = occ.addBox(-60, -30, -40, 120, 60, 40)
                arch_top = occ.cut([(3, arch)], [(3, clip)])[0][0][1]
                stock = occ.fuse([(3, base)], [(3, arch_top)])[0][0][1]
                bore = occ.addCylinder(0, -28, 0, 0, 56, 0, bore_r)
                return stock, [bore]
            return shape

        # Positive: R20 bore inside R30 saddle -> 10 mm solid radial wall
        res_ok = occ_acceptance.evaluate_step_acceptance(self.build(split_saddle(20.0)), min_wall_mm=1.0)
        self.assertTrue(res_ok["passed"], res_ok["failures"])
        self.assertAlmostEqual(res_ok["measurement"]["wall_summary"]["min_hole_to_edge_mm"], 10.0, places=2)
        self.assertTrue(any(h.get("split_half_bore") for h in res_ok["measurement"]["holes"]))

        # Negative A: R29.5 bore inside R30 saddle -> 0.5 mm thin arch wall -> MUST FAIL
        res_thin = occ_acceptance.evaluate_step_acceptance(self.build(split_saddle(29.5)), min_wall_mm=1.0)
        self.assertFalse(res_thin["passed"])
        self.assertIn("THIN_EDGE_WALL", {f["code"] for f in res_thin["failures"]})

        # Negative B: grazing breakout hole centered 2 mm inside a flat wall -> MUST FAIL
        def grazing_breakout(occ):
            return occ.addBox(0, -20, 0, 40, 40, 12), [occ.addCylinder(2.0, 0, 0, 0, 0, 12, 5.0)]
        res_brk = occ_acceptance.evaluate_step_acceptance(self.build(grazing_breakout), min_wall_mm=1.0)
        self.assertFalse(res_brk["passed"])
        self.assertIn("THIN_EDGE_WALL", {f["code"] for f in res_brk["failures"]})

    def test_protruding_rib_face_not_pocket_while_thin_blind_pocket_fails(self):
        """An exterior triangular rib stopping 0.4 mm from an edge is not a blind pocket; a 0.4 mm blind pocket still fails."""
        def rib_part(occ):
            base = occ.addBox(0, 0, 0, 60, 40, 8)
            wall = occ.addBox(0, 0, 0, 60, 10, 36)
            stock = occ.fuse([(3, base)], [(3, wall)])[0][0][1]
            # External triangular rib at X=27..33 stopping 0.4 mm short of Y=40
            p1 = occ.addPoint(27, 10, 8)
            p2 = occ.addPoint(27, 39.6, 8)
            p3 = occ.addPoint(27, 10, 34)
            w = occ.addWire([occ.addLine(p1, p2), occ.addLine(p2, p3), occ.addLine(p3, p1)])
            rib_f = occ.addPlaneSurface([w])
            rib_v = [t for d, t in occ.extrude([(2, rib_f)], 6, 0, 0) if d == 3][0]
            stock = occ.fuse([(3, stock)], [(3, rib_v)])[0][0][1]
            return stock, []

        # Note: self.build expects non-empty cutters, so cut a safe central Ø8 hole well away from edges
        def rib_with_hole(occ):
            stock, _ = rib_part(occ)
            return stock, [occ.addCylinder(48, 25, 0, 0, 0, 8, 4.0)]
        res_rib = occ_acceptance.evaluate_step_acceptance(self.build(rib_with_hole), min_wall_mm=1.0)
        self.assertTrue(res_rib["passed"], res_rib["failures"])

        # Negative: genuine enclosed blind rectangular pocket with 0.4 mm thin side wall -> MUST FAIL
        def thin_pocket(occ):
            return occ.addBox(0, 0, 0, 40, 40, 16), [occ.addBox(0.4, 8, 8, 20, 24, 8)]
        res_pkt = occ_acceptance.evaluate_step_acceptance(self.build(thin_pocket), min_wall_mm=1.0)
        self.assertFalse(res_pkt["passed"])
        self.assertIn("THIN_POCKET_WALL", {f["code"] for f in res_pkt["failures"]})

    def test_trimmed_torus_bbox_is_exact_without_occt_bloat(self):
        """Trimmed revolved torus fillets (R12 flange neck) and handwheel tori report exact dims, not bloated OCCT bounds."""
        from src.core import occ_builder, occ_step_measurement
        # 1) Axisymmetric flanged neck with concave R12 revolved torus (major R=88, minor r=12 -> true max R=103 flange)
        neck_instr = {
            "version": "2.0",
            "name": "TorusNeckTest",
            "unit": "mm",
            "features": [
                {
                    "id": "REV",
                    "op": "revolve",
                    "plane": "top",
                    "angle": 360.0,
                    "axis": {"from": [0.0, 0.0], "to": [0.0, -10.0]},
                    "profile": {
                        "type": "path",
                        "start": [40.0, 0.0],
                        "segments": [
                            {"type": "line", "to": [76.0, 0.0]},
                            {"type": "line", "to": [76.0, -40.0]},
                            {"type": "arc", "center": [88.0, -40.0], "to": [88.0, -52.0], "clockwise": False},
                            {"type": "line", "to": [103.0, -52.0]},
                            {"type": "line", "to": [103.0, -72.0]},
                            {"type": "line", "to": [40.0, -72.0]},
                            {"type": "line", "to": [40.0, 0.0]},
                        ],
                    },
                }
            ],
        }
        r_neck = occ_builder.build_part_occ(neck_instr, out_dir=self.folder / "torus_neck", project_root=self.folder)
        m_neck = occ_step_measurement.measure_step_geometry(r_neck["step"])
        self.assertAlmostEqual(m_neck["dims_mm"][0], 206.0, delta=0.05, msg=m_neck["dims_mm"])
        self.assertAlmostEqual(m_neck["dims_mm"][1], 206.0, delta=0.05, msg=m_neck["dims_mm"])
        self.assertAlmostEqual(m_neck["dims_mm"][2], 72.0, delta=0.05, msg=m_neck["dims_mm"])
        # Ensure plain Python floats (JSON serializable without numpy scalar leakage)
        self.assertTrue(all(type(v) is float for v in m_neck["bounds_mm"]))

        # 2) Circular torus handwheel rim + crossbar spoke (R=70, r=13 -> exact OD=166.0, height=26.0)
        rim_instr = {
            "version": "2.0",
            "name": "TorusRimTest",
            "unit": "mm",
            "features": [
                {
                    "id": "RIM",
                    "op": "revolve",
                    "plane": "right",
                    "angle": 360.0,
                    "axis": {"from": [0.0, 0.0], "to": [-10.0, 0.0]},
                    "profile": {"type": "circle", "cx": 0.0, "cy": 70.0, "r": 13.0},
                },
                {
                    "id": "SPOKE",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": -5.0,
                    "depth": 10.0,
                    "profile": {"type": "rect", "x": -64.0, "y": -4.0, "w": 128.0, "h": 8.0},
                },
            ],
        }
        r_rim = occ_builder.build_part_occ(rim_instr, out_dir=self.folder / "torus_rim", project_root=self.folder)
        m_rim = occ_step_measurement.measure_step_geometry(r_rim["step"])
        self.assertAlmostEqual(m_rim["dims_mm"][0], 166.0, delta=0.05, msg=m_rim["dims_mm"])
        self.assertAlmostEqual(m_rim["dims_mm"][1], 166.0, delta=0.05, msg=m_rim["dims_mm"])
        self.assertAlmostEqual(m_rim["dims_mm"][2], 26.0, delta=0.05, msg=m_rim["dims_mm"])

    def test_exterior_concave_gusset_rib_passes_while_parallel_boss_breakout_fails(self):
        """A shallow exterior concave cast gusset arc (center outside stock) meeting a perpendicular flange passes;
        a parallel drilled hole breaking out of a cylindrical boss still fails with THIN_EDGE_WALL."""
        import math
        from src.core import occ_builder
        # Compute exact R30 arc center through (80, -76) and (58, -80) above Z_max=80 (v < -80)
        p0, p1, rad = (80.0, -76.0), (58.0, -80.0), 30.0
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        chord = math.hypot(dx, dy)
        h = math.sqrt(rad * rad - 0.25 * chord * chord)
        cx = round(0.5 * (p0[0] + p1[0]) + h * (-dy / chord), 6)
        cy = round(0.5 * (p0[1] + p1[1]) + h * (dx / chord), 6)
        if cy > -80.0:
            cx = round(0.5 * (p0[0] + p1[0]) - h * (-dy / chord), 6)
            cy = round(0.5 * (p0[1] + p1[1]) - h * (dx / chord), 6)
        # Positive: Z-axis top flange + X-axis side flange bridged by Y-extruded 12 mm gusset with concave R30 arc
        gusset_instr = {
            "version": "2.0",
            "name": "ConcaveGussetBody",
            "unit": "mm",
            "features": [
                {"id": "BODY", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 80.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 40.0}},
                {"id": "TOP_FLG", "op": "extrude", "plane": "front", "start_offset": 64.0, "depth": 16.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 60.0}},
                {"id": "SIDE_PIPE", "op": "extrude", "plane": "right", "start_offset": 30.0, "depth": 52.0,
                 "profile": {"type": "circle", "cx": -40.0, "cy": 0.0, "r": 24.0}},
                {"id": "SIDE_FLG", "op": "extrude", "plane": "right", "start_offset": 80.0, "depth": 12.0,
                 "profile": {"type": "circle", "cx": -40.0, "cy": 0.0, "r": 36.0}},
                # Concave R30 top gusset rib on Y=-6..+6: arc center lies strictly above Z_max=80
                {"id": "TOP_RIB", "op": "extrude", "plane": "top", "start_offset": -6.0, "depth": 12.0,
                 "profile": {
                     "type": "path",
                     "start": [35.0, -56.0],
                     "segments": [
                         {"type": "line", "to": [82.0, -56.0]},
                         {"type": "line", "to": [82.0, -76.0]},
                         {"type": "line", "to": [80.0, -76.0]},
                         {"type": "arc", "center": [cx, cy], "to": [58.0, -80.0], "clockwise": True},
                         {"type": "line", "to": [35.0, -80.0]},
                         {"type": "line", "to": [35.0, -56.0]},
                     ],
                 }},
                {"id": "BORE_Z", "op": "cut", "plane": "front", "from_plane": True, "start_offset": 82.0, "depth": 84.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 25.0}},
            ],
        }
        r_ok = occ_builder.build_part_occ(gusset_instr, out_dir=self.folder / "gusset_ok", project_root=self.folder)
        res_ok = occ_acceptance.evaluate_step_acceptance(r_ok["step"], min_wall_mm=3.0)
        self.assertTrue(res_ok["passed"], res_ok["failures"])
        self.assertEqual(res_ok["measurement"]["exterior_breakouts"], [])
        self.assertGreaterEqual(res_ok["measurement"]["wall_summary"]["min_hole_to_edge_mm"], 10.0)

        # Negative: parallel hole breaking out of a cylindrical boss (even centered outside boss) MUST still FAIL!
        def parallel_breakout(occ):
            return occ.addCylinder(0, 0, 0, 0, 0, 16, 20), [occ.addCylinder(22.0, 0, 0, 0, 0, 16, 6.0)]
        res_bad = occ_acceptance.evaluate_step_acceptance(self.build(parallel_breakout), min_wall_mm=2.0)
        self.assertFalse(res_bad["passed"])
        self.assertIn("THIN_EDGE_WALL", {f["code"] for f in res_bad["failures"]})

    @unittest.skipUnless((ROOT / "output/blind_test_pump_body/build/PumpBody_BlindTest.step").is_file(),
                         "Local blind STEP unavailable")
    def test_blind_casting(self):
        step = ROOT / "output/blind_test_pump_body/build/PumpBody_BlindTest.step"
        result = occ_acceptance.evaluate_step_acceptance(step, requirements={"bbox_mm": [130, 77.5, 58]})
        self.assertEqual(result["status"], "PASS", result["failures"])
        measurement = result["measurement"]
        self.assertEqual(len(measurement["channel_junctions"]), 2)
        self.assertEqual(sum(bool(h.get("flush_spotface")) for h in measurement["holes"]), 4)
        drawing = production_drawing.render_production_drawing_pdf(
            part_name=step.stem, drawing_no="PB", step_path=step,
            out_dir=self.folder / "drawing", project_root=self.folder,
        )
        audit = drawing["drawing_completeness"]
        self.assertTrue(audit["complete"], audit)
        self.assertEqual(audit["annotated_holes"], 19)
        self.assertEqual(audit["annotated_pockets"], 2)
        self.assertEqual(audit["annotated_steps"], audit["total_steps"])
        self.assertEqual(audit["truncated_feature_count"], 0)
        self.assertEqual(drawing["layout"]["overlap_count"], 0)
        with fitz.open(drawing["pdf_path"]) as pdf:
            self.assertIn("月牙槽", "".join(page.get_text() for page in pdf))
            for page in pdf:
                spans = [s for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])
                         for s in line["spans"] if s["text"].strip()]
                for i, span in enumerate(spans):
                    for other in spans[:i]:
                        overlap = fitz.Rect(span["bbox"]) & fitz.Rect(other["bbox"])
                        self.assertFalse(overlap.width > .5 and overlap.height > .5,
                                         (span["text"], other["text"]))


if __name__ == "__main__":
    unittest.main()
