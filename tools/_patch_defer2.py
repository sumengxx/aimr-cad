# -*- coding: utf-8 -*-
"""延后圆角：插入在循环收尾（pending 完成）之后。CRLF 安全。"""
import sys
from pathlib import Path

p = Path("src/core/builder.py")
t = p.read_bytes().decode("utf-8")
if "延后圆角：在完成态几何上重找边再倒" in t:
    print("[SKIP] 已打补丁")
    sys.exit(0)


def crlf(s):
    return s.replace("\r\n", "\n").replace("\n", "\r\n")


old = '''        pending = None

    api.rebuild(model)
    vol = api.volume_m3(model)'''
new = '''        pending = None

    # 延后圆角：在完成态几何上重找边再倒（细节最后；建模中段创建偶发不生效）
    for (_dp, _dfid, _df, _dsrc, _dface) in deferred_fillets:
        try:
            z_edge = float(_dsrc["z1"] if _dface.startswith("top") else _dsrc["z0"])
            edges = _edges_on_profile_at_z(
                api.find_edges_at_z(model, z_edge), _dsrc["profile"])
            if not edges:
                warnings.append(f"{_dp}: 延后圆角没有找到边")
                continue
            feat, _via = _step(model, f"{_dp} 圆角 R{_df['radius']:g}",
                               lambda e=edges, r=_df["radius"]: api.fillet_edges(
                                   model, e, r))
            api.set_feature_name(feat, _dfid)
            print(f"[build-v2] {_dfid} 延后圆角 R{_df['radius']:g} ({len(edges)} 条边)")
        except Exception as exc:
            warnings.append(f"{_dp}: {exc}")

    api.rebuild(model)
    vol = api.volume_m3(model)'''
oc, nc = crlf(old), crlf(new)
if t.count(oc) != 1:
    print("FAIL count", t.count(oc))
    sys.exit(1)
p.write_bytes(t.replace(oc, nc).encode("utf-8"))
print("OK")
