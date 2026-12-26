"""Independent S10 STEP round-trip checks. No SolidWorks or saved results required."""
from pathlib import Path
import sys
import shutil
from uuid import uuid4
import unittest

import numpy as np

import gmsh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from core import occ_section_slice


def helical_tool(occ, radius, z0, pitch, turns, polygon=None):
    """Independent radial loft fixture, including a fixed seam for the wire."""
    wires = []
    for i in range(48 * turns + 1):
        angle = np.pi * i / 24
        z = z0 + pitch * i / 48
        c, s = np.cos(angle), np.sin(angle)

        def point(r, h):
            return occ.addPoint((radius + r) * c, (radius + r) * s, z + h)

        if polygon is None:
            center = point(0, 0)
            corners = [point(1.5, 0), point(0, 1.5), point(-1.5, 0), point(0, -1.5)]
            edges = [occ.addCircleArc(a, center, b) for a, b in zip(corners, corners[1:] + corners[:1])]
        else:
            corners = [point(*p) for p in polygon]
            edges = [occ.addLine(a, b) for a, b in zip(corners, corners[1:] + corners[:1])]
        wires.append(occ.addCurveLoop(edges))
    return occ.addThruSections(wires, maxDegree=3)


def spring(occ):
    coil = helical_tool(occ, 12, -3, 6, 6)
    occ.intersect(coil, [(3, occ.addBox(-16, -16, 0, 32, 32, 30))])


def shaft(occ):
    # Revolve the finished axial outline directly, including the end bore.
    outline = [(0, 4), (2, 4), (2, 0), (10, 0), (10, 18), (9.7, 18.3),
               (9.7, 19.5), (10.5, 20.3), (13.7, 20.3), (14, 20),
               (15, 20), (15, 28), (12, 28), (12, 46), (8, 46), (8, 56), (0, 56)]
    points = [occ.addPoint(r, 0, z) for r, z in outline]
    center = occ.addPoint(10.5, 0, 19.5)
    edges = [occ.addCircleArc(a, center, b) if i == 6 else occ.addLine(a, b)
             for i, (a, b) in enumerate(zip(points, points[1:] + points[:1]))]
    face = occ.addPlaneSurface([occ.addCurveLoop(edges)])
    stock = [e for e in occ.revolve([(2, face)], 0, 0, 0, 0, 0, 1, 2*np.pi) if e[0] == 3]
    occ.rotate(stock, 0, 0, 0, 0, 0, 1, 0.42)
    cutter = helical_tool(occ, 8, 47, 2, 5, [
        (-1.227, -0.1666), (0.1, -0.9328), (0.1, 0.9328), (-1.227, 0.1666)])
    occ.cut(stock, cutter)


