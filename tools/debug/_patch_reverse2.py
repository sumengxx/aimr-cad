# -*- coding: utf-8 -*-
"""补丁②：builder.py 透传 reverse（cut 平面分支 + hole plain 调用点）。"""
from pathlib import Path

B = Path(__file__).resolve().parents[1] / "src" / "core" / "builder.py"
t = B.read_bytes().decode("utf-8")
NL = "\r\n"


def sub(old, new, label):
    global t
    o, n = old.replace("\n", NL), new.replace("\n", NL)
    assert t.count(o) == 1, f"[{label}] 锚点匹配 {t.count(o)} 次"
    t = t.replace(o, n)
    print(f"  ✅ {label}")


sub(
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

sub(
    '''                        feat = _step(model, f"{path} 孔",
                                     lambda: api.cut_circles_at(
                                         model, f["plane"], positions, f["diameter"], depth,
                                         f.get("start_offset", 0.0)))''',
    '''                        feat = _step(model, f"{path} 孔",
                                     lambda: api.cut_circles_at(
                                         model, f["plane"], positions, f["diameter"], depth,
                                         f.get("start_offset", 0.0),
                                         f.get("reverse", False)))''',
    "hole plain 调用点透传 reverse",
)

B.write_bytes(t.encode("utf-8"))
print("builder 补丁②完成")
