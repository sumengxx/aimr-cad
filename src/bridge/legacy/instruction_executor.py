# -*- coding: utf-8 -*-
"""指令执行器：JSON 建模指令 → SolidWorks 参数化模型（带特征树）。

执行顺序固定：基础特征（草图+拉伸凸台）→ features 按序。
任何单步失败都会记录到 errors 并继续后续独立特征；基础特征失败则终止。
"""

from bridge.legacy import api_functions as api
from bridge.sw_session import cast


class Executor:
    def __init__(self, model):
        self.model = model
        self.errors = []
        self.warnings = []
        self.base_rect = None    # (x1, y1, x2, y2) mm，用于竖直边圆角定位
        self.base_depth = None   # mm
        self.base_plane = "front"

    # ---------------------------------------------------------------- 主流程

    def execute(self, instr: dict) -> dict:
        base_ok = self._base(instr["base_feature"])
        if base_ok:
            for i, f in enumerate(instr.get("features", [])):
                try:
                    self._feature(f)
                except Exception as exc:
                    self.errors.append(f"features[{i}]({f.get('type')}) 执行失败: {exc}")
        api.rebuild(self.model)

        tree = api.feature_tree(self.model)
        bbox = None
        try:
            bbox = api.bbox_mm(self.model)
        except Exception as exc:
            self.warnings.append(f"包围盒读取失败: {exc}")

        return {
            "ok": not self.errors,
            "errors": self.errors,
            "warnings": self.warnings,
            "feature_tree": [f"{n}[{t}]" for n, t in tree],
            "bbox_mm": {"L": bbox[0], "W": bbox[1], "H": bbox[2]} if bbox else None,
        }

    # ---------------------------------------------------------------- 各步骤

    def _base(self, base: dict) -> bool:
        try:
            self.base_plane = base["plane"]
            api.select_plane(self.model, self.base_plane)
            api.begin_sketch(self.model)
            sk = base["sketch"]
            if sk["type"] == "rect":
                x1, y1, x2, y2 = sk["rect"]
                api.sketch_rectangle(self.model, x1, y1, x2, y2)
                self.base_rect = (x1, y1, x2, y2)
            else:
                cx, cy, r = sk["circle"]
                api.sketch_circles(self.model, [(cx, cy, r)])
                self.base_rect = (cx - r, cy - r, cx + r, cy + r)
            api.end_sketch(self.model)
            api.boss_extrude(self.model, base["depth"])
            self.base_depth = base["depth"]
            return True
        except Exception as exc:
            self.errors.append(f"基础特征失败: {exc}")
            return False

    def _feature(self, f: dict):
        t = f["type"]
        if t == "hole_group":
            self._holes(f)
        elif t == "fillet":
            self._fillet(f)
        elif t in ("rect_cut", "circle_cut"):
            self._cut(f)
        else:  # schema 已拦截，防御性兜底
            raise api.SWAPIError(f"未知特征类型 {t}")

    def _holes(self, f: dict):
        r_mm = f["diameter"] / 2.0
        circles = [(x, y, r_mm) for x, y in f["positions"]]
        api.clear_selection(self.model)
        api.select_plane(self.model, self.base_plane)
        api.begin_sketch(self.model)
        api.sketch_circles(self.model, circles)
        api.end_sketch(self.model)
        api.cut_active_sketch(self.model, through=True)

    def _fillet(self, f: dict):
        if self.base_rect is None or self.base_depth is None:
            raise api.SWAPIError("基础特征缺失，无法定位竖直边")
        x1, y1, x2, y2 = self.base_rect
        corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
        api.fillet_vertical_edges(self.model, corners, self.base_depth, f["radius"])

    def _cut(self, f: dict):
        api.clear_selection(self.model)
        api.select_plane(self.model, self.base_plane)
        api.begin_sketch(self.model)
        if f["type"] == "rect_cut":
            api.sketch_rectangle(self.model, *f["rect"])
        else:
            api.sketch_circles(self.model, [f["circle"]])
        api.end_sketch(self.model)
        api.cut_active_sketch(self.model, through=f["through"], depth_mm=f.get("depth"))


def execute_instruction(model, instr: dict) -> dict:
    return Executor(model).execute(instr)
