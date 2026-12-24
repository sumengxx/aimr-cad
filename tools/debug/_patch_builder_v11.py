# -*- coding: utf-8 -*-
"""一次性补丁：builder.py 接入 features 多级凸台与盲切深度（CRLF）。"""
from pathlib import Path

P = Path(__file__).resolve().parents[1] / "src" / "core" / "builder.py"
t = P.read_bytes().decode("utf-8")
NL = "\r\n"


def sub(old: str, new: str, label: str):
    global t
    o, n = old.replace("\n", NL), new.replace("\n", NL)
    assert t.count(o) == 1, f"[{label}] 锚点匹配 {t.count(o)} 次"
    t = t.replace(o, n)
    print(f"  ✅ {label}")


sub(
    '''    _step(model, "拉伸凸台", lambda: api.boss_extrude(model, base["depth"]))
    print(f"[build] 拉伸凸台: {base['depth']:g}mm")

    # 2) 切除（在实体顶面画轮廓，完全贯穿）''',
    '''    _step(model, "拉伸凸台", lambda: api.boss_extrude(model, base["depth"]))
    print(f"[build] 拉伸凸台: {base['depth']:g}mm")

    # 1.1) 多级凸台（v1.1 features：在当前实体顶面叠加拉伸）
    for i, ft in enumerate(norm.get("features") or []):
        _step(model, f"凸台[{i}]拉伸",
              lambda ft=ft: api.boss_extrude_on_face(model, ft["profile"], ft["depth"]))
        print(f"[build] 顶面凸台[{i}]: {ft['profile']['type']} 深 {ft['depth']:g}mm")

    # 2) 切除（在实体顶面画轮廓，贯穿或盲切）''',
    "features 多级凸台接入",
)

sub(
    '''        _step(model, f"贯穿切除[{i}]", lambda: api.cut_profile_through_all(model, c["profile"]))''',
    '''        _cut_depth = None if c.get("through_all") else c.get("depth")
        _step(model, f"贯穿切除[{i}]",
              lambda c=c, d=_cut_depth: api.cut_profile_through_all(model, c["profile"], depth_mm=d))''',
    "切除深度透传（贯穿/盲切）",
)

P.write_bytes(t.encode("utf-8"))
print("builder.py 补丁完成")