class HelixAndShaftTest(unittest.TestCase):
    def setUp(self):
        # Use inherited directory permissions for the external OCC STEP writer on Windows.
        self.folder = ROOT / "output" / "shape_study_s10_helix_shaft" / ("test_" + uuid4().hex)
        self.folder.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.folder)

    def measure(self, builder, length):
        import json
        from collections import Counter

        step = self.folder / "case.step"
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            model = gmsh.model
            model.add("fixture")
            occ = model.occ
            builder(occ)
            occ.synchronize()
            for dim in (2, 1, 0):
                occ.remove(model.getEntities(dim), recursive=False)
                occ.synchronize()
            gmsh.write(str(step))
            gmsh.clear()
            occ.importShapes(str(step))
            occ.synchronize()
            solids = model.getEntities(3)
            self.assertEqual(len(solids), 1)
            self.assertGreater(occ.getMass(*solids[0]), 0)
            edges = Counter()
            planes = []
            for _, t in model.getBoundary(solids, oriented=True):
                face = (2, abs(t))
                if model.getType(*face) == "Plane":
                    planes.append(occ.getCenterOfMass(*face)[2])
                for _, edge in model.getBoundary([face], combined=False, oriented=True):
                    edges[edge if t > 0 else -edge] += 1
            self.assertTrue(edges)
            self.assertTrue(all(n == edges[-e] == 1 for e, n in edges.items()))
        finally:
            gmsh.finalize()
        report = occ_section_slice.slice_step_sections(
            step, out_dir=self.folder, allowed_out_roots=[self.folder], render_png=False,
            slices=[dict(u_axis=[0, 0, 1], v_axis=[1, 0, 0],
                         u_range=[0, length], v_range=[-16, 16], u_step_mm=0.1)])
        self.assertEqual(report["sw_solver_calls"], 0)
        cut = json.loads(Path(report["json_path"]).read_text("utf8"))["slices"][0]
        rows = {row["u"]: row["intervals"] for row in cut["scanlines"]}
        return sorted(planes), cut, rows

    def test_ground_spring(self):
        planes, cut, rows = self.measure(spring, 30)
        np.testing.assert_allclose(planes, [0, 30], atol=1e-5)
        self.assertEqual(cut["section_face_count"], 11)
        for intervals in rows.values():
            self.assertLessEqual(len(intervals), 1)
            for lo, hi in intervals:
                self.assertTrue(hi < -10.49 or lo > 10.49)
        for z in (3, 9, 15, 21, 27):
            np.testing.assert_allclose(rows[z], [[10.5, 13.5]], atol=0.005)
        for z in (6, 12, 18, 24):
            np.testing.assert_allclose(rows[z], [[-13.5, -10.5]], atol=0.005)
        points = np.vstack(cut["boundary_polylines"])
        for z in range(0, 31, 3):
            side = -1 if z % 6 == 0 else 1
            arc = points[(abs(points[:, 0] - z) <= 1.51) & (side * points[:, 1] > 0)]
            self.assertGreater(len(arc), 30)
            distances = np.hypot(arc[:, 0] - z, abs(arc[:, 1]) - 12)
            np.testing.assert_allclose(distances, 1.5, atol=0.005)
        self.assertAlmostEqual(np.ptp(points[:, 1]), 27, places=3)
        self.assertAlmostEqual(2 * abs(points[:, 1]).min(), 21, places=3)

    def test_turned_shaft(self):
        planes, cut, rows = self.measure(shaft, 56)
        # OCCT 7.8+/Gmsh 5.0 may split a revolved+threaded planar section along the seam into >=1 coplanar faces;
        # true solid continuity is verified on every scanline interval below.
        self.assertGreaterEqual(cut["section_face_count"], 1)
        self.assertAlmostEqual(planes[-1], 56, places=5)
        for z, radius in [(10, 10), (19, 9.7), (24, 15), (40, 12)]:
            np.testing.assert_allclose(rows[z], [[-radius, radius]], atol=0.001)
        self.assertEqual(rows[2], [[-10, -2], [2, 10]])
        self.assertEqual(rows[4.1], [[-10, 10]])
        self.assertEqual(len(rows[20.1]), 3)
        self.assertEqual(rows[20.3], [[-15, 15]])
        for sign in (-1, 1):
            arc = next(np.asarray(line) for line in cut["boundary_polylines"]
                       if len(line) > 10 and 18 < line[0][0] < 21 and sign * line[0][1] > 0)
            np.testing.assert_allclose(np.hypot(arc[:, 0] - 19.5, abs(arc[:, 1]) - 10.5),
                                       0.8, atol=0.001)
        for z in range(48, 56):
            expected = [-6.773, 8] if z % 2 == 0 else [-8, 6.773]
            np.testing.assert_allclose(rows[z], [expected], atol=0.002)
            flank = [rows[z + k / 10][0][z % 2] for k in (2, 3, 4, 5, 6, 7, 8)]
            np.testing.assert_allclose(abs(np.diff(flank)), 0.1732, atol=0.001)
        for z, intervals in rows.items():
            if 47.1 <= z <= 55.9:
                self.assertEqual(len(intervals), 1)
                self.assertLessEqual(intervals[0][0], -6.77)
                self.assertGreaterEqual(intervals[0][1], 6.77)


if __name__ == "__main__":
    unittest.main()

