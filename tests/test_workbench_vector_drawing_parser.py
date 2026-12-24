from __future__ import annotations

import io
import math
from pathlib import Path
import shutil
import sys
import unittest
from contextlib import contextmanager
from uuid import uuid4

from PIL import Image
import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core import occ_acceptance, occ_builder, schema
from core.vector_drawing_parser import (
    extract_vector_drawing_ir,
    format_vector_ir_for_planner,
    parse_dxf_drawing,
    parse_pdf_vector_drawing,
    reconstruct_instruction_from_vector_ir,
)
from drawing.dxf_drawing import DxfDrawingWriter, STANDARD_LAYERS
from drawing.production_drawing import render_production_drawing_pdf


@contextmanager
def _test_directory():
    # Inherit workspace ACLs on Windows. All CAD artifacts are disposable.
    root = Path(__file__).resolve().parents[1]
    path = root / f".vector_drawing_test_{uuid4().hex}"
    path.mkdir()
    try:
        yield path
    finally:
        if path.resolve().parent != root:
            raise RuntimeError("测试目录必须在工作区内")
        shutil.rmtree(path)


def _dxf(entities, *, units=True, blocks=()):
    pairs = [(0, "SECTION"), (2, "HEADER")]
    if units:
        pairs.extend([(9, "$INSUNITS"), (70, 4)])
    pairs.append((0, "ENDSEC"))
    if blocks:
        pairs.extend([(0, "SECTION"), (2, "BLOCKS"), *blocks, (0, "ENDSEC")])
    pairs.extend([(0, "SECTION"), (2, "ENTITIES"), *entities, (0, "ENDSEC"), (0, "EOF")])
    return "".join(f"{k}\n{v}\n" for k, v in pairs)


def _unscaled_plate(*, front=None, units=True, callout="Ø10 通孔", pocket=None, cb=False):
    writer = DxfDrawingWriter()
    writer.add_rect(20, 30, 120, 80, "OUTLINE")
    writer.add_circle(40, 50, 5)
    if cb:
        writer.add_circle(40, 50, 8)
    writer.add_text(38, 58, callout, layer="DIM")
    if front is not None:
        writer.add_rect(20, 140, front, 16, "OUTLINE")
    if pocket is not None:
        writer.add_rect(60, 65, 45, 22, "OUTLINE")
        writer.add_text(61, 70, pocket, layer="DIM")
    data = writer.to_dxf_string()
    return data if units else data.replace("9\n$INSUNITS\n70\n4\n", "")


def _source_instruction(flange):
    if flange:
        profile = {"type": "circle", "cx": 60, "cy": 60, "r": 60}
        groups = [(40, [[60, 60]]), (12, [[17, 60], [60, 17], [60, 103], [103, 60]])]
        name, thickness = "M1 flange", 18
    else:
        profile = {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 80}
        groups = [(10, [[18, 16], [102, 16], [18, 64], [102, 64]])]
        name, thickness = "M1 plate", 16
    base = {"id": "Base", "op": "extrude", "plane": "front", "profile": profile, "depth": thickness}
    holes = [{"id": f"H{i}", "op": "hole", "plane": "front", "start_offset": thickness,
              "positions": positions, "diameter": diameter, "through": True}
             for i, (diameter, positions) in enumerate(groups, 1)]
    return {"version": "2.0", "name": name, "unit": "mm", "features": [base, *holes]}


