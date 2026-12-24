# -*- coding: utf-8 -*-
"""_build_v2 集成路径冒烟测试（伪造 api 层，不启动 SolidWorks）。临时脚本。"""
import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core import api_functions as api
from core import builder

state = {"vol": 0.0, "bodies": 1}


def fake_rebuild(model):
    pass


def fake_volume(model):
    return state["vol"]


def fake_bodies(model):
    return state["bodies"]


def fake_box(model):
    return ((0.06, 0.06, 0.075), None)


def fake_name(feat, name):
    return True


def _area(profile):
    if profile["type"] == "circle":
        return math.pi * profile["r"] ** 2
    if profile["type"] == "rect":
        return profile["w"] * profile["h"]
    pts = profile["points"]
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def fake_extrude_profile_at(model, plane, profile, depth, start=0.0, merge=True, draft=0.0):
    state["vol"] += _area(profile) * depth * 1e-9
    return ("extrude", start, depth)


def fake_extrude_on_ref(model, info, profile, depth, merge=True, draft=0.0, reverse=False):
    state["vol"] += _area(profile) * depth * 1e-9
    return ("extrude_on_ref", depth)


def fake_revolve_sphere_at(model, plane, cx, cy, r, merge):
    state["vol"] += (4 / 3) * math.pi * r ** 3 * 1e-9
    return ("sphere", r)


def fake_cut_profile_at(model, plane, profile, depth=None, start=0.0, draft=0.0,
                        *args, **kwargs):
    if depth:
        state["vol"] -= _area(profile) * depth * 1e-9
    return ("cut",)


def fake_cut_circles_at(model, plane, positions, dia, depth=None, start=0.0,
                        *args, **kwargs):
    if depth:
        state["vol"] -= len(positions) * math.pi * (dia / 2) ** 2 * depth * 1e-9
    return ("hole",)


def fake_tree(model):
    return ["S1[Revolve]", "F2_embed[Extrusion]", "F2[Extrusion]", "H1[Cut]"]


class FakeSession:
    def __init__(self, visible=True):
        pass

    def new_part(self):
        return object()

    def save_as(self, path):
        Path(path).write_bytes(b"offline diagnostic fixture, not a SolidWorks part")
        return True

    def close_current(self):
        pass


api.rebuild = fake_rebuild
api.volume_m3 = fake_volume
api.body_count = fake_bodies
api.read_part_box_m = fake_box
api.set_feature_name = fake_name
api.extrude_profile_at = fake_extrude_profile_at
api.extrude_on_ref = fake_extrude_on_ref
api.revolve_sphere_at = fake_revolve_sphere_at
api.cut_profile_at = fake_cut_profile_at
api.cut_circles_at = fake_cut_circles_at
api.feature_tree = fake_tree
builder.SWSession = FakeSession

instr = {
    "version": "2.0", "unit": "mm", "name": "冒烟-球+埋入",
    "features": [
        # 乱序书写：细节在前、主体在后，验证分层重排 + 依赖保持
        {"id": "H1", "op": "hole", "plane": "front", "start_offset": 0,
         "diameter": 6, "positions": [[0, 0]], "depth": 5, "through": False},
        {"id": "F2", "op": "extrude", "plane": "front", "start_offset": 25,
         "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 20},
         "depth": 20, "merge": True},          # 球面上部分接触 → 应拆埋入段
        {"id": "S1", "op": "sphere", "plane": "front", "center": [0, 0],
         "diameter": 60, "merge": False},
    ],
}

with tempfile.TemporaryDirectory() as directory:
    previous = Path(directory) / "冒烟-球+埋入.sldprt"
    previous.write_bytes(b"previous accepted model")
    rep = builder._build_v2(builder.schema.validate_instruction(instr), out_dir=directory)
    assert rep["ok"] is False, "离线扫描缺失不得冒充几何验收通过"
    assert rep["delivery_status"] == "needs_review", rep["validation"]
    assert rep["save_ok"] is True and "_diagnostics" in rep["saved"]
    assert previous.read_bytes() == b"previous accepted model"
    assert (Path(rep["artifact_dir"]) / "build_report.json").is_file()
    assert not list(Path(directory).rglob("latest.json")), "诊断件不得更新最新版本"
ids = [m["id"] for m in rep["execution_order"]]
assert ids == ["S1", "F2", "H1"], f"执行顺序错误: {ids}"
assert len(rep["junctions"]) == 1 and "F2" in rep["junctions"][0], \
    f"埋入段未拆分: {rep['junctions']}"
assert rep["quality"]["available"] is False, "离线质量扫描应降级"
print("[SMOKE OK] 执行顺序:", ids)
print("[SMOKE OK] junctions:", rep["junctions"])
print("[SMOKE OK] saved:", rep["saved"])
print("[SMOKE OK] warnings:", rep["warnings"])
