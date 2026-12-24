"""Measure material removed from exported STEP, including thin floors."""
import math
import os
from pathlib import Path
import site
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / "output/software_v01_runtime"))
sys.path.insert(0, str(ROOT / "src"))

import gmsh
from core import occ_builder


class BlindDepthTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"AIMR_DATA_DIR": tmp}))

    def check_step(self, operations, removed, levels):
        base = dict(id="B", op="extrude", plane="front", start_offset=0, depth=12,
                    profile=dict(type="rect", x=0, y=0, w=60, h=36))
        built = occ_builder.build_part_occ(dict(version="2.0", unit="mm", name="depth",
                                                 features=[base, *operations]))
        self.assertTrue(built["accepted"], built["warnings"])
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("measure_step")
            gmsh.model.occ.importShapes(built["step"])
            gmsh.model.occ.synchronize()
            bodies = gmsh.model.getEntities(3)
            self.assertEqual(len(bodies), 1)
            self.assertAlmostEqual(60 * 36 * 12 - gmsh.model.occ.getMass(*bodies[0]), removed, places=4)
            faces = [gmsh.model.getBoundingBox(*v) for v in gmsh.model.getEntities(2)]
            self.assertEqual({round(b[2], 5) for b in faces if b[5] - b[2] < 1e-5}, {0, 12, *levels})
        finally:
            gmsh.finalize()

    def test_hole_and_pocket_leave_exact_floor(self):
        for depth in (5, 11.75):
            for op, area in (("hole", 16 * math.pi), ("cut", 20 * 16)):
                with self.subTest(op=op, depth=depth):
                    f = dict(id="P", op=op, on="B.top", depth=depth, through=False)
                    if op == "hole":
                        f.update(type="simple", diameter=8, positions=[[20, 15]])
                    else:
                        f.update(profile=dict(type="rect", x=9, y=7, w=20, h=16))
                    self.check_step([f], area * depth, [12 - depth])

    def test_reverse_from_lower_datum(self):
        f = dict(id="P", op="cut", plane="front", start_offset=0, from_plane=True, reverse=True,
                 depth=4, profile=dict(type="rect", x=8, y=6, w=17, h=13))
        self.check_step([f], 17 * 13 * 4, [4])

    def test_pattern_preserves_source_depth(self):
        f = dict(id="P", op="cut", on="B.top", depth=5, through=False,
                 profile=dict(type="circle", cx=40, cy=18, r=3))
        copies = dict(id="A", op="pattern", type="circular", source=["P"], count=4,
                      angle=360, center=[30, 18])
        self.check_step([f, copies], 4 * math.pi * 9 * 5, [7])

    def test_counterbore_has_two_correct_depths(self):
        for through in (True, False):
            with self.subTest(through=through):
                f = dict(id="P", op="hole", on="B.top", type="counterbore", diameter=6.6,
                         cb_diameter=11, cb_depth=3.2, through=through, positions=[[20, 18]])
                if not through:
                    f["depth"] = 9
                volume = math.pi * (5.5 ** 2 * 3.2 + 3.3 ** 2 * ((12 if through else 9) - 3.2))
                self.check_step([f], volume, [8.8] if through else [3, 8.8])

    def test_countersink_and_threaded_blind_holes_exact_volume_and_floor(self):
        for through in (True, False):
            with self.subTest(kind="countersink", through=through):
                dia, cs_d, ang = 6.6, 12.0, 90.0
                cone_h = (cs_d - dia) * 0.5 / math.tan(math.radians(ang * 0.5))
                dep = 12.0 if through else 9.0
                f = dict(id="CS", op="hole", on="B.top", type="countersink", diameter=dia,
                         cs_diameter=cs_d, cs_angle=ang, through=through, positions=[[22, 18]])
                if not through:
                    f["depth"] = dep
                r1, r2 = cs_d * 0.5, dia * 0.5
                cone_vol = math.pi * cone_h / 3.0 * (r1 * r1 + r1 * r2 + r2 * r2)
                cyl_vol = math.pi * r2 * r2 * (dep - cone_h)
                self.check_step([f], cone_vol + cyl_vol, [] if through else [12.0 - dep])

        # Shallow countersink (cone_h = 0.3 mm < 0.5 mm) must preserve true 90-deg angle without over-cut
        with self.subTest(kind="shallow_countersink"):
            dia, cs_d, ang, dep = 6.6, 7.2, 90.0, 6.0
            cone_h = (cs_d - dia) * 0.5 / math.tan(math.radians(ang * 0.5))
            r1, r2 = cs_d * 0.5, dia * 0.5
            cone_vol = math.pi * cone_h / 3.0 * (r1 * r1 + r1 * r2 + r2 * r2)
            cyl_vol = math.pi * r2 * r2 * (dep - cone_h)
            f = dict(id="CS2", op="hole", on="B.top", type="countersink", diameter=dia,
                     cs_diameter=cs_d, cs_angle=ang, through=False, depth=dep, positions=[[24, 18]])
            self.check_step([f], cone_vol + cyl_vol, [6.0])

        # Threaded blind hole (M8 -> GB/T 196 tap drill 6.75 mm) cuts exact blind depth
        with self.subTest(kind="threaded_blind"):
            f = dict(id="TH", op="hole", on="B.top", type="threaded", spec="M8",
                     through=False, depth=8.5, positions=[[30, 18]])
            tap_r = 6.75 * 0.5
            self.check_step([f], math.pi * tap_r * tap_r * 8.5, [3.5])

        # Bottom-face inward blind hole (`on: B.bottom`) cuts upward from Z=0 to Z=5
        with self.subTest(kind="bottom_face_blind"):
            f = dict(id="BH", op="hole", on="B.bottom", type="simple", diameter=8.0,
                     through=False, depth=5.0, positions=[[30, 18]])
            self.check_step([f], math.pi * 16.0 * 5.0, [5.0])

    def test_angled_blind_and_reverse_cuts_exact_depth_and_direction(self):
        # Build a tilted block (60x40x16) on a 25-deg tilted datum plane, then cut a 5 mm blind pocket
        # from its top face (-n_rot) and a 4 mm reverse blind pocket (+n_rot) from its bottom face!
        t_deg = 25.0
        rad = math.radians(t_deg)
        nx, ny, nz = 0.0, -math.sin(rad), math.cos(rad)  # Rodrigues rotate (0,0,1) about X by +25 deg
        # Base tilted block extruded +16 along n_rot starting from plane_offset=0
        base_angled = dict(
            id="TB", op="angled", mode="extrude", base_plane="front", plane_offset=0.0,
            tilt_axis="x", tilt_angle=t_deg, depth=16.0,
            profile=dict(type="rect", x=10, y=5, w=50, h=30),
        )
        # Wait: top face of TB lies at normal offset w=+16 from origin (plane_offset = 16 / cos(25°) along Z!)
        # Even simpler and exact: cut reverse=+n_rot depth=4 from plane_offset=0 (bottom face of TB),
        # AND cut through=True from plane_offset=0 to verify through-cut cleans the full 16 mm thickness!
        cut_rev = dict(
            id="AC_REV", op="angled", mode="cut", base_plane="front", plane_offset=0.0,
            tilt_axis="x", tilt_angle=t_deg, reverse=True, through=False, depth=4.0,
            profile=dict(type="rect", x=18, y=12, w=12, h=10),
        )
        # Second angled block extruded -16 (reverse=True), so default cut (-n_rot) enters cleanly from w=0 by 5.0 mm!
        base_neg = dict(
            id="TN", op="angled", mode="extrude", base_plane="front", plane_offset=0.0,
            tilt_axis="x", tilt_angle=t_deg, reverse=True, depth=16.0,
            profile=dict(type="rect", x=10, y=5, w=50, h=30),
        )
        cut_fwd = dict(
            id="AC_FWD", op="angled", mode="cut", base_plane="front", plane_offset=0.0,
            tilt_axis="x", tilt_angle=t_deg, reverse=False, through=False, depth=5.0,
            profile=dict(type="rect", x=20, y=10, w=14, h=12),
        )
        cut_thru = dict(
            id="AC_THRU", op="angled", mode="cut", base_plane="front", plane_offset=0.0,
            tilt_axis="x", tilt_angle=t_deg, reverse=False, through=True,
            profile=dict(type="circle", cx=48, cy=20, r=4.0),
        )

        for label, feats, expected_vol, expected_signed_levels in (
            ("angled_reverse_blind_4mm", [base_angled, cut_rev], 50 * 30 * 16 - 12 * 10 * 4.0, {0.0, 4.0, 16.0}),
            ("angled_forward_blind_5mm_and_through", [base_neg, cut_fwd, cut_thru],
             50 * 30 * 16 - 14 * 12 * 5.0 - math.pi * 16.0 * 16.0, {0.0, -5.0, -16.0}),
        ):
            with self.subTest(case=label):
                built = occ_builder.build_part_occ(dict(version="2.0", unit="mm", name=label, features=feats))
                self.assertTrue(built["accepted"], built["warnings"])
                gmsh.initialize(interruptible=False)
                try:
                    gmsh.option.setNumber("General.Terminal", 0)
                    gmsh.model.add("measure_angled")
                    gmsh.model.occ.importShapes(built["step"])
                    gmsh.model.occ.synchronize()
                    bodies = gmsh.model.getEntities(3)
                    self.assertEqual(len(bodies), 1)
                    vol = abs(gmsh.model.occ.getMass(*bodies[0]))
                    self.assertAlmostEqual(vol, expected_vol, places=3)
                    # Measure signed distance along tilted normal n_rot for every planar face parallel to tilted plane
                    plane_dists = set()
                    for dim, tag in gmsh.model.getEntities(2):
                        if gmsh.model.getType(dim, tag) != "Plane":
                            continue
                        umin, umax = gmsh.model.getParametrizationBounds(dim, tag)
                        uv = [0.5 * (umin[0] + umax[0]), 0.5 * (umin[1] + umax[1])]
                        fn = gmsh.model.getNormal(tag, uv)
                        dot = abs(fn[0] * nx + fn[1] * ny + fn[2] * nz)
                        if dot > 0.999:
                            pt = gmsh.model.getValue(dim, tag, uv)
                            dist = round(pt[0] * nx + pt[1] * ny + pt[2] * nz, 4)
                            plane_dists.add(dist)
                    self.assertEqual(plane_dists, expected_signed_levels)
                finally:
                    gmsh.finalize()

    def test_hole_with_depth_omitting_through_stays_blind(self):
        """Regression from Round-2 R2_F3: specifying `depth` on a hole without `through` MUST NOT pierce through."""
        ops = [
            dict(id="H_BLIND_IMPLICIT", op="hole", on="B.top", diameter=10, positions=[[20, 18]], depth=7),
            dict(id="H_THRU_IMPLICIT", op="hole", on="B.top", diameter=8, positions=[[42, 18]]),
        ]
        removed = math.pi * 25.0 * 7.0 + math.pi * 16.0 * 12.0
        self.check_step(ops, removed, [5.0])