class VectorDrawingParserTests(unittest.TestCase):
    def test_dxf_and_pdf_step_round_trip(self):
        with _test_directory() as root:
            for flange in (False, True):
                instruction = _source_instruction(flange)
                name = instruction["name"]
                source = occ_builder.build_part_occ(instruction, out_dir=root / f"{name}_source", project_root=root)
                original = occ_acceptance.measure_step_geometry(source["step"])
                self.assertTrue(original["ok"])
                self.assertEqual(len(original["holes"]), 5 if flange else 4)
                drawing = render_production_drawing_pdf(
                    part_name=name, drawing_no="M1-120", material="Q235B",
                    step_path=source["step"], instruction=instruction,
                    export_dxf=True, render_png_preview=False,
                    out_dir=root / f"{name}_drawing", project_root=root)
                self.assertEqual(drawing["sw_solver_calls"], 0)
                self.assertGreater(drawing["step_wireframe_edges"], 0)
                self.assertTrue(drawing["dxf_verification"]["ok"])
                dxf = parse_dxf_drawing(Path(drawing["dxf_path"]))
                self.assertEqual(set(dxf["layers"]), set(STANDARD_LAYERS))
                self.assertEqual(len(dxf["entities"]), drawing["dxf_verification"]["total_entities"])
                self.assertEqual(dxf["layer_counts"], drawing["dxf_verification"]["layer_entity_counts"])
                for kind in ("dxf", "pdf"):
                    with self.subTest(part=name, kind=kind):
                        ir = extract_vector_drawing_ir(Path(drawing[f"{kind}_path"]))
                        self.assertEqual(ir["version"], "aimr.vector_drawing_ir.v1")
                        self.assertEqual(ir["unit"], "mm")
                        self.assertEqual(ir["scale"], "1:2")
                        self.assertEqual(ir["scale_factor"], 2.0)
                        self.assertEqual(ir["title_block"]["drawing_no"], "M1-120")
                        self.assertTrue(ir["title_block"]["material"].startswith("Q235B"))
                        self.assertTrue({"front", "top", "left", "section"}.issubset(
                            v["label"] for v in ir["views"]))
                        result = reconstruct_instruction_from_vector_ir(ir, part_name=name)
                        self.assertTrue(result["can_reconstruct_offline"], result["reason"])
                        self.assertEqual(result["archetype"],
                                         "round_flange_disc" if flange else "prismatic_plate_with_holes")
                        schema.validate_instruction(result["instruction"])
                        rebuilt = occ_builder.build_part_occ(
                            result["instruction"], geometry_requirements=result["geometry_requirements"],
                            out_dir=root / f"{name}_{kind}_rebuilt", project_root=root)
                        acceptance = occ_acceptance.evaluate_step_acceptance(
                            rebuilt["step"], requirements=result["geometry_requirements"],
                            instruction=result["instruction"])
                        self.assertEqual(acceptance["status"], "PASS", acceptance["failures"])
                        actual = acceptance["measurement"]
                        volume_error = abs(actual["volume_mm3"] / original["volume_mm3"] - 1)
                        envelope_error = max(abs(a - b) for a, b in zip(actual["bounds_mm"], original["bounds_mm"]))
                        self.assertLess(volume_error, 0.005)
                        self.assertLess(envelope_error, 0.2)
                        unmatched = list(actual["holes"])
                        self.assertEqual(len(unmatched), len(original["holes"]))
                        position_error = 0.0
                        for expected in original["holes"]:
                            hole = min(unmatched, key=lambda h: math.dist(h["center_2d_mm"], expected["center_2d_mm"]))
                            position_error = max(position_error, math.dist(hole["center_2d_mm"], expected["center_2d_mm"]))
                            self.assertEqual(hole["axis"], expected["axis"])
                            self.assertTrue(hole["is_through"])
                            self.assertAlmostEqual(hole["diameter_mm"], expected["diameter_mm"], delta=0.2)
                            unmatched.remove(hole)
                        self.assertLess(position_error, 0.2)
                        print(f"{name} {kind.upper()} PASS, volume error={volume_error:.8%}, "
                              f"envelope={envelope_error:.6f} mm, max hole error={position_error:.6f} mm")

    def test_ascii_dxf_entities_and_insert(self):
        blocks = [
            (0, "BLOCK"), (2, "B"), (10, 1), (20, 2),
            (0, "LINE"), (8, "0"), (10, 1), (20, 2), (11, 4), (21, 2),
            (0, "CIRCLE"), (8, "0"), (10, 2), (20, 2), (40, 2),
            (0, "ENDBLK"),
        ]
        entities = [
            (0, "INSERT"), (2, "b"), (8, "VISIBLE"), (10, 10), (20, 20), (41, 2), (42, 2), (50, 90),
            (0, "LINE"), (8, "CENTER"), (10, 0), (20, 0), (11, 3), (21, 4),
            (0, "ARC"), (8, "OUTLINE"), (10, 0), (20, 0), (40, 6), (50, 350), (51, 30),
            (0, "LWPOLYLINE"), (90, 3), (70, 1), (10, 0), (20, 0), (42, 1),
            (10, 8), (20, 0), (10, 8), (20, 7),
            (0, "POLYLINE"), (8, "HATCH"), (70, 1),
            (0, "VERTEX"), (10, 0), (20, 0), (0, "VERTEX"), (10, 4), (20, 0),
            (0, "VERTEX"), (10, 4), (20, 3), (0, "SEQEND"),
            (0, "MTEXT"), (10, 1), (20, 2), (3, r"{\fArial;4×%%c10}\P"), (1, r"\U+22055 %%d %%p"),
            (0, "TEXT"), (10, 1), (20, 2), (1, r"R2 %%c4"),
            (0, "DIMENSION"), (8, "DIM"), (10, 2), (20, 8), (11, 3), (21, 9),
            (13, 0), (23, 0), (14, 120), (24, 0), (70, 1), (42, 119.98), (1, "120"),
        ]
        parsed = parse_dxf_drawing(_dxf(entities, blocks=blocks).encode())
        self.assertEqual(parsed["insunits"], 4)
        line = parsed["lines"][0]
        self.assertEqual(line["layer"], "VISIBLE")
        self.assertEqual(line["start"], (10.0, 20.0))
        self.assertEqual(line["end"], (10.0, 26.0))
        self.assertEqual(parsed["circles"][0]["center"], (10.0, 22.0))
        self.assertEqual(parsed["circles"][0]["radius"], 4.0)
        self.assertEqual(parsed["arcs"][0]["sweep_deg"], 40.0)
        bulge = parsed["arcs"][1]
        self.assertEqual((bulge["center"], bulge["radius"], bulge["sweep_deg"]), ((4.0, 0.0), 4.0, 180.0))
        self.assertTrue(next(e for e in parsed["entities"] if e["type"] == "POLYLINE")["closed"])
        self.assertEqual(parsed["texts"][0]["text"], "4×Ø10\nØ5 ° ±")
        dim = parsed["dimensions"][0]
        self.assertEqual(dim["text"], "120")
        self.assertEqual(dim["measurement"], 119.98)
        self.assertEqual(dim["coordinates"]["14"], (120.0, 0.0))

    def test_pdf_beziers_polygon_hatching_frames_crop_and_raster(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=600, height=400)
            page.draw_rect(pymupdf.Rect(12, 12, 588, 388))
            page.draw_rect(pymupdf.Rect(345, 319, 585, 386))
            page.insert_text((357, 340), "Material: Q235B")
            page.draw_circle((180, 160), 40)
            vertices = [(370 + 29 * math.cos(math.tau * i / 19),
                         124 + 29 * math.sin(math.tau * i / 19)) for i in range(19)]
            for start, end in zip(vertices, vertices[1:] + vertices[:1]):
                page.draw_line(start, end)
            for shift in range(0, 35, 4):
                page.draw_line((220 + shift, 270), (251 + shift, 239), width=0.4)
            page.insert_text((35, 35), "All dimensions mm")
            data = doc.tobytes()
        result = parse_pdf_vector_drawing(data)
        self.assertTrue(result["is_vector_drawing"])
        self.assertEqual(result["hatch_filtered_count"], 9)
        self.assertEqual(len(result["geometry_lines"]), 0)
        self.assertEqual({c["source"] for c in result["circles"]}, {"bezier_fit", "polygon_fit"})
        a, b = sorted(result["circles"], key=lambda c: c["center"])
        for circle, cx, cy, radius in [(a, 180, 160, 40), (b, 370, 124, 29)]:
            self.assertAlmostEqual(circle["center"][0], cx * 25.4 / 72, delta=0.015)
            self.assertAlmostEqual(circle["center"][1], (400 - cy) * 25.4 / 72, delta=0.015)
            self.assertAlmostEqual(circle["radius"], radius * 25.4 / 72, delta=0.015)
        self.assertEqual([t["text"] for t in result["title_block_texts"]], ["Material: Q235B"])
        cropped = parse_pdf_vector_drawing(data, crop={"x": 0.5, "y": 0, "w": 0.5, "h": 0.8})
        self.assertEqual(len(cropped["circles"]), 1)
        self.assertEqual(cropped["circles"][0]["center"], b["center"])

        image = io.BytesIO()
        Image.new("RGB", (120, 160), "white").save(image, "JPEG")
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_image(page.rect, stream=image.getvalue())
            page.insert_text((60, 60), "Optical text layer mm 1:1")
            data = doc.tobytes()
        ir = extract_vector_drawing_ir(data)
        self.assertFalse(ir["is_vector_drawing"])
        self.assertEqual(ir["mode"], "raster_only")
        self.assertFalse(reconstruct_instruction_from_vector_ir(ir)["can_reconstruct_offline"])

    def test_refuses_missing_units_thickness_and_conflicts(self):
        cases = [
            (_unscaled_plate(), "missing_dimensions", "thickness"),
            (_unscaled_plate(front=120, units=False), "missing_dimensions", "unit"),
            (_unscaled_plate(front=110), "conflicts", "外包络"),
            (_unscaled_plate(front=120, callout="Ø10 盲"), "missing_dimensions", "hole_depth"),
            (_unscaled_plate(front=120, callout="Ø10 通孔", pocket="矩形腔"), "missing_dimensions", "pocket_depth"),
            (_unscaled_plate(front=120, callout="Ø11 通孔"), "conflicts", "圈数或直径"),
        ]
        for source, field, keyword in cases:
            with self.subTest(keyword=keyword):
                result = reconstruct_instruction_from_vector_ir(extract_vector_drawing_ir(source))
                self.assertFalse(result["can_reconstruct_offline"])
                self.assertIsNone(result["instruction"])
                self.assertTrue(any(keyword in s for s in result[field]), result["reason"])

        writer = DxfDrawingWriter()
        writer.add_rect(30, 40, 60, 40, "OUTLINE")
        writer.add_rect(30, 100, 60, 8, "OUTLINE")
        writer.add_circle(42, 52, 2.5)
        writer.add_dim_h(30, 90, 108, 115, "120")
        writer.add_text(45, 60, "Ø10 通孔", layer="DIM")
        data = writer.to_dxf_string()
        ir = extract_vector_drawing_ir(data)
        self.assertEqual(ir["scale_factor"], 2.0)
        result = reconstruct_instruction_from_vector_ir(ir)
        self.assertTrue(result["ok"], result["reason"])
        self.assertEqual(result["geometry_requirements"]["expected_dims_mm"], [120, 80, 16])
        writer.add_text(240, 45, "Scale: 1:1")
        result = reconstruct_instruction_from_vector_ir(extract_vector_drawing_ir(writer.to_dxf_string()))
        self.assertFalse(result["ok"])
        self.assertTrue(any("总尺寸" in item for item in result["conflicts"]))

    def test_geometry_requirements_for_pocket_and_counterbore(self):
        with _test_directory() as root:
            for index, (pocket, callout, cb) in enumerate((
                ("矩形腔 深6", "Ø10 深9 / CBØ16×3", True),
                ("矩形通槽", "Ø10 通孔", False),
            )):
                with self.subTest(pocket=pocket):
                    result = reconstruct_instruction_from_vector_ir(extract_vector_drawing_ir(
                        _unscaled_plate(front=120, callout=callout, pocket=pocket, cb=cb)))
                    self.assertTrue(result["ok"], result["reason"])
                    self.assertEqual(result["archetype"], "prismatic_plate_with_pocket")
                    norm = schema.validate_instruction(result["instruction"])
                    self.assertEqual([feature["op"] for feature in norm["features"]], ["extrude", "hole", "cut"])
                    self.assertEqual(norm["features"][2]["through"], not cb)
                    if cb:
                        self.assertEqual(norm["features"][1]["type"], "counterbore")
                        self.assertEqual(norm["features"][1]["depth"], 9)
                    built = occ_builder.build_part_occ(norm, out_dir=root / str(index), project_root=root,
                                                       geometry_requirements=result["geometry_requirements"])
                    self.assertEqual(built["acceptance"]["status"], "PASS", built["acceptance"]["failures"])
                    volume = 120 * 80 * 16 - 45 * 22 * (6 if cb else 16)
                    volume -= math.pi * (5 ** 2 * (9 if cb else 16) + (8 ** 2 - 5 ** 2) * (3 if cb else 0))
                    self.assertAlmostEqual(built["acceptance"]["measurement"]["volume_mm3"], volume, delta=0.01)
                    if not cb:
                        slot, = result["geometry_requirements"]["expected_through_slots"]
                        self.assertEqual(slot["bounds_2d_mm"], [40.0, 35.0, 85.0, 57.0])
                        self.assertEqual(slot["depth_mm"], 16.0)

    def test_summary_and_invalid_input(self):
        text = _unscaled_plate(front=120)
        with _test_directory() as root:
            path = root / "drawing.dxf"
            path.write_text(text, encoding="utf-8")
            ir = extract_vector_drawing_ir(str(path))
        summary = format_vector_ir_for_planner(ir)
        for value in ("DXF", "mm", "比例", "Ø10", "模型中心 (20, 20)", "标注转录"):
            self.assertIn(value, summary)
        self.assertLessEqual(len(format_vector_ir_for_planner(ir, max_chars=50)), 50)
        self.assertEqual(format_vector_ir_for_planner(ir, max_chars=0), "")
        for source in (b"", b"AutoCAD Binary DXF\r\n\x1a\x00", "0\nSECTION\n2\nENTITIES\n0\nEOF\n"):
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError, "DXF"):
                    parse_dxf_drawing(source)
        with self.assertRaisesRegex(ValueError, "超过大小上限"):
            parse_dxf_drawing(text, max_bytes=80)
        with self.assertRaisesRegex(ValueError, "PDF"):
            parse_pdf_vector_drawing(b"%PDF-1.7\ninvalid")
        with pymupdf.open() as doc:
            doc.new_page()
            data = doc.tobytes()
            protected = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                                    owner_pw=uuid4().hex, user_pw=uuid4().hex)
        with self.assertRaisesRegex(ValueError, "超出范围"):
            parse_pdf_vector_drawing(data, page=2)
        with self.assertRaisesRegex(ValueError, "大小上限"):
            parse_pdf_vector_drawing(data, max_bytes=20)
        with self.assertRaisesRegex(ValueError, "归一化"):
            parse_pdf_vector_drawing(data, crop={"x": 0.5, "y": 0, "w": 0.7, "h": 0.9})
        with self.assertRaisesRegex(ValueError, "加密"):
            parse_pdf_vector_drawing(protected)


if __name__ == "__main__":
    unittest.main()
