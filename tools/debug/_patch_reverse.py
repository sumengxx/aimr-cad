# -*- coding: utf-8 -*-
"""补丁：平面切除/孔切除支持 reverse（向下切），builder 透传 reverse。"""
from pathlib import Path

A = Path(__file__).resolve().parents[1] / "src" / "core" / "api_functions.py"
B = Path(__file__).resolve().parents[1] / "src" / "core" / "builder.py"
NL = "\r\n"

# ---------- api_functions ----------
t = A.read_bytes().decode("utf-8")


def sub(text, old, new, label, count=1):
    o, n = old.replace("\n", NL), new.replace("\n", NL)
    assert text.count(o) == count, f"[{label}] 锚点匹配 {text.count(o)} 次（应为 {count}）"
    text = text.replace(o, n)
    print(f"  ✅ {label}")
    return text


# 1) cut_profile_at 签名 + FeatureCut3 方向（出现 1 次）
t = sub(
    t,
    '''def cut_profile_at(model, plane: str, profile: dict, depth_mm: float = None,
                   start_mm: float = 0.0, draft_angle: float = 0.0):''',
    '''def cut_profile_at(model, plane: str, profile: dict, depth_mm: float = None,
                   start_mm: float = 0.0, draft_angle: float = 0.0,
                   reverse: bool = False):''',
    "cut_profile_at 签名加 reverse",
)
# 2) cut_circles_at 签名
t = sub(
    t,
    '''def cut_circles_at(model, plane: str, positions, diameter_mm: float,
                   depth_mm: float = None, start_mm: float = 0.0):''',
    '''def cut_circles_at(model, plane: str, positions, diameter_mm: float,
                   depth_mm: float = None, start_mm: float = 0.0,
                   reverse: bool = False):''',
    "cut_circles_at 签名加 reverse",
)
# 3) 两处 FeatureCut3 方向位（cut_profile_at / cut_circles_at 内各一次）
t = sub(
    t,
    '''    feat = fm.FeatureCut3(
        True, False, False,
        1 if through else 0, 0,''',
    '''    feat = fm.FeatureCut3(
        True, False, bool(reverse),
        1 if through else 0, 0,''',
    "两处 FeatureCut3 方向位接 reverse",
    count=2,
)
A.write_bytes(t.encode("utf-8"))

# ---------- builder ----------
t = B.read_bytes().decode("utf-8")
# 4) cut 平面分支透传 reverse
t = sub(
    t,
    '''                feat = _step(model, f"{path} 切除",
                             lambda f=f, d=depth: api.cut_profile_at(
                                 model, f["plane"], f["profile"], d,
                                 f.get("start_offset", 0.0), f.get("draft_angle", 0.0)))''',
    '''                feat = _step(model, f"{path} 切除",
                             lambda f=f, d=depth: api.cut_profile_at(
                                 model, f["plane"], f["profile"], d,
                                 f.get("start_offset", 0.0), f.get("draft_angle", 0.0),
                                 f.get("reverse", False)))''',
    "cut 平面分支透传 reverse",
)
# 5) hole 平面分支（cut_circles_at 两处调用）透传 reverse
t = sub(
    t,
    '''                                 model, f["plane"], positions, f["diameter"],
                                 depth, f.get("start_offset", 0.0))''',
    '''                                 model, f["plane"], positions, f["diameter"],
                                 depth, f.get("start_offset", 0.0),
                                 f.get("reverse", False))''',
    "hole 平面分支透传 reverse",
    count=2,
)
B.write_bytes(t.encode("utf-8"))
print("补丁完成")
