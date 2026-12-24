# -*- coding: utf-8 -*-
"""一次性补丁：api_functions.py 增加圆轮廓 / 盲切 / 多级凸台（CRLF 精确替换）。"""
from pathlib import Path

P = Path(__file__).resolve().parents[1] / "src" / "core" / "api_functions.py"
t = P.read_bytes().decode("utf-8")

NL = "\r\n"


def sub(old: str, new: str, label: str):
    global t
    o = old.replace("\n", NL)
    n = new.replace("\n", NL)
    assert t.count(o) == 1, f"[{label}] 锚点匹配 {t.count(o)} 次（应为 1）"
    t = t.replace(o, n)
    print(f"  ✅ {label}")


sub(
    '''    画完先补驱动尺寸（关闭草图前），返回 {"dims_added", "warnings", "sketch_manager"}。
    """
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    if profile["type"] == "rect":''',
    '''    画完先补驱动尺寸（关闭草图前），返回 {"dims_added", "warnings", "sketch_manager"}。
    """
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    if profile["type"] == "circle":
        sk.CreateCircleByRadius(mm_to_m(profile["cx"]), mm_to_m(profile["cy"]), 0.0,
                                mm_to_m(profile["r"]))
    elif profile["type"] == "rect":''',
    "草图函数支持 circle 轮廓",
)

sub(
    '''def cut_profile_through_all(model, profile: dict):
    """在当前选中面上画轮廓并完全贯穿切除（T1=1 ThroughAll）。"""''',
    '''def cut_profile_through_all(model, profile: dict, depth_mm: float | None = None):
    """在当前选中面上画轮廓并切除：depth_mm=None 完全贯穿（T1=1），否则盲切（T1=0）。"""''',
    "切除函数支持盲切深度",
)

sub(
    '''    feat = fm.FeatureCut3(
        True, False, False, 1, 0,        # Sd, Flip, Dir, T1=ThroughAll, T2
        0.0, 0.002,                      # D1, D2（拔模未启用）''',
    '''    feat = fm.FeatureCut3(
        True, False, False, 1 if depth_mm is None else 0, 0,   # T1: ThroughAll / Blind
        mm_to_m(depth_mm) if depth_mm else 0.0, 0.002,          # D1（盲切深度）/ D2''',
    "FeatureCut3 盲切参数",
)

sub(
    '''    p = Path(path)
    return bool(ok and p.exists() and p.stat().st_size > 0)''',
    '''    p = Path(path)
    return bool(ok and p.exists() and p.stat().st_size > 0)


def boss_extrude_on_face(model, profile: dict, depth_mm: float):
    """在当前实体顶面画轮廓并拉伸凸台（多级特征，v1.1）。"""
    _, box = read_part_box_m(model)
    z_top = max(float(box[2]), float(box[5]))
    if profile["type"] == "circle":
        cx, cy = float(profile["cx"]), float(profile["cy"])
    elif profile["type"] == "rect":
        cx, cy = profile["x"] + profile["w"] / 2.0, profile["y"] + profile["h"] / 2.0
    else:
        xs = [float(q[0]) for q in profile["points"]]
        ys = [float(q[1]) for q in profile["points"]]
        cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
    if not select_face_by_point(model, mm_to_m(cx), mm_to_m(cy), z_top):
        raise RuntimeError("boss_extrude_on_face: 未能选中顶面")
    sk = cast(model.SketchManager, "ISketchManager")
    sk.InsertSketch(True)
    if profile["type"] == "circle":
        sk.CreateCircleByRadius(mm_to_m(cx), mm_to_m(cy), 0.0, mm_to_m(profile["r"]))
    elif profile["type"] == "rect":
        sk.CreateCornerRectangle(
            mm_to_m(profile["x"]), mm_to_m(profile["y"]), 0.0,
            mm_to_m(profile["x"] + profile["w"]), mm_to_m(profile["y"] + profile["h"]), 0.0)
    else:
        pts = profile["points"]
        n = len(pts)
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            sk.CreateLine(mm_to_m(x1), mm_to_m(y1), 0.0, mm_to_m(x2), mm_to_m(y2), 0.0)
    sk.InsertSketch(True)
    return boss_extrude(model, depth_mm)''',
    "新增 boss_extrude_on_face（多级凸台）",
)

# 切除草图的轮廓绘制同样补 circle 分支（cut 函数内的 if rect / else 结构）
sub(
    '''    sk.InsertSketch(True)
    if profile["type"] == "rect":
        sk.CreateCornerRectangle(
            mm_to_m(profile["x"]), mm_to_m(profile["y"]), 0.0,
            mm_to_m(profile["x"] + profile["w"]), mm_to_m(profile["y"] + profile["h"]), 0.0,
        )
    else:
        pts = profile["points"]
        n = len(pts)
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            sk.CreateLine(mm_to_m(x1), mm_to_m(y1), 0.0, mm_to_m(x2), mm_to_m(y2), 0.0)
    sk.InsertSketch(True)
    fm = cast(model.FeatureManager, "IFeatureManager")''',
    '''    sk.InsertSketch(True)
    if profile["type"] == "circle":
        sk.CreateCircleByRadius(mm_to_m(profile["cx"]), mm_to_m(profile["cy"]), 0.0,
                                mm_to_m(profile["r"]))
    elif profile["type"] == "rect":
        sk.CreateCornerRectangle(
            mm_to_m(profile["x"]), mm_to_m(profile["y"]), 0.0,
            mm_to_m(profile["x"] + profile["w"]), mm_to_m(profile["y"] + profile["h"]), 0.0,
        )
    else:
        pts = profile["points"]
        n = len(pts)
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            sk.CreateLine(mm_to_m(x1), mm_to_m(y1), 0.0, mm_to_m(x2), mm_to_m(y2), 0.0)
    sk.InsertSketch(True)
    fm = cast(model.FeatureManager, "IFeatureManager")''',
    "切除草图支持 circle 轮廓",
)

P.write_bytes(t.encode("utf-8"))
print("api_functions.py 补丁完成")
