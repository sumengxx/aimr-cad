# -*- coding: utf-8 -*-
"""front 平面孔/切除选面前切 *Top 视角（修正缩进版）。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")
if "TOP 视角选面" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


reps = []

reps.append((
    '''                    else:
                        feat = _step(model, f"{path} 孔",
                                     lambda: api.cut_circles_at(
                                         model, f["plane"], positions, f["diameter"], depth,
                                         f.get("start_offset", 0.0)))
                    method = "tap_drill" if htype == "threaded" else "plain_cut"''',
    '''                    else:
                        # TOP 视角选面（SelectByID2 点选依赖相机射线）
                        model.ShowNamedView2("*Top", 5)
                        model.ViewZoomtofit2()
                        feat = _step(model, f"{path} 孔",
                                     lambda: api.cut_circles_at(
                                         model, f["plane"], positions, f["diameter"], depth,
                                         f.get("start_offset", 0.0)))
                    method = "tap_drill" if htype == "threaded" else "plain_cut"'''))

reps.append((
    '''            else:
                feat = _step(model, f"{path} 切除",
                             lambda f=f, d=depth: api.cut_profile_at(
                                 model, f["plane"], f["profile"], d,
                                 f.get("start_offset", 0.0), f.get("draft_angle", 0.0)))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            prev_vol, _iss = _post_body_check(model, fid, prev_vol, mode="cut")''',
    '''            else:
                # TOP 视角选面（SelectByID2 点选依赖相机射线）
                model.ShowNamedView2("*Top", 5)
                model.ViewZoomtofit2()
                feat = _step(model, f"{path} 切除",
                             lambda f=f, d=depth: api.cut_profile_at(
                                 model, f["plane"], f["profile"], d,
                                 f.get("start_offset", 0.0), f.get("draft_angle", 0.0)))
            api.set_feature_name(feat, fid)
            api.rebuild(model)
            prev_vol, _iss = _post_body_check(model, fid, prev_vol, mode="cut")'''))

fails = []
for i, (o, n) in enumerate(reps, 1):
    oc, nc = crlf(o), crlf(n)
    cnt = t.count(oc)
    if cnt != 1:
        fails.append((i, cnt))
        continue
    t = t.replace(oc, nc)
if fails:
    print("FAIL", fails)
    sys.exit(1)
p.write_bytes(t.encode("utf-8"))
print("OK 2")
