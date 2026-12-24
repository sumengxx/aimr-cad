# -*- coding: utf-8 -*-
"""侧平面选面前转视角 + 失败自动换视角重试。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")
if "选面前先转视角" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


# 1) cut 侧平面：主视角失败换另一侧重试
old1 = '''                if prof.get("type") == "circle":
                    side_circle = (cxx, cyy, rr)
                print(f"[build-v2] {fid} 侧平面切除 @{kind}面 x={start:g} "
                      f"pick=({u_pick:g},{v_pick:g})")
            if info is not None:
                if side_circle is not None:
                    _scx, _scy, _srr = side_circle
                    feat = _step(model, f"{path} 切除",
                                 lambda: api.cut_circles_on_ref(
                                     model, info, [[_scx, _scy]], _srr * 2.0, depth,
                                     reverse=f.get("reverse", False)))
                else:'''
new1 = '''                if prof.get("type") == "circle":
                    side_circle = (cxx, cyy, rr)
                print(f"[build-v2] {fid} 侧平面切除 @{kind}面 x={start:g} "
                      f"pick=({u_pick:g},{v_pick:g})")
            if info is not None:
                if side_circle is not None:
                    # SelectByID2 点选面依赖当前视角（相机射线拾取）：
                    # 先转到目标面正对视角，失败换另一侧重试（native 教训收编）
                    _views = (("*Left", 3), ("*Right", 4)) if kind == "left" \\
                        else (("*Right", 4), ("*Left", 3))
                    feat = None
                    _last_exc = None
                    for _vn, _sid in _views:
                        model.ShowNamedView2(_vn, _sid)
                        model.ViewZoomtofit2()
                        try:
                            _scx, _scy, _srr = side_circle
                            feat = _step(model, f"{path} 切除",
                                         lambda: api.cut_circles_on_ref(
                                             model, info, [[_scx, _scy]],
                                             _srr * 2.0, depth,
                                             reverse=f.get("reverse", False)))
                            break
                        except BuildError as _be:
                            _last_exc = _be
                            feat = None
                    if feat is None:
                        raise _last_exc
                else:'''
r1 = t.count(crlf(old1)) == 1
if r1:
    t = t.replace(crlf(old1), crlf(new1))

# 2) SimpleHole2 侧平面孔：同样双视角重试
old2 = '''                else:
                    start = float(f.get("start_offset", 0.0))
                    d_eff = depth if depth is not None else 60.0
                    ft = None
                    for k, (u, v) in enumerate(positions, 1):
                        ft = _step(model, f"{path} SimpleHole2",
                                   lambda u=u, v=v: api.simple_hole2(
                                       model, (start, float(u), float(v)),
                                       f["diameter"], d_eff))
                        api.set_feature_name(
                            ft, f"{fid}_{k}" if len(positions) > 1 else fid)
                    method = "simple_hole2"
                    feat = ft'''
new2 = '''                else:
                    start = float(f.get("start_offset", 0.0))
                    d_eff = depth if depth is not None else 60.0
                    ft = None
                    for k, (u, v) in enumerate(positions, 1):
                        pt = (start, float(u), float(v))
                        ft = None
                        for _vn, _sid in (("*Left", 3), ("*Right", 4)):
                            # 选面前转视角（相机射线拾取），失败换侧重试
                            model.ShowNamedView2(_vn, _sid)
                            model.ViewZoomtofit2()
                            try:
                                ft = _step(model, f"{path} SimpleHole2",
                                           lambda pt=pt: api.simple_hole2(
                                               model, pt, f["diameter"], d_eff))
                                break
                            except BuildError:
                                ft = None
                        if ft is None:
                            raise BuildError(f"{path} SimpleHole2",
                                             f"两个视角均选面失败: {pt}")
                        api.set_feature_name(
                            ft, f"{fid}_{k}" if len(positions) > 1 else fid)
                    method = "simple_hole2"
                    feat = ft'''
r2 = t.count(crlf(old2)) == 1
if r2:
    t = t.replace(crlf(old2), crlf(new2))

if not (r1 and r2):
    print("FAIL", r1, r2)
    sys.exit(1)
p.write_bytes(t.encode("utf-8"))
print("OK 2")
